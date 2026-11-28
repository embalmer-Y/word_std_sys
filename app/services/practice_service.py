import math
import random
import re
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.deps import get_config_value, get_school_now, get_utc_now
from app.models import (
    AudioAsset,
    MistakeRecord,
    PracticeItem,
    PracticeRound,
    User,
    Word,
    WordMastery,
    Wordlist,
    WordlistItem,
)
from app.services.audio_service import ensure_word_audio
from app.services.growth_service import award_xp, evaluate_post_round_badges_and_groups


VALID_QUESTION_TYPES = {"en_to_zh", "zh_to_en", "chunk_spelling", "listen_to_zh", "pos_transform"}


def compute_difficulty_coeff(
    db: Session,
    word_count: int,
    seconds_per_question: int,
    question_type_counts: dict[str, int],
) -> float:
    """
    方案第 8.5 节：D = 词数系数 × 题型系数（混合按实际题量加权）× 时间系数。
    """
    wc_map = get_config_value(db, "difficulty_word_counts")
    tm_map = get_config_value(db, "difficulty_time_seconds")
    qt_map = get_config_value(db, "difficulty_question_types")

    wc_coeff = float(wc_map.get(str(word_count), 1.0))
    tm_coeff = float(tm_map.get(str(seconds_per_question), 1.0))

    total_q = sum(question_type_counts.values())
    if total_q <= 0:
        qt_coeff = 1.0
    else:
        weighted_sum = sum(float(qt_map.get(qt, 1.0)) * cnt for qt, cnt in question_type_counts.items())
        qt_coeff = weighted_sum / total_q

    return round(wc_coeff * qt_coeff * tm_coeff, 4)


def _normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _word_supports_type(w: Word, qt: str) -> bool:
    if qt in {"en_to_zh", "zh_to_en"}:
        return bool(w.spelling and w.meaning)
    if qt == "chunk_spelling":
        return bool(w.spelling_chunks_json and len(w.spelling_chunks_json) >= 1)
    if qt == "listen_to_zh":
        return bool(w.meaning)  # 音频若缺失会在构建快照前自动兜底生成
    if qt == "pos_transform":
        return bool(w.pos_transforms_json and len(w.pos_transforms_json) >= 1)
    return False


def _allocate_question_type_counts(word_count: int, question_types: list[str], ratios: Optional[dict[str, float]] = None) -> dict[str, int]:
    unique_types = [qt for qt in question_types if qt in VALID_QUESTION_TYPES]
    if not unique_types:
        raise HTTPException(status_code=400, detail="至少需要选择一种有效题型")
    if len(unique_types) == 1:
        return {unique_types[0]: word_count}

    weights = {qt: float((ratios or {}).get(qt, 1.0)) for qt in unique_types}
    total_w = sum(w for w in weights.values() if w > 0)
    if total_w <= 0:
        weights = {qt: 1.0 for qt in unique_types}
        total_w = float(len(unique_types))

    counts = {qt: int(math.floor(word_count * weights[qt] / total_w)) for qt in unique_types}
    rem = word_count - sum(counts.values())
    # 按余数降序分配剩余题量
    order = sorted(unique_types, key=lambda qt: (word_count * weights[qt] / total_w) - counts[qt], reverse=True)
    for idx in range(rem):
        counts[order[idx % len(order)]] += 1
    return {qt: c for qt, c in counts.items() if c > 0}


