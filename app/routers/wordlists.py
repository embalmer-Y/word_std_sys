import random
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_class_access,
    assert_wordbook_read,
    assert_wordlist_access,
    get_current_user,
    get_student_class_ids,
    require_roles,
    write_audit_log,
)
from app.models import SchoolClass, User, Word, Wordbook, Wordlist, WordlistItem

router = APIRouter(prefix="/api/wordlists", tags=["wordlists"])


class WordlistCreate(BaseModel):
    name: str
    class_id: Optional[int] = None
    purpose: str = "general"  # general | morning_reading | self_checkin | weekly_clearance
    word_ids: list[int] = []
    wordbook_ids: list[int] = []
    is_open_for_self_checkin: bool = True
    allowed_difficulty: Optional[dict] = None


class WordlistReorderReq(BaseModel):
    word_ids: list[int]
    highlighted_word_ids: Optional[list[int]] = None


class WordlistValidateReq(BaseModel):
    word_count: int = 20
    question_types: list[str] = ["en_to_zh"]


def validate_wordlist_for_practice(db: Session, wordlist_id: int, word_count: int, question_types: list[str]) -> dict:
    """方案第 5 章：发布或开练前严格检查可用词数与题型所需字段，不得静默减题。"""
    items = (
        db.query(Word)
        .join(WordlistItem, WordlistItem.word_id == Word.id)
        .filter(WordlistItem.wordlist_id == wordlist_id, Word.is_active == True)  # noqa: E712
        .order_by(WordlistItem.sort_order.asc())
        .all()
    )
    problems = []
    eligible_by_type = {}
    for qt in question_types:
        ok_words = []
        missing = []
        for w in items:
            if qt == "en_to_zh":
                valid = bool(w.spelling and w.meaning)
            elif qt == "zh_to_en":
                valid = bool(w.spelling and w.meaning)
            elif qt == "chunk_spelling":
                valid = bool(w.spelling_chunks_json and len(w.spelling_chunks_json) >= 1)
            elif qt == "listen_to_zh":
                valid = bool(w.audio_asset_id and w.meaning)
            elif qt == "pos_transform":
                valid = bool(w.pos_transforms_json and len(w.pos_transforms_json) >= 1)
            else:
                valid = False
            if valid:
                ok_words.append(w.id)
            else:
                missing.append(w.spelling)
        eligible_by_type[qt] = len(ok_words)
        if not ok_words:
            problems.append(f"题型 [{qt}] 缺少具备所需数据的单词（缺失示例: {', '.join(missing[:5])}）")

    # 若单一题型，该题型可用词必须 >= word_count；混合题型要求总可用词 >= word_count
    if len(items) < word_count:
        problems.append(f"词单有效单词数不足：当前 {len(items)} 词，要求 {word_count} 词")
    elif len(question_types) == 1 and eligible_by_type.get(question_types[0], 0) < word_count:
        qt = question_types[0]
        problems.append(f"题型 [{qt}] 满足数据条件的单词仅 {eligible_by_type[qt]} 个，不足 {word_count} 词")

    return {
        "valid": len(problems) == 0,
        "total_active_words": len(items),
        "eligible_by_type": eligible_by_type,
        "problems": problems,
    }


@router.get("")
def list_wordlists(
    purpose: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Wordlist).filter(Wordlist.status == "active")
    if purpose:
        q = q.filter(Wordlist.purpose == purpose)

    if user.role == "teacher":
        q = q.filter(Wordlist.owner_teacher_id == user.id)
    elif user.role == "student":
        cids = get_student_class_ids(db, user.id)
        teacher_ids = [
            r[0]
            for r in db.query(SchoolClass.owner_teacher_id).filter(SchoolClass.id.in_(cids)).all()
        ] if cids else []
        q = q.filter(Wordlist.is_open_for_self_checkin == True)  # noqa: E712
        if cids or teacher_ids:
            q = q.filter((Wordlist.class_id.in_(cids)) | ((Wordlist.class_id.is_(None)) & (Wordlist.owner_teacher_id.in_(teacher_ids))))
        else:
            q = q.filter(False)

    rows = q.order_by(Wordlist.id.desc()).all()
    out = []
    for wl in rows:
        cnt = db.query(WordlistItem).filter(WordlistItem.wordlist_id == wl.id).count()
        out.append(
            {
                "id": wl.id,
                "name": wl.name,
                "owner_teacher_id": wl.owner_teacher_id,
                "class_id": wl.class_id,
                "purpose": wl.purpose,
                "is_open_for_self_checkin": wl.is_open_for_self_checkin,
                "allowed_difficulty": wl.allowed_difficulty_json,
                "version": wl.version,
                "word_count": cnt,
            }
        )
    return out


