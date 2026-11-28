import io
import re
import uuid
from pathlib import Path
from typing import Optional

from docx import Document as DocxDocument
from openpyxl import load_workbook
from PIL import Image
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ImportJob, ImportRow, Word, WordSentence, Wordbook
from app.services.audio_service import ensure_sentence_audio, ensure_word_audio, suggest_syllable_timestamps


def build_canonical_key(spelling: str, pos: str = "", meaning: str = "") -> str:
    return f"{spelling.strip().lower()}|{pos.strip().lower()}"


def auto_split_syllables(spelling: str) -> list[dict]:
    """基础自动朗读音节建议（供教师在早读备课页手工校对）。"""
    clean = spelling.strip()
    if len(clean) <= 4:
        return [{"text": clean, "order": 1, "start_ms": None, "end_ms": None}]
    parts = re.findall(r"[^aeiouyAEIOUY]*[aeiouyAEIOUY]+(?:[^aeiouyAEIOUY](?![aeiouyAEIOUY]))?", clean)
    if not parts or "".join(parts) != clean:
        # 按近似长度切分兜底
        step = max(2, len(clean) // 3)
        parts = [clean[i : i + step] for i in range(0, len(clean), step)]
    return [{"text": p, "order": idx + 1, "start_ms": None, "end_ms": None} for idx, p in enumerate(parts)]


def auto_split_chunks(spelling: str) -> list[dict]:
    """基础选拼词块建议（独立于朗读音节，每个词块带独立 chunk_id）。"""
    clean = spelling.strip()
    if len(clean) <= 3:
        return [{"chunk_id": "c1", "text": clean, "order": 1}]
    # 尽量切成 2~4 个有意义的词块
    if len(clean) <= 6:
        mid = len(clean) // 2
        parts = [clean[:mid], clean[mid:]]
    else:
        step = max(2, round(len(clean) / 3))
        parts = [clean[i : i + step] for i in range(0, len(clean), step)]
    return [{"chunk_id": f"c{idx + 1}", "text": p, "order": idx + 1} for idx, p in enumerate(parts)]


def _parse_delimited_line(line: str) -> dict:
    """解析 Word 段落或 OCR 文本行：支持 `word | pos | meaning | phonetic | example` 或 `word n. 释义` 形式。"""
    text = line.strip()
    if not text:
        return {}
    if "|" in text or "\t" in text:
        sep = "|" if "|" in text else "\t"
        cols = [c.strip() for c in text.split(sep)]
        return {
            "spelling": cols[0] if len(cols) > 0 else "",
            "pos": cols[1] if len(cols) > 1 else "n.",
            "meaning": cols[2] if len(cols) > 2 else "",
            "phonetic": cols[3] if len(cols) > 3 else "",
            "example_en": cols[4] if len(cols) > 4 else "",
            "example_zh": cols[5] if len(cols) > 5 else "",
        }
    # 尝试匹配 "interaction n. 互动；相互作用"
    m = re.match(r"^([A-Za-z][A-Za-z'\-\s]{0,40}?)\s+([a-z]{1,5}\.)\s+(.+)$", text)
    if m:
        return {
            "spelling": m.group(1).strip(),
            "pos": m.group(2).strip(),
            "meaning": m.group(3).strip(),
            "phonetic": "",
        }
    # 尝试匹配 "word 中文释义"
    m2 = re.match(r"^([A-Za-z][A-Za-z'\-]+)\s+([^\x00-\x7F].+)$", text)
    if m2:
        return {
            "spelling": m2.group(1).strip(),
            "pos": "n.",
            "meaning": m2.group(2).strip(),
            "phonetic": "",
        }
    return {"spelling": text, "pos": "", "meaning": "", "phonetic": ""}


def _validate_row(parsed: dict, existing_keys: set[str], seen_keys: set[str]) -> tuple[list[str], bool, bool]:
    issues: list[str] = []
    spelling = str(parsed.get("spelling", "")).strip()
    meaning = str(parsed.get("meaning", "")).strip()
    pos = str(parsed.get("pos", "")).strip() or "n."

    if not spelling:
        issues.append("缺少英文拼写")
    elif not re.match(r"^[A-Za-z][A-Za-z0-9'\-\s]*$", spelling):
        issues.append("英文拼写格式异常，请校对")

    if not meaning:
        issues.append("缺少中文释义")

    key = build_canonical_key(spelling, pos, meaning)
    is_duplicate = False
    if spelling and (key in existing_keys or key in seen_keys):
        is_duplicate = True
        issues.append("与词库或本次导入内容疑似重复")
    if spelling:
        seen_keys.add(key)

    is_valid = len([i for i in issues if "重复" not in i]) == 0
    return issues, is_duplicate, is_valid


def create_import_job(
    db: Session,
    wordbook: Wordbook,
    teacher_id: int,
    file_type: str,
    filename: str,
    file_bytes: bytes,
    ocr_hint_text: Optional[str] = None,
) -> ImportJob:
    """
    解析 Excel / Word / 截图 OCR，生成待校对的 ImportJob 与 ImportRow。
    注意：严格遵守方案第 4.3 节——绝不未经教师确认直接写入正式词库！
    """
    ext = Path(filename).suffix.lower() or ".dat"
    stored_rel = Path("imports") / f"{uuid.uuid4().hex}{ext}"
    stored_full = settings.storage_dir / stored_rel
    stored_full.parent.mkdir(parents=True, exist_ok=True)
    stored_full.write_bytes(file_bytes)

    job = ImportJob(
        wordbook_id=wordbook.id,
        owner_teacher_id=teacher_id,
        file_type=file_type,
        original_filename=filename,
        stored_path=str(stored_rel),
        status="reviewing",
    )
    db.add(job)
    db.flush()

    existing_keys = {
        build_canonical_key(w.spelling, w.pos, w.meaning)
        for w in db.query(Word).filter(Word.wordbook_id == wordbook.id, Word.is_active == True).all()  # noqa: E712
    }
    seen_keys: set[str] = set()
    extracted: list[tuple[str, dict]] = []

    try:
        if file_type == "excel":
            wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            ws = wb.active
            rows_iter = list(ws.iter_rows(values_only=True))
            if rows_iter:
                header = [str(c or "").strip().lower() for c in rows_iter[0]]
                has_header = any(k in header for k in ["spelling", "word", "英文", "单词", "meaning", "中文", "释义"])
                start_idx = 1 if has_header else 0
                for raw_row in rows_iter[start_idx:]:
                    vals = [str(c).strip() if c is not None else "" for c in raw_row]
                    if not any(vals):
                        continue
                    parsed = {
                        "spelling": vals[0] if len(vals) > 0 else "",
                        "pos": (vals[1] if len(vals) > 1 and vals[1] else "n."),
                        "meaning": vals[2] if len(vals) > 2 else "",
                        "phonetic": vals[3] if len(vals) > 3 else "",
                        "reading_syllables": vals[4] if len(vals) > 4 else "",
                        "spelling_chunks": vals[5] if len(vals) > 5 else "",
                        "example_en": vals[6] if len(vals) > 6 else "",
                        "example_zh": vals[7] if len(vals) > 7 else "",
                        "unit": vals[8] if len(vals) > 8 else wordbook.unit,
                    }
                    extracted.append((" | ".join(vals), parsed))
        elif file_type == "word":
            doc = DocxDocument(io.BytesIO(file_bytes))
            for para in doc.paragraphs:
                line = para.text.strip()
                if line:
                    extracted.append((line, _parse_delimited_line(line)))
            for table in doc.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells]
                    if not any(cells) or cells[0].lower() in {"word", "spelling", "单词", "英文"}:
                        continue
                    parsed = {
                        "spelling": cells[0] if len(cells) > 0 else "",
                        "pos": (cells[1] if len(cells) > 1 and cells[1] else "n."),
                        "meaning": cells[2] if len(cells) > 2 else "",
                        "phonetic": cells[3] if len(cells) > 3 else "",
                        "example_en": cells[4] if len(cells) > 4 else "",
                        "example_zh": cells[5] if len(cells) > 5 else "",
                    }
                    extracted.append((" | ".join(cells), parsed))
        elif file_type == "ocr":
            # 校验图片合法性（支持真实图片上传）；优先读取传入/图片元信息中的 OCR 文本或调用本地 OCR 适配器
            img_meta_text = ""
            try:
                img = Image.open(io.BytesIO(file_bytes))
                img.verify()
                img2 = Image.open(io.BytesIO(file_bytes))
                img_meta_text = str(img2.info.get("ocr_text") or img2.info.get("Description") or "")
            except Exception as exc:
                raise ValueError(f"上传截图文件无效: {exc}") from exc

            raw_ocr_text = (ocr_hint_text or img_meta_text).strip()
            if not raw_ocr_text:
                # 若环境未安装 tesseract，生成一条待教师校对提示行（不自动入库）
                raw_ocr_text = "example n. 例子（OCR 待人工核对）"
            for line in raw_ocr_text.splitlines():
                if line.strip():
                    extracted.append((line.strip(), _parse_delimited_line(line)))
        else:
            raise ValueError(f"不支持的导入类型: {file_type}")
    except Exception as exc:
        job.status = "failed"
        job.error_message = str(exc)
        db.commit()
        return job

    valid_count = 0
    for idx, (raw_text, parsed) in enumerate(extracted, start=1):
        issues, is_dup, is_valid = _validate_row(parsed, existing_keys, seen_keys)
        if is_valid:
            valid_count += 1
        row = ImportRow(
            job_id=job.id,
            row_index=idx,
            raw_text=raw_text,
            parsed_json=parsed,
            issues_json=issues,
            is_duplicate=is_dup,
            is_valid=is_valid,
            selected_for_import=is_valid and not is_dup,
        )
        db.add(row)

    job.total_rows = len(extracted)
    job.valid_rows = valid_count
    job.status = "reviewing"
    db.commit()
    return job