def _select_words_with_mistake_reflow(
    db: Session,
    student_id: int,
    wordlist_words: list[Word],
    word_count: int,
    round_type: str,
) -> tuple[list[Word], set[int]]:
    """
    方案第 9 章：下一轮抽题采用“错题优先随机 + 当前词库补足”。
    默认错题占比 30%，错题池非空时至少出现 1 题；周清仅抽本次任务词单范围内的错题。
    """
    if len(wordlist_words) < word_count:
        raise HTTPException(
            status_code=400,
            detail=f"词单有效词数不足：当前 {len(wordlist_words)} 词，无法生成 {word_count} 词练习（不得静默减题）",
        )

    mistake_cfg = get_config_value(db, "mistake_ratio")
    ratio = float(mistake_cfg.get("ratio", 0.30))
    min_non_empty = int(mistake_cfg.get("min_when_non_empty", 1))

    wl_word_map = {w.id: w for w in wordlist_words}
    wl_word_ids = set(wl_word_map.keys())

    # 拉取学生在该词单范围内的错题（高优先级优先，其次普通，最后低优先级）
    mistakes = (
        db.query(MistakeRecord)
        .filter(
            MistakeRecord.student_id == student_id,
            MistakeRecord.word_id.in_(wl_word_ids),
        )
        .all()
    )
    priority_rank = {"high": 0, "normal": 1, "low": 2}
    # 按单词去重，取最高优先级
    best_by_word: dict[int, int] = {}
    for m in mistakes:
        r = priority_rank.get(m.priority_level, 1)
        if m.word_id not in best_by_word or r < best_by_word[m.word_id]:
            best_by_word[m.word_id] = r

    mistake_buckets: dict[int, list[int]] = {0: [], 1: [], 2: []}
    for wid, rank in best_by_word.items():
        mistake_buckets[rank].append(wid)
    for b in mistake_buckets.values():
        random.shuffle(b)

    ordered_mistake_wids = mistake_buckets[0] + mistake_buckets[1] + mistake_buckets[2]
    chosen_ids: list[int] = []
    mistake_used: set[int] = set()

    if ordered_mistake_wids:
        target_mistakes = max(min_non_empty, int(round(word_count * ratio)))
        target_mistakes = min(target_mistakes, len(ordered_mistake_wids), word_count)
        chosen_ids = ordered_mistake_wids[:target_mistakes]
        mistake_used = set(chosen_ids)

    remaining_pool = [w.id for w in wordlist_words if w.id not in mistake_used]
    random.shuffle(remaining_pool)
    need = word_count - len(chosen_ids)
    chosen_ids.extend(remaining_pool[:need])
    random.shuffle(chosen_ids)

    return [wl_word_map[wid] for wid in chosen_ids], mistake_used


def _build_item_snapshot(
    db: Session,
    word: Word,
    question_type: str,
    distractor_meanings: list[str],
) -> tuple[dict, dict]:
    """为单题生成不可变题目快照和答案快照。"""
    # 确保音频存在并固化音频版本号与资源 ID
    asset = db.get(AudioAsset, word.audio_asset_id) if word.audio_asset_id else None
    if asset is None and question_type == "listen_to_zh":
        asset = ensure_word_audio(db, word, source_type="tts_fallback")

    audio_meta = (
        {
            "audio_asset_id": asset.id,
            "audio_version": asset.version,
            "source_type": asset.source_type,
            "duration_ms": asset.duration_ms,
            "url": f"/api/audio/assets/{asset.id}/stream",
        }
        if asset
        else None
    )

    if question_type in {"en_to_zh", "listen_to_zh"}:
        other_meanings = [m for m in distractor_meanings if m and m != word.meaning]
        random.shuffle(other_meanings)
        choices = [word.meaning] + other_meanings[:3]
        while len(choices) < 4:
            choices.append(f"干扰释义{len(choices)}")
        random.shuffle(choices)

        prompt = {
            "question_type": question_type,
            "word_version": word.version_number,
            "pos": word.pos,
            "choices": choices,
            "audio": audio_meta,
        }
        if question_type == "en_to_zh":
            prompt["spelling"] = word.spelling
            prompt["phonetic"] = word.phonetic
        # 注意：listen_to_zh 绝不向前端暴露英文拼写！
        answer = {
            "correct_meaning": word.meaning,
            "spelling": word.spelling,
            "audio_asset_id": asset.id if asset else None,
            "audio_version": asset.version if asset else None,
        }
        return prompt, answer

    if question_type == "zh_to_en":
        acceptable = list({word.spelling.strip(), *[a.strip() for a in (word.acceptable_answers_json or []) if a.strip()]})
        prompt = {
            "question_type": "zh_to_en",
            "word_version": word.version_number,
            "meaning": word.meaning,
            "pos": word.pos,
            "audio": audio_meta,
        }
        answer = {
            "correct_spelling": word.spelling,
            "acceptable_answers": acceptable,
            "audio_asset_id": asset.id if asset else None,
        }
        return prompt, answer

    if question_type == "chunk_spelling":
        ordered_chunks = sorted(word.spelling_chunks_json or [], key=lambda c: c.get("order", 0))
        if not ordered_chunks:
            raise HTTPException(status_code=400, detail=f"单词 {word.spelling} 缺少选拼词块配置")
        # 赋予独立不可混淆的 chunk_id，并乱序展示（不展示完整单词）
        frozen_chunks = [
            {"chunk_id": str(c.get("chunk_id") or f"c{idx + 1}"), "text": str(c["text"]), "order": idx + 1}
            for idx, c in enumerate(ordered_chunks)
        ]
        shuffled = [{"chunk_id": c["chunk_id"], "text": c["text"]} for c in frozen_chunks]
        if len(shuffled) > 1:
            for _ in range(5):
                random.shuffle(shuffled)
                if [c["text"] for c in shuffled] != [c["text"] for c in frozen_chunks]:
                    break
        prompt = {
            "question_type": "chunk_spelling",
            "word_version": word.version_number,
            "meaning": word.meaning,
            "pos": word.pos,
            "chunks": shuffled,  # 仅下发乱序词块，不含完整单词
            "audio": audio_meta,
        }
        answer = {
            "expected_chunk_texts": [c["text"] for c in frozen_chunks],
            "expected_chunk_ids": [c["chunk_id"] for c in frozen_chunks],
            "chunk_id_to_text": {c["chunk_id"]: c["text"] for c in frozen_chunks},
            "correct_spelling": word.spelling,
        }
        return prompt, answer

    if question_type == "pos_transform":
        transforms = word.pos_transforms_json or []
        if not transforms:
            raise HTTPException(status_code=400, detail=f"单词 {word.spelling} 缺少词性转化配置")
        tf = random.choice(transforms)
        correct_form = str(tf["correct_form"]).strip()
        acceptable = list({correct_form, *[str(x).strip() for x in tf.get("acceptable_answers", []) if str(x).strip()]})
        prompt = {
            "question_type": "pos_transform",
            "word_version": word.version_number,
            "root_spelling": word.spelling,
            "root_pos": word.pos,
            "meaning": word.meaning,
            "target_pos": tf["target_pos"],
            "audio": audio_meta,
        }
        answer = {
            "correct_form": correct_form,
            "acceptable_answers": acceptable,
            "root_spelling": word.spelling,
            "target_pos": tf["target_pos"],
        }
        return prompt, answer

    raise HTTPException(status_code=400, detail=f"未知题型: {question_type}")