@router.post("")
def create_wordlist(
    req: WordlistCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    if req.class_id is not None:
        assert_class_access(db, user, req.class_id)

    # 从 word_ids 和/或 wordbook_ids 收集单词，并做权限检查与跨词库 canonical_key 去重
    candidate_words: list[Word] = []
    if req.wordbook_ids:
        for wb_id in req.wordbook_ids:
            wb = db.get(Wordbook, wb_id)
            if not wb:
                continue
            assert_wordbook_read(db, user, wb)
            candidate_words.extend(
                db.query(Word).filter(Word.wordbook_id == wb.id, Word.is_active == True).order_by(Word.id.asc()).all()  # noqa: E712
            )
    if req.word_ids:
        for wid in req.word_ids:
            w = db.get(Word, wid)
            if not w or not w.is_active:
                continue
            wb = db.get(Wordbook, w.wordbook_id)
            assert_wordbook_read(db, user, wb)
            candidate_words.append(w)

    deduped: list[Word] = []
    seen_canonical: set[str] = set()
    for w in candidate_words:
        if w.canonical_key in seen_canonical:
            continue
        seen_canonical.add(w.canonical_key)
        deduped.append(w)

    if not deduped:
        raise HTTPException(status_code=400, detail="词单至少需要包含 1 个有效单词")

    wl = Wordlist(
        name=req.name.strip(),
        owner_teacher_id=user.id,
        class_id=req.class_id,
        purpose=req.purpose,
        source_scope_json={"wordbook_ids": req.wordbook_ids, "initial_word_ids": req.word_ids},
        is_open_for_self_checkin=req.is_open_for_self_checkin,
        allowed_difficulty_json=req.allowed_difficulty
        or {
            "word_counts": [20, 30, 50],
            "seconds_per_question": [3, 5, 8, 10],
            "question_types": ["en_to_zh", "zh_to_en", "chunk_spelling", "listen_to_zh", "pos_transform"],
        },
        version=1,
    )
    db.add(wl)
    db.flush()
    for idx, w in enumerate(deduped, start=1):
        db.add(WordlistItem(wordlist_id=wl.id, word_id=w.id, sort_order=idx, is_highlighted=False))

    write_audit_log(db, user, "wordlist", wl.id, "create", after={"name": wl.name, "word_count": len(deduped)})
    db.commit()
    return {"id": wl.id, "name": wl.name, "word_count": len(deduped), "version": wl.version}


@router.get("/{wordlist_id}")
def get_wordlist_detail(
    wordlist_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wl = db.get(Wordlist, wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, user, wl, write=False)
    items = (
        db.query(WordlistItem, Word)
        .join(Word, Word.id == WordlistItem.word_id)
        .filter(WordlistItem.wordlist_id == wl.id)
        .order_by(WordlistItem.sort_order.asc())
        .all()
    )
    return {
        "id": wl.id,
        "name": wl.name,
        "owner_teacher_id": wl.owner_teacher_id,
        "class_id": wl.class_id,
        "purpose": wl.purpose,
        "is_open_for_self_checkin": wl.is_open_for_self_checkin,
        "allowed_difficulty": wl.allowed_difficulty_json,
        "version": wl.version,
        "items": [
            {
                "item_id": it.id,
                "word_id": w.id,
                "sort_order": it.sort_order,
                "is_highlighted": it.is_highlighted,
                "spelling": w.spelling,
                "meaning": w.meaning,
                "pos": w.pos,
                "phonetic": w.phonetic,
                "is_active": w.is_active,
                "has_audio": bool(w.audio_asset_id),
                "has_chunks": bool(w.spelling_chunks_json),
                "has_pos_transforms": bool(w.pos_transforms_json),
            }
            for it, w in items
        ],
    }


@router.put("/{wordlist_id}/reorder")
def reorder_wordlist(
    wordlist_id: int,
    req: WordlistReorderReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wl = db.get(Wordlist, wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, user, wl, write=True)

    highlighted_set = set(req.highlighted_word_ids or [])
    existing = {it.word_id: it for it in db.query(WordlistItem).filter(WordlistItem.wordlist_id == wl.id).all()}
    order = 1
    for wid in req.word_ids:
        if wid in existing:
            existing[wid].sort_order = order
            if req.highlighted_word_ids is not None:
                existing[wid].is_highlighted = wid in highlighted_set
            order += 1
    wl.version += 1
    db.commit()
    return {"id": wl.id, "version": wl.version}


@router.post("/{wordlist_id}/shuffle")
def shuffle_wordlist(
    wordlist_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wl = db.get(Wordlist, wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, user, wl, write=True)

    items = db.query(WordlistItem).filter(WordlistItem.wordlist_id == wl.id).all()
    random.shuffle(items)
    for idx, it in enumerate(items, start=1):
        it.sort_order = idx
    wl.version += 1
    db.commit()
    return {"id": wl.id, "version": wl.version, "new_order": [it.word_id for it in items]}


@router.post("/{wordlist_id}/validate")
def validate_wordlist(
    wordlist_id: int,
    req: WordlistValidateReq,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wl = db.get(Wordlist, wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, user, wl, write=False)
    return validate_wordlist_for_practice(db, wl.id, req.word_count, req.question_types)
