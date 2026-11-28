from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import (
    assert_wordbook_read,
    assert_wordbook_write,
    get_current_user,
    require_roles,
    write_audit_log,
)
from app.models import AudioAsset, User, VoiceProfile, Word, Wordbook
from app.services.audio_service import (
    ensure_default_voice_profiles,
    ensure_word_audio,
    save_uploaded_word_audio,
    suggest_syllable_timestamps,
)

router = APIRouter(prefix="/api/audio", tags=["audio_center"])


class RegenerateAudioReq(BaseModel):
    voice_profile_id: Optional[int] = None
    pronunciation_variant: Optional[str] = None
    source_type: str = "tts_fallback"


class SyllableTimestampUpdate(BaseModel):
    reading_syllables: list[dict]


@router.get("/voice-profiles")
def list_voice_profiles(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    profiles = ensure_default_voice_profiles(db)
    return [
        {
            "id": p.id,
            "name": p.name,
            "accent": p.accent,
            "voice_id": p.voice_id,
            "rate": p.rate,
            "pitch": p.pitch,
            "pause_ms": p.pause_ms,
            "is_default": p.is_default,
            "description": p.description,
        }
        for p in profiles
    ]


@router.post("/wordbooks/{wordbook_id}/batch-generate")
def batch_generate_missing_audio(
    wordbook_id: int,
    voice_profile_id: Optional[int] = None,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wb = db.get(Wordbook, wordbook_id)
    if not wb:
        raise HTTPException(status_code=404, detail="词库不存在")
    assert_wordbook_write(user, wb)
    words = db.query(Word).filter(Word.wordbook_id == wb.id, Word.is_active == True).all()  # noqa: E712
    generated = 0
    for w in words:
        if not w.audio_asset_id:
            asset = ensure_word_audio(
                db,
                w,
                voice_profile_id=voice_profile_id or wb.voice_profile_id,
                source_type="tts_fallback",
                created_by=user.id,
            )
            w.reading_syllables_json = suggest_syllable_timestamps(w.reading_syllables_json, asset.duration_ms)
            generated += 1
    db.commit()
    return {"wordbook_id": wb.id, "total_words": len(words), "generated": generated}


@router.post("/words/{word_id}/regenerate")
def regenerate_word_audio(
    word_id: int,
    req: RegenerateAudioReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """按指定声音配置或一词多音变体重新生成新版本音频（保留旧版本以供历史快照复核）。"""
    w = db.get(Word, word_id)
    if not w:
        raise HTTPException(status_code=404, detail="单词不存在")
    wb = db.get(Wordbook, w.wordbook_id)
    assert_wordbook_write(user, wb)

    old_asset_id = w.audio_asset_id
    asset = ensure_word_audio(
        db,
        w,
        voice_profile_id=req.voice_profile_id or wb.voice_profile_id,
        pronunciation_variant=req.pronunciation_variant or w.pronunciation_variant,
        source_type=req.source_type,
        created_by=user.id,
        force_new_version=True,
    )
    write_audit_log(
        db,
        user,
        "word_audio",
        w.id,
        "regenerate",
        before={"audio_asset_id": old_asset_id},
        after={"audio_asset_id": asset.id, "version": asset.version, "variant": asset.pronunciation_variant},
    )
    db.commit()
    return {
        "audio_asset_id": asset.id,
        "version": asset.version,
        "source_type": asset.source_type,
        "pronunciation_variant": asset.pronunciation_variant,
        "duration_ms": asset.duration_ms,
        "url": f"/api/audio/assets/{asset.id}/stream",
    }


@router.post("/words/{word_id}/upload")
async def upload_word_audio(
    word_id: int,
    source_type: str = Form(default="teacher_locked"),
    pronunciation_variant: str = Form(default="default"),
    file: UploadFile = File(...),
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """教师上传替换并锁定音频：优先级最高，生成新版本，历史快照继续保留原版本音频。"""
    w = db.get(Word, word_id)
    if not w:
        raise HTTPException(status_code=404, detail="单词不存在")
    wb = db.get(Wordbook, w.wordbook_id)
    assert_wordbook_write(user, wb)

    old_asset_id = w.audio_asset_id
    raw = await file.read()
    try:
        asset = save_uploaded_word_audio(
            db=db,
            word=w,
            file_bytes=raw,
            filename=file.filename or "upload.wav",
            source_type=source_type,
            pronunciation_variant=pronunciation_variant,
            actor_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    write_audit_log(
        db,
        user,
        "word_audio",
        w.id,
        "upload_replace",
        before={"audio_asset_id": old_asset_id},
        after={"audio_asset_id": asset.id, "version": asset.version, "source_type": asset.source_type},
    )
    db.commit()
    return {
        "audio_asset_id": asset.id,
        "version": asset.version,
        "source_type": asset.source_type,
        "review_status": asset.review_status,
        "duration_ms": asset.duration_ms,
        "url": f"/api/audio/assets/{asset.id}/stream",
    }


@router.get("/words/{word_id}/versions")
def list_word_audio_versions(
    word_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    w = db.get(Word, word_id)
    if not w:
        raise HTTPException(status_code=404, detail="单词不存在")
    wb = db.get(Wordbook, w.wordbook_id)
    assert_wordbook_read(db, user, wb)
    assets = (
        db.query(AudioAsset)
        .filter(AudioAsset.word_id == w.id)
        .order_by(AudioAsset.version.desc())
        .all()
    )
    return [
        {
            "id": a.id,
            "version": a.version,
            "source_type": a.source_type,
            "pronunciation_variant": a.pronunciation_variant,
            "duration_ms": a.duration_ms,
            "review_status": a.review_status,
            "is_current": a.is_current,
            "url": f"/api/audio/assets/{a.id}/stream",
            "created_at": a.created_at.isoformat(),
        }
        for a in assets
    ]


@router.put("/words/{word_id}/syllables")
def update_word_syllables(
    word_id: int,
    req: SyllableTimestampUpdate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """教师手工修正分音节朗读文本与音频起止时间戳（不影响选拼词块）。"""
    w = db.get(Word, word_id)
    if not w:
        raise HTTPException(status_code=404, detail="单词不存在")
    wb = db.get(Wordbook, w.wordbook_id)
    assert_wordbook_write(user, wb)
    w.reading_syllables_json = req.reading_syllables
    db.commit()
    return {"word_id": w.id, "reading_syllables": w.reading_syllables_json}


@router.get("/assets/{asset_id}/stream")
def stream_audio_asset(
    asset_id: int,
    token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """受控音频流访问（避免猜测路径直读存储目录；支持前端 <audio src="...?token=..."> 鉴权）。"""
    from app.security import decode_access_token

    if token:
        if not decode_access_token(token):
            raise HTTPException(status_code=401, detail="音频访问令牌无效")
    asset = db.get(AudioAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="音频资源不存在")
    full_path = settings.storage_dir / asset.file_path
    if not full_path.exists():
        raise HTTPException(status_code=404, detail="音频文件缺失")
    return FileResponse(str(full_path), media_type=asset.mime_type)