def create_practice_round(
    db: Session,
    student: User,
    wordlist: Wordlist,
    round_type: str,
    word_count: int,
    seconds_per_question: int,
    question_types: list[str],
    question_type_ratios: Optional[dict[str, float]] = None,
    class_id: Optional[int] = None,
    weekly_task_id: Optional[int] = None,
    weekly_daily_record_id: Optional[int] = None,
    pk_match_id: Optional[int] = None,
    predefined_items: Optional[list[dict]] = None,
    idempotency_key: Optional[str] = None,
) -> PracticeRound:
    """
    统一练习引擎创建轮次：校验词数与题型数据、错题回流、计算加权难度系数 D、固化不可变题目快照。
    """
    if idempotency_key:
        existing = db.query(PracticeRound).filter(PracticeRound.idempotency_key == idempotency_key).first()
        if existing:
            return existing

    # 校验允许的参数
    wc_cfg = get_config_value(db, "difficulty_word_counts")
    tm_cfg = get_config_value(db, "difficulty_time_seconds")
    if str(word_count) not in wc_cfg and predefined_items is None:
        raise HTTPException(status_code=400, detail=f"每轮词数仅支持 {list(wc_cfg.keys())}")
    if str(seconds_per_question) not in tm_cfg:
        raise HTTPException(status_code=400, detail=f"每题停留时间仅支持 {list(tm_cfg.keys())} 秒")

    wl_words = (
        db.query(Word)
        .join(WordlistItem, WordlistItem.word_id == Word.id)
        .filter(WordlistItem.wordlist_id == wordlist.id, Word.is_active == True)  # noqa: E712
        .order_by(WordlistItem.sort_order.asc())
        .all()
    )

    if predefined_items is not None:
        # 用于异步 PK：双方使用完全一致的题目快照
        actual_type_counts: dict[str, int] = {}
        for it in predefined_items:
            qt = it["question_type"]
            actual_type_counts[qt] = actual_type_counts.get(qt, 0) + 1
        d_coeff = compute_difficulty_coeff(db, len(predefined_items), seconds_per_question, actual_type_counts)
        rnd = PracticeRound(
            round_type=round_type,
            owner_teacher_id=wordlist.owner_teacher_id,
            class_id=class_id or wordlist.class_id,
            student_id=student.id,
            wordlist_id=wordlist.id,
            pk_match_id=pk_match_id,
            word_count=len(predefined_items),
            seconds_per_question=seconds_per_question,
            question_types_json=actual_type_counts,
            difficulty_coeff=d_coeff,
            snapshot_json={"wordlist_name": wordlist.name, "wordlist_version": wordlist.version, "pk_shared": True},
            status="in_progress",
            total_questions=len(predefined_items),
            idempotency_key=idempotency_key,
            started_at=get_utc_now(),
        )
        db.add(rnd)
        db.flush()
        now = get_utc_now()
        for idx, spec in enumerate(predefined_items):
            is_first = idx == 0
            qt = spec["question_type"]
            db.add(
                PracticeItem(
                    round_id=rnd.id,
                    item_index=idx,
                    word_id=spec["word_id"],
                    question_type=qt,
                    prompt_snapshot_json=spec["prompt_snapshot"],
                    answer_snapshot_json=spec["answer_snapshot"],
                    from_mistake=False,
                    shown_at=now if is_first else None,
                    countdown_started_at=(now if (is_first and qt != "listen_to_zh") else None),
                )
            )
        db.commit()
        return rnd

    # 正常抽题流程：先按错题回流选词，再为每个词分配满足数据条件的题型
    type_counts = _allocate_question_type_counts(word_count, question_types, question_type_ratios)
    selected_words, mistake_used = _select_words_with_mistake_reflow(
        db, student.id, wl_words, word_count, round_type
    )

    # 匹配题型与满足数据条件的词（不得静默减少题量或用不完整数据凑题）
    type_slots: list[str] = []
    for qt, cnt in type_counts.items():
        type_slots.extend([qt] * cnt)
    # 优先分配数据要求更严格的题型（如 pos_transform, chunk_spelling）
    strictness = {"pos_transform": 0, "chunk_spelling": 1, "listen_to_zh": 2, "zh_to_en": 3, "en_to_zh": 4}
    type_slots.sort(key=lambda qt: strictness.get(qt, 5))

    available = list(selected_words)
    assigned_pairs: list[tuple[Word, str]] = []
    for qt in type_slots:
        match_idx = next((i for i, w in enumerate(available) if _word_supports_type(w, qt)), None)
        if match_idx is None:
            # 尝试从词单中其他支持该题型的词替换一个未占用的词
            used_ids = {w.id for w, _ in assigned_pairs} | {w.id for w in available}
            alt = next((w for w in wl_words if w.id not in used_ids and _word_supports_type(w, qt)), None)
            if alt is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"题型 [{qt}] 在当前词单中缺少足够具备完整数据的单词，无法生成本轮练习",
                )
            available.pop()
            assigned_pairs.append((alt, qt))
        else:
            assigned_pairs.append((available.pop(match_idx), qt))

    random.shuffle(assigned_pairs)

    actual_type_counts: dict[str, int] = {}
    for _, qt in assigned_pairs:
        actual_type_counts[qt] = actual_type_counts.get(qt, 0) + 1

    d_coeff = compute_difficulty_coeff(db, word_count, seconds_per_question, actual_type_counts)
    distractor_meanings = list({w.meaning for w in wl_words if w.meaning})

    rnd = PracticeRound(
        round_type=round_type,
        owner_teacher_id=wordlist.owner_teacher_id,
        class_id=class_id or wordlist.class_id,
        student_id=student.id,
        wordlist_id=wordlist.id,
        weekly_task_id=weekly_task_id,
        weekly_daily_record_id=weekly_daily_record_id,
        pk_match_id=pk_match_id,
        word_count=word_count,
        seconds_per_question=seconds_per_question,
        question_types_json=actual_type_counts,
        difficulty_coeff=d_coeff,
        snapshot_json={
            "wordlist_name": wordlist.name,
            "wordlist_version": wordlist.version,
            "mistake_reflow_count": sum(1 for w, _ in assigned_pairs if w.id in mistake_used),
        },
        status="in_progress",
        total_questions=len(assigned_pairs),
        idempotency_key=idempotency_key,
        started_at=get_utc_now(),
    )
    db.add(rnd)
    db.flush()

    now = get_utc_now()
    for idx, (word, qt) in enumerate(assigned_pairs):
        prompt_snap, answer_snap = _build_item_snapshot(db, word, qt, distractor_meanings)
        is_first = idx == 0
        db.add(
            PracticeItem(
                round_id=rnd.id,
                item_index=idx,
                word_id=word.id,
                question_type=qt,
                prompt_snapshot_json=prompt_snap,
                answer_snapshot_json=answer_snap,
                from_mistake=(word.id in mistake_used),
                shown_at=now if is_first else None,
                # A08：听音选意音频播放完毕后才开始答题倒计时！
                countdown_started_at=(now if (is_first and qt != "listen_to_zh") else None),
            )
        )

    db.commit()
    return rnd


