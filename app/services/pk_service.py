from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.deps import get_utc_now
from app.models import PkMatch, PracticeItem, PracticeRound, User, Word, Wordlist, WordlistItem
from app.services.practice_service import (
    _allocate_question_type_counts,
    _build_item_snapshot,
    _word_supports_type,
    create_practice_round,
)


def create_pk_match(
    db: Session,
    challenger: User,
    opponent: User,
    wordlist: Wordlist,
    class_id: int,
    word_count: int = 20,
    seconds_per_question: int = 8,
    question_types: list[str] | None = None,
) -> PkMatch:
    """
    创建异步单词 PK：双方共享完全一致的词单、难度和冻结题目快照。
    不改变周清正式积分，失败不扣等级，双方均可获得参与 XP。
    """
    qts = question_types or ["en_to_zh"]
    wl_words = (
        db.query(Word)
        .join(WordlistItem, WordlistItem.word_id == Word.id)
        .filter(WordlistItem.wordlist_id == wordlist.id, Word.is_active == True)  # noqa: E712
        .all()
    )
    if len(wl_words) < word_count:
        raise HTTPException(status_code=400, detail="词单可用词数不足以发起该词数 PK")

    type_counts = _allocate_question_type_counts(word_count, qts)
    distractors = list({w.meaning for w in wl_words if w.meaning})

    pool = list(wl_words)
    shared_items = []
    for qt, cnt in type_counts.items():
        matched = [w for w in pool if _word_supports_type(w, qt)][:cnt]
        if len(matched) < cnt:
            raise HTTPException(status_code=400, detail=f"题型 [{qt}] 可用词数不足以发起 PK")
        for w in matched:
            pool.remove(w)
            p_snap, a_snap = _build_item_snapshot(db, w, qt, distractors)
            shared_items.append(
                {
                    "word_id": w.id,
                    "question_type": qt,
                    "prompt_snapshot": p_snap,
                    "answer_snapshot": a_snap,
                }
            )

    match = PkMatch(
        owner_teacher_id=wordlist.owner_teacher_id,
        class_id=class_id,
        wordlist_id=wordlist.id,
        difficulty_json={
            "word_count": word_count,
            "seconds_per_question": seconds_per_question,
            "question_types": qts,
        },
        challenger_id=challenger.id,
        opponent_id=opponent.id,
        shared_questions_json=shared_items,
        status="active",
        expires_at=get_utc_now() + timedelta(hours=48),
    )
    db.add(match)
    db.commit()
    return match


def start_pk_round_for_player(db: Session, match: PkMatch, student: User) -> PracticeRound:
    if student.id not in {match.challenger_id, match.opponent_id}:
        raise HTTPException(status_code=403, detail="您不是该场异步 PK 的参赛者")
    if match.status == "completed":
        raise HTTPException(status_code=400, detail="该场 PK 已结束")

    existing_id = match.challenger_round_id if student.id == match.challenger_id else match.opponent_round_id
    if existing_id:
        existing = db.get(PracticeRound, existing_id)
        if existing:
            return existing

    wl = db.get(Wordlist, match.wordlist_id)
    diff = match.difficulty_json
    rnd = create_practice_round(
        db=db,
        student=student,
        wordlist=wl,
        round_type="pk",
        word_count=int(diff.get("word_count", len(match.shared_questions_json))),
        seconds_per_question=int(diff.get("seconds_per_question", 8)),
        question_types=list(diff.get("question_types", ["en_to_zh"])),
        class_id=match.class_id,
        pk_match_id=match.id,
        predefined_items=match.shared_questions_json,
    )
    if student.id == match.challenger_id:
        match.challenger_round_id = rnd.id
    else:
        match.opponent_round_id = rnd.id
    db.commit()
    return rnd


def settle_pk_round(db: Session, rnd: PracticeRound) -> None:
    """双方均完成后自动判定胜负：先比较是否全对过关，再比较正确率，再比较有效用时。"""
    match = db.get(PkMatch, rnd.pk_match_id)
    if not match or match.status == "completed":
        return
    if not match.challenger_round_id or not match.opponent_round_id:
        return
    r1 = db.get(PracticeRound, match.challenger_round_id)
    r2 = db.get(PracticeRound, match.opponent_round_id)
    if not r1 or not r2:
        return
    if r1.status == "in_progress" or r2.status == "in_progress":
        return

    k1 = (1 if r1.status == "passed" else 0, r1.accuracy, -r1.total_valid_duration_ms)
    k2 = (1 if r2.status == "passed" else 0, r2.accuracy, -r2.total_valid_duration_ms)
    if k1 > k2:
        match.winner_id = match.challenger_id
    elif k2 > k1:
        match.winner_id = match.opponent_id
    else:
        match.winner_id = None  # 平局
    match.status = "completed"
    db.flush()
