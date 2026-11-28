from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, get_student_class_ids, get_teacher_class_ids, write_audit_log
from app.models import SchoolClass, User, UserCosmetic
from app.security import create_access_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class PreferenceUpdate(BaseModel):
    sound_enabled: Optional[bool] = None
    notifications_enabled: Optional[bool] = None
    active_frame: Optional[str] = None
    active_theme: Optional[str] = None
    active_title: Optional[str] = None


@router.post("/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == req.username.strip()).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号或密码错误")
    if user.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="账号已停用")

    token = create_access_token(user.id, user.role, user.username)
    write_audit_log(db, user, "user", user.id, "login", after={"username": user.username})
    db.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": _serialize_user(db, user),
    }


@router.get("/me")
def get_me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _serialize_user(db, user)


@router.patch("/preferences")
def update_preferences(
    req: PreferenceUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if req.sound_enabled is not None:
        user.sound_enabled = req.sound_enabled
    if req.notifications_enabled is not None:
        user.notifications_enabled = req.notifications_enabled

    owned_codes = {
        c.cosmetic_code for c in db.query(UserCosmetic).filter(UserCosmetic.student_id == user.id).all()
    } | {"default_frame", "classic_blue", "词汇新星"}
    if req.active_frame is not None and req.active_frame in owned_codes:
        user.active_frame = req.active_frame
    if req.active_theme is not None and req.active_theme in owned_codes:
        user.active_theme = req.active_theme
    if req.active_title is not None:
        user.active_title = req.active_title
    db.commit()
    return _serialize_user(db, user)


def _serialize_user(db: Session, user: User) -> dict:
    classes = []
    if user.role == "teacher":
        cids = get_teacher_class_ids(db, user.id)
        rows = db.query(SchoolClass).filter(SchoolClass.id.in_(cids)).all() if cids else []
        classes = [{"id": c.id, "name": c.name, "grade_id": c.grade_id} for c in rows]
    elif user.role == "student":
        cids = get_student_class_ids(db, user.id)
        rows = db.query(SchoolClass).filter(SchoolClass.id.in_(cids)).all() if cids else []
        classes = [
            {"id": c.id, "name": c.name, "grade_id": c.grade_id, "owner_teacher_id": c.owner_teacher_id}
            for c in rows
        ]
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "status": user.status,
        "grade_id": user.grade_id,
        "xp_total": user.xp_total,
        "level": user.level,
        "active_frame": user.active_frame,
        "active_theme": user.active_theme,
        "active_title": user.active_title,
        "sound_enabled": user.sound_enabled,
        "notifications_enabled": user.notifications_enabled,
        "classes": classes,
    }