def mark_item_shown(db: Session, rnd: PracticeRound, item: PracticeItem) -> PracticeItem:
    now = get_utc_now()
    if item.shown_at is None:
        item.shown_at = now
    if item.question_type != "listen_to_zh" and item.countdown_started_at is None:
        item.countdown_started_at = now
    db.commit()
    return item


def mark_listen_audio_ended(db: Session, rnd: PracticeRound, item: PracticeItem) -> PracticeItem:
    """A08：听音题音频播放完成后记录倒计时起点，此前音频播放时长不占用答题时间。"""
    if item.question_type != "listen_to_zh":
        return item
    now = get_utc_now()
    if item.shown_at is None:
        item.shown_at = now
    if item.audio_ended_at is None:
        item.audio_ended_at = now
        item.countdown_started_at = now
    db.commit()
    return item


def _grade_answer(item: PracticeItem, student_answer: dict) -> tuple[bool, str, str]:
    qt = item.question_type
    ans_snap = item.answer_snapshot_json or {}

    if qt in {"en_to_zh", "listen_to_zh"}:
        chosen = str(student_answer.get("choice", "")).strip()
        expected = str(ans_snap.get("correct_meaning", "")).strip()
        return chosen == expected, chosen, expected

    if qt == "zh_to_en":
        typed = _normalize_text(str(student_answer.get("text", "")))
        acceptable = {_normalize_text(x) for x in ans_snap.get("acceptable_answers", [])}
        expected = str(ans_snap.get("correct_spelling", ""))
        return typed in acceptable, str(student_answer.get("text", "")), expected

    if qt == "pos_transform":
        typed = _normalize_text(str(student_answer.get("text", "")))
        acceptable = {_normalize_text(x) for x in ans_snap.get("acceptable_answers", [])}
        expected = str(ans_snap.get("correct_form", ""))
        return typed in acceptable, str(student_answer.get("text", "")), expected

    if qt == "chunk_spelling":
        # A07：校验独立 chunk_id 不重复复用，且选中词块按顺序拼出完全一致的词块序列（保留连字符与撇号）
        chunk_ids = student_answer.get("chunk_ids") or []
        id_to_text: dict[str, str] = ans_snap.get("chunk_id_to_text", {})
        expected_texts: list[str] = ans_snap.get("expected_chunk_texts", [])
        expected_full = "".join(expected_texts)

        if not isinstance(chunk_ids, list):
            return False, str(chunk_ids), expected_full
        str_ids = [str(cid) for cid in chunk_ids]
        # 1. 不得重复使用同一 chunk_id（防止重复词块混淆或复用）
        if len(str_ids) != len(set(str_ids)):
            return False, "/".join(str_ids), expected_full
        # 2. 所有 chunk_id 必须合法且数量一致
        if len(str_ids) != len(expected_texts) or any(cid not in id_to_text for cid in str_ids):
            chosen_text = "".join(id_to_text.get(cid, "?") for cid in str_ids)
            return False, chosen_text, expected_full
        # 3. 顺序必须完全正确
        chosen_texts = [id_to_text[cid] for cid in str_ids]
        return chosen_texts == expected_texts, "".join(chosen_texts), expected_full

    return False, "", ""


