import io
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_class_access,
    assert_wordlist_access,
    get_current_user,
    get_school_now,
    get_student_class_ids,
    get_utc_now,
    require_roles,
    write_audit_log,
)
from app.models import (
    ClassMembership,
    SchoolClass,
    User,
    WeeklyDailyRecord,
    WeeklyDrawLog,
    WeeklyRoster,
    WeeklyTask,
    Wordlist,
)
from app.services.practice_service import serialize_round_for_taking
from app.services.weekly_service import (
    compute_difficulty_coeff_from_spec,
    compute_weekly_ranking,
    draw_weighted_random_roster,
    normalize_week_monday,
    publish_weekly_task,
    start_weekly_challenge,
    sync_daily_statuses,
    week_dates,
)

router = APIRouter(prefix="/api/weekly", tags=["weekly_clearance"])


class DifficultySpec(BaseModel):
    word_count: int = 20
    seconds_per_question: int = 8
    question_types: list[str] = ["en_to_zh"]
    question_type_ratios: Optional[dict[str, float]] = None


class WeeklyTaskCreate(BaseModel):
    name: str
    class_id: int
    wordlist_id: int
    week_date: Optional[str] = None  # 任意日期，服务端对齐该自然周周一至周五
    default_difficulty: DifficultySpec = DifficultySpec()


class ManualRosterReq(BaseModel):
    student_ids: list[int]


class RandomDrawReq(BaseModel):
    count: int


class PersonalDifficultyReq(BaseModel):
    difficulty: DifficultySpec
    reason: str = ""


class DailyActionReq(BaseModel):
    action: str  # exempt | approve_makeup
    reason: str = ""


class StartWeeklyReq(BaseModel):
    target_date: Optional[str] = None
    idempotency_key: Optional[str] = None


def _get_task_with_auth(db: Session, task_id: int, user: User, write: bool = False) -> WeeklyTask:
    task = db.get(WeeklyTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="周清任务不存在")
    if user.role == "admin":
        return task
    if user.role == "teacher":
        if task.owner_teacher_id != user.id:
            raise HTTPException(status_code=403, detail="无权访问其他教师的周清任务")
        return task
    if user.role == "student":
        if write:
            raise HTTPException(status_code=403, detail="学生无权修改周清任务")
        roster = (
            db.query(WeeklyRoster)
            .filter(
                WeeklyRoster.weekly_task_id == task.id,
                WeeklyRoster.student_id == user.id,
                WeeklyRoster.status == "active",
            )
            .first()
        )
        if not roster:
            raise HTTPException(status_code=403, detail="您不在本周清固定名单内，无权访问")
        return task
    raise HTTPException(status_code=403, detail="无权访问")


