from datetime import datetime, timezone
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Header, status
from sqlalchemy.orm import Session

from app.config import DEFAULT_SYSTEM_CONFIGS, settings
from app.database import get_db
from app.models import (
    AuditLog,
    ClassMembership,
    SchoolClass,
    SystemConfig,
    User,
    Wordbook,
    Wordlist,
)
from app.security import decode_access_token


# 测试时可覆写的权威时钟钩子（默认使用服务端真实时钟）
_clock_override: Optional[Callable[[], datetime]] = None


def set_clock_override(fn: Optional[Callable[[], datetime]]) -> None:
    global _clock_override
    _clock_override = fn


def get_utc_now() -> datetime:
    if _clock_override is not None:
        dt = _clock_override()
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_school_now(db: Optional[Session] = None) -> datetime:
    tz_name = settings.school_timezone
    if db is not None:
        cfg = get_config_value(db, "weekly_clearance_rules")
        tz_name = cfg.get("timezone", tz_name)
    tz = ZoneInfo(tz_name)
    utc_dt = get_utc_now().replace(tzinfo=timezone.utc)
    return utc_dt.astimezone(tz)


def get_config_value(db: Session, key: str) -> dict:
    row = db.get(SystemConfig, key)
    if row is not None:
        return row.value_json
    default = DEFAULT_SYSTEM_CONFIGS.get(key)
    return dict(default["value"]) if default else {}


def ensure_default_configs(db: Session) -> None:
    for key, meta in DEFAULT_SYSTEM_CONFIGS.items():
        if db.get(SystemConfig, key) is None:
            db.add(
                SystemConfig(
                    key=key,
                    value_json=meta["value"],
                    description=meta["description"],
                )
            )
    db.commit()


def write_audit_log(
    db: Session,
    actor: Optional[User],
    object_type: str,
    object_id: str | int,
    action: str,
    before: Optional[dict] = None,
    after: Optional[dict] = None,
    source: str = "api",
) -> AuditLog:
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        actor_role=actor.role if actor else "system",
        object_type=object_type,
        object_id=str(object_id),
        action=action,
        before_json=before,
        after_json=after,
        source=source,
    )
    db.add(entry)
    return entry


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    token_query: Optional[str] = None,
    db: Session = Depends(get_db),
) -> User:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif token_query:
        token = token_query.strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或缺少访问令牌")
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌无效或已过期")
    user = db.get(User, int(payload["sub"]))
    if not user or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号不存在或已停用")
    return user


def require_roles(*roles: str):
    def _guard(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权限执行此操作")
        return user

    return _guard


def get_teacher_class_ids(db: Session, teacher_id: int) -> list[int]:
    rows = db.query(SchoolClass.id).filter(SchoolClass.owner_teacher_id == teacher_id).all()
    return [r[0] for r in rows]


def get_student_class_ids(db: Session, student_id: int) -> list[int]:
    rows = (
        db.query(ClassMembership.class_id)
        .filter(ClassMembership.student_id == student_id, ClassMembership.status == "active")
        .all()
    )
    return [r[0] for r in rows]


def assert_class_access(db: Session, user: User, class_id: int) -> SchoolClass:
    cls = db.get(SchoolClass, class_id)
    if not cls:
        raise HTTPException(status_code=404, detail="班级不存在")
    if user.role == "admin":
        return cls
    if user.role == "teacher":
        if cls.owner_teacher_id != user.id:
            raise HTTPException(status_code=403, detail="无权访问其他教师的班级数据")
        return cls
    if user.role == "student":
        member = (
            db.query(ClassMembership)
            .filter(
                ClassMembership.class_id == class_id,
                ClassMembership.student_id == user.id,
                ClassMembership.status == "active",
            )
            .first()
        )
        if not member:
            raise HTTPException(status_code=403, detail="您不属于该班级")
        return cls
    raise HTTPException(status_code=403, detail="无权限访问班级")


def assert_wordbook_read(db: Session, user: User, wordbook: Wordbook) -> Wordbook:
    if user.role == "admin":
        return wordbook
    if wordbook.book_type == "textbook":
        return wordbook
    if user.role == "teacher":
        if wordbook.owner_teacher_id == user.id:
            return wordbook
        if wordbook.visibility == "grade_shared" and user.grade_id and wordbook.grade_id == user.grade_id:
            return wordbook
        raise HTTPException(status_code=403, detail="无权访问该私有或跨年级词库")
    if user.role == "student":
        # 学生可读取课本词库，或所属班级教师的词库
        student_classes = (
            db.query(SchoolClass.owner_teacher_id)
            .join(ClassMembership, ClassMembership.class_id == SchoolClass.id)
            .filter(ClassMembership.student_id == user.id, ClassMembership.status == "active")
            .all()
        )
        teacher_ids = {r[0] for r in student_classes}
        if wordbook.owner_teacher_id in teacher_ids:
            return wordbook
        if wordbook.visibility == "grade_shared" and user.grade_id and wordbook.grade_id == user.grade_id:
            return wordbook
        raise HTTPException(status_code=403, detail="无权访问该词库")
    raise HTTPException(status_code=403, detail="无权访问该词库")


def assert_wordbook_write(user: User, wordbook: Wordbook) -> Wordbook:
    if wordbook.book_type == "textbook":
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="课本单词表全员只读，仅管理员可维护")
        return wordbook
    if user.role == "admin":
        return wordbook
    if user.role == "teacher" and wordbook.owner_teacher_id == user.id:
        return wordbook
    raise HTTPException(status_code=403, detail="只有词库创建者可修改原词库")


def assert_wordlist_access(db: Session, user: User, wordlist: Wordlist, write: bool = False) -> Wordlist:
    if user.role == "admin":
        return wordlist
    if user.role == "teacher":
        if wordlist.owner_teacher_id != user.id:
            raise HTTPException(status_code=403, detail="无权访问其他教师的词单")
        return wordlist
    if user.role == "student":
        if write:
            raise HTTPException(status_code=403, detail="学生不能修改词单")
        if wordlist.class_id is not None:
            member_class_ids = get_student_class_ids(db, user.id)
            if wordlist.class_id not in member_class_ids:
                raise HTTPException(status_code=403, detail="您不在该词单所属班级")
        else:
            teacher_ids = {
                r[0]
                for r in db.query(SchoolClass.owner_teacher_id)
                .join(ClassMembership, ClassMembership.class_id == SchoolClass.id)
                .filter(ClassMembership.student_id == user.id, ClassMembership.status == "active")
                .all()
            }
            if wordlist.owner_teacher_id not in teacher_ids:
                raise HTTPException(status_code=403, detail="无权使用该教师的词单")
        return wordlist
    raise HTTPException(status_code=403, detail="无权访问词单")
