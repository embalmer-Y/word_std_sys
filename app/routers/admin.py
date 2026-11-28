from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    assert_class_access,
    get_current_user,
    get_teacher_class_ids,
    require_roles,
    write_audit_log,
)
from app.models import (
    AudioAsset,
    AuditLog,
    ClassMembership,
    Grade,
    ImportJob,
    PracticeRound,
    SchoolClass,
    SystemConfig,
    User,
    WeeklyTask,
    Wordbook,
)
from app.security import hash_password

router = APIRouter(prefix="/api", tags=["admin_and_classes"])


class GradeCreate(BaseModel):
    name: str
    code: str


class UserCreate(BaseModel):
    username: str
    password: str
    display_name: str
    role: str
    grade_id: Optional[int] = None


class UserStatusUpdate(BaseModel):
    status: Optional[str] = None
    role: Optional[str] = None
    grade_id: Optional[int] = None
    display_name: Optional[str] = None


class ClassCreate(BaseModel):
    name: str
    grade_id: int
    owner_teacher_id: Optional[int] = None


class AddMemberReq(BaseModel):
    student_id: int


class ConfigUpdate(BaseModel):
    value: dict
    description: Optional[str] = None


@router.get("/admin/dashboard")
def admin_dashboard(
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    failed_imports = db.query(ImportJob).filter(ImportJob.status == "failed").count()
    failed_audio = db.query(AudioAsset).filter(AudioAsset.review_status == "failed").count()
    return {
        "counts": {
            "users": db.query(User).count(),
            "teachers": db.query(User).filter(User.role == "teacher").count(),
            "students": db.query(User).filter(User.role == "student").count(),
            "classes": db.query(SchoolClass).count(),
            "wordbooks": db.query(Wordbook).count(),
            "practice_rounds": db.query(PracticeRound).count(),
            "weekly_tasks": db.query(WeeklyTask).count(),
        },
        "anomalies": {
            "failed_imports": failed_imports,
            "failed_audio": failed_audio,
        },
    }


@router.get("/grades")
def list_grades(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(Grade).order_by(Grade.id.asc()).all()
    return [{"id": g.id, "name": g.name, "code": g.code} for g in rows]


@router.post("/admin/grades")
def create_grade(
    req: GradeCreate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    g = Grade(name=req.name.strip(), code=req.code.strip().upper())
    db.add(g)
    db.flush()
    write_audit_log(db, admin, "grade", g.id, "create", after={"name": g.name, "code": g.code})
    db.commit()
    return {"id": g.id, "name": g.name, "code": g.code}


@router.get("/admin/users")
def list_users(
    role: Optional[str] = None,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    q = db.query(User)
    if role:
        q = q.filter(User.role == role)
    rows = q.order_by(User.id.asc()).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name,
            "role": u.role,
            "status": u.status,
            "grade_id": u.grade_id,
            "xp_total": u.xp_total,
            "level": u.level,
        }
        for u in rows
    ]


@router.post("/admin/users")
def create_user(
    req: UserCreate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    if req.role not in {"admin", "teacher", "student"}:
        raise HTTPException(status_code=400, detail="角色必须为 admin / teacher / student")
    if db.query(User).filter(User.username == req.username.strip()).first():
        raise HTTPException(status_code=400, detail="账号已存在")
    u = User(
        username=req.username.strip(),
        password_hash=hash_password(req.password),
        display_name=req.display_name.strip(),
        role=req.role,
        grade_id=req.grade_id,
    )
    db.add(u)
    db.flush()
    write_audit_log(db, admin, "user", u.id, "create", after={"username": u.username, "role": u.role})
    db.commit()
    return {"id": u.id, "username": u.username, "display_name": u.display_name, "role": u.role, "grade_id": u.grade_id}


@router.patch("/admin/users/{user_id}")
def update_user(
    user_id: int,
    req: UserStatusUpdate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    before = {"status": u.status, "role": u.role, "grade_id": u.grade_id, "display_name": u.display_name}
    if req.status is not None:
        u.status = req.status
    if req.role is not None:
        u.role = req.role
    if req.grade_id is not None:
        u.grade_id = req.grade_id
    if req.display_name is not None:
        u.display_name = req.display_name
    after = {"status": u.status, "role": u.role, "grade_id": u.grade_id, "display_name": u.display_name}
    write_audit_log(db, admin, "user", u.id, "update", before=before, after=after)
    db.commit()
    return {"id": u.id, **after}


# ==================== 班级与成员（严格数据隔离） ====================


@router.get("/classes")
def list_classes(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(SchoolClass)
    if user.role == "teacher":
        q = q.filter(SchoolClass.owner_teacher_id == user.id)
    elif user.role == "student":
        cids = [
            r[0]
            for r in db.query(ClassMembership.class_id)
            .filter(ClassMembership.student_id == user.id, ClassMembership.status == "active")
            .all()
        ]
        q = q.filter(SchoolClass.id.in_(cids)) if cids else q.filter(False)
    rows = q.order_by(SchoolClass.id.asc()).all()
    result = []
    for c in rows:
        teacher = db.get(User, c.owner_teacher_id)
        grade = db.get(Grade, c.grade_id)
        student_count = (
            db.query(ClassMembership)
            .filter(ClassMembership.class_id == c.id, ClassMembership.status == "active")
            .count()
        )
        result.append(
            {
                "id": c.id,
                "name": c.name,
                "grade_id": c.grade_id,
                "grade_name": grade.name if grade else "",
                "owner_teacher_id": c.owner_teacher_id,
                "owner_teacher_name": teacher.display_name if teacher else "",
                "student_count": student_count,
                "status": c.status,
            }
        )
    return result


@router.post("/classes")
def create_class(
    req: ClassCreate,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    owner_id = user.id if user.role == "teacher" else (req.owner_teacher_id or user.id)
    cls = SchoolClass(name=req.name.strip(), grade_id=req.grade_id, owner_teacher_id=owner_id)
    db.add(cls)
    db.flush()
    write_audit_log(db, user, "class", cls.id, "create", after={"name": cls.name, "owner_teacher_id": owner_id})
    db.commit()
    return {"id": cls.id, "name": cls.name, "grade_id": cls.grade_id, "owner_teacher_id": cls.owner_teacher_id}


@router.get("/classes/{class_id}/students")
def list_class_students(
    class_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    # A01 关键隔离校验：教师访问非本人班级直接 403
    assert_class_access(db, user, class_id)
    rows = (
        db.query(User, ClassMembership)
        .join(ClassMembership, ClassMembership.student_id == User.id)
        .filter(ClassMembership.class_id == class_id, ClassMembership.status == "active")
        .order_by(User.id.asc())
        .all()
    )
    return [
        {
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name,
            "grade_id": u.grade_id,
            "xp_total": u.xp_total,
            "level": u.level,
            "membership_id": m.id,
        }
        for u, m in rows
    ]


@router.post("/classes/{class_id}/students")
def add_student_to_class(
    class_id: int,
    req: AddMemberReq,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    assert_class_access(db, user, class_id)
    stu = db.get(User, req.student_id)
    if not stu or stu.role != "student":
        raise HTTPException(status_code=404, detail="学生不存在")
    existing = (
        db.query(ClassMembership)
        .filter(ClassMembership.class_id == class_id, ClassMembership.student_id == stu.id)
        .first()
    )
    if existing:
        existing.status = "active"
    else:
        db.add(ClassMembership(class_id=class_id, student_id=stu.id))
    write_audit_log(db, user, "class_membership", f"{class_id}:{stu.id}", "add_student")
    db.commit()
    return {"ok": True, "class_id": class_id, "student_id": stu.id}


@router.delete("/classes/{class_id}/students/{student_id}")
def remove_student_from_class(
    class_id: int,
    student_id: int,
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    assert_class_access(db, user, class_id)
    m = (
        db.query(ClassMembership)
        .filter(ClassMembership.class_id == class_id, ClassMembership.student_id == student_id)
        .first()
    )
    if not m:
        raise HTTPException(status_code=404, detail="该学生不在班级中")
    m.status = "removed"
    write_audit_log(db, user, "class_membership", f"{class_id}:{student_id}", "remove_student")
    db.commit()
    return {"ok": True}


# ==================== 全局配置与审计日志 ====================


@router.get("/admin/configs")
def list_configs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(SystemConfig).order_by(SystemConfig.key.asc()).all()
    return [
        {"key": r.key, "value": r.value_json, "description": r.description, "updated_at": r.updated_at.isoformat()}
        for r in rows
    ]


@router.put("/admin/configs/{key}")
def update_config(
    key: str,
    req: ConfigUpdate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    row = db.get(SystemConfig, key)
    before = row.value_json if row else None
    if row:
        row.value_json = req.value
        if req.description is not None:
            row.description = req.description
        row.updated_by = admin.id
    else:
        row = SystemConfig(
            key=key,
            value_json=req.value,
            description=req.description or "",
            updated_by=admin.id,
        )
        db.add(row)
    write_audit_log(db, admin, "system_config", key, "update", before=before, after=req.value)
    db.commit()
    return {"key": row.key, "value": row.value_json, "description": row.description}


@router.get("/admin/audit-logs")
def list_audit_logs(
    limit: int = 100,
    object_type: Optional[str] = None,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    q = db.query(AuditLog)
    if object_type:
        q = q.filter(AuditLog.object_type == object_type)
    rows = q.order_by(AuditLog.id.desc()).limit(min(limit, 500)).all()
    return [
        {
            "id": r.id,
            "actor_id": r.actor_id,
            "actor_role": r.actor_role,
            "object_type": r.object_type,
            "object_id": r.object_id,
            "action": r.action,
            "before": r.before_json,
            "after": r.after_json,
            "source": r.source,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/teacher/available-students")
def list_students_for_teacher_add(
    user: User = Depends(require_roles("admin", "teacher")),
    db: Session = Depends(get_db),
):
    """返回同年级可加入班级的学生基本名录（不包含其他班级的学习成绩）。"""
    q = db.query(User).filter(User.role == "student", User.status == "active")
    if user.role == "teacher" and user.grade_id:
        q = q.filter(User.grade_id == user.grade_id)
    rows = q.order_by(User.id.asc()).all()
    return [{"id": s.id, "username": s.username, "display_name": s.display_name, "grade_id": s.grade_id} for s in rows]
