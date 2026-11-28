import random
from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.deps import get_config_value, get_school_now, get_utc_now, write_audit_log
from app.models import (
    ClassMembership,
    PracticeRound,
    User,
    WeeklyDailyRecord,
    WeeklyDrawLog,
    WeeklyRoster,
    WeeklyTask,
    Wordlist,
)
from app.services.practice_service import _allocate_question_type_counts, compute_difficulty_coeff, create_practice_round


def normalize_week_monday(date_str: str) -> tuple[str, str]:
    """将任意日期对齐到所在自然周的周一和周五（YYYY-MM-DD）。"""
    d = date.fromisoformat(date_str)
    monday = d - timedelta(days=d.weekday())
    friday = monday + timedelta(days=4)
    return monday.isoformat(), friday.isoformat()


def week_dates(week_start_date: str) -> list[str]:
    monday = date.fromisoformat(week_start_date)
    return [(monday + timedelta(days=i)).isoformat() for i in range(5)]


def compute_difficulty_coeff_from_spec(db: Session, diff_spec: dict) -> float:
    wc = int(diff_spec.get("word_count", 20))
    sec = int(diff_spec.get("seconds_per_question", 8))
    qts = diff_spec.get("question_types", ["en_to_zh"])
    ratios = diff_spec.get("question_type_ratios")
    counts = _allocate_question_type_counts(wc, qts, ratios)
    return compute_difficulty_coeff(db, wc, sec, counts)


def check_weekly_open_window(db: Session, task: WeeklyTask, allow_makeup: bool = False) -> str:
    """
    A12：服务端使用学校时区判断周清开放日期与时段。
    非开放日（如周六/周日、节假日或非任务周）即使直接调用接口也必须拒绝！
    """
    cfg = get_config_value(db, "weekly_clearance_rules")
    school_now = get_school_now(db)
    today_str = school_now.strftime("%Y-%m-%d")
    weekday = school_now.weekday()  # Mon=0 .. Sun=6
    open_weekdays = cfg.get("open_weekdays", [0, 1, 2, 3, 4])
    holidays = set(cfg.get("holidays", []))

    if today_str in holidays:
        raise HTTPException(status_code=403, detail=f"今日（{today_str}）为配置节假日，周清暂不开放")

    if weekday not in open_weekdays:
        if allow_makeup and cfg.get("weekend_makeup_allowed", False):
            return today_str
        raise HTTPException(status_code=403, detail="当前非周清开放时段（默认周一至周五按学校时区开放）")

    if not allow_makeup and not (task.week_start_date <= today_str <= task.week_end_date):
        raise HTTPException(
            status_code=403,
            detail=f"当前日期（{today_str}）不在本周清任务开放周期（{task.week_start_date} ~ {task.week_end_date}）内",
        )
    return today_str


def sync_daily_statuses(db: Session, task: WeeklyTask) -> None:
    """
    A16 & A18：
    - 跨自然日零点后，历史未过关记录固定保留为 incomplete（不自动消失），且清除旧冷却；
    - 当日冷却到期自动恢复为 not_started；
    - 若存在次日生效的个人难度调整，自动应用到 >= effective_date 的未完成记录。
    """
    today_str = get_school_now(db).strftime("%Y-%m-%d")
    now_utc = get_utc_now()

    rosters = db.query(WeeklyRoster).filter(WeeklyRoster.weekly_task_id == task.id, WeeklyRoster.status == "active").all()
    for r in rosters:
        if r.pending_difficulty_json and r.pending_effective_date and today_str >= r.pending_effective_date:
            r.personal_difficulty_json = r.pending_difficulty_json
            new_coeff = compute_difficulty_coeff_from_spec(db, r.personal_difficulty_json)
            future_records = (
                db.query(WeeklyDailyRecord)
                .filter(
                    WeeklyDailyRecord.weekly_task_id == task.id,
                    WeeklyDailyRecord.student_id == r.student_id,
                    WeeklyDailyRecord.task_date >= r.pending_effective_date,
                    WeeklyDailyRecord.status.in_(["not_started", "cooldown"]),
                )
                .all()
            )
            for dr in future_records:
                dr.effective_difficulty_json = r.personal_difficulty_json
                dr.difficulty_coeff = new_coeff
            r.pending_difficulty_json = None
            r.pending_effective_date = None

    records = db.query(WeeklyDailyRecord).filter(WeeklyDailyRecord.weekly_task_id == task.id).all()
    changed = False
    for rec in records:
        if rec.task_date < today_str:
            if rec.status in {"not_started", "in_progress", "cooldown"}:
                rec.status = "incomplete"
                rec.cooldown_until = None
                changed = True
            elif rec.cooldown_until is not None:
                rec.cooldown_until = None
                changed = True
        elif rec.task_date == today_str:
            if rec.status == "cooldown" and rec.cooldown_until and now_utc >= rec.cooldown_until:
                rec.status = "not_started"
                rec.cooldown_until = None
                changed = True
    if changed:
        db.flush()


