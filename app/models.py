from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ==================== 1. 账号、年级、班级与审计 ====================


class Grade(Base):
    __tablename__ = "grades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # admin | teacher | student
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    grade_id: Mapped[Optional[int]] = mapped_column(ForeignKey("grades.id"), nullable=True)

    # 学生成长属性（失败不扣XP，等级不倒退）
    xp_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    active_frame: Mapped[str] = mapped_column(String(64), default="default_frame", nullable=False)
    active_theme: Mapped[str] = mapped_column(String(64), default="classic_blue", nullable=False)
    active_title: Mapped[str] = mapped_column(String(64), default="词汇新星", nullable=False)
    sound_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SchoolClass(Base):
    __tablename__ = "classes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id"), nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ClassMembership(Base):
    __tablename__ = "class_memberships"
    __table_args__ = (UniqueConstraint("class_id", "student_id", name="uq_class_student"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), index=True, nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    valid_to: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SystemConfig(Base):
    __tablename__ = "system_configs"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    description: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    updated_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(16), default="system", nullable=False)
    object_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    object_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    before_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    after_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(64), default="api", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)


# ==================== 2. 音频中心与词库中心 ====================


class VoiceProfile(Base):
    __tablename__ = "voice_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    accent: Mapped[str] = mapped_column(String(16), default="en-GB", nullable=False)
    voice_id: Mapped[str] = mapped_column(String(64), default="en-GB-LibbyNeural", nullable=False)
    rate: Mapped[str] = mapped_column(String(16), default="-8%", nullable=False)
    pitch: Mapped[str] = mapped_column(String(16), default="+0Hz", nullable=False)
    pause_ms: Mapped[int] = mapped_column(Integer, default=450, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Wordbook(Base):
    __tablename__ = "wordbooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    book_type: Mapped[str] = mapped_column(String(16), nullable=False)  # textbook | teacher
    owner_teacher_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    grade_id: Mapped[Optional[int]] = mapped_column(ForeignKey("grades.id"), index=True, nullable=True)
    visibility: Mapped[str] = mapped_column(String(24), default="private", nullable=False)  # public_readonly | private | grade_shared
    textbook_edition: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    volume: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    voice_profile_id: Mapped[Optional[int]] = mapped_column(ForeignKey("voice_profiles.id"), nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class WordbookVersion(Base):
    __tablename__ = "wordbook_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wordbook_id: Mapped[int] = mapped_column(ForeignKey("wordbooks.id"), index=True, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    change_note: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    published_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class AudioAsset(Base):
    __tablename__ = "audio_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    word_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    sentence_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    # 优先级：teacher_locked > textbook_authorized > school_recorded > tts_fallback
    source_type: Mapped[str] = mapped_column(String(32), default="tts_fallback", nullable=False)
    voice_profile_id: Mapped[Optional[int]] = mapped_column(ForeignKey("voice_profiles.id"), nullable=True)
    pronunciation_variant: Mapped[str] = mapped_column(String(64), default="default", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    cache_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    file_path: Mapped[str] = mapped_column(String(256), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), default="audio/wav", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), default="approved", nullable=False)  # pending | approved | locked | failed
    quality_check_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Word(Base):
    __tablename__ = "words"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wordbook_id: Mapped[int] = mapped_column(ForeignKey("wordbooks.id"), index=True, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    spelling: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    meaning: Mapped[str] = mapped_column(String(256), nullable=False)
    pos: Mapped[str] = mapped_column(String(32), default="n.", nullable=False)
    phonetic: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    pronunciation_variant: Mapped[str] = mapped_column(String(64), default="default", nullable=False)
    textbook_edition: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    volume: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    # 朗读音节与选拼词块必须独立保存
    reading_syllables_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    spelling_chunks_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    acceptable_answers_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    pos_transforms_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    audio_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("audio_assets.id"), nullable=True)
    owner_teacher_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), default="approved", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    sentences: Mapped[list["WordSentence"]] = relationship("WordSentence", back_populates="word", cascade="all, delete-orphan")


class WordSentence(Base):
    __tablename__ = "word_sentences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), index=True, nullable=False)
    english_text: Mapped[str] = mapped_column(Text, nullable=False)
    chinese_translation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sense_groups_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    audio_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("audio_assets.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    word: Mapped["Word"] = relationship("Word", back_populates="sentences")


class ImportJob(Base):
    __tablename__ = "import_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wordbook_id: Mapped[int] = mapped_column(ForeignKey("wordbooks.id"), index=True, nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)  # excel | word | ocr
    original_filename: Mapped[str] = mapped_column(String(256), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="parsed", nullable=False)  # parsed | reviewing | published | failed
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    total_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valid_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    imported_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ImportRow(Base):
    __tablename__ = "import_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id"), index=True, nullable=False)
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    parsed_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    issues_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    selected_for_import: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    imported_word_id: Mapped[Optional[int]] = mapped_column(ForeignKey("words.id"), nullable=True)


