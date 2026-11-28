from pathlib import Path
from pydantic_settings import BaseSettings


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    app_name: str = "高中英语单词复习巩固系统"
    secret_key: str = "word-std-sys-dev-secret-key-change-in-prod-2026"
    database_url: str = f"sqlite:///{BASE_DIR / 'word_std_sys.db'}"
    storage_dir: Path = BASE_DIR / "storage"
    school_timezone: str = "Asia/Shanghai"
    token_expire_hours: int = 24 * 7

    model_config = {"env_prefix": "WORD_SYS_"}


settings = Settings()
settings.storage_dir.mkdir(parents=True, exist_ok=True)
(settings.storage_dir / "audio").mkdir(parents=True, exist_ok=True)
(settings.storage_dir / "imports").mkdir(parents=True, exist_ok=True)


DEFAULT_SYSTEM_CONFIGS: dict[str, dict] = {
    "difficulty_word_counts": {
        "value": {"20": 1.00, "30": 1.10, "50": 1.20},
        "description": "每轮词数默认难度系数",
    },
    "difficulty_time_seconds": {
        "value": {"10": 1.00, "8": 1.10, "5": 1.20, "3": 1.30},
        "description": "每题停留时间默认难度系数",
    },
    "difficulty_question_types": {
        "value": {
            "en_to_zh": 1.00,
            "listen_to_zh": 1.05,
            "zh_to_en": 1.10,
            "chunk_spelling": 1.15,
            "pos_transform": 1.15,
        },
        "description": "五类题型默认难度系数",
    },
    "mistake_ratio": {
        "value": {"ratio": 0.30, "min_when_non_empty": 1, "consecutive_correct_to_lower": 2},
        "description": "错题回流抽题默认比例与降权阈值",
    },
    "weekly_clearance_rules": {
        "value": {
            "open_weekdays": [0, 1, 2, 3, 4],  # Mon=0 .. Fri=4
            "holidays": [],
            "weekend_makeup_allowed": False,
            "default_weight": 1.0,
            "prev_week_random_weight": 0.3,
            "free_fail_attempts": 2,
            "cooldown_increment_minutes": 1,
            "timezone": "Asia/Shanghai",
        },
        "description": "周清开放时间、随机权重与冷却默认规则",
    },
    "xp_rules": {
        "value": {
            "base_round_xp": 20,
            "pass_bonus_xp": 30,
            "new_word_mastered_xp": 15,
            "mistake_conquered_xp": 10,
            "high_difficulty_bonus_xp": 15,
            "pk_participation_xp": 12,
            "same_day_decay_factors": [1.0, 0.5, 0.25, 0.1],
            "xp_per_level": 200,
        },
        "description": "双轨成长XP规则（同日同内容递减、失败不扣分）",
    },
    "audio_defaults": {
        "value": {
            "accent": "en-GB",
            "default_voice_id": "en-GB-LibbyNeural",
            "candidate_voices": ["en-GB-LibbyNeural", "en-GB-SoniaNeural", "en-GB-RyanNeural"],
            "word_rate": "-8%",
            "sentence_rate": "-2%",
            "enable_online_tts": False,
        },
        "description": "自然音频中心默认英式教学配置",
    },
}
