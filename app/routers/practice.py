from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_wordlist_access,
    get_current_user,
    get_teacher_class_ids,
    require_roles,
)
from app.models import (
    MistakeRecord,
    PracticeItem,
    PracticeRound,
    User,
    Word,
    Wordlist,
)
from app.services.practice_service import (
    abandon_practice_round,
    create_practice_round,
    finish_practice_round,
    mark_item_shown,
    mark_listen_audio_ended,
    serialize_round_for_taking,
    serialize_round_result,
    submit_item_answer,
)

router = APIRouter(prefix="/api", tags=["practice_and_mistakes"])


class StartSelfCheckinReq(BaseModel):
    wordlist_id: int
    class_id: Optional[int] = None
    word_count: int = 20
    seconds_per_question: int = 8
    question_types: list[str] = ["en_to_zh"]
    question_type_ratios: Optional[dict[str, float]] = None
    idempotency_key: Optional[str] = None


class SubmitAnswerReq(BaseModel):
    answer: dict = {}
    client_timeout: bool = False
    idempotency_key: Optional[str] = None


def _get_student_round(db: Session, round_id: int, user: User) -> PracticeRound:
    rnd = db.get(PracticeRound, round_id)
    if not rnd:
        raise HTTPException(status_code=404, detail="练习轮次不存在")
    if user.role == "student" and rnd.student_id != user.id:
        raise HTTPException(status_code=403, detail="无权访问他人练习轮次")
    if user.role == "teacher" and rnd.owner_teacher_id != user.id:
        raise HTTPException(status_code=403, detail="无权访问其他教师范围内的练习轮次")
    return rnd


@router.post("/practice/self-checkin/start")
def start_self_checkin(
    req: StartSelfCheckinReq,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    wl = db.get(Wordlist, req.wordlist_id)
    if not wl or not wl.is_open_for_self_checkin:
        raise HTTPException(status_code=404, detail="该词单不存在或未对自助打卡开放")
    assert_wordlist_access(db, student, wl, write=False)

    # 校验教师开放的难度范围
    allowed = wl.allowed_difficulty_json or {}
    if allowed.get("word_counts") and req.word_count not in allowed["word_counts"]:
        raise HTTPException(status_code=400, detail=f"该词单仅开放词数: {allowed['word_counts']}")
    if allowed.get("seconds_per_question") and req.seconds_per_question not in allowed["seconds_per_question"]:
        raise HTTPException(status_code=400, detail=f"该词单仅开放每题时长: {allowed['seconds_per_question']} 秒")
    if allowed.get("question_types"):
        for qt in req.question_types:
            if qt not in allowed["question_types"]:
                raise HTTPException(status_code=400, detail=f"该词单未开放题型: {qt}")

    rnd = create_practice_round(
        db=db,
        student=student,
        wordlist=wl,
        round_type="self_checkin",
        word_count=req.word_count,
        seconds_per_question=req.seconds_per_question,
        question_types=req.question_types,
        question_type_ratios=req.question_type_ratios,
        class_id=req.class_id or wl.class_id,
        idempotency_key=req.idempotency_key,
    )
    return serialize_round_for_taking(db, rnd)


@router.get("/practice/rounds/{round_id}")
def get_practice_round(
    round_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """刷新页面后可继续获取原快照题目；若已结束则返回完整复核快照。"""
    rnd = _get_student_round(db, round_id, user)
    if rnd.status == "in_progress" and user.role == "student":
        return serialize_round_for_taking(db, rnd)
    return serialize_round_result(db, rnd)


@router.post("/practice/rounds/{round_id}/items/{item_index}/show")
def show_practice_item(
    round_id: int,
    item_index: int,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    rnd = _get_student_round(db, round_id, student)
    item = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id, PracticeItem.item_index == item_index)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="题目不存在")
    mark_item_shown(db, rnd, item)
    return {
        "item_index": item.item_index,
        "shown_at": item.shown_at.isoformat() if item.shown_at else None,
        "countdown_started_at": item.countdown_started_at.isoformat() if item.countdown_started_at else None,
    }


@router.post("/practice/rounds/{round_id}/items/{item_index}/audio-ended")
def listen_audio_ended(
    round_id: int,
    item_index: int,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    """A08：听音题音频播放完成后通知服务端启动倒计时。"""
    rnd = _get_student_round(db, round_id, student)
    item = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id, PracticeItem.item_index == item_index)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="题目不存在")
    mark_listen_audio_ended(db, rnd, item)
    return {
        "item_index": item.item_index,
        "audio_ended_at": item.audio_ended_at.isoformat() if item.audio_ended_at else None,
        "countdown_started_at": item.countdown_started_at.isoformat() if item.countdown_started_at else None,
        "seconds_per_question": rnd.seconds_per_question,
    }


