from typing import Optional

from sqlalchemy.orm import Session

from app.deps import get_config_value, get_school_now
from app.models import (
    GroupGoal,
    MistakeRecord,
    PracticeRound,
    StudyGroupMember,
    User,
    UserBadge,
    UserCosmetic,
    WeeklyDailyRecord,
    WordMastery,
    XpLedger,
    utcnow,
)

BADGE_CATALOG = {
    "first_strike": ("一击即中", "首次尝试即全对过关"),
    "combo_50": ("五十连击", "累计达成 50 词连续正确或高词量全对挑战"),
    "mistake_buster": ("错题克星", "通过跨轮复习成功征服 5 个旧错题"),
    "challenge_accepted": ("迎难而上", "在难度系数 D ≥ 1.30 条件下全对过关"),
    "five_day_streak": ("五日全勤", "完成同一周清任务周一至周五五日全勤过关"),
    "comeback_king": ("卷土重来", "经历失败冷却后坚持挑战并最终全对过关"),
}

COSMETIC_BY_BADGE = {
    "first_strike": ("avatar_frame", "frame_gold_spark", "星火头像框"),
    "combo_50": ("title", "title_combo_master", "连击大师称号"),
    "mistake_buster": ("codex_decor", "decor_shield", "错题克星徽纹"),
    "challenge_accepted": ("theme", "theme_aurora", "极光主页主题"),
    "five_day_streak": ("projection_skin", "skin_sunrise", "晨曦早读投屏皮肤"),
    "comeback_king": ("title", "title_resilient", "百折不挠称号"),
}


