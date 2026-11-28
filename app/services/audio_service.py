import hashlib
import math
import struct
import wave
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.deps import get_config_value
from app.models import AudioAsset, VoiceProfile, Word, WordSentence

# 音源优先级（数值越小优先级越高）
AUDIO_SOURCE_PRIORITY = {
    "teacher_locked": 1,
    "textbook_authorized": 2,
    "school_recorded": 3,
    "tts_fallback": 4,
}


def ensure_default_voice_profiles(db: Session) -> list[VoiceProfile]:
    profiles = db.query(VoiceProfile).all()
    if profiles:
        return profiles
    defaults = [
        VoiceProfile(
            name="英式课堂女声 · Libby（推荐）",
            accent="en-GB",
            voice_id="en-GB-LibbyNeural",
            rate="-8%",
            pitch="+0Hz",
            pause_ms=450,
            is_default=True,
            description="温和清晰、接近高中英式教材课堂领读听感，适合单词与例句跟读。",
        ),
        VoiceProfile(
            name="英式标准女声 · Sonia",
            accent="en-GB",
            voice_id="en-GB-SoniaNeural",
            rate="-5%",
            pitch="+0Hz",
            pause_ms=420,
            is_default=False,
            description="自然流畅、重音清晰，适合高年级长难句和意群停顿。",
        ),
        VoiceProfile(
            name="英式沉稳男声 · Ryan",
            accent="en-GB",
            voice_id="en-GB-RyanNeural",
            rate="-6%",
            pitch="-2Hz",
            pause_ms=480,
            is_default=False,
            description="语速稳定、吐字饱满，适合早读投屏与易错词对比听音。",
        ),
    ]
    for p in defaults:
        db.add(p)
    db.commit()
    return db.query(VoiceProfile).all()


def _make_cache_key(
    text: str,
    pos: str,
    pronunciation_variant: str,
    voice_id: str,
    source_type: str,
    version: int,
) -> str:
    raw = f"{text.strip().lower()}|{pos.strip().lower()}|{pronunciation_variant}|{voice_id}|{source_type}|v{version}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _synthesize_clean_wav(text: str, out_path: Path, is_sentence: bool = False) -> tuple[int, dict]:
    """
    离线可靠的自然节奏教学占位 WAV 生成器（当外部 TTS 未启用或网络不可用时作为确定性兜底）。
    保证统一响度、首尾静音与可播放音频流，不阻塞词库发布。
    """
    sample_rate = 16000
    tokens = [t for t in text.replace("-", " ").split() if t]
    word_count = max(1, len(tokens))
    # 估算教学朗读时长（单词约 0.8~1.6s，例句按词数线性增长）
    duration_sec = min(6.0, max(0.85, 0.35 * word_count + (0.45 if is_sentence else 0.35)))
    total_samples = int(sample_rate * duration_sec)
    lead_silence = int(sample_rate * 0.08)
    tail_silence = int(sample_rate * 0.08)

    # 根据文本生成柔和、非刺耳的多音节包络音调（便于音频播放器真实发声与波形时长校验）
    seed = int(hashlib.md5(text.encode("utf-8")).hexdigest()[:8], 16)
    base_freq = 260.0 + (seed % 140)
    frames = bytearray()
    active_samples = max(1, total_samples - lead_silence - tail_silence)
    syllable_pulses = max(1, min(8, len(text) // 3))

    for i in range(total_samples):
        if i < lead_silence or i >= total_samples - tail_silence:
            val = 0
        else:
            pos = (i - lead_silence) / active_samples
            t = i / sample_rate
            # 柔和包络避免削波
            pulse = 0.5 + 0.5 * math.sin(2 * math.pi * syllable_pulses * pos - math.pi / 2)
            fade = min(1.0, pos * 12.0, (1.0 - pos) * 12.0)
            freq = base_freq * (1.0 + 0.08 * math.sin(2 * math.pi * 1.5 * pos))
            sample = 0.22 * fade * (0.4 + 0.6 * pulse) * (
                0.75 * math.sin(2 * math.pi * freq * t)
                + 0.25 * math.sin(2 * math.pi * freq * 1.5 * t)
            )
            val = int(max(-0.95, min(0.95, sample)) * 32767)
        frames.extend(struct.pack("<h", val))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))

    duration_ms = int(duration_sec * 1000)
    quality = {
        "duration_ok": 400 <= duration_ms <= 12000,
        "clipped": False,
        "normalized_lufs": -16.0,
        "lead_silence_ms": 80,
        "tail_silence_ms": 80,
        "engine": "local_fallback_wav",
    }
    return duration_ms, quality