def draw_weighted_random_roster(
    db: Session,
    task: WeeklyTask,
    requested_count: int,
    operator: User,
    rng: Optional[random.Random] = None,
) -> dict:
    """
    A13, A14, A15 权威加权随机不放回抽人算法：
    1. 发布后禁止重新随机。
    2. 候选池 = 本班所有活跃学生 排除 本周手动名单（手动名单绝不进入当前随机池）。
    3. 只有“上一自然周被系统随机抽中（source_type='random'）”的学生降权为 0.3；
       历史手动名单绝不降权，其余候选人权重一律为 1.0。
    4. 按权重不放回抽取 requested_count 人，并保存完整审计抽取日志。
    """
    if task.status != "draft":
        raise HTTPException(status_code=400, detail="周清任务发布后不得重新随机抽取，只能手动增补或审计调整")

    cfg = get_config_value(db, "weekly_clearance_rules")
    default_weight = float(cfg.get("default_weight", 1.0))
    prev_random_weight = float(cfg.get("prev_week_random_weight", 0.3))

    # 本班全体活跃学生
    class_student_ids = [
        r[0]
        for r in db.query(ClassMembership.student_id)
        .filter(ClassMembership.class_id == task.class_id, ClassMembership.status == "active")
        .order_by(ClassMembership.student_id.asc())
        .all()
    ]

    # 当前周手动名单（必须从当前随机候选池排除）
    manual_ids = {
        r[0]
        for r in db.query(WeeklyRoster.student_id)
        .filter(
            WeeklyRoster.weekly_task_id == task.id,
            WeeklyRoster.source_type == "manual",
            WeeklyRoster.status == "active",
        )
        .all()
    }

    candidate_pool = [sid for sid in class_student_ids if sid not in manual_ids]
    if requested_count < 0:
        raise HTTPException(status_code=400, detail="抽取人数不能为负")
    if requested_count > len(candidate_pool):
        raise HTTPException(
            status_code=400,
            detail=f"排除手动名单后剩余候选人仅 {len(candidate_pool)} 人，不足以抽取 {requested_count} 人",
        )

    # 查询上一自然周（week_start_date - 7天）中“被系统随机抽中”的学生集合
    prev_monday = (date.fromisoformat(task.week_start_date) - timedelta(days=7)).isoformat()
    prev_random_ids = {
        r[0]
        for r in db.query(WeeklyRoster.student_id)
        .join(WeeklyTask, WeeklyTask.id == WeeklyRoster.weekly_task_id)
        .filter(
            WeeklyTask.class_id == task.class_id,
            WeeklyTask.week_start_date == prev_monday,
            WeeklyTask.status.in_(["published", "closed"]),
            WeeklyRoster.source_type == "random",
            WeeklyRoster.status == "active",
        )
        .all()
    }

    weights_map = {
        sid: (prev_random_weight if sid in prev_random_ids else default_weight)
        for sid in candidate_pool
    }

    # 加权不放回抽取
    rand = rng or random.Random()
    remaining = list(candidate_pool)
    selected: list[int] = []
    for _ in range(requested_count):
        total_w = sum(weights_map[sid] for sid in remaining)
        pick = rand.uniform(0.0, total_w)
        acc = 0.0
        chosen_sid = remaining[-1]
        for sid in remaining:
            acc += weights_map[sid]
            if pick <= acc:
                chosen_sid = sid
                break
        selected.append(chosen_sid)
        remaining.remove(chosen_sid)

    # 清除该草稿任务上一次未发布的随机名单，写入本次随机结果
    db.query(WeeklyRoster).filter(
        WeeklyRoster.weekly_task_id == task.id,
        WeeklyRoster.source_type == "random",
    ).delete()

    for sid in selected:
        db.add(
            WeeklyRoster(
                weekly_task_id=task.id,
                student_id=sid,
                source_type="random",
                personal_difficulty_json=dict(task.default_difficulty_json),
                status="active",
            )
        )

    draw_log = WeeklyDrawLog(
        weekly_task_id=task.id,
        operator_id=operator.id,
        candidate_pool_json=candidate_pool,
        weights_json={str(k): v for k, v in weights_map.items()},
        requested_count=requested_count,
        selected_student_ids_json=selected,
        is_published_snapshot=False,
    )
    db.add(draw_log)
    write_audit_log(
        db,
        operator,
        "weekly_task",
        task.id,
        "random_draw",
        after={"requested_count": requested_count, "selected_student_ids": selected, "weights": {str(k): v for k, v in weights_map.items()}},
    )
    db.commit()
    return {
        "draw_log_id": draw_log.id,
        "candidate_pool": candidate_pool,
        "weights": {str(k): v for k, v in weights_map.items()},
        "prev_week_random_ids": sorted(prev_random_ids),
        "selected_student_ids": selected,
    }


