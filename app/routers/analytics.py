import io
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_class_access,
    get_teacher_class_ids,
    require_roles,
    write_audit_log,
)
from app.models import (
    ClassMembership,
    MistakeRecord,
    MorningReadingPlan,
    PracticeRound,
    SchoolClass,
    User,
    WeeklyDailyRecord,
    WeeklyTask,
    Word,
    WordMastery,
)

router = APIRouter(prefix="/api/analytics", tags=["teacher_analytics"])


@router.get("/teacher/workbench")
def teacher_workbench(
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    cids = get_teacher_class_ids(db, user.id) if user.role == "teacher" else [c.id for c in db.query(SchoolClass).all()]

    plans = (
        db.query(MorningReadingPlan)
        .filter(MorningReadingPlan.owner_teacher_id == user.id if user.role == "teacher" else True)
        .order_by(MorningReadingPlan.id.desc())
        .limit(5)
        .all()
    )

    weekly_tasks = (
        db.query(WeeklyTask)
        .filter(WeeklyTask.owner_teacher_id == user.id if user.role == "teacher" else True)
        .order_by(WeeklyTask.id.desc())
        .limit(5)
        .all()
    )
    task_summaries = []
    for t in weekly_tasks:
        total_rec = db.query(WeeklyDailyRecord).filter(WeeklyDailyRecord.weekly_task_id == t.id).count()
        passed_rec = (
            db.query(WeeklyDailyRecord)
            .filter(WeeklyDailyRecord.weekly_task_id == t.id, WeeklyDailyRecord.status == "passed")
            .count()
        )
        task_summaries.append(
            {
                "id": t.id,
                "name": t.name,
                "week": f"{t.week_start_date} ~ {t.week_end_date}",
                "status": t.status,
                "passed_daily_records": passed_rec,
                "total_daily_records": total_rec,
            }
        )

    # 班级高频错词 Top 10
    m_q = db.query(MistakeRecord, Word).join(Word, Word.id == MistakeRecord.word_id)
    if user.role == "teacher":
        m_q = m_q.filter(MistakeRecord.owner_teacher_id == user.id)
    mistake_rows = m_q.all()
    word_agg: dict[int, dict] = {}
    for m, w in mistake_rows:
        if w.id not in word_agg:
            word_agg[w.id] = {"word_id": w.id, "spelling": w.spelling, "meaning": w.meaning, "error_total": 0, "students": set()}
        word_agg[w.id]["error_total"] += m.error_count
        word_agg[w.id]["students"].add(m.student_id)
    top_mistakes = sorted(
        [
            {
                "word_id": v["word_id"],
                "spelling": v["spelling"],
                "meaning": v["meaning"],
                "error_total": v["error_total"],
                "affected_students": len(v["students"]),
            }
            for v in word_agg.values()
        ],
        key=lambda x: (-x["error_total"], -x["affected_students"]),
    )[:10]

    return {
        "class_count": len(cids),
        "morning_reading_plans": [{"id": p.id, "name": p.name, "mode": p.mode} for p in plans],
        "weekly_tasks": task_summaries,
        "top_mistakes": top_mistakes,
    }


@router.get("/teacher/class-overview")
def class_analytics_overview(
    class_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """教师班级视角数据报表：高频错题、单词错误率、学生完成率与掌握度汇总。"""
    cls = assert_class_access(db, user, class_id)
    students = (
        db.query(User)
        .join(ClassMembership, ClassMembership.student_id == User.id)
        .filter(ClassMembership.class_id == cls.id, ClassMembership.status == "active")
        .all()
    )
    rounds = db.query(PracticeRound).filter(PracticeRound.class_id == cls.id).all()
    mistakes = (
        db.query(MistakeRecord, Word)
        .join(Word, Word.id == MistakeRecord.word_id)
        .filter(MistakeRecord.class_id == cls.id)
        .all()
    )

    student_rows = []
    for s in students:
        s_rounds = [r for r in rounds if r.student_id == s.id]
        passed_cnt = sum(1 for r in s_rounds if r.status == "passed")
        avg_acc = round(sum(r.accuracy for r in s_rounds) / len(s_rounds) * 100, 1) if s_rounds else 0.0
        mastered_cnt = (
            db.query(WordMastery)
            .filter(WordMastery.student_id == s.id, WordMastery.level == "mastered")
            .count()
        )
        student_rows.append(
            {
                "student_id": s.id,
                "display_name": s.display_name,
                "username": s.username,
                "rounds_total": len(s_rounds),
                "rounds_passed": passed_cnt,
                "avg_accuracy_pct": avg_acc,
                "mastered_words": mastered_cnt,
                "xp_total": s.xp_total,
                "level": s.level,
            }
        )

    word_err: dict[int, dict] = {}
    for m, w in mistakes:
        if w.id not in word_err:
            word_err[w.id] = {"word_id": w.id, "spelling": w.spelling, "meaning": w.meaning, "errors": 0, "students": set()}
        word_err[w.id]["errors"] += m.error_count
        word_err[w.id]["students"].add(m.student_id)
    high_freq = sorted(
        [
            {
                "word_id": v["word_id"],
                "spelling": v["spelling"],
                "meaning": v["meaning"],
                "error_count": v["errors"],
                "affected_students": len(v["students"]),
            }
            for v in word_err.values()
        ],
        key=lambda x: -x["error_count"],
    )[:20]

    return {
        "class_id": cls.id,
        "class_name": cls.name,
        "student_count": len(students),
        "total_rounds": len(rounds),
        "pass_rate_pct": round(sum(1 for r in rounds if r.status == "passed") / len(rounds) * 100, 1) if rounds else 0.0,
        "students": student_rows,
        "high_freq_mistakes": high_freq,
    }


@router.get("/teacher/export-class-report")
def export_class_report_excel(
    class_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    data = class_analytics_overview(class_id=class_id, user=user, db=db)
    wb = Workbook()
    ws = wb.active
    ws.title = "班级学习报表"
    ws.append(["学生姓名", "账号", "练习轮次", "过关轮次", "平均正确率(%)", "已掌握词数", "成长XP", "等级"])
    for s in data["students"]:
        ws.append(
            [
                s["display_name"],
                s["username"],
                s["rounds_total"],
                s["rounds_passed"],
                s["avg_accuracy_pct"],
                s["mastered_words"],
                s["xp_total"],
                s["level"],
            ]
        )

    ws2 = wb.create_sheet("高频错词")
    ws2.append(["英文拼写", "中文释义", "累计错误次数", "涉及学生人数"])
    for m in data["high_freq_mistakes"]:
        ws2.append([m["spelling"], m["meaning"], m["error_count"], m["affected_students"]])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    write_audit_log(db, user, "class_report", class_id, "export_excel", after={"student_count": data["student_count"]})
    db.commit()
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=class_{class_id}_report.xlsx"},
    )
