from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_wordbook_read,
    assert_wordbook_write,
    get_current_user,
    require_roles,
    write_audit_log,
)
from app.models import (
    AudioAsset,
    ImportJob,
    ImportRow,
    PracticeItem,
    User,
    Word,
    WordSentence,
    Wordbook,
    WordbookVersion,
    WordlistItem,
)
from app.services.audio_service import ensure_sentence_audio, ensure_word_audio, suggest_syllable_timestamps
from app.services.import_service import (
    auto_split_chunks,
    auto_split_syllables,
    build_canonical_key,
    confirm_publish_import_job,
    create_import_job,
    update_import_row,
)

router = APIRouter(prefix="/api", tags=["wordbooks_and_imports"])


class WordbookCreate(BaseModel):
    name: str
    book_type: str = "teacher"  # textbook (admin only) | teacher
    grade_id: Optional[int] = None
    visibility: str = "private"  # public_readonly | private | grade_shared
    textbook_edition: str = ""
    volume: str = ""
    unit: str = ""
    voice_profile_id: Optional[int] = None


class WordbookUpdate(BaseModel):
    name: Optional[str] = None
    visibility: Optional[str] = None
    unit: Optional[str] = None
    voice_profile_id: Optional[int] = None
    change_note: str = "更新词库"


class SentencePayload(BaseModel):
    english_text: str
    chinese_translation: str = ""
    sense_groups: Optional[list[dict]] = None


class WordCreate(BaseModel):
    spelling: str
    meaning: str
    pos: str = "n."
    phonetic: str = ""
    pronunciation_variant: str = "default"
    unit: str = ""
    reading_syllables: Optional[list[dict]] = None
    spelling_chunks: Optional[list[dict]] = None
    acceptable_answers: Optional[list[str]] = None
    pos_transforms: Optional[list[dict]] = None
    sentences: Optional[list[SentencePayload]] = None


class WordUpdate(BaseModel):
    spelling: Optional[str] = None
    meaning: Optional[str] = None
    pos: Optional[str] = None
    phonetic: Optional[str] = None
    pronunciation_variant: Optional[str] = None
    reading_syllables: Optional[list[dict]] = None
    spelling_chunks: Optional[list[dict]] = None
    acceptable_answers: Optional[list[str]] = None
    pos_transforms: Optional[list[dict]] = None
    is_active: Optional[bool] = None
    sentences: Optional[list[SentencePayload]] = None


class ImportRowPatch(BaseModel):
    parsed: dict
    selected_for_import: Optional[bool] = None


def _serialize_word(db: Session, w: Word) -> dict:
    audio = db.get(AudioAsset, w.audio_asset_id) if w.audio_asset_id else None
    sents = []
    for s in w.sentences:
        s_audio = db.get(AudioAsset, s.audio_asset_id) if s.audio_asset_id else None
        sents.append(
            {
                "id": s.id,
                "english_text": s.english_text,
                "chinese_translation": s.chinese_translation,
                "sense_groups": s.sense_groups_json or [],
                "audio_asset_id": s.audio_asset_id,
                "audio_url": f"/api/audio/assets/{s_audio.id}/stream" if s_audio else None,
                "audio_duration_ms": s_audio.duration_ms if s_audio else 0,
            }
        )
    return {
        "id": w.id,
        "wordbook_id": w.wordbook_id,
        "version_number": w.version_number,
        "canonical_key": w.canonical_key,
        "spelling": w.spelling,
        "meaning": w.meaning,
        "pos": w.pos,
        "phonetic": w.phonetic,
        "pronunciation_variant": w.pronunciation_variant,
        "textbook_edition": w.textbook_edition,
        "volume": w.volume,
        "unit": w.unit,
        "reading_syllables": w.reading_syllables_json or [],
        "spelling_chunks": w.spelling_chunks_json or [],
        "acceptable_answers": w.acceptable_answers_json or [w.spelling],
        "pos_transforms": w.pos_transforms_json or [],
        "is_active": w.is_active,
        "review_status": w.review_status,
        "audio": (
            {
                "id": audio.id,
                "version": audio.version,
                "source_type": audio.source_type,
                "pronunciation_variant": audio.pronunciation_variant,
                "duration_ms": audio.duration_ms,
                "review_status": audio.review_status,
                "url": f"/api/audio/assets/{audio.id}/stream",
            }
            if audio
            else None
        ),
        "sentences": sents,
    }