# ==================== 3. 统一词单与早读子系统 ====================


class Wordlist(Base):
    __tablename__ = "wordlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    class_id: Mapped[Optional[int]] = mapped_column(ForeignKey("classes.id"), index=True, nullable=True)
    purpose: Mapped[str] = mapped_column(String(32), default="general", nullable=False)  # general | morning_reading | self_checkin | weekly_clearance
    source_scope_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_open_for_self_checkin: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allowed_difficulty_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class WordlistItem(Base):
    __tablename__ = "wordlist_items"
    __table_args__ = (UniqueConstraint("wordlist_id", "word_id", name="uq_wordlist_word"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wordlist_id: Mapped[int] = mapped_column(ForeignKey("wordlists.id"), index=True, nullable=False)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), index=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_highlighted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class MorningReadingPlan(Base):
    __tablename__ = "morning_reading_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    class_id: Mapped[Optional[int]] = mapped_column(ForeignKey("classes.id"), nullable=True)
    wordlist_id: Mapped[int] = mapped_column(ForeignKey("wordlists.id"), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="word_and_sentence", nullable=False)  # word_only | word_and_sentence | sentence_only
    speed: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    pause_ms: Mapped[int] = mapped_column(Integer, default=1500, nullable=False)
    loop_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    show_meaning: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    show_phonetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    show_translation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    projection_skin: Mapped[str] = mapped_column(String(64), default="classroom_dark", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ==================== 4. 统一练习引擎、错题本与掌握度 ====================


class PracticeRound(Base):
    __tablename__ = "practice_rounds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # self_checkin | weekly_clearance | pk
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    class_id: Mapped[Optional[int]] = mapped_column(ForeignKey("classes.id"), index=True, nullable=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    wordlist_id: Mapped[int] = mapped_column(ForeignKey("wordlists.id"), nullable=False)
    weekly_task_id: Mapped[Optional[int]] = mapped_column(ForeignKey("weekly_tasks.id"), index=True, nullable=True)
    weekly_daily_record_id: Mapped[Optional[int]] = mapped_column(ForeignKey("weekly_daily_records.id"), nullable=True)
    pk_match_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    seconds_per_question: Mapped[int] = mapped_column(Integer, nullable=False)
    question_types_json: Mapped[dict] = mapped_column(JSON, nullable=False)  # {type: count or weight}
    difficulty_coeff: Mapped[float] = mapped_column(Float, nullable=False)
    snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    status: Mapped[str] = mapped_column(String(24), default="in_progress", nullable=False)  # in_progress | passed | failed | abandoned
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False)
    correct_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    accuracy: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    round_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_valid_duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    xp_awarded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)

    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class PracticeItem(Base):
    __tablename__ = "practice_items"
    __table_args__ = (UniqueConstraint("round_id", "item_index", name="uq_round_item_idx"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("practice_rounds.id"), index=True, nullable=False)
    item_index: Mapped[int] = mapped_column(Integer, nullable=False)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), nullable=False)
    question_type: Mapped[str] = mapped_column(String(32), nullable=False)

    # 不可变题目快照（含单词、选项、词块唯一ID、音频版本与地址、正确答案）
    prompt_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    answer_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    from_mistake: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    shown_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    audio_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    countdown_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    student_answer_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    is_correct: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    is_timeout: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    submit_idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


