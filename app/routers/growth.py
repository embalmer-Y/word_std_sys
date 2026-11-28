from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_class_access,
    assert_wordlist_access,
    get_current_user,
    get_school_now,
    get_student_class_ids,
    require_roles,
)
from app.models import (
    ClassMembership,
    GroupGoal,
    MistakeRecord,
    PkMatch,
    PracticeRound,
    StudyGroup,
    StudyGroupMember,
    User,
    UserBadge,
    UserCosmetic,
    WeeklyDailyRecord,
    WeeklyTask,
    Word,
    WordMastery,
    Wordbook,
    Wordlist,
    XpLedger,
)
from app.services.growth_service import BADGE_CATALOG
from app.services.pk_service import create_pk_match, start_pk_round_for_player
from app.services.practice_service import serialize_round_for_taking
from app.services.weekly_service import compute_weekly_ranking, normalize_week_monday

router = APIRouter(prefix="/api", tags=["growth_leaderboards_groups_pk"])


class GroupCreate(BaseModel):
    name: str
    class_id: int
    student_ids: list[int]


class GroupGoalCreate(BaseModel):
    goal_type: str = "mastered_words"  # mastered_words | daily_clearance | mistake_clear
    title: str
    target_value: int
    week_date: Optional[str] = None


class PkCreateReq(BaseModel):
    class_id: int
    wordlist_id: int
    opponent_id: int
    word_count: int = 20
    seconds_per_question: int = 8
    question_types: list[str] = ["en_to_zh"]


def _slice_student_window(full_entries: list[dict], student_id: int, score_key: str) -> dict:
    """方案 11.2：学生端仅展示本人、前后各 2 名、与前一名差距，防止末位羞辱。"""
    my_idx = next((i for i, e in enumerate(full_entries) if e.get("student_id") == student_id), None)
    if my_idx is None:
        return {"mode": "student_window", "my_rank": None, "total": len(full_entries), "gap_to_prev": 0, "entries": []}
    lo = max(0, my_idx - 2)
    hi = min(len(full_entries), my_idx + 3)
    gap = round(full_entries[my_idx - 1][score_key] - full_entries[my_idx][score_key], 2) if my_idx > 0 else 0
    window = [{**e, "is_me": e.get("student_id") == student_id} for e in full_entries[lo:hi]]
    return {
        "mode": "student_window",
        "my_rank": full_entries[my_idx]["rank"],
        "total": len(full_entries),
        "gap_to_prev": gap,
        "entries": window,
    }