def award_xp(
    db: Session,
    student: User,
    source: str,
    base_amount: int,
    biz_type: str,
    biz_id: str | int,
    content_key: str,
    idempotency_key: str,
    apply_same_day_decay: bool = True,
) -> int:
    """
    发放成长经验 XP（严格幂等、永不为负、同日同内容递减防刷、等级永不倒退）。
    """
    existing = db.query(XpLedger).filter(XpLedger.idempotency_key == idempotency_key).first()
    if existing:
        return existing.amount

    if base_amount <= 0:
        return 0

    xp_cfg = get_config_value(db, "xp_rules")
    date_key = get_school_now(db).strftime("%Y-%m-%d")

    amount = int(base_amount)
    if apply_same_day_decay:
        prior_count = (
            db.query(XpLedger)
            .filter(
                XpLedger.student_id == student.id,
                XpLedger.content_key == content_key,
                XpLedger.date_key == date_key,
            )
            .count()
        )
        decay_factors = xp_cfg.get("same_day_decay_factors", [1.0, 0.5, 0.25, 0.1])
        factor = decay_factors[min(prior_count, len(decay_factors) - 1)]
        amount = max(1, int(round(base_amount * factor)))

    amount = max(0, amount)
    ledger = XpLedger(
        student_id=student.id,
        source=source,
        amount=amount,
        biz_type=biz_type,
        biz_id=str(biz_id),
        content_key=content_key,
        date_key=date_key,
        idempotency_key=idempotency_key,
    )
    db.add(ledger)

    student.xp_total += amount
    xp_per_level = max(50, int(xp_cfg.get("xp_per_level", 200)))
    computed_level = 1 + (student.xp_total // xp_per_level)
    # 等级永不倒退
    if computed_level > student.level:
        student.level = computed_level
    return amount


def grant_badge_if_missing(
    db: Session,
    student_id: int,
    badge_code: str,
    season_week: str = "",
    idem_suffix: str = "global",
) -> Optional[UserBadge]:
    if badge_code not in BADGE_CATALOG:
        return None
    idem_key = f"badge:{student_id}:{badge_code}:{idem_suffix}"
    existing = db.query(UserBadge).filter(UserBadge.idempotency_key == idem_key).first()
    if existing:
        return None

    name, desc = BADGE_CATALOG[badge_code]
    badge = UserBadge(
        student_id=student_id,
        badge_code=badge_code,
        badge_name=name,
        description=desc,
        season_week=season_week,
        idempotency_key=idem_key,
    )
    db.add(badge)

    if badge_code in COSMETIC_BY_BADGE:
        ctype, ccode, cname = COSMETIC_BY_BADGE[badge_code]
        cos_idem = f"cosmetic:{student_id}:{ccode}"
        if not db.query(UserCosmetic).filter(UserCosmetic.idempotency_key == cos_idem).first():
            db.add(
                UserCosmetic(
                    student_id=student_id,
                    cosmetic_type=ctype,
                    cosmetic_code=ccode,
                    cosmetic_name=cname,
                    idempotency_key=cos_idem,
                )
            )
    return badge


def evaluate_post_round_badges_and_groups(
    db: Session,
    student: User,
    round_obj: PracticeRound,
    newly_mastered_count: int = 0,
    newly_conquered_count: int = 0,
    weekly_daily: Optional[WeeklyDailyRecord] = None,
) -> list[str]:
    """一轮练习结束后检测并幂等发放徽章，同时推进小组合作目标进度。"""
    unlocked: list[str] = []
    school_now = get_school_now(db)
    monday = school_now.date().fromordinal(school_now.date().toordinal() - school_now.date().weekday())
    season_week = monday.isoformat()

    if round_obj.status == "passed":
        if round_obj.difficulty_coeff >= 1.30:
            if grant_badge_if_missing(db, student.id, "challenge_accepted", season_week, idem_suffix="first"):
                unlocked.append("challenge_accepted")
        if round_obj.total_questions >= 50:
            if grant_badge_if_missing(db, student.id, "combo_50", season_week, idem_suffix="first"):
                unlocked.append("combo_50")
        if weekly_daily is not None:
            if weekly_daily.is_first_attempt_pass:
                if grant_badge_if_missing(db, student.id, "first_strike", season_week, idem_suffix="first"):
                    unlocked.append("first_strike")
            if weekly_daily.fail_count >= 3:
                if grant_badge_if_missing(db, student.id, "comeback_king", season_week, idem_suffix="first"):
                    unlocked.append("comeback_king")
            passed_days = (
                db.query(WeeklyDailyRecord)
                .filter(
                    WeeklyDailyRecord.weekly_task_id == weekly_daily.weekly_task_id,
                    WeeklyDailyRecord.student_id == student.id,
                    WeeklyDailyRecord.status == "passed",
                )
                .count()
            )
            if passed_days >= 5:
                if grant_badge_if_missing(
                    db,
                    student.id,
                    "five_day_streak",
                    season_week,
                    idem_suffix=f"wt:{weekly_daily.weekly_task_id}",
                ):
                    unlocked.append("five_day_streak")

    conquered_total = (
        db.query(MistakeRecord)
        .filter(MistakeRecord.student_id == student.id, MistakeRecord.conquered_at.is_not(None))
        .count()
    )
    if conquered_total >= 5:
        if grant_badge_if_missing(db, student.id, "mistake_buster", season_week, idem_suffix="first"):
            unlocked.append("mistake_buster")

    # 更新学生所在学习小组的目标进度
    group_ids = [
        r[0]
        for r in db.query(StudyGroupMember.group_id).filter(StudyGroupMember.student_id == student.id).all()
    ]
    if group_ids:
        goals = db.query(GroupGoal).filter(GroupGoal.group_id.in_(group_ids)).all()
        for g in goals:
            delta = 0
            if g.goal_type == "mastered_words":
                delta = newly_mastered_count
            elif g.goal_type == "mistake_clear":
                delta = newly_conquered_count
            elif g.goal_type == "daily_clearance" and weekly_daily and round_obj.status == "passed" and weekly_daily.first_pass_round_id == round_obj.id:
                delta = 1
            if delta > 0:
                g.current_value += delta
                if g.current_value >= g.target_value and g.completed_at is None:
                    g.completed_at = utcnow()
    return unlocked