@router.get("/wordbooks")
def list_wordbooks(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    all_books = db.query(Wordbook).filter(Wordbook.status == "active").order_by(Wordbook.id.asc()).all()
    visible = []
    for b in all_books:
        try:
            assert_wordbook_read(db, user, b)
            word_count = db.query(Word).filter(Word.wordbook_id == b.id, Word.is_active == True).count()  # noqa: E712
            owner = db.get(User, b.owner_teacher_id) if b.owner_teacher_id else None
            can_edit = (
                user.role == "admin"
                or (b.book_type == "teacher" and user.role == "teacher" and b.owner_teacher_id == user.id)
            )
            visible.append(
                {
                    "id": b.id,
                    "name": b.name,
                    "book_type": b.book_type,
                    "owner_teacher_id": b.owner_teacher_id,
                    "owner_name": owner.display_name if owner else "教务处课本词库",
                    "grade_id": b.grade_id,
                    "visibility": b.visibility,
                    "textbook_edition": b.textbook_edition,
                    "volume": b.volume,
                    "unit": b.unit,
                    "voice_profile_id": b.voice_profile_id,
                    "current_version": b.current_version,
                    "word_count": word_count,
                    "can_edit": can_edit,
                }
            )
        except HTTPException:
            continue
    return visible


@router.post("/wordbooks")
def create_wordbook(
    req: WordbookCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    if req.book_type == "textbook":
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="仅管理员可创建课本单词表")
        visibility = "public_readonly"
        owner_id = None
    else:
        visibility = req.visibility if req.visibility in {"private", "grade_shared"} else "private"
        owner_id = user.id

    wb = Wordbook(
        name=req.name.strip(),
        book_type=req.book_type,
        owner_teacher_id=owner_id,
        grade_id=req.grade_id if req.grade_id is not None else user.grade_id,
        visibility=visibility,
        textbook_edition=req.textbook_edition.strip(),
        volume=req.volume.strip(),
        unit=req.unit.strip(),
        voice_profile_id=req.voice_profile_id,
        current_version=1,
    )
    db.add(wb)
    db.flush()
    db.add(WordbookVersion(wordbook_id=wb.id, version_number=1, change_note="初始创建", published_by=user.id))
    write_audit_log(db, user, "wordbook", wb.id, "create", after={"name": wb.name, "visibility": wb.visibility})
    db.commit()
    return {"id": wb.id, "name": wb.name, "book_type": wb.book_type, "visibility": wb.visibility, "current_version": wb.current_version}


@router.patch("/wordbooks/{wordbook_id}")
def update_wordbook(
    wordbook_id: int,
    req: WordbookUpdate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wb = db.get(Wordbook, wordbook_id)
    if not wb:
        raise HTTPException(status_code=404, detail="词库不存在")
    assert_wordbook_write(user, wb)
    before = {"name": wb.name, "visibility": wb.visibility, "current_version": wb.current_version}
    if req.name is not None:
        wb.name = req.name.strip()
    if req.visibility is not None and wb.book_type == "teacher":
        if req.visibility not in {"private", "grade_shared"}:
            raise HTTPException(status_code=400, detail="教师词库可见范围只能为 private 或 grade_shared")
        wb.visibility = req.visibility
    if req.unit is not None:
        wb.unit = req.unit
    if req.voice_profile_id is not None:
        wb.voice_profile_id = req.voice_profile_id

    wb.current_version += 1
    db.add(
        WordbookVersion(
            wordbook_id=wb.id,
            version_number=wb.current_version,
            change_note=req.change_note,
            published_by=user.id,
        )
    )
    write_audit_log(
        db,
        user,
        "wordbook",
        wb.id,
        "update",
        before=before,
        after={"name": wb.name, "visibility": wb.visibility, "current_version": wb.current_version},
    )
    db.commit()
    return {"id": wb.id, "name": wb.name, "visibility": wb.visibility, "current_version": wb.current_version}


@router.post("/wordbooks/{wordbook_id}/copy")
def copy_shared_wordbook(
    wordbook_id: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
):
    """允许同年级教师复制年级共享词库或课本词库到本人私有词库，原件不受影响。"""
    src = db.get(Wordbook, wordbook_id)
    if not src:
        raise HTTPException(status_code=404, detail="源词库不存在")
    assert_wordbook_read(db, user, src)

    new_wb = Wordbook(
        name=f"{src.name}（副本）",
        book_type="teacher",
        owner_teacher_id=user.id,
        grade_id=user.grade_id or src.grade_id,
        visibility="private",
        textbook_edition=src.textbook_edition,
        volume=src.volume,
        unit=src.unit,
        voice_profile_id=src.voice_profile_id,
        current_version=1,
    )
    db.add(new_wb)
    db.flush()
    db.add(WordbookVersion(wordbook_id=new_wb.id, version_number=1, change_note=f"复制自词库#{src.id}", published_by=user.id))

    src_words = db.query(Word).filter(Word.wordbook_id == src.id, Word.is_active == True).all()  # noqa: E712
    for w in src_words:
        nw = Word(
            wordbook_id=new_wb.id,
            version_number=1,
            canonical_key=w.canonical_key,
            spelling=w.spelling,
            meaning=w.meaning,
            pos=w.pos,
            phonetic=w.phonetic,
            pronunciation_variant=w.pronunciation_variant,
            textbook_edition=w.textbook_edition,
            volume=w.volume,
            unit=w.unit,
            reading_syllables_json=w.reading_syllables_json,
            spelling_chunks_json=w.spelling_chunks_json,
            acceptable_answers_json=w.acceptable_answers_json,
            pos_transforms_json=w.pos_transforms_json,
            audio_asset_id=w.audio_asset_id,
            owner_teacher_id=user.id,
            is_active=True,
        )
        db.add(nw)
        db.flush()
        for s in w.sentences:
            db.add(
                WordSentence(
                    word_id=nw.id,
                    english_text=s.english_text,
                    chinese_translation=s.chinese_translation,
                    sense_groups_json=s.sense_groups_json,
                    audio_asset_id=s.audio_asset_id,
                )
            )
    db.commit()
    return {"id": new_wb.id, "name": new_wb.name, "copied_words": len(src_words)}


@router.get("/wordbooks/{wordbook_id}/words")
def list_words(
    wordbook_id: int,
    include_inactive: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wb = db.get(Wordbook, wordbook_id)
    if not wb:
        raise HTTPException(status_code=404, detail="词库不存在")
    assert_wordbook_read(db, user, wb)
    q = db.query(Word).filter(Word.wordbook_id == wb.id)
    if not include_inactive:
        q = q.filter(Word.is_active == True)  # noqa: E712
    rows = q.order_by(Word.id.asc()).all()
    return [_serialize_word(db, w) for w in rows]


@router.post("/wordbooks/{wordbook_id}/words")
def add_word(
    wordbook_id: int,
    req: WordCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wb = db.get(Wordbook, wordbook_id)
    if not wb:
        raise HTTPException(status_code=404, detail="词库不存在")
    assert_wordbook_write(user, wb)

    syllables = req.reading_syllables if req.reading_syllables else auto_split_syllables(req.spelling)
    chunks = req.spelling_chunks if req.spelling_chunks else auto_split_chunks(req.spelling)
    # 确保选拼词块都有独立 chunk_id
    norm_chunks = [
        {"chunk_id": c.get("chunk_id") or f"c{idx + 1}", "text": c["text"], "order": c.get("order", idx + 1)}
        for idx, c in enumerate(chunks)
    ]

    wb.current_version += 1
    db.add(WordbookVersion(wordbook_id=wb.id, version_number=wb.current_version, change_note=f"新增单词 {req.spelling}", published_by=user.id))

    w = Word(
        wordbook_id=wb.id,
        version_number=wb.current_version,
        canonical_key=build_canonical_key(req.spelling, req.pos, req.meaning),
        spelling=req.spelling.strip(),
        meaning=req.meaning.strip(),
        pos=req.pos.strip() or "n.",
        phonetic=req.phonetic.strip(),
        pronunciation_variant=req.pronunciation_variant or "default",
        textbook_edition=wb.textbook_edition,
        volume=wb.volume,
        unit=req.unit or wb.unit,
        reading_syllables_json=syllables,
        spelling_chunks_json=norm_chunks,
        acceptable_answers_json=req.acceptable_answers or [req.spelling.strip()],
        pos_transforms_json=req.pos_transforms or [],
        owner_teacher_id=wb.owner_teacher_id,
        is_active=True,
    )
    db.add(w)
    db.flush()

    asset = ensure_word_audio(
        db,
        w,
        voice_profile_id=wb.voice_profile_id,
        pronunciation_variant=w.pronunciation_variant,
        source_type="tts_fallback",
        created_by=user.id,
    )
    w.reading_syllables_json = suggest_syllable_timestamps(w.reading_syllables_json, asset.duration_ms)

    for sp in req.sentences or []:
        sg = sp.sense_groups or [{"text": sp.english_text, "order": 1, "start_ms": None, "end_ms": None}]
        sent = WordSentence(
            word_id=w.id,
            english_text=sp.english_text.strip(),
            chinese_translation=sp.chinese_translation.strip(),
            sense_groups_json=sg,
        )
        db.add(sent)
        db.flush()
        ensure_sentence_audio(db, sent, voice_profile_id=wb.voice_profile_id, created_by=user.id)

    write_audit_log(db, user, "word", w.id, "create", after={"spelling": w.spelling, "wordbook_id": wb.id})
    db.commit()
    return _serialize_word(db, w)


@router.patch("/words/{word_id}")
def update_word(
    word_id: int,
    req: WordUpdate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    w = db.get(Word, word_id)
    if not w:
        raise HTTPException(status_code=404, detail="单词不存在")
    wb = db.get(Wordbook, w.wordbook_id)
    assert_wordbook_write(user, wb)

    before = {"spelling": w.spelling, "meaning": w.meaning, "pos": w.pos, "version": w.version_number}
    if req.spelling is not None:
        w.spelling = req.spelling.strip()
    if req.meaning is not None:
        w.meaning = req.meaning.strip()
    if req.pos is not None:
        w.pos = req.pos.strip()
    if req.phonetic is not None:
        w.phonetic = req.phonetic.strip()
    if req.pronunciation_variant is not None:
        w.pronunciation_variant = req.pronunciation_variant
    if req.reading_syllables is not None:
        w.reading_syllables_json = req.reading_syllables
    if req.spelling_chunks is not None:
        w.spelling_chunks_json = [
            {"chunk_id": c.get("chunk_id") or f"c{idx + 1}", "text": c["text"], "order": c.get("order", idx + 1)}
            for idx, c in enumerate(req.spelling_chunks)
        ]
    if req.acceptable_answers is not None:
        w.acceptable_answers_json = req.acceptable_answers
    if req.pos_transforms is not None:
        w.pos_transforms_json = req.pos_transforms
    if req.is_active is not None:
        w.is_active = req.is_active
    if req.sentences is not None:
        db.query(WordSentence).filter(WordSentence.word_id == w.id).delete()
        for sp in req.sentences:
            sg = sp.sense_groups or [{"text": sp.english_text, "order": 1, "start_ms": None, "end_ms": None}]
            sent = WordSentence(
                word_id=w.id,
                english_text=sp.english_text.strip(),
                chinese_translation=sp.chinese_translation.strip(),
                sense_groups_json=sg,
            )
            db.add(sent)
            db.flush()
            ensure_sentence_audio(db, sent, voice_profile_id=wb.voice_profile_id, created_by=user.id)

    w.canonical_key = build_canonical_key(w.spelling, w.pos, w.meaning)
    wb.current_version += 1
    w.version_number = wb.current_version
    db.add(WordbookVersion(wordbook_id=wb.id, version_number=wb.current_version, change_note=f"修改单词 {w.spelling}", published_by=user.id))
    write_audit_log(db, user, "word", w.id, "update", before=before, after={"spelling": w.spelling, "meaning": w.meaning, "version": w.version_number})
    db.commit()
    return _serialize_word(db, w)


@router.delete("/words/{word_id}")
def delete_or_deactivate_word(
    word_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """方案 4.4：已被历史任务或词单引用的单词不得物理删除，只能停用。"""
    w = db.get(Word, word_id)
    if not w:
        raise HTTPException(status_code=404, detail="单词不存在")
    wb = db.get(Wordbook, w.wordbook_id)
    assert_wordbook_write(user, wb)

    referenced = (
        db.query(PracticeItem).filter(PracticeItem.word_id == w.id).first() is not None
        or db.query(WordlistItem).filter(WordlistItem.word_id == w.id).first() is not None
    )
    if referenced:
        w.is_active = False
        write_audit_log(db, user, "word", w.id, "deactivate", after={"reason": "referenced_by_history"})
        db.commit()
        return {"id": w.id, "action": "deactivated", "message": "该单词已被历史练习或词单引用，已安全停用（未物理删除）"}

    db.delete(w)
    write_audit_log(db, user, "word", word_id, "delete")
    db.commit()
    return {"id": word_id, "action": "deleted"}


# ==================== 文件导入（Excel / Word / 截图 OCR 校对发布） ====================


@router.post("/wordbooks/{wordbook_id}/imports")
async def upload_import_file(
    wordbook_id: int,
    file_type: str = Form(...),  # excel | word | ocr
    ocr_hint_text: Optional[str] = Form(default=None),
    file: UploadFile = File(...),
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    wb = db.get(Wordbook, wordbook_id)
    if not wb:
        raise HTTPException(status_code=404, detail="词库不存在")
    assert_wordbook_write(user, wb)

    raw = await file.read()
    job = create_import_job(
        db=db,
        wordbook=wb,
        teacher_id=user.id,
        file_type=file_type,
        filename=file.filename or f"upload.{file_type}",
        file_bytes=raw,
        ocr_hint_text=ocr_hint_text,
    )
    write_audit_log(db, user, "import_job", job.id, "upload_parse", after={"file_type": file_type, "status": job.status, "total_rows": job.total_rows})
    db.commit()
    return _serialize_import_job(db, job)


@router.get("/imports/{job_id}")
def get_import_job(
    job_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    job = db.get(ImportJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="导入任务不存在")
    if user.role == "teacher" and job.owner_teacher_id != user.id:
        raise HTTPException(status_code=403, detail="无权查看其他教师的导入任务")
    return _serialize_import_job(db, job)


@router.patch("/imports/{job_id}/rows/{row_id}")
def edit_import_row(
    job_id: int,
    row_id: int,
    req: ImportRowPatch,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    job = db.get(ImportJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="导入任务不存在")
    if user.role == "teacher" and job.owner_teacher_id != user.id:
        raise HTTPException(status_code=403, detail="无权编辑其他教师的导入任务")
    row = db.get(ImportRow, row_id)
    if not row or row.job_id != job.id:
        raise HTTPException(status_code=404, detail="导入行不存在")
    update_import_row(db, row, req.parsed, req.selected_for_import)
    return _serialize_import_job(db, job)


@router.post("/imports/{job_id}/confirm")
def confirm_import_job(
    job_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    job = db.get(ImportJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="导入任务不存在")
    wb = db.get(Wordbook, job.wordbook_id)
    assert_wordbook_write(user, wb)
    try:
        words = confirm_publish_import_job(db, job, wb, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    write_audit_log(db, user, "import_job", job.id, "confirm_publish", after={"imported_rows": len(words)})
    db.commit()
    return {
        "job_id": job.id,
        "status": job.status,
        "imported_count": len(words),
        "word_ids": [w.id for w in words],
    }


def _serialize_import_job(db: Session, job: ImportJob) -> dict:
    rows = db.query(ImportRow).filter(ImportRow.job_id == job.id).order_by(ImportRow.row_index.asc()).all()
    return {
        "id": job.id,
        "wordbook_id": job.wordbook_id,
        "file_type": job.file_type,
        "original_filename": job.original_filename,
        "status": job.status,
        "error_message": job.error_message,
        "total_rows": job.total_rows,
        "valid_rows": job.valid_rows,
        "imported_rows": job.imported_rows,
        "rows": [
            {
                "id": r.id,
                "row_index": r.row_index,
                "raw_text": r.raw_text,
                "parsed": r.parsed_json,
                "issues": r.issues_json,
                "is_duplicate": r.is_duplicate,
                "is_valid": r.is_valid,
                "selected_for_import": r.selected_for_import,
                "imported_word_id": r.imported_word_id,
            }
            for r in rows
        ],
    }