@router.get("/growth/home")
def student_growth_home(
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    school_now = get_school_now(db)
    today_str = school_now.strftime("%Y-%m-%d")
    mon, fri = normalize_week_monday(today_str)

    today_xp = sum(
        x.amount
        for x in db.query(XpLedger)
        .filter(XpLedger.student_id == student.id, XpLedger.date_key == today_str)
        .all()
    )
    masteries = db.query(WordMastery).filter(WordMastery.student_id == student.id).all()
    mastery_counts = {"learning": 0, "familiar": 0, "mastered": 0}
    for m in masteries:
        if m.level in mastery_counts:
            mastery_counts[m.level] += 1

    earned_badges = db.query(UserBadge).filter(UserBadge.student_id == student.id).all()
    earned_codes = {b.badge_code for b in earned_badges}
    next_badge = next(
        ({"code": code, "name": meta[0], "description": meta[1]} for code, meta in BADGE_CATALOG.items() if code not in earned_codes),
        None,
    )

    active_mistakes = (
        db.query(MistakeRecord)
        .filter(MistakeRecord.student_id == student.id, MistakeRecord.priority_level != "low")
        .count()
    )

    xp_per_level = 200
    level_progress = student.xp_total % xp_per_level

    return {
        "student": {
            "id": student.id,
            "display_name": student.display_name,
            "xp_total": student.xp_total,
            "level": student.level,
            "level_progress": level_progress,
            "xp_to_next_level": xp_per_level - level_progress,
            "active_frame": student.active_frame,
            "active_theme": student.active_theme,
            "active_title": student.active_title,
        },
        "season": {"week_start": mon, "week_end": fri, "today": today_str},
        "today_xp": today_xp,
        "daily_xp_goal": 60,
        "mastery_counts": mastery_counts,
        "active_mistake_count": active_mistakes,
        "badge_count": len(earned_badges),
        "next_badge": next_badge,
    }


@router.get("/growth/codex")
def get_word_codex(
    wordbook_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    student_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """单词图鉴：按词库/单元组织，展示点亮与掌握进度（严格与掌握度一致）。"""
    target_sid = user.id if user.role == "student" else (student_id or user.id)
    mastery_map = {
        m.word_id: m
        for m in db.query(WordMastery).filter(WordMastery.student_id == target_sid).all()
    }

    q = db.query(Wordbook).filter(Wordbook.status == "active")
    if wordbook_id:
        q = q.filter(Wordbook.id == wordbook_id)
    books = q.order_by(Wordbook.id.asc()).all()

    collections = []
    for b in books:
        words = db.query(Word).filter(Word.wordbook_id == b.id, Word.is_active == True).order_by(Word.id.asc()).all()  # noqa: E712
        if not words:
            continue
        cards = []
        lit_count = 0
        mastered_count = 0
        for w in words:
            wm = mastery_map.get(w.id)
            lvl = wm.level if wm else "unlearned"
            if lvl != "unlearned":
                lit_count += 1
            if lvl == "mastered":
                mastered_count += 1
            cards.append(
                {
                    "word_id": w.id,
                    "spelling": w.spelling,
                    "meaning": w.meaning,
                    "pos": w.pos,
                    "phonetic": w.phonetic,
                    "unit": w.unit,
                    "level": lvl,
                    "correct_rounds_count": wm.correct_rounds_count if wm else 0,
                    "distinct_correct_dates": wm.distinct_correct_dates_json if wm else [],
                }
            )
        collections.append(
            {
                "wordbook_id": b.id,
                "name": b.name,
                "textbook_edition": b.textbook_edition,
                "volume": b.volume,
                "unit": b.unit,
                "total_words": len(words),
                "lit_count": lit_count,
                "mastered_count": mastered_count,
                "completion_pct": round((mastered_count / len(words)) * 100, 1),
                "cards": cards,
            }
        )
    return {"collections": collections}


@router.get("/growth/badges")
def get_badges_and_cosmetics(
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    earned = {b.badge_code: b for b in db.query(UserBadge).filter(UserBadge.student_id == student.id).all()}
    badges = []
    for code, (name, desc) in BADGE_CATALOG.items():
        b = earned.get(code)
        badges.append(
            {
                "code": code,
                "name": name,
                "description": desc,
                "unlocked": b is not None,
                "awarded_at": b.awarded_at.isoformat() if b else None,
            }
        )
    cosmetics = db.query(UserCosmetic).filter(UserCosmetic.student_id == student.id).all()
    return {
        "badges": badges,
        "cosmetics": [
            {
                "id": c.id,
                "type": c.cosmetic_type,
                "code": c.cosmetic_code,
                "name": c.cosmetic_name,
                "unlocked_at": c.unlocked_at.isoformat(),
            }
            for c in cosmetics
        ],
    }


# ==================== 五大维度榜单与每周赛季 ====================


@router.get("/leaderboards/{board_type}")
def get_leaderboard(
    board_type: str,
    class_id: int,
    weekly_task_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    五大榜单：
    - weekly_strength: 周清实力榜
    - personal_improvement: 个人进步榜（对比自身近期平均正确率与得分提升）
    - mistake_conqueror: 错题征服榜（跨轮复习征服旧错题数）
    - persistence: 坚持完成榜（有效学习天数与达标轮次）
    - group_collaboration: 小组协作榜（团队共同目标完成度）
    """
    assert_class_access(db, user, class_id)
    members = (
        db.query(User)
        .join(ClassMembership, ClassMembership.student_id == User.id)
        .filter(ClassMembership.class_id == class_id, ClassMembership.status == "active")
        .all()
    )
    student_ids = [m.id for m in members]

    if board_type == "weekly_strength":
        task = None
        if weekly_task_id:
            task = db.get(WeeklyTask, weekly_task_id)
        else:
            task = (
                db.query(WeeklyTask)
                .filter(WeeklyTask.class_id == class_id, WeeklyTask.status.in_(["published", "closed"]))
                .order_by(WeeklyTask.week_start_date.desc(), WeeklyTask.id.desc())
                .first()
            )
        if not task:
            return {"board_type": board_type, "entries": [], "mode": "empty"}
        full = compute_weekly_ranking(db, task)
        if user.role == "student":
            res = _slice_student_window(full, user.id, "weekly_score")
            res["board_type"] = board_type
            return res
        return {"board_type": board_type, "mode": "teacher_full", "entries": full}

    if board_type == "personal_improvement":
        entries = []
        for stu in members:
            rounds = (
                db.query(PracticeRound)
                .filter(
                    PracticeRound.student_id == stu.id,
                    PracticeRound.class_id == class_id,
                    PracticeRound.status.in_(["passed", "failed"]),
                )
                .order_by(PracticeRound.id.asc())
                .all()
            )
            if len(rounds) >= 2:
                half = len(rounds) // 2
                prev_avg = sum(r.accuracy for r in rounds[:half]) / half
                recent_avg = sum(r.accuracy for r in rounds[half:]) / (len(rounds) - half)
                delta = round((recent_avg - prev_avg) * 100, 1)
            elif len(rounds) == 1:
                delta = round(rounds[0].accuracy * 50, 1)
            else:
                delta = 0.0
            entries.append(
                {
                    "student_id": stu.id,
                    "student_name": stu.display_name,
                    "improvement_score": delta,
                    "rounds_count": len(rounds),
                }
            )
        entries.sort(key=lambda x: (-x["improvement_score"], -x["rounds_count"], x["student_id"]))
        for idx, e in enumerate(entries, start=1):
            e["rank"] = idx
        if user.role == "student":
            res = _slice_student_window(entries, user.id, "improvement_score")
            res["board_type"] = board_type
            return res
        return {"board_type": board_type, "mode": "teacher_full", "entries": entries}

    if board_type == "mistake_conqueror":
        entries = []
        for stu in members:
            cnt = (
                db.query(MistakeRecord)
                .filter(
                    MistakeRecord.student_id == stu.id,
                    MistakeRecord.class_id == class_id,
                    MistakeRecord.conquered_at.is_not(None),
                )
                .count()
            )
            entries.append({"student_id": stu.id, "student_name": stu.display_name, "conquered_count": cnt})
        entries.sort(key=lambda x: (-x["conquered_count"], x["student_id"]))
        for idx, e in enumerate(entries, start=1):
            e["rank"] = idx
        if user.role == "student":
            res = _slice_student_window(entries, user.id, "conquered_count")
            res["board_type"] = board_type
            return res
        return {"board_type": board_type, "mode": "teacher_full", "entries": entries}

    if board_type == "persistence":
        entries = []
        for stu in members:
            days = (
                db.query(XpLedger.date_key)
                .filter(XpLedger.student_id == stu.id)
                .distinct()
                .count()
            )
            entries.append(
                {
                    "student_id": stu.id,
                    "student_name": stu.display_name,
                    "active_days": days,
                    "xp_total": stu.xp_total,
                }
            )
        entries.sort(key=lambda x: (-x["active_days"], -x["xp_total"], x["student_id"]))
        for idx, e in enumerate(entries, start=1):
            e["rank"] = idx
        if user.role == "student":
            res = _slice_student_window(entries, user.id, "active_days")
            res["board_type"] = board_type
            return res
        return {"board_type": board_type, "mode": "teacher_full", "entries": entries}

    if board_type == "group_collaboration":
        groups = db.query(StudyGroup).filter(StudyGroup.class_id == class_id).all()
        entries = []
        for g in groups:
            goals = db.query(GroupGoal).filter(GroupGoal.group_id == g.id).all()
            if goals:
                pct = round(
                    sum(min(1.0, (gl.current_value / max(1, gl.target_value))) for gl in goals) / len(goals) * 100,
                    1,
                )
            else:
                pct = 0.0
            member_cnt = db.query(StudyGroupMember).filter(StudyGroupMember.group_id == g.id).count()
            entries.append(
                {
                    "group_id": g.id,
                    "group_name": g.name,
                    "member_count": member_cnt,
                    "completion_pct": pct,
                    "goals_count": len(goals),
                }
            )
        entries.sort(key=lambda x: (-x["completion_pct"], x["group_id"]))
        for idx, e in enumerate(entries, start=1):
            e["rank"] = idx
        return {"board_type": board_type, "mode": "group_team", "entries": entries}

    raise HTTPException(status_code=400, detail=f"未知榜单类型: {board_type}")


@router.get("/seasons/current")
def get_current_season(
    class_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """每周赛季（周一至周五）称号评选：本周新秀、五日全勤、最佳进步、高难度挑战者、错题清扫者。"""
    assert_class_access(db, user, class_id)
    today_str = get_school_now(db).strftime("%Y-%m-%d")
    mon, fri = normalize_week_monday(today_str)

    latest_task = (
        db.query(WeeklyTask)
        .filter(WeeklyTask.class_id == class_id, WeeklyTask.week_start_date == mon)
        .first()
    )
    awards = []
    if latest_task:
        ranking = compute_weekly_ranking(db, latest_task)
        if ranking:
            awards.append({"title": "本周实力榜首", "winner": ranking[0]["student_name"], "metric": f"{ranking[0]['weekly_score']} 分"})
        five_day = [r for r in ranking if r["passed_days"] >= 5]
        if five_day:
            awards.append({"title": "五日全勤之星", "winner": ", ".join(r["student_name"] for r in five_day[:3]), "metric": "5/5天"})
        hardest = sorted(ranking, key=lambda x: (-x["difficulty_coeff"], -x["weekly_score"]))
        if hardest and hardest[0]["difficulty_coeff"] >= 1.2:
            awards.append({"title": "高难度挑战者", "winner": hardest[0]["student_name"], "metric": f"D={hardest[0]['difficulty_coeff']}"})

    # 错题清扫者
    conq_rows = (
        db.query(User.display_name, MistakeRecord.student_id)
        .join(MistakeRecord, MistakeRecord.student_id == User.id)
        .filter(MistakeRecord.class_id == class_id, MistakeRecord.conquered_at.is_not(None))
        .all()
    )
    if conq_rows:
        counts: dict[str, int] = {}
        for name, _ in conq_rows:
            counts[name] = counts.get(name, 0) + 1
        top_name, top_cnt = max(counts.items(), key=lambda kv: kv[1])
        awards.append({"title": "错题清扫者", "winner": top_name, "metric": f"征服 {top_cnt} 词"})

    return {"season_week": f"{mon} ~ {fri}", "awards": awards}


# ==================== 异质小组合作 ====================


@router.get("/groups")
def list_groups(
    class_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(StudyGroup)
    if user.role == "teacher":
        q = q.filter(StudyGroup.owner_teacher_id == user.id)
    elif user.role == "student":
        my_gids = [r[0] for r in db.query(StudyGroupMember.group_id).filter(StudyGroupMember.student_id == user.id).all()]
        q = q.filter(StudyGroup.id.in_(my_gids)) if my_gids else q.filter(False)
    if class_id is not None:
        assert_class_access(db, user, class_id)
        q = q.filter(StudyGroup.class_id == class_id)

    groups = q.order_by(StudyGroup.id.desc()).all()
    out = []
    for g in groups:
        mem_rows = (
            db.query(User)
            .join(StudyGroupMember, StudyGroupMember.student_id == User.id)
            .filter(StudyGroupMember.group_id == g.id)
            .all()
        )
        goals = db.query(GroupGoal).filter(GroupGoal.group_id == g.id).order_by(GroupGoal.id.desc()).all()
        # 方案 11.6：学生端重点展示团队整体进度，个人漏过详情仅教师掌握，避免公开归责
        out.append(
            {
                "id": g.id,
                "name": g.name,
                "class_id": g.class_id,
                "members": [
                    {"student_id": m.id, "display_name": m.display_name, "level": m.level}
                    for m in mem_rows
                ],
                "goals": [
                    {
                        "id": gl.id,
                        "week_start_date": gl.week_start_date,
                        "goal_type": gl.goal_type,
                        "title": gl.title,
                        "target_value": gl.target_value,
                        "current_value": gl.current_value,
                        "progress_pct": min(100, round((gl.current_value / max(1, gl.target_value)) * 100, 1)),
                        "completed": gl.completed_at is not None,
                    }
                    for gl in goals
                ],
            }
        )
    return out


@router.post("/groups")
def create_group(
    req: GroupCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    cls = assert_class_access(db, user, req.class_id)
    if not (2 <= len(req.student_ids) <= 8):
        raise HTTPException(status_code=400, detail="学习小组建议 4~6 人（允许范围 2~8 人）")
    g = StudyGroup(name=req.name.strip(), owner_teacher_id=cls.owner_teacher_id, class_id=cls.id)
    db.add(g)
    db.flush()
    for sid in set(req.student_ids):
        db.add(StudyGroupMember(group_id=g.id, student_id=sid))
    db.commit()
    return {"id": g.id, "name": g.name, "member_count": len(set(req.student_ids))}


@router.post("/groups/{group_id}/goals")
def create_group_goal(
    group_id: int,
    req: GroupGoalCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    g = db.get(StudyGroup, group_id)
    if not g:
        raise HTTPException(status_code=404, detail="小组不存在")
    if user.role == "teacher" and g.owner_teacher_id != user.id:
        raise HTTPException(status_code=403, detail="无权操作其他教师的小组")
    mon, _ = normalize_week_monday(req.week_date or get_school_now(db).strftime("%Y-%m-%d"))
    gl = GroupGoal(
        group_id=g.id,
        week_start_date=mon,
        goal_type=req.goal_type,
        title=req.title.strip(),
        target_value=max(1, req.target_value),
    )
    db.add(gl)
    db.commit()
    return {"id": gl.id, "title": gl.title, "target_value": gl.target_value}


# ==================== 异步单词 PK ====================


@router.get("/pk/matches")
def list_pk_matches(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(PkMatch)
    if user.role == "student":
        q = q.filter((PkMatch.challenger_id == user.id) | (PkMatch.opponent_id == user.id))
    elif user.role == "teacher":
        q = q.filter(PkMatch.owner_teacher_id == user.id)
    matches = q.order_by(PkMatch.id.desc()).limit(30).all()
    out = []
    for m in matches:
        c = db.get(User, m.challenger_id)
        o = db.get(User, m.opponent_id)
        r1 = db.get(PracticeRound, m.challenger_round_id) if m.challenger_round_id else None
        r2 = db.get(PracticeRound, m.opponent_round_id) if m.opponent_round_id else None
        out.append(
            {
                "id": m.id,
                "class_id": m.class_id,
                "wordlist_id": m.wordlist_id,
                "difficulty": m.difficulty_json,
                "challenger": {"id": m.challenger_id, "name": c.display_name if c else "", "status": r1.status if r1 else "pending", "accuracy": r1.accuracy if r1 else None, "duration_ms": r1.total_valid_duration_ms if r1 else None},
                "opponent": {"id": m.opponent_id, "name": o.display_name if o else "", "status": r2.status if r2 else "pending", "accuracy": r2.accuracy if r2 else None, "duration_ms": r2.total_valid_duration_ms if r2 else None},
                "winner_id": m.winner_id,
                "status": m.status,
                "created_at": m.created_at.isoformat(),
            }
        )
    return out


@router.post("/pk/matches")
def initiate_pk(
    req: PkCreateReq,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    assert_class_access(db, student, req.class_id)
    if req.opponent_id == student.id:
        raise HTTPException(status_code=400, detail="不能向自己发起 PK")
    opp = db.get(User, req.opponent_id)
    if not opp or opp.role != "student":
        raise HTTPException(status_code=404, detail="对手不存在")
    wl = db.get(Wordlist, req.wordlist_id)
    if not wl:
        raise HTTPException(status_code=404, detail="词单不存在")
    assert_wordlist_access(db, student, wl, write=False)

    match = create_pk_match(
        db=db,
        challenger=student,
        opponent=opp,
        wordlist=wl,
        class_id=req.class_id,
        word_count=req.word_count,
        seconds_per_question=req.seconds_per_question,
        question_types=req.question_types,
    )
    return {"match_id": match.id, "status": match.status}


@router.post("/pk/matches/{match_id}/start")
def start_pk_match(
    match_id: int,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    match = db.get(PkMatch, match_id)
    if not match:
        raise HTTPException(status_code=404, detail="PK 赛局不存在")
    rnd = start_pk_round_for_player(db, match, student)
    return serialize_round_for_taking(db, rnd)


@router.get("/pk/classmates/{class_id}")
def list_pk_classmates(
    class_id: int,
    student: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    assert_class_access(db, student, class_id)
    rows = (
        db.query(User)
        .join(ClassMembership, ClassMembership.student_id == User.id)
        .filter(
            ClassMembership.class_id == class_id,
            ClassMembership.status == "active",
            User.id != student.id,
        )
        .all()
    )
    return [{"id": u.id, "display_name": u.display_name, "level": u.level} for u in rows]