def submit_item_answer(
    db: Session,
    rnd: PracticeRound,
    item: PracticeItem,
    student_answer: dict,
    client_timeout: bool = False,
    idempotency_key: Optional[str] = None,
) -> PracticeItem:
    """服务端权威判分与计时校验（幂等、防刷新、防超时代答）。"""
    if rnd.status != "in_progress":
        raise HTTPException(status_code=400, detail="该练习轮次已结束，不能继续作答")

    # 幂等保护：同一题重复提交直接返回已有结果
    if item.answered_at is not None:
        return item

    now = get_utc_now()
    if item.shown_at is None:
        item.shown_at = now

    if item.question_type == "listen_to_zh":
        # 若音频刚播完未单独调 audio-ended，服务端兜底以当前时间视为刚播完（不消耗音频时间）
        if item.countdown_started_at is None:
            item.audio_ended_at = now
            item.countdown_started_at = now
    elif item.countdown_started_at is None:
        item.countdown_started_at = item.shown_at

    elapsed_ms = max(0, int((now - item.countdown_started_at).total_seconds() * 1000))
    limit_ms = rnd.seconds_per_question * 1000
    is_timeout = bool(client_timeout or elapsed_ms > limit_ms)

    if is_timeout:
        is_correct = False
        _, stu_disp, exp_disp = _grade_answer(item, student_answer)
    else:
        is_correct, stu_disp, exp_disp = _grade_answer(item, student_answer)

    item.answered_at = now
    item.student_answer_json = {"raw": student_answer, "display": stu_disp, "expected": exp_disp}
    item.is_timeout = is_timeout
    item.is_correct = is_correct
    item.duration_ms = min(elapsed_ms, limit_ms) if not is_timeout else limit_ms
    item.submit_idempotency_key = idempotency_key

    # 启动下一题的展示与倒计时起点
    next_item = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id, PracticeItem.item_index == item.item_index + 1)
        .first()
    )
    if next_item and next_item.shown_at is None:
        next_item.shown_at = now
        if next_item.question_type != "listen_to_zh":
            next_item.countdown_started_at = now

    db.commit()
    return item