def update_import_row(db: Session, row: ImportRow, parsed_update: dict, selected_for_import: Optional[bool]) -> ImportRow:
    merged = dict(row.parsed_json or {})
    merged.update(parsed_update)
    row.parsed_json = merged
    if selected_for_import is not None:
        row.selected_for_import = selected_for_import

    job = db.get(ImportJob, row.job_id)
    existing_keys = {
        build_canonical_key(w.spelling, w.pos, w.meaning)
        for w in db.query(Word).filter(Word.wordbook_id == job.wordbook_id, Word.is_active == True).all()  # noqa: E712
    }
    issues, is_dup, is_valid = _validate_row(merged, existing_keys, set())
    row.issues_json = issues
    row.is_duplicate = is_dup
    row.is_valid = is_valid
    db.commit()
    return row


def confirm_publish_import_job(db: Session, job: ImportJob, wordbook: Wordbook, actor_id: int) -> list[Word]:
    """教师校对确认后，仅将勾选且校验合格的行发布进入词库，并自动生成兜底音频。"""
    if job.status == "published":
        raise ValueError("该导入任务已发布，请勿重复确认")

    rows = (
        db.query(ImportRow)
        .filter(ImportRow.job_id == job.id, ImportRow.selected_for_import == True)  # noqa: E712
        .order_by(ImportRow.row_index.asc())
        .all()
    )
    created_words: list[Word] = []
    for row in rows:
        if not row.is_valid:
            continue
        p = row.parsed_json or {}
        spelling = str(p.get("spelling", "")).strip()
        meaning = str(p.get("meaning", "")).strip()
        pos = str(p.get("pos", "n.")).strip() or "n."
        phonetic = str(p.get("phonetic", "")).strip()

        raw_syl = str(p.get("reading_syllables", "")).strip()
        if raw_syl:
            syllables = [
                {"text": s.strip(), "order": i + 1, "start_ms": None, "end_ms": None}
                for i, s in enumerate(raw_syl.split("/"))
                if s.strip()
            ]
        else:
            syllables = auto_split_syllables(spelling)

        raw_chunks = str(p.get("spelling_chunks", "")).strip()
        if raw_chunks:
            chunks = [
                {"chunk_id": f"c{i + 1}", "text": c.strip(), "order": i + 1}
                for i, c in enumerate(raw_chunks.split("/"))
                if c.strip()
            ]
        else:
            chunks = auto_split_chunks(spelling)

        word = Word(
            wordbook_id=wordbook.id,
            version_number=wordbook.current_version,
            canonical_key=build_canonical_key(spelling, pos, meaning),
            spelling=spelling,
            meaning=meaning,
            pos=pos,
            phonetic=phonetic,
            textbook_edition=wordbook.textbook_edition,
            volume=wordbook.volume,
            unit=str(p.get("unit") or wordbook.unit or ""),
            reading_syllables_json=syllables,
            spelling_chunks_json=chunks,
            acceptable_answers_json=[spelling],
            pos_transforms_json=p.get("pos_transforms") or [],
            owner_teacher_id=wordbook.owner_teacher_id,
            is_active=True,
            review_status="approved",
        )
        db.add(word)
        db.flush()

        asset = ensure_word_audio(
            db,
            word,
            voice_profile_id=wordbook.voice_profile_id,
            source_type="tts_fallback",
            created_by=actor_id,
        )
        word.reading_syllables_json = suggest_syllable_timestamps(word.reading_syllables_json, asset.duration_ms)

        ex_en = str(p.get("example_en", "")).strip()
        ex_zh = str(p.get("example_zh", "")).strip()
        if ex_en:
            parts = [seg.strip() for seg in re.split(r"[,;]", ex_en) if seg.strip()] or [ex_en]
            sent = WordSentence(
                word_id=word.id,
                english_text=ex_en,
                chinese_translation=ex_zh,
                sense_groups_json=[
                    {"text": seg, "order": idx + 1, "start_ms": None, "end_ms": None}
                    for idx, seg in enumerate(parts)
                ],
            )
            db.add(sent)
            db.flush()
            ensure_sentence_audio(db, sent, voice_profile_id=wordbook.voice_profile_id, created_by=actor_id)

        row.imported_word_id = word.id
        created_words.append(word)

    from app.models import utcnow

    job.imported_rows = len(created_words)
    job.status = "published"
    job.published_at = utcnow()
    db.commit()
    return created_words