@router.post("/practice/rounds/{round_id}/items/{item_index}/answer")
def answer_practice_item(
    round_id: int,
    item_index: int,
    req: SubmitAnswerReq,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    rnd = _get_student_round(db, round_id, student)
    item = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == rnd.id, PracticeItem.item_index == item_index)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="题目不存在")

    graded = submit_item_answer(
        db=db,
        rnd=rnd,
        item=item,
        student_answer=req.answer,
        client_timeout=req.client_timeout,
        idempotency_key=req.idempotency_key,
    )
    return {
        "item_index": graded.item_index,
        "is_correct": graded.is_correct,
        "is_timeout": graded.is_timeout,
        "duration_ms": graded.duration_ms,
        "expected": (graded.student_answer_json or {}).get("expected"),
        "display": (graded.student_answer_json or {}).get("display"),
    }


@router.post("/practice/rounds/{round_id}/finish")
def finish_round(
    round_id: int,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    rnd = _get_student_round(db, round_id, student)
    return finish_practice_round(db, rnd)


@router.post("/practice/rounds/{round_id}/abandon")
def abandon_round(
    round_id: int,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    rnd = _get_student_round(db, round_id, student)
    return abandon_practice_round(db, rnd)


@router.get("/practice/history")
def list_practice_history(
    round_type: Optional[str] = None,
    class_id: Optional[int] = None,
    student_id: Optional[int] = None,
    limit: int = 50,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(PracticeRound)
    if user.role == "student":
        q = q.filter(PracticeRound.student_id == user.id)
    elif user.role == "teacher":
        q = q.filter(PracticeRound.owner_teacher_id == user.id)
        if student_id:
            q = q.filter(PracticeRound.student_id == student_id)
    elif student_id:
        q = q.filter(PracticeRound.student_id == student_id)

    if round_type:
        q = q.filter(PracticeRound.round_type == round_type)
    if class_id is not None:
        if user.role == "teacher" and class_id not in get_teacher_class_ids(db, user.id):
            raise HTTPException(status_code=403, detail="无权查询其他教师班级的练习历史")
        q = q.filter(PracticeRound.class_id == class_id)

    rows = q.order_by(PracticeRound.id.desc()).limit(min(limit, 200)).all()
    out = []
    for r in rows:
        stu = db.get(User, r.student_id)
        out.append(
            {
                "round_id": r.id,
                "round_type": r.round_type,
                "student_id": r.student_id,
                "student_name": stu.display_name if stu else "",
                "class_id": r.class_id,
                "wordlist_id": r.wordlist_id,
                "wordlist_name": (r.snapshot_json or {}).get("wordlist_name", ""),
                "word_count": r.word_count,
                "seconds_per_question": r.seconds_per_question,
                "question_types": r.question_types_json,
                "difficulty_coeff": r.difficulty_coeff,
                "status": r.status,
                "correct_count": r.correct_count,
                "total_questions": r.total_questions,
                "accuracy": r.accuracy,
                "round_score": r.round_score,
                "xp_awarded": r.xp_awarded,
                "total_valid_duration_ms": r.total_valid_duration_ms,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
        )
    return out


# ==================== 错题本 ====================


@router.get("/mistakes")
def list_mistakes(
    source: Optional[str] = None,
    priority: Optional[str] = None,
    student_id: Optional[int] = None,
    class_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(MistakeRecord, Word).join(Word, Word.id == MistakeRecord.word_id)
    if user.role == "student":
        q = q.filter(MistakeRecord.student_id == user.id)
    elif user.role == "teacher":
        q = q.filter(MistakeRecord.owner_teacher_id == user.id)
        if student_id:
            q = q.filter(MistakeRecord.student_id == student_id)
    elif student_id:
        q = q.filter(MistakeRecord.student_id == student_id)

    if source:
        q = q.filter(MistakeRecord.source == source)
    if priority:
        q = q.filter(MistakeRecord.priority_level == priority)
    if class_id is not None:
        if user.role == "teacher" and class_id not in get_teacher_class_ids(db, user.id):
            raise HTTPException(status_code=403, detail="无权查询其他教师班级的错题")
        q = q.filter(MistakeRecord.class_id == class_id)

    rows = q.order_by(MistakeRecord.error_count.desc(), MistakeRecord.last_wrong_at.desc()).all()
    return [
        {
            "id": m.id,
            "student_id": m.student_id,
            "class_id": m.class_id,
            "word_id": m.word_id,
            "spelling": w.spelling,
            "meaning": w.meaning,
            "pos": w.pos,
            "phonetic": w.phonetic,
            "source": m.source,
            "question_type": m.question_type,
            "last_student_answer": m.last_student_answer,
            "correct_answer": m.correct_answer,
            "is_timeout": m.is_timeout,
            "error_count": m.error_count,
            "consecutive_correct_rounds": m.consecutive_correct_rounds,
            "priority_level": m.priority_level,
            "conquered": m.conquered_at is not None,
            "last_wrong_at": m.last_wrong_at.isoformat(),
        }
        for m, w in rows
    ]