def _update_mistakes_and_mastery(
    db: Session,
    rnd: PracticeRound,
    items: list[PracticeItem],
) -> tuple[int, int]:
    """
    结算错题本与掌握度（A11 & A23）：
    - 错误/超时写入或累加错题记录，重置连续正确轮数并提高优先级
    - 正确且已有错题记录：连续2轮答对降权为 low（不删历史）
    - 掌握度升级必须跨轮且跨自然日（单轮/同日不可速刷至已掌握）
    """
    mistake_cfg = get_config_value(db, "mistake_ratio")
    threshold = int(mistake_cfg.get("consecutive_correct_to_lower", 2))
    today_str = get_school_now(db).strftime("%Y-%m-%d")
    now = get_utc_now()

    newly_mastered = 0
    newly_conquered = 0

    # 同一轮内每个单词只按本轮综合表现更新一次掌握度，避免同轮重复刷级
    per_word_correct: dict[int, bool] = {}
    for it in items:
        ok = bool(it.is_correct and not it.is_timeout)
        if it.word_id not in per_word_correct:
            per_word_correct[it.word_id] = ok
        else:
            per_word_correct[it.word_id] = per_word_correct[it.word_id] and ok

        ans_info = it.student_answer_json or {}
        if not ok:
            m = (
                db.query(MistakeRecord)
                .filter(
                    MistakeRecord.student_id == rnd.student_id,
                    MistakeRecord.word_id == it.word_id,
                    MistakeRecord.source == ("weekly_clearance" if rnd.round_type == "weekly_clearance" else "self_checkin"),
                )
                .first()
            )
            if m:
                m.error_count += 1
                m.consecutive_correct_rounds = 0
                m.priority_level = "high"
                m.question_type = it.question_type
                m.last_student_answer = str(ans_info.get("display", ""))
                m.correct_answer = str(ans_info.get("expected", ""))
                m.is_timeout = bool(it.is_timeout)
                m.last_wrong_at = now
                m.source_task_id = rnd.weekly_task_id or rnd.wordlist_id
            else:
                db.add(
                    MistakeRecord(
                        student_id=rnd.student_id,
                        owner_teacher_id=rnd.owner_teacher_id,
                        class_id=rnd.class_id,
                        word_id=it.word_id,
                        source="weekly_clearance" if rnd.round_type == "weekly_clearance" else "self_checkin",
                        source_task_id=rnd.weekly_task_id or rnd.wordlist_id,
                        question_type=it.question_type,
                        last_student_answer=str(ans_info.get("display", "")),
                        correct_answer=str(ans_info.get("expected", "")),
                        is_timeout=bool(it.is_timeout),
                        error_count=1,
                        consecutive_correct_rounds=0,
                        priority_level="high",
                        last_wrong_at=now,
                    )
                )
        else:
            # 复习答对所有来源下的历史错题（不删除历史）
            existing_mistakes = (
                db.query(MistakeRecord)
                .filter(MistakeRecord.student_id == rnd.student_id, MistakeRecord.word_id == it.word_id)
                .all()
            )
            for m in existing_mistakes:
                m.consecutive_correct_rounds += 1
                m.last_reviewed_at = now
                if m.consecutive_correct_rounds >= threshold:
                    if m.priority_level != "low":
                        m.priority_level = "low"
                    if m.conquered_at is None:
                        m.conquered_at = now
                        newly_conquered += 1

    # 更新掌握度（严格跨轮且跨日）
    for wid, is_ok in per_word_correct.items():
        wm = (
            db.query(WordMastery)
            .filter(WordMastery.student_id == rnd.student_id, WordMastery.word_id == wid)
            .first()
        )
        if not wm:
            wm = WordMastery(
                student_id=rnd.student_id,
                word_id=wid,
                level="unlearned",
                correct_rounds_count=0,
                distinct_correct_dates_json=[],
            )
            db.add(wm)
            db.flush()

        wm.last_reviewed_at = now
        if is_ok and wm.last_correct_round_id != rnd.id:
            wm.correct_rounds_count += 1
            wm.last_correct_round_id = rnd.id
            dates = list(wm.distinct_correct_dates_json or [])
            if today_str not in dates:
                dates.append(today_str)
            wm.distinct_correct_dates_json = dates

            prev_level = wm.level
            if len(dates) >= 3 and wm.correct_rounds_count >= 3:
                wm.level = "mastered"
                if prev_level != "mastered":
                    wm.mastered_at = now
                    newly_mastered += 1
            elif len(dates) >= 2 and wm.correct_rounds_count >= 2:
                if wm.level in {"unlearned", "learning"}:
                    wm.level = "familiar"
            else:
                if wm.level == "unlearned":
                    wm.level = "learning"

    return newly_mastered, newly_conquered