class MistakeRecord(Base):
    __tablename__ = "mistakes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    class_id: Mapped[Optional[int]] = mapped_column(ForeignKey("classes.id"), index=True, nullable=True)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # self_checkin | weekly_clearance
    source_task_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    question_type: Mapped[str] = mapped_column(String(32), nullable=False)
    last_student_answer: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    correct_answer: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    is_timeout: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    consecutive_correct_rounds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    priority_level: Mapped[str] = mapped_column(String(16), default="high", nullable=False)  # high | normal | low
    conquered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_wrong_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class WordMastery(Base):
    __tablename__ = "word_masteries"
    __table_args__ = (UniqueConstraint("student_id", "word_id", name="uq_student_word_mastery"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    word_id: Mapped[int] = mapped_column(ForeignKey("words.id"), index=True, nullable=False)
    # unlearned | learning | familiar | mastered
    level: Mapped[str] = mapped_column(String(16), default="unlearned", nullable=False)
    correct_rounds_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    distinct_correct_dates_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    last_correct_round_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    mastered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ==================== 5. 周清过关子系统 ====================


class WeeklyTask(Base):
    __tablename__ = "weekly_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    grade_id: Mapped[int] = mapped_column(ForeignKey("grades.id"), nullable=False)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), index=True, nullable=False)
    wordlist_id: Mapped[int] = mapped_column(ForeignKey("wordlists.id"), nullable=False)
    week_start_date: Mapped[str] = mapped_column(String(10), index=True, nullable=False)  # Monday YYYY-MM-DD
    week_end_date: Mapped[str] = mapped_column(String(10), nullable=False)  # Friday YYYY-MM-DD
    default_difficulty_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)  # draft | published | closed
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class WeeklyRoster(Base):
    __tablename__ = "weekly_rosters"
    __table_args__ = (UniqueConstraint("weekly_task_id", "student_id", name="uq_weekly_roster_student"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    weekly_task_id: Mapped[int] = mapped_column(ForeignKey("weekly_tasks.id"), index=True, nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)  # manual | random
    personal_difficulty_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    pending_difficulty_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    pending_effective_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    pending_reason: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class WeeklyDrawLog(Base):
    __tablename__ = "weekly_draw_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    weekly_task_id: Mapped[int] = mapped_column(ForeignKey("weekly_tasks.id"), index=True, nullable=False)
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    candidate_pool_json: Mapped[list] = mapped_column(JSON, nullable=False)
    weights_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    requested_count: Mapped[int] = mapped_column(Integer, nullable=False)
    selected_student_ids_json: Mapped[list] = mapped_column(JSON, nullable=False)
    is_published_snapshot: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class WeeklyDailyRecord(Base):
    __tablename__ = "weekly_daily_records"
    __table_args__ = (UniqueConstraint("weekly_task_id", "student_id", "task_date", name="uq_weekly_daily_student"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    weekly_task_id: Mapped[int] = mapped_column(ForeignKey("weekly_tasks.id"), index=True, nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    task_date: Mapped[str] = mapped_column(String(10), index=True, nullable=False)  # YYYY-MM-DD
    effective_difficulty_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    difficulty_coeff: Mapped[float] = mapped_column(Float, nullable=False)
    # not_started | in_progress | cooldown | passed | incomplete | exempted
    status: Mapped[str] = mapped_column(String(24), default="not_started", nullable=False)
    fail_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    first_pass_round_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_first_attempt_pass: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_makeup: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_exempted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    exempt_reason: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    daily_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_valid_duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_passed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ==================== 6. 学生激励、小组合作与异步PK ====================


class XpLedger(Base):
    __tablename__ = "xp_ledgers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)  # >= 0 strictly enforced
    biz_type: Mapped[str] = mapped_column(String(32), nullable=False)
    biz_id: Mapped[str] = mapped_column(String(64), nullable=False)
    content_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    date_key: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class UserBadge(Base):
    __tablename__ = "user_badges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    badge_code: Mapped[str] = mapped_column(String(64), nullable=False)
    badge_name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    season_week: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    awarded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class UserCosmetic(Base):
    __tablename__ = "user_cosmetics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    cosmetic_type: Mapped[str] = mapped_column(String(32), nullable=False)  # avatar_frame | theme | title | codex_decor | projection_skin
    cosmetic_code: Mapped[str] = mapped_column(String(64), nullable=False)
    cosmetic_name: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    unlocked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class StudyGroup(Base):
    __tablename__ = "study_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class StudyGroupMember(Base):
    __tablename__ = "study_group_members"
    __table_args__ = (UniqueConstraint("group_id", "student_id", name="uq_group_member"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("study_groups.id"), index=True, nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class GroupGoal(Base):
    __tablename__ = "group_goals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("study_groups.id"), index=True, nullable=False)
    week_start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    goal_type: Mapped[str] = mapped_column(String(32), nullable=False)  # mastered_words | daily_clearance | mistake_clear
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    target_value: Mapped[int] = mapped_column(Integer, nullable=False)
    current_value: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class PkMatch(Base):
    __tablename__ = "pk_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), index=True, nullable=False)
    wordlist_id: Mapped[int] = mapped_column(ForeignKey("wordlists.id"), nullable=False)
    difficulty_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    challenger_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    opponent_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    shared_questions_json: Mapped[list] = mapped_column(JSON, nullable=False)
    challenger_round_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    opponent_round_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    winner_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)  # active | completed
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