def publish_weekly_task(db: Session, task: WeeklyTask, operator: User) -> WeeklyTask:
    if task.status != "draft":
        raise HTTPException(status_code=400, detail="周清任务已发布，请勿重复发布")

    rosters = (
        db.query(WeeklyRoster)
        .filter(WeeklyRoster.weekly_task_id == task.id, WeeklyRoster.status == "active")
        .all()
    )
    if not rosters:
        raise HTTPException(status_code=400, detail="本周清名单为空，请先添加手动名单或抽取随机名单")

    # 校验词单对每名学生个人难度的可用词数
    from app.routers.wordlists import validate_wordlist_for_practice

    for r in rosters:
        diff = r.personal_difficulty_json or task.default_difficulty_json
        val = validate_wordlist_for_practice(
            db,
            task.wordlist_id,
            int(diff.get("word_count", 20)),
            list(diff.get("question_types", ["en_to_zh"])),
        )
        if not val["valid"]:
            raise HTTPException(status_code=400, detail=f"发布前词单校验失败（学生ID={r.student_id}）: {'; '.join(val['problems'])}")

    # 锁定最新一次抽取记录为发布快照
    latest_draw = (
        db.query(WeeklyDrawLog)
        .filter(WeeklyDrawLog.weekly_task_id == task.id)
        .order_by(WeeklyDrawLog.id.desc())
        .first()
    )
    if latest_draw:
        latest_draw.is_published_snapshot = True

    days = week_dates(task.week_start_date)
    for r in rosters:
        diff = r.personal_difficulty_json or task.default_difficulty_json
        coeff = compute_difficulty_coeff_from_spec(db, diff)
        for day_str in days:
            existing = (
                db.query(WeeklyDailyRecord)
                .filter(
                    WeeklyDailyRecord.weekly_task_id == task.id,
                    WeeklyDailyRecord.student_id == r.student_id,
                    WeeklyDailyRecord.task_date == day_str,
                )
                .first()
            )
            if not existing:
                db.add(
                    WeeklyDailyRecord(
                        weekly_task_id=task.id,
                        student_id=r.student_id,
                        task_date=day_str,
                        effective_difficulty_json=diff,
                        difficulty_coeff=coeff,
                        status="not_started",
                    )
                )

    task.status = "published"
    task.published_at = get_utc_now()
    sync_daily_statuses(db, task)
    write_audit_log(db, operator, "weekly_task", task.id, "publish", after={"roster_count": len(rosters), "week": task.week_start_date})
    db.commit()
    return task