def finish_practice_round(db: Session, rnd: PracticeRound) -> dict:
    """
    完成并结算一轮练习（严格幂等）：
    - 只有全部实际题目均答对才判定为 passed（A10）
    - 未答完/超时均判定为 failed（A09）
    - 同步更新错题本、掌握度、双轨 XP、徽章、小组目标、周清每日状态或异步 PK
    """
    if rnd.status in {"passed", "failed", "abandoned"} and rnd.finished_at is not None:
        return serialize_round_result(db, rnd)

    items = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id)
        .order_by(PracticeItem.item_index.asc())
        .all()
    )
    total = len(items)
    correct = sum(1 for it in items if it.is_correct is True and not it.is_timeout)
    all_answered = all(it.answered_at is not None for it in items)
    total_valid_ms = sum(it.duration_ms for it in items if it.answered_at is not None)

    accuracy = (correct / total) if total > 0 else 0.0
    passed = (total > 0) and all_answered and (correct == total)
    round_score = int(round(100.0 * accuracy * rnd.difficulty_coeff))

    rnd.correct_count = correct
    rnd.accuracy = round(accuracy, 4)
    rnd.round_score = round_score
    rnd.total_valid_duration_ms = total_valid_ms
    rnd.status = "passed" if passed else "failed"
    rnd.finished_at = get_utc_now()

    newly_mastered, newly_conquered = _update_mistakes_and_mastery(db, rnd, items)

    student = db.get(User, rnd.student_id)
    xp_cfg = get_config_value(db, "xp_rules")
    xp_earned = 0

    # 发放成长 XP（失败不扣分；同内容同日递减；严格幂等）
    if rnd.round_type == "pk":
        xp_earned += award_xp(
            db,
            student,
            source="pk_participation",
            base_amount=int(xp_cfg.get("pk_participation_xp", 12)) + (10 if passed else 0),
            biz_type="practice_round",
            biz_id=rnd.id,
            content_key=f"pk:{rnd.wordlist_id}",
            idempotency_key=f"round:{rnd.id}:xp_base",
            apply_same_day_decay=True,
        )
    else:
        base_xp = int(round(int(xp_cfg.get("base_round_xp", 20)) * max(0.2, accuracy)))
        if passed:
            base_xp += int(xp_cfg.get("pass_bonus_xp", 30))
            if rnd.difficulty_coeff >= 1.30:
                base_xp += int(xp_cfg.get("high_difficulty_bonus_xp", 15))
        xp_earned += award_xp(
            db,
            student,
            source=rnd.round_type,
            base_amount=base_xp,
            biz_type="practice_round",
            biz_id=rnd.id,
            content_key=f"{rnd.round_type}:wl:{rnd.wordlist_id}",
            idempotency_key=f"round:{rnd.id}:xp_base",
            apply_same_day_decay=True,
        )

    if newly_mastered > 0:
        xp_earned += award_xp(
            db,
            student,
            source="word_mastered",
            base_amount=newly_mastered * int(xp_cfg.get("new_word_mastered_xp", 15)),
            biz_type="practice_round",
            biz_id=rnd.id,
            content_key=f"mastery:{rnd.id}",
            idempotency_key=f"round:{rnd.id}:xp_mastery",
            apply_same_day_decay=False,
        )
    if newly_conquered > 0:
        xp_earned += award_xp(
            db,
            student,
            source="mistake_conquered",
            base_amount=newly_conquered * int(xp_cfg.get("mistake_conquered_xp", 10)),
            biz_type="practice_round",
            biz_id=rnd.id,
            content_key=f"conquer:{rnd.id}",
            idempotency_key=f"round:{rnd.id}:xp_conquer",
            apply_same_day_decay=False,
        )

    rnd.xp_awarded = xp_earned

    # 若属于周清任务，回调周清每日结算逻辑
    weekly_daily = None
    if rnd.round_type == "weekly_clearance" and rnd.weekly_daily_record_id:
        from app.services.weekly_service import settle_weekly_round

        weekly_daily = settle_weekly_round(db, rnd)

    # 若属于异步 PK，回调 PK 结算逻辑
    if rnd.round_type == "pk" and rnd.pk_match_id:
        from app.services.pk_service import settle_pk_round

        settle_pk_round(db, rnd)

    evaluate_post_round_badges_and_groups(
        db,
        student=student,
        round_obj=rnd,
        newly_mastered_count=newly_mastered,
        newly_conquered_count=newly_conquered,
        weekly_daily=weekly_daily,
    )
    db.commit()
    return serialize_round_result(db, rnd)