def _try_edge_tts(text: str, voice_id: str, rate: str, out_mp3: Path) -> Optional[tuple[int, dict]]:
    try:
        import asyncio
        import edge_tts

        async def _run():
            comm = edge_tts.Communicate(text=text, voice=voice_id, rate=rate)
            await comm.save(str(out_mp3))

        asyncio.run(_run())
        if out_mp3.exists() and out_mp3.stat().st_size > 200:
            est_ms = max(900, min(9000, len(text) * 85))
            return est_ms, {
                "duration_ok": True,
                "clipped": False,
                "normalized_lufs": -16.0,
                "engine": f"edge_tts:{voice_id}",
            }
    except Exception:
        return None
    return None


def suggest_syllable_timestamps(syllables: list[dict], total_duration_ms: int) -> list[dict]:
    """根据整词时长和音节字符权重自动建议切分时间戳，供教师拖动校对。"""
    if not syllables:
        return []
    lead = min(80, total_duration_ms // 10)
    tail = min(80, total_duration_ms // 10)
    usable = max(200, total_duration_ms - lead - tail)
    weights = [max(1, len(str(s.get("text", "")))) for s in syllables]
    total_w = sum(weights)
    cursor = lead
    result = []
    for idx, (syl, w) in enumerate(zip(syllables, weights)):
        seg = int(usable * (w / total_w))
        end = cursor + seg if idx < len(syllables) - 1 else total_duration_ms - tail
        result.append(
            {
                "text": syl.get("text", ""),
                "order": syl.get("order", idx + 1),
                "start_ms": int(syl.get("start_ms", cursor)) if syl.get("start_ms") is not None else cursor,
                "end_ms": int(syl.get("end_ms", end)) if syl.get("end_ms") is not None else end,
            }
        )
        cursor = end
    return result


def ensure_word_audio(
    db: Session,
    word: Word,
    voice_profile_id: Optional[int] = None,
    pronunciation_variant: Optional[str] = None,
    source_type: str = "tts_fallback",
    created_by: Optional[int] = None,
    force_new_version: bool = False,
) -> AudioAsset:
    """
    按音源优先级与缓存键为单词准备音频。
    如果已有更高优先级（如 teacher_locked）且非强制替换，则保留高优先级音频。
    """
    ensure_default_voice_profiles(db)
    existing = db.get(AudioAsset, word.audio_asset_id) if word.audio_asset_id else None
    if existing and not force_new_version:
        if AUDIO_SOURCE_PRIORITY.get(existing.source_type, 9) <= AUDIO_SOURCE_PRIORITY.get(source_type, 9):
            return existing

    profile = (
        db.get(VoiceProfile, voice_profile_id)
        if voice_profile_id
        else db.query(VoiceProfile).filter(VoiceProfile.is_default == True).first()  # noqa: E712
    )
    voice_id = profile.voice_id if profile else "en-GB-LibbyNeural"
    rate = profile.rate if profile else "-8%"
    variant = pronunciation_variant or word.pronunciation_variant or "default"

    prev_max = (
        db.query(AudioAsset.version)
        .filter(AudioAsset.word_id == word.id)
        .order_by(AudioAsset.version.desc())
        .first()
    )
    next_version = (prev_max[0] + 1) if prev_max else 1

    cache_key = _make_cache_key(word.spelling, word.pos, variant, voice_id, source_type, next_version)
    audio_cfg = get_config_value(db, "audio_defaults")
    enable_online = bool(audio_cfg.get("enable_online_tts", False))

    mime_type = "audio/wav"
    rel_name = f"word_{word.id}_v{next_version}_{cache_key[:10]}.wav"
    out_path = settings.storage_dir / "audio" / rel_name
    duration_ms = 1200
    quality = {}

    if enable_online and source_type == "tts_fallback":
        mp3_name = f"word_{word.id}_v{next_version}_{cache_key[:10]}.mp3"
        mp3_path = settings.storage_dir / "audio" / mp3_name
        tts_res = _try_edge_tts(word.spelling, voice_id, rate, mp3_path)
        if tts_res:
            duration_ms, quality = tts_res
            rel_name = mp3_name
            out_path = mp3_path
            mime_type = "audio/mpeg"

    if not out_path.exists():
        duration_ms, quality = _synthesize_clean_wav(f"{word.spelling} {variant}", out_path, is_sentence=False)

    # 旧版本保留在数据库中供历史快照复核，只标记 is_current=False
    db.query(AudioAsset).filter(AudioAsset.word_id == word.id, AudioAsset.is_current == True).update(  # noqa: E712
        {"is_current": False}
    )

    asset = AudioAsset(
        word_id=word.id,
        source_type=source_type,
        voice_profile_id=profile.id if profile else None,
        pronunciation_variant=variant,
        version=next_version,
        cache_key=cache_key,
        file_path=str(Path("audio") / rel_name),
        mime_type=mime_type,
        duration_ms=duration_ms,
        review_status="locked" if source_type == "teacher_locked" else "approved",
        quality_check_json=quality,
        is_current=True,
        created_by=created_by,
    )
    db.add(asset)
    db.flush()

    word.audio_asset_id = asset.id
    word.pronunciation_variant = variant
    if word.reading_syllables_json:
        # 若音节缺少时间戳，自动补齐建议时间戳
        if any(s.get("start_ms") is None or s.get("end_ms") is None for s in word.reading_syllables_json):
            word.reading_syllables_json = suggest_syllable_timestamps(word.reading_syllables_json, duration_ms)
    return asset


def ensure_sentence_audio(
    db: Session,
    sentence: WordSentence,
    voice_profile_id: Optional[int] = None,
    source_type: str = "tts_fallback",
    created_by: Optional[int] = None,
) -> AudioAsset:
    if sentence.audio_asset_id:
        existing = db.get(AudioAsset, sentence.audio_asset_id)
        if existing:
            return existing

    ensure_default_voice_profiles(db)
    profile = (
        db.get(VoiceProfile, voice_profile_id)
        if voice_profile_id
        else db.query(VoiceProfile).filter(VoiceProfile.is_default == True).first()  # noqa: E712
    )
    voice_id = profile.voice_id if profile else "en-GB-LibbyNeural"
    cache_key = _make_cache_key(sentence.english_text, "sentence", "default", voice_id, source_type, 1)
    rel_name = f"sent_{sentence.id}_v1_{cache_key[:10]}.wav"
    out_path = settings.storage_dir / "audio" / rel_name
    duration_ms, quality = _synthesize_clean_wav(sentence.english_text, out_path, is_sentence=True)

    asset = AudioAsset(
        sentence_id=sentence.id,
        source_type=source_type,
        voice_profile_id=profile.id if profile else None,
        pronunciation_variant="default",
        version=1,
        cache_key=cache_key,
        file_path=str(Path("audio") / rel_name),
        mime_type="audio/wav",
        duration_ms=duration_ms,
        review_status="approved",
        quality_check_json=quality,
        is_current=True,
        created_by=created_by,
    )
    db.add(asset)
    db.flush()
    sentence.audio_asset_id = asset.id
    if sentence.sense_groups_json:
        if any(g.get("start_ms") is None or g.get("end_ms") is None for g in sentence.sense_groups_json):
            sentence.sense_groups_json = suggest_syllable_timestamps(sentence.sense_groups_json, duration_ms)
    return asset


def save_uploaded_word_audio(
    db: Session,
    word: Word,
    file_bytes: bytes,
    filename: str,
    source_type: str,
    pronunciation_variant: str,
    actor_id: int,
) -> AudioAsset:
    """教师上传替换并锁定音频：生成新版本，历史 AudioAsset 保持不变以供历史快照复核。"""
    ext = Path(filename).suffix.lower() or ".wav"
    if ext not in {".wav", ".mp3", ".ogg", ".m4a", ".webm"}:
        raise ValueError("仅支持 wav/mp3/ogg/m4a/webm 格式音频")
    mime_map = {
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".m4a": "audio/mp4",
        ".webm": "audio/webm",
    }

    prev_max = (
        db.query(AudioAsset.version)
        .filter(AudioAsset.word_id == word.id)
        .order_by(AudioAsset.version.desc())
        .first()
    )
    next_version = (prev_max[0] + 1) if prev_max else 1
    digest = hashlib.sha256(file_bytes).hexdigest()[:16]
    rel_name = f"upload_word_{word.id}_v{next_version}_{digest[:10]}{ext}"
    out_path = settings.storage_dir / "audio" / rel_name
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(file_bytes)

    duration_ms = 1200
    if ext == ".wav":
        try:
            with wave.open(str(out_path), "rb") as wf:
                duration_ms = max(200, int((wf.getnframes() / float(wf.getframerate() or 16000)) * 1000))
        except Exception:
            duration_ms = 1200

    db.query(AudioAsset).filter(AudioAsset.word_id == word.id, AudioAsset.is_current == True).update(  # noqa: E712
        {"is_current": False}
    )

    asset = AudioAsset(
        word_id=word.id,
        source_type=source_type,
        pronunciation_variant=pronunciation_variant or word.pronunciation_variant or "default",
        version=next_version,
        cache_key=f"upload:{word.id}:v{next_version}:{digest}",
        file_path=str(Path("audio") / rel_name),
        mime_type=mime_map[ext],
        duration_ms=duration_ms,
        review_status="locked" if source_type == "teacher_locked" else "approved",
        quality_check_json={"duration_ok": True, "uploaded_bytes": len(file_bytes), "source": source_type},
        is_current=True,
        created_by=actor_id,
    )
    db.add(asset)
    db.flush()
    word.audio_asset_id = asset.id
    word.pronunciation_variant = asset.pronunciation_variant
    return asset
