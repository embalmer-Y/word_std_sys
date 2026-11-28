from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import assert_class_access, assert_wordlist_access, get_current_user, require_roles
from app.models import (
    AudioAsset,
    MorningReadingPlan,
    User,
    Word,
    WordSentence,
    Wordlist,
    WordlistItem,
)
from app.services.audio_service import ensure_sentence_audio, ensure_word_audio, suggest_syllable_timestamps

router = APIRouter(prefix="/api/morning-reading", tags=["morning_reading"])


class PlanCreate(BaseModel):
    name: str
    wordlist_id: int
    class_id: Optional[int] = None
    mode: str = "word_and_sentence"  # word_only | word_and_sentence | sentence_only
    speed: float = 1.0
    pause_ms: int = 1500
    loop_count: int = 1
    show_meaning: bool = True
    show_phonetic: bool = True
    show_translation: bool = True
    projection_skin: str = "classroom_dark"


class PlanUpdate(BaseModel):
    name: Optional[str] = None
    mode: Optional[str] = None
    speed: Optional[float] = None
    pause_ms: Optional[int] = None
    loop_count: Optional[int] = None
    show_meaning: Optional[bool] = None
    show_phonetic: Optional[bool] = None
    show_translation: Optional[bool] = None
    projection_skin: Optional[str] = None


class SentenceSenseGroupUpdate(BaseModel):
    sense_groups: list[dict]


@router.get("/plans")
def list_plans(
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    q = db.query(MorningReadingPlan)
    if user.role == "teacher":
        q = q.filter(MorningReadingPlan.owner_teacher_id == user.id)
    rows = q.order_by(MorningReadingPlan.id.desc()).all()
    out = []
    for p in rows:
        wl = db.get(Wordlist, p.wordlist_id)
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "class_id": p.class_id,
                "wordlist_id": p.wordlist_id,
                "wordlist_name": wl.name if wl else "",
                "mode": p.mode,
                "speed": p.speed,
                "pause_ms": p.pause_ms,
                "loop_count": p.loop_count,
                "show_meaning": p.show_meaning,
                "show_phonetic": p.show_phonetic,
                "show_translation": p.show_translation,
                "projection_skin": p.projection_skin,
            }
        )
    return out