def abandon_practice_round(db: Session, rnd: PracticeRound) -> dict:
    """A09：中途退出记为未完成（abandoned），绝不得视为过关；若为周清，不计过关且触发失败处理。"""
    if rnd.status != "in_progress":
        return serialize_round_result(db, rnd)

    items = db.query(PracticeItem).filter(PracticeItem.round_id == rnd.id).all()
    rnd.correct_count = sum(1 for it in items if it.is_correct is True and not it.is_timeout)
    rnd.accuracy = round((rnd.correct_count / rnd.total_questions) if rnd.total_questions else 0.0, 4)
    rnd.round_score = 0
    rnd.status = "abandoned"
    rnd.finished_at = get_utc_now()

    if rnd.round_type == "weekly_clearance" and rnd.weekly_daily_record_id:
        from app.services.weekly_service import settle_weekly_round

        settle_weekly_round(db, rnd)

    db.commit()
    return serialize_round_result(db, rnd)


def serialize_round_for_taking(db: Session, rnd: PracticeRound) -> dict:
    items = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id)
        .order_by(PracticeItem.item_index.asc())
        .all()
    )
    return {
        "round_id": rnd.id,
        "round_type": rnd.round_type,
        "wordlist_id": rnd.wordlist_id,
        "weekly_task_id": rnd.weekly_task_id,
        "word_count": rnd.word_count,
        "seconds_per_question": rnd.seconds_per_question,
        "question_types": rnd.question_types_json,
        "difficulty_coeff": rnd.difficulty_coeff,
        "status": rnd.status,
        "snapshot": rnd.snapshot_json,
        "items": [
            {
                "item_index": it.item_index,
                "word_id": it.word_id,
                "question_type": it.question_type,
                "from_mistake": it.from_mistake,
                "prompt": it.prompt_snapshot_json,
                "answered": it.answered_at is not None,
                "is_correct": it.is_correct,
                "is_timeout": it.is_timeout,
                "countdown_started_at": it.countdown_started_at.isoformat() if it.countdown_started_at else None,
            }
            for it in items
        ],
    }


def serialize_round_result(db: Session, rnd: PracticeRound) -> dict:
    items = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id)
        .order_by(PracticeItem.item_index.asc())
        .all()
    )
    return {
        "round_id": rnd.id,
        "round_type": rnd.round_type,
        "wordlist_id": rnd.wordlist_id,
        "weekly_task_id": rnd.weekly_task_id,
        "status": rnd.status,
        "passed": rnd.status == "passed",
        "word_count": rnd.word_count,
        "seconds_per_question": rnd.seconds_per_question,
        "question_types": rnd.question_types_json,
        "difficulty_coeff": rnd.difficulty_coeff,
        "total_questions": rnd.total_questions,
        "correct_count": rnd.correct_count,
        "accuracy": rnd.accuracy,
        "round_score": rnd.round_score,
        "total_valid_duration_ms": rnd.total_valid_duration_ms,
        "xp_awarded": rnd.xp_awarded,
        "snapshot": rnd.snapshot_json,
        "started_at": rnd.started_at.isoformat() if rnd.started_at else None,
        "finished_at": rnd.finished_at.isoformat() if rnd.finished_at else None,
        "items": [
            {
                "item_index": it.item_index,
                "word_id": it.word_id,
                "question_type": it.question_type,
                "from_mistake": it.from_mistake,
                "prompt": it.prompt_snapshot_json,
                "answer_snapshot": it.answer_snapshot_json,
                "student_answer": it.student_answer_json,
                "is_correct": it.is_correct,
                "is_timeout": it.is_timeout,
                "duration_ms": it.duration_ms,
            }
            for it in items
        ],
    }