def start_weekly_challenge(
    db: Session,
    task: WeeklyTask,
    student: User,
    target_date: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> PracticeRound:
    """
    A12, A17, A18, A21：
    - 校验开放时段（学校时区）
    - 校验学生在本周固定名单内
    - 同步当日及跨日状态
    - 校验失败冷却（未过关且处于冷却期内拦截开始）
    - 锁定个人难度（学生不得降低）
    """
    if task.status != "published":
        raise HTTPException(status_code=400, detail="周清任务未处于开放发布状态")

    roster = (
        db.query(WeeklyRoster)
        .filter(
            WeeklyRoster.weekly_task_id == task.id,
            WeeklyRoster.student_id == student.id,
            WeeklyRoster.status == "active",
        )
        .first()
    )
    if not roster:
        raise HTTPException(status_code=403, detail="您不在本周清固定名单中，无权进入该周清任务")

    sync_daily_statuses(db, task)

    is_makeup_req = False
    today_str = check_weekly_open_window(db, task, allow_makeup=False)
    use_date = target_date or today_str

    daily = (
        db.query(WeeklyDailyRecord)
        .filter(
            WeeklyDailyRecord.weekly_task_id == task.id,
            WeeklyDailyRecord.student_id == student.id,
            WeeklyDailyRecord.task_date == use_date,
        )
        .first()
    )
    if not daily:
        raise HTTPException(status_code=404, detail=f"未找到日期 {use_date} 的周清记录")

    if use_date != today_str:
        # 只有教师批准补过（is_makeup=True 且未过关）才可挑战历史日期
        if not daily.is_makeup or daily.status == "passed":
            raise HTTPException(status_code=403, detail="只能挑战当日周清任务或教师批准补过的任务")
        is_makeup_req = True

    now_utc = get_utc_now()
    # A17：冷却期拦截（仅在尚未过关时生效；已过关后的额外练习不受冷却阻断）
    if daily.status != "passed" and daily.cooldown_until and now_utc < daily.cooldown_until:
        remaining_sec = int((daily.cooldown_until - now_utc).total_seconds()) + 1
        raise HTTPException(
            status_code=429,
            detail=f"当前处于失败冷却期，请等待 {remaining_sec} 秒后再开始下一次挑战",
        )

    if daily.status == "not_started" or daily.status == "cooldown":
        daily.status = "in_progress"
    elif is_makeup_req and daily.status == "incomplete":
        daily.status = "in_progress"

    diff = daily.effective_difficulty_json or roster.personal_difficulty_json or task.default_difficulty_json
    wl = db.get(Wordlist, task.wordlist_id)
    rnd = create_practice_round(
        db=db,
        student=student,
        wordlist=wl,
        round_type="weekly_clearance",
        word_count=int(diff.get("word_count", 20)),
        seconds_per_question=int(diff.get("seconds_per_question", 8)),
        question_types=list(diff.get("question_types", ["en_to_zh"])),
        question_type_ratios=diff.get("question_type_ratios"),
        class_id=task.class_id,
        weekly_task_id=task.id,
        weekly_daily_record_id=daily.id,
        idempotency_key=idempotency_key,
    )
    return rnd


def settle_weekly_round(db: Session, rnd: PracticeRound) -> Optional[WeeklyDailyRecord]:
    """
    A17, A19, A20, A21 周清每日结算核心不变量：
    - 若当日已过关：本次属于额外练习，不重复增加周清积分，不覆盖首过记录（A21）
    - 若尚未过关：
      - attempt_count += 1
      - 全对过关：status='passed', daily_score = round(100 * D, 2)（重试不扣分 A19），记录首过标记与用时
      - 失败/放弃：fail_count += 1，第1/2次 0 分钟，第 n>=3 次 n-2 分钟冷却（A17）
    """
    daily = db.get(WeeklyDailyRecord, rnd.weekly_daily_record_id)
    if not daily:
        return None

    # 幂等：若该轮次已经作为首过记录结算过，直接返回
    if daily.first_pass_round_id == rnd.id:
        return daily

    # A21：当日首次过关后的额外练习绝不增加周清积分，也不修改首过统计
    if daily.status == "passed" and daily.first_pass_round_id is not None:
        return daily

    if daily.status == "exempted":
        return daily

    daily.attempt_count += 1
    now_utc = get_utc_now()

    if rnd.status == "passed":
        daily.status = "passed"
        daily.first_pass_round_id = rnd.id
        daily.first_passed_at = now_utc
        daily.cooldown_until = None
        daily.is_first_attempt_pass = (daily.attempt_count == 1) and (not daily.is_makeup)
        # A19：重试不扣分，当日得分固定为 100 × D
        daily.daily_score = round(100.0 * daily.difficulty_coeff, 2)
        daily.total_valid_duration_ms = rnd.total_valid_duration_ms
    else:
        cfg = get_config_value(db, "weekly_clearance_rules")
        free_fails = int(cfg.get("free_fail_attempts", 2))
        inc_min = int(cfg.get("cooldown_increment_minutes", 1))

        daily.fail_count += 1
        if daily.fail_count <= free_fails:
            cooldown_min = 0
            daily.cooldown_until = None
            daily.status = "not_started"
        else:
            cooldown_min = (daily.fail_count - free_fails) * inc_min
            daily.cooldown_until = now_utc + timedelta(minutes=cooldown_min)
            daily.status = "cooldown"

    db.flush()
    return daily


def compute_weekly_ranking(db: Session, task: WeeklyTask) -> list[dict]:
    """
    A20 权威四级排名：
    1. 周清积分（五天当日得分之和）降序
    2. 首次尝试即过关天数 降序
    3. 本周总尝试次数 升序
    4. 有效作答总用时 升序
    """
    sync_daily_statuses(db, task)
    rosters = (
        db.query(WeeklyRoster, User)
        .join(User, User.id == WeeklyRoster.student_id)
        .filter(WeeklyRoster.weekly_task_id == task.id, WeeklyRoster.status == "active")
        .all()
    )
    all_records = db.query(WeeklyDailyRecord).filter(WeeklyDailyRecord.weekly_task_id == task.id).all()
    by_student: dict[int, list[WeeklyDailyRecord]] = {}
    for rec in all_records:
        by_student.setdefault(rec.student_id, []).append(rec)

    rows = []
    for roster, stu in rosters:
        recs = sorted(by_student.get(stu.id, []), key=lambda x: x.task_date)
        weekly_score = round(sum(r.daily_score for r in recs), 2)
        passed_days = sum(1 for r in recs if r.status == "passed")
        first_attempt_days = sum(1 for r in recs if r.status == "passed" and r.is_first_attempt_pass)
        total_attempts = sum(r.attempt_count for r in recs)
        total_fails = sum(r.fail_count for r in recs)
        total_duration_ms = sum(r.total_valid_duration_ms for r in recs if r.status == "passed")
        diff = roster.personal_difficulty_json or task.default_difficulty_json
        coeff = compute_difficulty_coeff_from_spec(db, diff)

        rows.append(
            {
                "student_id": stu.id,
                "student_name": stu.display_name,
                "username": stu.username,
                "source_type": roster.source_type,
                "personal_difficulty": diff,
                "difficulty_coeff": coeff,
                "weekly_score": weekly_score,
                "passed_days": passed_days,
                "first_attempt_pass_days": first_attempt_days,
                "total_attempts": total_attempts,
                "total_fails": total_fails,
                "total_valid_duration_ms": total_duration_ms,
                "days": [
                    {
                        "record_id": r.id,
                        "task_date": r.task_date,
                        "status": r.status,
                        "fail_count": r.fail_count,
                        "attempt_count": r.attempt_count,
                        "daily_score": r.daily_score,
                        "is_first_attempt_pass": r.is_first_attempt_pass,
                        "is_makeup": r.is_makeup,
                        "is_exempted": r.is_exempted,
                        "cooldown_until": r.cooldown_until.isoformat() if r.cooldown_until else None,
                    }
                    for r in recs
                ],
            }
        )

    rows.sort(
        key=lambda x: (
            -x["weekly_score"],
            -x["first_attempt_pass_days"],
            x["total_attempts"],
            x["total_valid_duration_ms"],
            x["student_id"],
        )
    )
    for idx, item in enumerate(rows, start=1):
        item["rank"] = idx
    return rows