@router.get("/tasks")
def list_weekly_tasks(
    class_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(WeeklyTask)
    if user.role == "teacher":
        q = q.filter(WeeklyTask.owner_teacher_id == user.id)
    elif user.role == "student":
        my_task_ids = [
            r[0]
            for r in db.query(WeeklyRoster.weekly_task_id)
            .filter(WeeklyRoster.student_id == user.id, WeeklyRoster.status == "active")
            .all()
        ]
        q = q.filter(WeeklyTask.id.in_(my_task_ids), WeeklyTask.status == "published") if my_task_ids else q.filter(False)
    if class_id is not None:
        if user.role == "teacher":
            assert_class_access(db, user, class_id)
        q = q.filter(WeeklyTask.class_id == class_id)

    tasks = q.order_by(WeeklyTask.week_start_date.desc(), WeeklyTask.id.desc()).all()
    out = []
    for t in tasks:
        sync_daily_statuses(db, t)
        cls = db.get(SchoolClass, t.class_id)
        wl = db.get(Wordlist, t.wordlist_id)
        roster_cnt = (
            db.query(WeeklyRoster)
            .filter(WeeklyRoster.weekly_task_id == t.id, WeeklyRoster.status == "active")
            .count()
        )
        out.append(
            {
                "id": t.id,
                "name": t.name,
                "class_id": t.class_id,
                "class_name": cls.name if cls else "",
                "wordlist_id": t.wordlist_id,
                "wordlist_name": wl.name if wl else "",
                "week_start_date": t.week_start_date,
                "week_end_date": t.week_end_date,
                "default_difficulty": t.default_difficulty_json,
                "status": t.status,
                "roster_count": roster_cnt,
            }
        )
    db.commit()
    return out


@router.post("/tasks")
def create_weekly_task(
    req: WeeklyTaskCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    cls = assert_class_access(db, user, req.class_id)
    wl = db.get(Wordlist, req.wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, user, wl, write=False)

    base_date = req.week_date or get_school_now(db).strftime("%Y-%m-%d")
    mon, fri = normalize_week_monday(base_date)

    task = WeeklyTask(
        name=req.name.strip(),
        owner_teacher_id=cls.owner_teacher_id,
        grade_id=cls.grade_id,
        class_id=cls.id,
        wordlist_id=wl.id,
        week_start_date=mon,
        week_end_date=fri,
        default_difficulty_json=req.default_difficulty.model_dump(),
        status="draft",
    )
    db.add(task)
    db.flush()
    write_audit_log(db, user, "weekly_task", task.id, "create", after={"name": task.name, "week": f"{mon}~{fri}"})
    db.commit()
    return {
        "id": task.id,
        "name": task.name,
        "class_id": task.class_id,
        "week_start_date": task.week_start_date,
        "week_end_date": task.week_end_date,
        "status": task.status,
    }


@router.get("/tasks/{task_id}")
def get_weekly_task_detail(
    task_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = _get_task_with_auth(db, task_id, user, write=False)
    sync_daily_statuses(db, task)
    db.commit()

    cls = db.get(SchoolClass, task.class_id)
    wl = db.get(Wordlist, task.wordlist_id)
    rosters = (
        db.query(WeeklyRoster, User)
        .join(User, User.id == WeeklyRoster.student_id)
        .filter(WeeklyRoster.weekly_task_id == task.id, WeeklyRoster.status == "active")
        .order_by(WeeklyRoster.id.asc())
        .all()
    )

    if user.role == "student":
        # 学生仅查看自己的每日状态与冷却倒计时（不暴露其他学生的个人失败明细）
        my_roster = next(((r, u) for r, u in rosters if u.id == user.id), None)
        my_days = (
            db.query(WeeklyDailyRecord)
            .filter(WeeklyDailyRecord.weekly_task_id == task.id, WeeklyDailyRecord.student_id == user.id)
            .order_by(WeeklyDailyRecord.task_date.asc())
            .all()
        )
        now_utc = get_utc_now()
        today_str = get_school_now(db).strftime("%Y-%m-%d")
        return {
            "id": task.id,
            "name": task.name,
            "class_name": cls.name if cls else "",
            "wordlist_name": wl.name if wl else "",
            "week_start_date": task.week_start_date,
            "week_end_date": task.week_end_date,
            "today_date": today_str,
            "status": task.status,
            "personal_difficulty": my_roster[0].personal_difficulty_json if my_roster else task.default_difficulty_json,
            "my_days": [
                {
                    "record_id": d.id,
                    "task_date": d.task_date,
                    "status": d.status,
                    "fail_count": d.fail_count,
                    "attempt_count": d.attempt_count,
                    "daily_score": d.daily_score,
                    "difficulty_coeff": d.difficulty_coeff,
                    "is_first_attempt_pass": d.is_first_attempt_pass,
                    "is_makeup": d.is_makeup,
                    "is_exempted": d.is_exempted,
                    "cooldown_remaining_seconds": (
                        max(0, int((d.cooldown_until - now_utc).total_seconds()))
                        if d.cooldown_until and d.cooldown_until > now_utc
                        else 0
                    ),
                }
                for d in my_days
            ],
        }

    draw_logs = (
        db.query(WeeklyDrawLog)
        .filter(WeeklyDrawLog.weekly_task_id == task.id)
        .order_by(WeeklyDrawLog.id.desc())
        .all()
    )
    ranking = compute_weekly_ranking(db, task)
    return {
        "id": task.id,
        "name": task.name,
        "class_id": task.class_id,
        "class_name": cls.name if cls else "",
        "wordlist_id": task.wordlist_id,
        "wordlist_name": wl.name if wl else "",
        "week_start_date": task.week_start_date,
        "week_end_date": task.week_end_date,
        "days_list": week_dates(task.week_start_date),
        "default_difficulty": task.default_difficulty_json,
        "status": task.status,
        "roster": [
            {
                "roster_id": r.id,
                "student_id": u.id,
                "student_name": u.display_name,
                "username": u.username,
                "source_type": r.source_type,
                "personal_difficulty": r.personal_difficulty_json,
                "pending_difficulty": r.pending_difficulty_json,
                "pending_effective_date": r.pending_effective_date,
            }
            for r, u in rosters
        ],
        "draw_logs": [
            {
                "id": dl.id,
                "operator_id": dl.operator_id,
                "requested_count": dl.requested_count,
                "candidate_pool": dl.candidate_pool_json,
                "weights": dl.weights_json,
                "selected_student_ids": dl.selected_student_ids_json,
                "is_published_snapshot": dl.is_published_snapshot,
                "created_at": dl.created_at.isoformat(),
            }
            for dl in draw_logs
        ],
        "ranking_matrix": ranking,
    }


@router.post("/tasks/{task_id}/manual-roster")
def add_manual_roster(
    task_id: int,
    req: ManualRosterReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    task = _get_task_with_auth(db, task_id, user, write=True)
    class_student_ids = {
        r[0]
        for r in db.query(ClassMembership.student_id)
        .filter(ClassMembership.class_id == task.class_id, ClassMembership.status == "active")
        .all()
    }
    added = []
    for sid in req.student_ids:
        if sid not in class_student_ids:
            raise HTTPException(status_code=400, detail=f"学生 ID={sid} 不属于本班级")
        existing = (
            db.query(WeeklyRoster)
            .filter(WeeklyRoster.weekly_task_id == task.id, WeeklyRoster.student_id == sid)
            .first()
        )
        if existing:
            existing.source_type = "manual"
            existing.status = "active"
        else:
            db.add(
                WeeklyRoster(
                    weekly_task_id=task.id,
                    student_id=sid,
                    source_type="manual",
                    personal_difficulty_json=dict(task.default_difficulty_json),
                    status="active",
                )
            )
            added.append(sid)
            # 若任务已发布，手动增补的学生同时生成本周每日记录
            if task.status == "published":
                coeff = compute_difficulty_coeff_from_spec(db, task.default_difficulty_json)
                for day_str in week_dates(task.week_start_date):
                    db.add(
                        WeeklyDailyRecord(
                            weekly_task_id=task.id,
                            student_id=sid,
                            task_date=day_str,
                            effective_difficulty_json=dict(task.default_difficulty_json),
                            difficulty_coeff=coeff,
                            status="not_started",
                        )
                    )
    write_audit_log(db, user, "weekly_task", task.id, "manual_roster_add", after={"student_ids": req.student_ids})
    db.commit()
    return {"task_id": task.id, "added": added}


@router.post("/tasks/{task_id}/draw-random")
def draw_random(
    task_id: int,
    req: RandomDrawReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    task = _get_task_with_auth(db, task_id, user, write=True)
    return draw_weighted_random_roster(db, task, req.count, user)


@router.put("/tasks/{task_id}/roster/{student_id}/difficulty")
def set_personal_difficulty(
    task_id: int,
    student_id: int,
    req: PersonalDifficultyReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """
    设置学生个人难度：
    - 发布前：立即生效
    - 发布后：次日生效并记录原因与审计日志，绝不追溯修改历史成绩！
    """
    task = _get_task_with_auth(db, task_id, user, write=True)
    roster = (
        db.query(WeeklyRoster)
        .filter(WeeklyRoster.weekly_task_id == task.id, WeeklyRoster.student_id == student_id)
        .first()
    )
    if not roster:
        raise HTTPException(status_code=404, detail="该学生不在本周清名单中")

    before = dict(roster.personal_difficulty_json)
    new_diff = req.difficulty.model_dump()

    if task.status == "draft":
        roster.personal_difficulty_json = new_diff
        mode = "immediate"
        effective_date = task.week_start_date
    else:
        tomorrow = (get_school_now(db).date() + timedelta(days=1)).isoformat()
        roster.pending_difficulty_json = new_diff
        roster.pending_effective_date = tomorrow
        roster.pending_reason = req.reason
        # 同步更新明日及之后的未开始记录，绝不修改今日或历史记录
        new_coeff = compute_difficulty_coeff_from_spec(db, new_diff)
        future_recs = (
            db.query(WeeklyDailyRecord)
            .filter(
                WeeklyDailyRecord.weekly_task_id == task.id,
                WeeklyDailyRecord.student_id == student_id,
                WeeklyDailyRecord.task_date >= tomorrow,
                WeeklyDailyRecord.status == "not_started",
            )
            .all()
        )
        for rec in future_recs:
            rec.effective_difficulty_json = new_diff
            rec.difficulty_coeff = new_coeff
        mode = "next_day"
        effective_date = tomorrow

    write_audit_log(
        db,
        user,
        "weekly_roster",
        roster.id,
        "update_difficulty",
        before=before,
        after={"difficulty": new_diff, "mode": mode, "effective_date": effective_date, "reason": req.reason},
    )
    db.commit()
    return {"student_id": student_id, "mode": mode, "effective_date": effective_date, "difficulty": new_diff}


@router.post("/tasks/{task_id}/publish")
def publish_task(
    task_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    task = _get_task_with_auth(db, task_id, user, write=True)
    publish_weekly_task(db, task, user)
    return {"task_id": task.id, "status": task.status, "published_at": task.published_at.isoformat()}


@router.post("/tasks/{task_id}/start")
def start_weekly_round(
    task_id: int,
    req: StartWeeklyReq,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    task = _get_task_with_auth(db, task_id, student, write=False)
    rnd = start_weekly_challenge(
        db=db,
        task=task,
        student=student,
        target_date=req.target_date,
        idempotency_key=req.idempotency_key,
    )
    return serialize_round_for_taking(db, rnd)


@router.post("/daily/{record_id}/teacher-action")
def teacher_daily_action(
    record_id: int,
    req: DailyActionReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """教师批准补过或豁免，保留审计日志；补过标记 is_makeup=True（不计入首次尝试即过关天数）。"""
    rec = db.get(WeeklyDailyRecord, record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="每日记录不存在")
    _get_task_with_auth(db, rec.weekly_task_id, user, write=True)

    before = {"status": rec.status, "is_makeup": rec.is_makeup, "is_exempted": rec.is_exempted}
    if req.action == "exempt":
        rec.status = "exempted"
        rec.is_exempted = True
        rec.exempt_reason = req.reason
        rec.cooldown_until = None
    elif req.action == "approve_makeup":
        if rec.status == "passed":
            raise HTTPException(status_code=400, detail="该日已过关，无需补过")
        rec.is_makeup = True
        rec.exempt_reason = req.reason
        rec.cooldown_until = None
    else:
        raise HTTPException(status_code=400, detail="仅支持 exempt 或 approve_makeup")

    write_audit_log(
        db,
        user,
        "weekly_daily_record",
        rec.id,
        req.action,
        before=before,
        after={"status": rec.status, "is_makeup": rec.is_makeup, "is_exempted": rec.is_exempted, "reason": req.reason},
    )
    db.commit()
    return {"record_id": rec.id, "status": rec.status, "is_makeup": rec.is_makeup, "is_exempted": rec.is_exempted}


@router.get("/tasks/{task_id}/ranking")
def get_weekly_ranking(
    task_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = _get_task_with_auth(db, task_id, user, write=False)
    full = compute_weekly_ranking(db, task)
    if user.role == "student":
        # 方案 11.2：学生端默认展示“我的名次、前后各2名、与前一名差距”（防止末位羞辱）
        my_idx = next((i for i, r in enumerate(full) if r["student_id"] == user.id), None)
        if my_idx is None:
            return {"mode": "student_window", "my_rank": None, "entries": []}
        lo = max(0, my_idx - 2)
        hi = min(len(full), my_idx + 3)
        window = []
        for entry in full[lo:hi]:
            window.append(
                {
                    "rank": entry["rank"],
                    "student_id": entry["student_id"],
                    "student_name": entry["student_name"],
                    "is_me": entry["student_id"] == user.id,
                    "difficulty_coeff": entry["difficulty_coeff"],
                    "weekly_score": entry["weekly_score"],
                    "passed_days": entry["passed_days"],
                    "first_attempt_pass_days": entry["first_attempt_pass_days"],
                }
            )
        gap_to_prev = round(full[my_idx - 1]["weekly_score"] - full[my_idx]["weekly_score"], 2) if my_idx > 0 else 0.0
        return {
            "mode": "student_window",
            "my_rank": full[my_idx]["rank"],
            "total_participants": len(full),
            "gap_to_prev": gap_to_prev,
            "entries": window,
        }
    return {"mode": "teacher_full", "entries": full}


@router.get("/tasks/{task_id}/export")
def export_weekly_excel(
    task_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """教师导出周清五日矩阵与榜单 Excel（严格受数据范围限制并记审计日志）。"""
    task = _get_task_with_auth(db, task_id, user, write=False)
    ranking = compute_weekly_ranking(db, task)
    wb = Workbook()
    ws = wb.active
    ws.title = "周清监控与排名"
    days = week_dates(task.week_start_date)
    ws.append(
        [
            "名次",
            "学生姓名",
            "账号",
            "名单来源",
            "难度系数D",
            "周清积分",
            "已过关天数",
            "首过天数",
            "总尝试次数",
            "总失败次数",
            "有效用时(秒)",
            *days,
        ]
    )
    for r in ranking:
        day_map = {d["task_date"]: d["status"] for d in r["days"]}
        ws.append(
            [
                r["rank"],
                r["student_name"],
                r["username"],
                "手动" if r["source_type"] == "manual" else "随机",
                r["difficulty_coeff"],
                r["weekly_score"],
                r["passed_days"],
                r["first_attempt_pass_days"],
                r["total_attempts"],
                r["total_fails"],
                round(r["total_valid_duration_ms"] / 1000.0, 2),
                *[day_map.get(d, "") for d in days],
            ]
        )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    write_audit_log(db, user, "weekly_task", task.id, "export_excel", after={"rows": len(ranking)})
    db.commit()
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=weekly_task_{task.id}.xlsx"},
    )