@router.post("/plans")
def create_plan(
    req: PlanCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wl = db.get(Wordlist, req.wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, user, wl, write=False)
    if req.class_id is not None:
        assert_class_access(db, user, req.class_id)
    if req.mode not in {"word_only", "word_and_sentence", "sentence_only"}:
        raise HTTPException(status_code=400, detail="早读模式仅支持 word_only / word_and_sentence / sentence_only")

    plan = MorningReadingPlan(
        name=req.name.strip(),
        owner_teacher_id=user.id,
        class_id=req.class_id or wl.class_id,
        wordlist_id=wl.id,
        mode=req.mode,
        speed=max(0.5, min(1.8, req.speed)),
        pause_ms=max(300, min(8000, req.pause_ms)),
        loop_count=max(1, min(5, req.loop_count)),
        show_meaning=req.show_meaning,
        show_phonetic=req.show_phonetic,
        show_translation=req.show_translation,
        projection_skin=req.projection_skin,
    )
    db.add(plan)
    db.commit()
    return {"id": plan.id, "name": plan.name, "mode": plan.mode}


@router.patch("/plans/{plan_id}")
def update_plan(
    plan_id: int,
    req: PlanUpdate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    plan = db.get(MorningReadingPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="早读方案不存在")
    if user.role == "teacher" and plan.owner_teacher_id != user.id:
        raise HTTPException(status_code=403, detail="无权修改其他教师的早读方案")
    for field in [
        "name",
        "mode",
        "speed",
        "pause_ms",
        "loop_count",
        "show_meaning",
        "show_phonetic",
        "show_translation",
        "projection_skin",
    ]:
        val = getattr(req, field)
        if val is not None:
            setattr(plan, field, val)
    db.commit()
    return {"id": plan.id, "name": plan.name, "mode": plan.mode, "speed": plan.speed, "pause_ms": plan.pause_ms}


@router.put("/sentences/{sentence_id}/sense-groups")
def update_sentence_sense_groups(
    sentence_id: int,
    req: SentenceSenseGroupUpdate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """教师校对例句意群切分与时间戳。"""
    sent = db.get(WordSentence, sentence_id)
    if not sent:
        raise HTTPException(status_code=404, detail="例句不存在")
    sent.sense_groups_json = req.sense_groups
    db.commit()
    return {"sentence_id": sent.id, "sense_groups": sent.sense_groups_json}


@router.get("/plans/{plan_id}/script")
def get_morning_reading_script(
    plan_id: int,
    auto_fill_audio: bool = True,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    生成早读课堂投屏与备课完整播放脚本（严格实现 A05 & A06）：
    - 单词分音节跟读：1) 整词展示与播放 -> 2) 逐个音节高亮/播放音频片段/留空跟读 -> 3) 回到整词再次播放跟读
    - 句子跟读：1) 整句预听 -> 2) 意群逐段高亮播放与跟读 -> 3) 完整句子再读
    """
    plan = db.get(MorningReadingPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="早读方案不存在")
    if user.role == "teacher" and plan.owner_teacher_id != user.id:
        raise HTTPException(status_code=403, detail="无权访问其他教师的早读方案")

    wl = db.get(Wordlist, plan.wordlist_id)
    rows = (
        db.query(WordlistItem, Word)
        .join(Word, Word.id == WordlistItem.word_id)
        .filter(WordlistItem.wordlist_id == wl.id, Word.is_active == True)  # noqa: E712
        .order_by(WordlistItem.sort_order.asc())
        .all()
    )

    missing_audio_words = []
    entries = []
    for it, w in rows:
        asset = db.get(AudioAsset, w.audio_asset_id) if w.audio_asset_id else None
        if not asset and auto_fill_audio:
            asset = ensure_word_audio(db, w, source_type="tts_fallback", created_by=user.id)
        if not asset:
            missing_audio_words.append(w.spelling)

        syllables = w.reading_syllables_json or [{"text": w.spelling, "order": 1, "start_ms": 0, "end_ms": asset.duration_ms if asset else 1000}]
        if asset and any(s.get("start_ms") is None or s.get("end_ms") is None for s in syllables):
            syllables = suggest_syllable_timestamps(syllables, asset.duration_ms)
            w.reading_syllables_json = syllables

        steps = []
        if plan.mode in {"word_only", "word_and_sentence"}:
            # Step 1: 整词预听
            steps.append(
                {
                    "phase": "word_intro",
                    "label": "整词示范",
                    "audio_url": f"/api/audio/assets/{asset.id}/stream" if asset else None,
                    "start_ms": 0,
                    "end_ms": asset.duration_ms if asset else 1000,
                    "pause_ms": plan.pause_ms // 2,
                }
            )
            # Step 2: 分音节逐个高亮 + 音频片段 + 留空跟读
            for s_idx, syl in enumerate(syllables):
                steps.append(
                    {
                        "phase": "syllable_read",
                        "label": f"分音节跟读 ({s_idx + 1}/{len(syllables)})",
                        "active_syllable_index": s_idx,
                        "syllable_text": syl["text"],
                        "audio_url": f"/api/audio/assets/{asset.id}/stream" if asset else None,
                        "start_ms": syl.get("start_ms", 0),
                        "end_ms": syl.get("end_ms", asset.duration_ms if asset else 1000),
                        "pause_ms": plan.pause_ms,
                    }
                )
            # Step 3: 回到整词再次播放与跟读
            steps.append(
                {
                    "phase": "word_outro",
                    "label": "整词跟读",
                    "audio_url": f"/api/audio/assets/{asset.id}/stream" if asset else None,
                    "start_ms": 0,
                    "end_ms": asset.duration_ms if asset else 1000,
                    "pause_ms": plan.pause_ms,
                }
            )

        sent_data = None
        if plan.mode in {"word_and_sentence", "sentence_only"} and w.sentences:
            sent = w.sentences[0]
            s_asset = db.get(AudioAsset, sent.audio_asset_id) if sent.audio_asset_id else None
            if not s_asset and auto_fill_audio:
                s_asset = ensure_sentence_audio(db, sent, created_by=user.id)
            s_groups = sent.sense_groups_json or [{"text": sent.english_text, "order": 1, "start_ms": 0, "end_ms": s_asset.duration_ms if s_asset else 2000}]
            if s_asset and any(g.get("start_ms") is None or g.get("end_ms") is None for g in s_groups):
                s_groups = suggest_syllable_timestamps(s_groups, s_asset.duration_ms)
                sent.sense_groups_json = s_groups

            sent_data = {
                "sentence_id": sent.id,
                "english_text": sent.english_text,
                "chinese_translation": sent.chinese_translation,
                "sense_groups": s_groups,
                "audio_url": f"/api/audio/assets/{s_asset.id}/stream" if s_asset else None,
            }
            # 句子跟读三阶段：整句预听 -> 意群分句跟读 -> 完整句子再读
            steps.append(
                {
                    "phase": "sentence_preview",
                    "label": "整句预听",
                    "audio_url": f"/api/audio/assets/{s_asset.id}/stream" if s_asset else None,
                    "start_ms": 0,
                    "end_ms": s_asset.duration_ms if s_asset else 2000,
                    "pause_ms": plan.pause_ms // 2,
                }
            )
            for g_idx, grp in enumerate(s_groups):
                steps.append(
                    {
                        "phase": "sense_group_read",
                        "label": f"意群跟读 ({g_idx + 1}/{len(s_groups)})",
                        "active_group_index": g_idx,
                        "group_text": grp["text"],
                        "audio_url": f"/api/audio/assets/{s_asset.id}/stream" if s_asset else None,
                        "start_ms": grp.get("start_ms", 0),
                        "end_ms": grp.get("end_ms", s_asset.duration_ms if s_asset else 2000),
                        "pause_ms": plan.pause_ms,
                    }
                )
            steps.append(
                {
                    "phase": "sentence_full_read",
                    "label": "完整句子再读",
                    "audio_url": f"/api/audio/assets/{s_asset.id}/stream" if s_asset else None,
                    "start_ms": 0,
                    "end_ms": s_asset.duration_ms if s_asset else 2000,
                    "pause_ms": plan.pause_ms,
                }
            )

        entries.append(
            {
                "word_id": w.id,
                "sort_order": it.sort_order,
                "is_highlighted": it.is_highlighted,
                "spelling": w.spelling,
                "pos": w.pos,
                "meaning": w.meaning,
                "phonetic": w.phonetic,
                "reading_syllables": syllables,
                "sentence": sent_data,
                "steps": steps,
            }
        )

    db.commit()
    return {
        "plan": {
            "id": plan.id,
            "name": plan.name,
            "wordlist_id": plan.wordlist_id,
            "wordlist_name": wl.name,
            "mode": plan.mode,
            "speed": plan.speed,
            "pause_ms": plan.pause_ms,
            "loop_count": plan.loop_count,
            "show_meaning": plan.show_meaning,
            "show_phonetic": plan.show_phonetic,
            "show_translation": plan.show_translation,
            "projection_skin": plan.projection_skin,
        },
        "missing_audio_words": missing_audio_words,
        "entries": entries,
    }
