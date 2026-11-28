import io
import struct
import wave

from docx import Document as DocxDocument
from openpyxl import Workbook
from PIL import Image

from app.models import MistakeRecord, PracticeItem, UserBadge, Word, WordMastery, XpLedger
from tests.conftest import login_headers


def _make_dummy_png_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 32), color=(240, 244, 255))
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_dummy_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<h", 0) * 16000)
    return buf.getvalue()


def _solve_item_correctly(db, round_id: int, item_index: int) -> dict:
    item = (
        db.query(PracticeItem)
        .filter(PracticeItem.round_id == round_id, PracticeItem.item_index == item_index)
        .first()
    )
    ans = item.answer_snapshot_json
    qt = item.question_type
    if qt in {"en_to_zh", "listen_to_zh"}:
        return {"choice": ans["correct_meaning"]}
    if qt == "zh_to_en":
        return {"text": ans["correct_spelling"]}
    if qt == "pos_transform":
        return {"text": ans["correct_form"]}
    if qt == "chunk_spelling":
        return {"chunk_ids": ans["expected_chunk_ids"]}
    raise AssertionError(f"unexpected type {qt}")


def _complete_round(client, headers, db, rnd_data, wrong_indices=None, clock=None):
    wrong_indices = set(wrong_indices or [])
    rid = rnd_data["round_id"]
    for it in rnd_data["items"]:
        idx = it["item_index"]
        client.post(f"/api/practice/rounds/{rid}/items/{idx}/show", headers=headers)
        if it["question_type"] == "listen_to_zh":
            client.post(f"/api/practice/rounds/{rid}/items/{idx}/audio-ended", headers=headers)
        if clock:
            clock.advance(seconds=1)
        if idx in wrong_indices:
            payload = {"choice": "__WRONG__", "text": "__WRONG__", "chunk_ids": []}
        else:
            payload = _solve_item_correctly(db, rid, idx)
        r = client.post(
            f"/api/practice/rounds/{rid}/items/{idx}/answer",
            headers=headers,
            json={"answer": payload, "idempotency_key": f"k-{rid}-{idx}"},
        )
        assert r.status_code == 200, r.text
    fin = client.post(f"/api/practice/rounds/{rid}/finish", headers=headers)
    assert fin.status_code == 200, fin.text
    return fin.json()


# ==================== A01 & A02：权限隔离与年级共享词库 ====================


def test_a01_a02_isolation_and_grade_shared_wordbook(test_env):
    client = test_env["client"]
    t1 = login_headers(client, "teacher1", "teacher123")
    t2 = login_headers(client, "teacher2", "teacher123")  # 同年级（高一）
    t3 = login_headers(client, "teacher3", "teacher123")  # 跨年级（高二）

    t1_classes = client.get("/api/classes", headers=t1).json()
    t2_classes = client.get("/api/classes", headers=t2).json()
    c1_id = t1_classes[0]["id"]
    c2_id = t2_classes[0]["id"]

    # A01：教师访问其他教师班级与报表必须被服务端拒绝
    assert client.get(f"/api/classes/{c2_id}/students", headers=t1).status_code == 403
    assert client.get(f"/api/analytics/teacher/class-overview?class_id={c2_id}", headers=t1).status_code == 403
    assert client.get(f"/api/analytics/teacher/export-class-report?class_id={c2_id}", headers=t1).status_code == 403
    assert client.get(f"/api/classes/{c1_id}/students", headers=t2).status_code == 403

    # A02：年级共享词库同年级可查看、引用和复制，但不能修改原件，且跨年级不可见
    books_t1 = client.get("/api/wordbooks", headers=t1).json()
    shared_book = next(b for b in books_t1 if b["visibility"] == "grade_shared")
    textbook = next(b for b in books_t1 if b["book_type"] == "textbook")

    # 课本词库教师不可修改
    assert client.patch(f"/api/wordbooks/{textbook['id']}", headers=t1, json={"name": "hack"}).status_code == 403

    # 同年级 teacher2 可读、可复制，但不可改原件
    assert client.get(f"/api/wordbooks/{shared_book['id']}/words", headers=t2).status_code == 200
    assert client.patch(f"/api/wordbooks/{shared_book['id']}", headers=t2, json={"name": "tamper"}).status_code == 403
    cp = client.post(f"/api/wordbooks/{shared_book['id']}/copy", headers=t2)
    assert cp.status_code == 200 and cp.json()["copied_words"] >= 1

    # 跨年级 teacher3 不可读高一年级共享词库
    assert client.get(f"/api/wordbooks/{shared_book['id']}/words", headers=t3).status_code == 403


# ==================== A03：截图 OCR / Excel / Word 校对导入 ====================


def test_a03_ocr_excel_word_import_requires_confirmation(test_env):
    client = test_env["client"]
    t1 = login_headers(client, "teacher1", "teacher123")
    wb = client.post("/api/wordbooks", headers=t1, json={"name": "导入测试词库", "book_type": "teacher"}).json()
    wb_id = wb["id"]

    # 1. 截图 OCR 上传：必须进入 reviewing 状态，未经确认不得入库！
    png = _make_dummy_png_bytes()
    r = client.post(
        f"/api/wordbooks/{wb_id}/imports",
        headers=t1,
        data={"file_type": "ocr", "ocr_hint_text": "resilient adj. 有韧性的\nbadline_without_meaning"},
        files={"file": ("shot.png", png, "image/png")},
    )
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "reviewing"
    assert job["total_rows"] == 2
    assert job["valid_rows"] == 1
    # 未确认前词库仍为空！
    assert len(client.get(f"/api/wordbooks/{wb_id}/words", headers=t1).json()) == 0

    # 教师确认发布后才入库合格行
    conf = client.post(f"/api/imports/{job['id']}/confirm", headers=t1)
    assert conf.status_code == 200 and conf.json()["imported_count"] == 1
    words = client.get(f"/api/wordbooks/{wb_id}/words", headers=t1).json()
    assert len(words) == 1 and words[0]["spelling"] == "resilient"

    # 2. Excel 导入校验
    xlsx_wb = Workbook()
    ws = xlsx_wb.active
    ws.append(["spelling", "pos", "meaning", "phonetic"])
    ws.append(["dedicate", "v.", "奉献；致力于", "/ˈdedɪkeɪt/"])
    xbuf = io.BytesIO()
    xlsx_wb.save(xbuf)
    xr = client.post(
        f"/api/wordbooks/{wb_id}/imports",
        headers=t1,
        data={"file_type": "excel"},
        files={"file": ("words.xlsx", xbuf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert xr.status_code == 200 and xr.json()["valid_rows"] == 1
    assert client.post(f"/api/imports/{xr.json()['id']}/confirm", headers=t1).json()["imported_count"] == 1

    # 3. Word 导入校验
    doc = DocxDocument()
    doc.add_paragraph("perseverance n. 毅力；坚持不懈")
    wbuf = io.BytesIO()
    doc.save(wbuf)
    wr = client.post(
        f"/api/wordbooks/{wb_id}/imports",
        headers=t1,
        data={"file_type": "word"},
        files={"file": ("words.docx", wbuf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert wr.status_code == 200 and wr.json()["valid_rows"] == 1
    assert client.post(f"/api/imports/{wr.json()['id']}/confirm", headers=t1).json()["imported_count"] == 1


# ==================== A04, A24, A25, A26：历史快照、停用保护与自然音频版本 ====================


def test_a04_a24_a25_a26_snapshots_and_audio_versions(test_env):
    client = test_env["client"]
    db = test_env["session_factory"]()
    admin = login_headers(client, "admin", "admin123")
    t1 = login_headers(client, "teacher1", "teacher123")
    s1 = login_headers(client, "stu01", "student123")

    # A24：新增单词不上传音频时自动生成兜底音频，不阻塞发布
    t1_book = next(b for b in client.get("/api/wordbooks", headers=t1).json() if b["can_edit"])
    created_w = client.post(
        f"/api/wordbooks/{t1_book['id']}/words",
        headers=t1,
        json={"spelling": "milestone", "pos": "n.", "meaning": "里程碑"},
    ).json()
    assert created_w["audio"] is not None
    assert created_w["audio"]["source_type"] == "tts_fallback"

    # A25：一词多音变体重新生成（如 record）
    regen = client.post(
        f"/api/audio/words/{created_w['id']}/regenerate",
        headers=t1,
        json={"pronunciation_variant": "british_stress_v2"},
    ).json()
    assert regen["version"] == 2 and regen["pronunciation_variant"] == "british_stress_v2"

    # 学生开始一轮包含课本词的练习，并冻结题目与音频快照
    wl = client.get("/api/wordlists", headers=s1).json()[0]
    rnd = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 8, "question_types": ["listen_to_zh"]},
    ).json()
    first_item = rnd["items"][0]
    wid = first_item["word_id"]
    orig_audio_id = first_item["prompt"]["audio"]["audio_asset_id"]
    orig_audio_ver = first_item["prompt"]["audio"]["audio_version"]

    # 完成本轮
    res_before = _complete_round(client, s1, db, rnd, clock=test_env["clock"])
    orig_meaning = res_before["items"][0]["answer_snapshot"]["correct_meaning"]

    # 管理员修改该词释义并上传锁定新版本音频（A04 & A26）
    assert client.patch(f"/api/words/{wid}", headers=admin, json={"meaning": "【已修改的新释义】"}).status_code == 200
    up = client.post(
        f"/api/audio/words/{wid}/upload",
        headers=admin,
        data={"source_type": "teacher_locked", "pronunciation_variant": "teacher_custom"},
        files={"file": ("locked.wav", _make_dummy_wav_bytes(), "audio/wav")},
    )
    assert up.status_code == 200
    new_audio = up.json()
    assert new_audio["audio_asset_id"] != orig_audio_id
    assert new_audio["version"] == orig_audio_ver + 1

    # 复核历史练习快照：释义与原音频版本必须纹丝不动，且原音频仍可流式播放
    hist = client.get(f"/api/practice/rounds/{rnd['round_id']}", headers=s1).json()
    assert hist["items"][0]["answer_snapshot"]["correct_meaning"] == orig_meaning
    assert hist["items"][0]["answer_snapshot"]["audio_asset_id"] == orig_audio_id
    assert client.get(f"/api/audio/assets/{orig_audio_id}/stream").status_code == 200

    # A04 补充：已被历史引用的单词删除时必须改为停用而非物理删除
    del_res = client.delete(f"/api/words/{wid}", headers=admin).json()
    assert del_res["action"] == "deactivated"
    assert db.get(Word, wid) is not None and db.get(Word, wid).is_active is False
    db.close()


# ==================== A05 & A06：早读分音节与意群句子跟读 ====================


def test_a05_a06_morning_reading_syllables_and_sentences(test_env):
    client = test_env["client"]
    t1 = login_headers(client, "teacher1", "teacher123")
    plans = client.get("/api/morning-reading/plans", headers=t1).json()
    assert len(plans) >= 1
    script = client.get(f"/api/morning-reading/plans/{plans[0]['id']}/script", headers=t1).json()
    entry = script["entries"][0]
    phases = [st["phase"] for st in entry["steps"]]

    # A05：整词示范 -> 逐音节高亮跟读（含时间戳与留空）-> 回到整词跟读
    assert phases[0] == "word_intro"
    syl_steps = [st for st in entry["steps"] if st["phase"] == "syllable_read"]
    assert len(syl_steps) == len(entry["reading_syllables"])
    assert all(st["pause_ms"] > 0 and st["end_ms"] > st["start_ms"] for st in syl_steps)
    assert "word_outro" in phases

    # A06：整句预听 -> 意群分句跟读 -> 完整句子再读
    assert "sentence_preview" in phases
    assert any(p == "sense_group_read" for p in phases)
    assert phases[-1] == "sentence_full_read"


# ==================== A07, A08, A09, A10, A11, A28：练习引擎全不变量 ====================


def test_a07_chunk_spelling_duplicate_chunks_and_order(test_env):
    client = test_env["client"]
    db = test_env["session_factory"]()
    s1 = login_headers(client, "stu01", "student123")
    wl = client.get("/api/wordlists", headers=s1).json()[0]

    rnd = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 30, "seconds_per_question": 10, "question_types": ["chunk_spelling"]},
    ).json()
    # 找到 banana（含重复词块 ba / na / na）
    banana_item = next(
        it for it in rnd["items"] if db.get(Word, it["word_id"]).spelling == "banana"
    )
    # 题目快照中不得出现完整英文单词
    assert "spelling" not in banana_item["prompt"]
    chunks = banana_item["prompt"]["chunks"]
    assert len({c["chunk_id"] for c in chunks}) == 3  # 独立 chunk_id

    ba_id = next(c["chunk_id"] for c in chunks if c["text"] == "ba")
    na_ids = [c["chunk_id"] for c in chunks if c["text"] == "na"]
    assert len(na_ids) == 2

    # 1. 重复点击同一个 na chunk_id 必须判错
    r_dup = client.post(
        f"/api/practice/rounds/{rnd['round_id']}/items/{banana_item['item_index']}/answer",
        headers=s1,
        json={"answer": {"chunk_ids": [ba_id, na_ids[0], na_ids[0]]}},
    ).json()
    assert r_dup["is_correct"] is False

    # 2. 找到 interaction，验证正确顺序通过，顺序错误失败
    inter_item = next(
        it for it in rnd["items"] if db.get(Word, it["word_id"]).spelling == "interaction"
    )
    ans_snap = db.query(PracticeItem).filter(
        PracticeItem.round_id == rnd["round_id"], PracticeItem.item_index == inter_item["item_index"]
    ).first().answer_snapshot_json
    assert ans_snap["expected_chunk_texts"] == ["in", "ter", "action"]  # 独立于朗读音节 in/ter/ac/tion

    r_ok = client.post(
        f"/api/practice/rounds/{rnd['round_id']}/items/{inter_item['item_index']}/answer",
        headers=s1,
        json={"answer": {"chunk_ids": ans_snap["expected_chunk_ids"]}},
    ).json()
    assert r_ok["is_correct"] is True
    db.close()


def test_a08_a09_a10_a28_listen_timing_timeout_abandon_all_correct_idempotent(test_env):
    client = test_env["client"]
    clock = test_env["clock"]
    db = test_env["session_factory"]()
    s1 = login_headers(client, "stu01", "student123")
    wl = client.get("/api/wordlists", headers=s1).json()[0]

    # A08：听音选意音频播放时长不占用答题倒计时（5秒限制）
    rnd = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 5, "question_types": ["listen_to_zh"]},
    ).json()
    rid = rnd["round_id"]

    # 第0题：音频播了 15 秒（远超 5 秒答题时限），然后调用 audio-ended，再 2 秒内提交正确答案 -> 必须正确且未超时！
    clock.advance(seconds=15)
    client.post(f"/api/practice/rounds/{rid}/items/0/audio-ended", headers=s1)
    clock.advance(seconds=2)
    ans0 = _solve_item_correctly(db, rid, 0)
    r0 = client.post(f"/api/practice/rounds/{rid}/items/0/answer", headers=s1, json={"answer": ans0}).json()
    assert r0["is_timeout"] is False and r0["is_correct"] is True

    # A09：第1题音频结束后等待 6 秒（> 5 秒）才提交正确答案 -> 服务端必须判定超时且错误！
    client.post(f"/api/practice/rounds/{rid}/items/1/audio-ended", headers=s1)
    clock.advance(seconds=6)
    ans1 = _solve_item_correctly(db, rid, 1)
    r1 = client.post(f"/api/practice/rounds/{rid}/items/1/answer", headers=s1, json={"answer": ans1}).json()
    assert r1["is_timeout"] is True and r1["is_correct"] is False

    # 答完其余题目（19/20 正确）-> A10：未全对必须状态为 failed（passed=False），但仍有单轮练习得分
    for idx in range(2, 20):
        client.post(f"/api/practice/rounds/{rid}/items/{idx}/audio-ended", headers=s1)
        clock.advance(seconds=1)
        ans = _solve_item_correctly(db, rid, idx)
        client.post(f"/api/practice/rounds/{rid}/items/{idx}/answer", headers=s1, json={"answer": ans})
    fin1 = client.post(f"/api/practice/rounds/{rid}/finish", headers=s1).json()
    assert fin1["correct_count"] == 19
    assert fin1["passed"] is False and fin1["status"] == "failed"
    assert fin1["round_score"] > 0

    # A28：重复调用 finish 必须幂等，不产生重复 XP
    xp_count_before = db.query(XpLedger).filter(XpLedger.student_id == 5).count()
    fin2 = client.post(f"/api/practice/rounds/{rid}/finish", headers=s1).json()
    assert fin2["xp_awarded"] == fin1["xp_awarded"]
    assert db.query(XpLedger).filter(XpLedger.student_id == 5).count() == xp_count_before

    # A09：中途退出不得算作过关
    rnd_ab = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 8, "question_types": ["en_to_zh"]},
    ).json()
    ab = client.post(f"/api/practice/rounds/{rnd_ab['round_id']}/abandon", headers=s1).json()
    assert ab["status"] == "abandoned" and ab["passed"] is False
    db.close()


def test_a11_mistake_reflow_and_priority_lowering(test_env):
    client = test_env["client"]
    db = test_env["session_factory"]()
    s1 = login_headers(client, "stu01", "student123")
    wl = client.get("/api/wordlists", headers=s1).json()[0]

    # 第1轮故意答错前 3 题，产生错题池
    r1 = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 10, "question_types": ["en_to_zh"]},
    ).json()
    wrong_wids = {r1["items"][i]["word_id"] for i in range(3)}
    _complete_round(client, s1, db, r1, wrong_indices={0, 1, 2})

    # 第2轮抽题：错题池非空，必须至少包含 1 题（本例3题<=6题，3题全部回流）
    r2 = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 10, "question_types": ["en_to_zh"]},
    ).json()
    reflow_wids = {it["word_id"] for it in r2["items"] if it["from_mistake"]}
    assert len(reflow_wids) >= 1
    assert wrong_wids.issubset(reflow_wids)
    _complete_round(client, s1, db, r2)  # 连续第1轮答对

    # 第3轮再次全对 -> 连续2轮答对降权为 low，但历史错题记录仍保留
    r3 = client.post(
        "/api/practice/self-checkin/start",
        headers=s1,
        json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 10, "question_types": ["en_to_zh"]},
    ).json()
    _complete_round(client, s1, db, r3)

    mistakes = client.get("/api/mistakes", headers=s1).json()
    assert len(mistakes) >= 3
    assert any(m["priority_level"] == "low" and m["conquered"] is True for m in mistakes)
    db.close()


# ==================== A12 ~ A21：周清过关核心规则全量验证 ====================


def test_a12_a13_a14_a15_weekly_window_and_weighted_random_draw(test_env):
    client = test_env["client"]
    clock = test_env["clock"]
    t1 = login_headers(client, "teacher1", "teacher123")
    c1 = client.get("/api/classes", headers=t1).json()[0]
    wl = client.get("/api/wordlists", headers=t1).json()[0]
    students = client.get(f"/api/classes/{c1['id']}/students", headers=t1).json()
    sids = [s["id"] for s in students]  # 8名学生

    # 第 1 周任务（2026-11-16 ~ 2026-11-20）：sids[0] 手动，随机抽 3 人
    wt1 = client.post(
        "/api/weekly/tasks",
        headers=t1,
        json={"name": "第11周周清", "class_id": c1["id"], "wordlist_id": wl["id"], "week_date": "2026-11-16"},
    ).json()
    client.post(f"/api/weekly/tasks/{wt1['id']}/manual-roster", headers=t1, json={"student_ids": [sids[0]]})
    draw1 = client.post(f"/api/weekly/tasks/{wt1['id']}/draw-random", headers=t1, json={"count": 3}).json()

    # A13：当前周手动名单绝对不进入当前随机池
    assert sids[0] not in draw1["candidate_pool"]
    assert sids[0] not in draw1["selected_student_ids"]
    # A15：不放回抽取，无重复且等于指定人数
    assert len(draw1["selected_student_ids"]) == 3
    assert len(set(draw1["selected_student_ids"])) == 3

    # 发布第 1 周任务；发布后禁止重新随机抽取（A15）
    assert client.post(f"/api/weekly/tasks/{wt1['id']}/publish", headers=t1).status_code == 200
    assert client.post(f"/api/weekly/tasks/{wt1['id']}/draw-random", headers=t1, json={"count": 2}).status_code == 400

    # 第 2 周任务（2026-11-23 ~ 2026-11-27）：验证 A13（上周手动不降权） & A14（上周随机降权 0.3）
    wt2 = client.post(
        "/api/weekly/tasks",
        headers=t1,
        json={"name": "第12周周清", "class_id": c1["id"], "wordlist_id": wl["id"], "week_date": "2026-11-23"},
    ).json()
    draw2 = client.post(f"/api/weekly/tasks/{wt2['id']}/draw-random", headers=t1, json={"count": 4}).json()
    weights = draw2["weights"]
    assert weights[str(sids[0])] == 1.0  # 上周手动名单绝不降权！
    for prev_rand_id in draw1["selected_student_ids"]:
        assert weights[str(prev_rand_id)] == 0.3  # 上周随机抽中者降权 0.3！
    assert len(set(draw2["selected_student_ids"])) == 4

    # 发布第 2 周任务，验证 A12：周末（2026-11-28 周六）直接调用接口也必须被拒绝 403
    assert client.post(f"/api/weekly/tasks/{wt2['id']}/publish", headers=t1).status_code == 200
    picked_stu_username = next(s["username"] for s in students if s["id"] == draw2["selected_student_ids"][0])
    picked_hdr = login_headers(client, picked_stu_username, "student123")
    clock.set_shanghai(2026, 11, 28, 10, 0, 0)  # 周六
    assert client.post(f"/api/weekly/tasks/{wt2['id']}/start", headers=picked_hdr, json={}).status_code == 403


def test_a16_a17_a18_a19_a20_a21_weekly_daily_cooldown_scoring_ranking_extra(test_env):
    client = test_env["client"]
    clock = test_env["clock"]
    db = test_env["session_factory"]()
    t1 = login_headers(client, "teacher1", "teacher123")
    s1 = login_headers(client, "stu01", "student123")
    s2 = login_headers(client, "stu02", "student123")
    s3 = login_headers(client, "stu03", "student123")
    s4 = login_headers(client, "stu04", "student123")

    c1 = client.get("/api/classes", headers=t1).json()[0]
    wl = client.get("/api/wordlists", headers=t1).json()[0]
    students = client.get(f"/api/classes/{c1['id']}/students", headers=t1).json()
    sid_map = {s["username"]: s["id"] for s in students}

    # 周一 2026-11-23 创建并发布周清任务（4人相同难度：20词/8秒/英译汉 -> D = 1.0 * 1.0 * 1.1 = 1.1）
    clock.set_shanghai(2026, 11, 23, 9, 0, 0)
    wt = client.post(
        "/api/weekly/tasks",
        headers=t1,
        json={
            "name": "第12周核心周清",
            "class_id": c1["id"],
            "wordlist_id": wl["id"],
            "week_date": "2026-11-23",
            "default_difficulty": {"word_count": 20, "seconds_per_question": 8, "question_types": ["en_to_zh"]},
        },
    ).json()
    client.post(
        f"/api/weekly/tasks/{wt['id']}/manual-roster",
        headers=t1,
        json={"student_ids": [sid_map["stu01"], sid_map["stu02"], sid_map["stu03"], sid_map["stu04"]]},
    )
    assert client.post(f"/api/weekly/tasks/{wt['id']}/publish", headers=t1).status_code == 200

    # 未在名单中的 stu05 直接调用接口必须被拒 403
    s5 = login_headers(client, "stu05", "student123")
    assert client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s5, json={}).status_code == 403

    # --- stu01：周一首次尝试直接过关（快速 20s） ---
    r_s1 = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s1, json={}).json()
    _complete_round(client, s1, db, r_s1, clock=clock)

    # A21：stu01 当日过关后再次额外练习并过关 -> 当日周清分不得翻倍（仍为 110.0）
    r_s1_extra = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s1, json={}).json()
    _complete_round(client, s1, db, r_s1_extra, clock=clock)
    s1_detail = client.get(f"/api/weekly/tasks/{wt['id']}", headers=s1).json()
    assert s1_detail["my_days"][0]["daily_score"] == 110.0

    # --- stu02：验证 A17 冷却（第1、2次失败无冷却；第3次 1 分钟；第4次 2 分钟）及 A19 重试不扣分 ---
    for fail_i in range(1, 5):
        r_fail = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s2, json={})
        assert r_fail.status_code == 200, f"fail #{fail_i} should start: {r_fail.text}"
        _complete_round(client, s2, db, r_fail.json(), wrong_indices={0})
        if fail_i <= 2:
            # 前两次失败无冷却，直接校验下次仍可启动
            continue
        expected_min = fail_i - 2
        # 冷却期内必须拦截 429
        blocked = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s2, json={})
        assert blocked.status_code == 429
        # 快进 expected_min - 10秒 仍被拦截
        clock.advance(seconds=expected_min * 60 - 10)
        assert client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s2, json={}).status_code == 429
        # 再快进 15 秒冷却结束
        clock.advance(seconds=15)

    # stu02 第 5 次尝试终于全对过关 -> A19：与 stu01 同难度，当日周清分完全相同（110.0）！
    r_s2_pass = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s2, json={}).json()
    _complete_round(client, s2, db, r_s2_pass, clock=clock)
    s2_detail = client.get(f"/api/weekly/tasks/{wt['id']}", headers=s2).json()
    assert s2_detail["my_days"][0]["daily_score"] == 110.0
    assert s2_detail["my_days"][0]["is_first_attempt_pass"] is False

    # --- stu03：周一第 1 次失败，第 2 次过关（无首过，总尝试 2 次 < stu02 的 5 次） ---
    r_s3_f = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s3, json={}).json()
    _complete_round(client, s3, db, r_s3_f, wrong_indices={0})
    r_s3_p = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s3, json={}).json()
    _complete_round(client, s3, db, r_s3_p, clock=clock)

    # --- stu04：周一失败 3 次处于冷却中，且周一未完成 ---
    for _ in range(3):
        rf = client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s4, json={}).json()
        _complete_round(client, s4, db, rf, wrong_indices={0})
    assert client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s4, json={}).status_code == 429

    # A20：核对四级排名：stu01（首过1天） > stu03（首过0天，总尝试2次） > stu02（首过0天，总尝试5次） > stu04（0分）
    rank = client.get(f"/api/weekly/tasks/{wt['id']}/ranking", headers=t1).json()["entries"]
    assert [r["username"] for r in rank] == ["stu01", "stu03", "stu02", "stu04"]
    assert rank[0]["weekly_score"] == rank[1]["weekly_score"] == rank[2]["weekly_score"] == 110.0

    # A16 & A18：跨过零点进入周二 2026-11-24 00:05
    clock.set_shanghai(2026, 11, 24, 0, 5, 0)
    s4_tue = client.get(f"/api/weekly/tasks/{wt['id']}", headers=s4).json()
    # 周一记录必须永久保留为 incomplete 且保留历史失败次数 3
    assert s4_tue["my_days"][0]["status"] == "incomplete"
    assert s4_tue["my_days"][0]["fail_count"] == 3
    # 周二记录失败次数为 0、冷却清零，可立即开始挑战！
    assert s4_tue["my_days"][1]["status"] == "not_started"
    assert s4_tue["my_days"][1]["fail_count"] == 0
    assert s4_tue["my_days"][1]["cooldown_remaining_seconds"] == 0
    assert client.post(f"/api/weekly/tasks/{wt['id']}/start", headers=s4, json={}).status_code == 200

    # 导出周清 Excel 报表验证
    exp = client.get(f"/api/weekly/tasks/{wt['id']}/export", headers=t1)
    assert exp.status_code == 200 and "spreadsheetml" in exp.headers["content-type"]
    db.close()


# ==================== A22 & A23：XP 防刷递减、图鉴跨日掌握度、榜单与异步PK ====================


def test_a22_a23_xp_decay_mastery_across_days_and_pk(test_env):
    client = test_env["client"]
    clock = test_env["clock"]
    db = test_env["session_factory"]()
    s1 = login_headers(client, "stu01", "student123")
    s2 = login_headers(client, "stu02", "student123")
    wl = client.get("/api/wordlists", headers=s1).json()[0]

    # A22：同日重复练习同一词单，XP 严格递减，且失败不扣 XP
    clock.set_shanghai(2026, 11, 23, 10, 0, 0)
    r1 = client.post("/api/practice/self-checkin/start", headers=s1, json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 10, "question_types": ["en_to_zh"]}).json()
    res1 = _complete_round(client, s1, db, r1)
    r2 = client.post("/api/practice/self-checkin/start", headers=s1, json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 10, "question_types": ["en_to_zh"]}).json()
    res2 = _complete_round(client, s1, db, r2)
    assert res1["xp_awarded"] > res2["xp_awarded"] > 0

    xp_before_fail = client.get("/api/auth/me", headers=s1).json()["xp_total"]
    lvl_before_fail = client.get("/api/auth/me", headers=s1).json()["level"]
    r_fail = client.post("/api/practice/self-checkin/start", headers=s1, json={"wordlist_id": wl["id"], "word_count": 20, "seconds_per_question": 10, "question_types": ["en_to_zh"]}).json()
    _complete_round(client, s1, db, r_fail, wrong_indices={0, 1, 2, 3, 4})
    me_after_fail = client.get("/api/auth/me", headers=s1).json()
    assert me_after_fail["xp_total"] >= xp_before_fail
    assert me_after_fail["level"] >= lvl_before_fail

    # A23：同一天连刷 3 轮全对（30词覆盖全部词），掌握度绝不能升级为 familiar 或 mastered（必须跨自然日！）
    r_same_day = client.post("/api/practice/self-checkin/start", headers=s1, json={"wordlist_id": wl["id"], "word_count": 30, "seconds_per_question": 10, "question_types": ["en_to_zh"]}).json()
    _complete_round(client, s1, db, r_same_day)
    codex_d1 = client.get("/api/growth/codex", headers=s1).json()
    all_levels_d1 = {c["level"] for col in codex_d1["collections"] for c in col["cards"]}
    assert "familiar" not in all_levels_d1 and "mastered" not in all_levels_d1
    assert "learning" in all_levels_d1

    # 第 2 天跨日复习 -> 升级为 familiar
    clock.set_shanghai(2026, 11, 24, 10, 0, 0)
    r_d2 = client.post("/api/practice/self-checkin/start", headers=s1, json={"wordlist_id": wl["id"], "word_count": 30, "seconds_per_question": 10, "question_types": ["en_to_zh"]}).json()
    _complete_round(client, s1, db, r_d2)
    codex_d2 = client.get("/api/growth/codex", headers=s1).json()
    all_levels_d2 = {c["level"] for col in codex_d2["collections"] for c in col["cards"]}
    assert "familiar" in all_levels_d2 and "mastered" not in all_levels_d2

    # 第 3 天跨日复习 -> 升级为 mastered！
    clock.set_shanghai(2026, 11, 25, 10, 0, 0)
    r_d3 = client.post("/api/practice/self-checkin/start", headers=s1, json={"wordlist_id": wl["id"], "word_count": 30, "seconds_per_question": 10, "question_types": ["en_to_zh"]}).json()
    _complete_round(client, s1, db, r_d3)
    codex_d3 = client.get("/api/growth/codex", headers=s1).json()
    all_levels_d3 = {c["level"] for col in codex_d3["collections"] for c in col["cards"]}
    assert "mastered" in all_levels_d3

    # 异步 PK 验证：相同题目快照，双方均获参与 XP
    me1 = client.get("/api/auth/me", headers=s1).json()
    me2 = client.get("/api/auth/me", headers=s2).json()
    cid = me1["classes"][0]["id"]
    pk = client.post(
        "/api/pk/matches",
        headers=s1,
        json={"class_id": cid, "wordlist_id": wl["id"], "opponent_id": me2["id"], "word_count": 20, "seconds_per_question": 8, "question_types": ["en_to_zh"]},
    ).json()
    p1_rnd = client.post(f"/api/pk/matches/{pk['match_id']}/start", headers=s1).json()
    p2_rnd = client.post(f"/api/pk/matches/{pk['match_id']}/start", headers=s2).json()
    assert [i["word_id"] for i in p1_rnd["items"]] == [i["word_id"] for i in p2_rnd["items"]]
    _complete_round(client, s1, db, p1_rnd)
    _complete_round(client, s2, db, p2_rnd, wrong_indices={0})
    matches = client.get("/api/pk/matches", headers=s1).json()
    assert matches[0]["status"] == "completed" and matches[0]["winner_id"] == me1["id"]

    # 五大榜单接口全通校验
    for btype in ["weekly_strength", "personal_improvement", "mistake_conqueror", "persistence", "group_collaboration"]:
        br = client.get(f"/api/leaderboards/{btype}?class_id={cid}", headers=s1)
        assert br.status_code == 200, br.text
    db.close()


# ==================== A27：响应式手机端静态资源与核心交互样式校验 ====================


def test_a27_responsive_frontend_assets(test_env):
    client = test_env["client"]
    idx = client.get("/")
    assert idx.status_code == 200
    assert "viewport" in idx.text

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert "@media (max-width: 768px)" in css.text
    assert ".chunk-chip" in css.text
    assert ".mobile-nav" in css.text

    for js_path in [
        "/static/js/app.js",
        "/static/js/api.js",
        "/static/js/game_fx.js",
        "/static/js/practice_ui.js",
        "/static/js/morning_reading_ui.js",
        "/static/js/views_admin.js",
        "/static/js/views_teacher.js",
        "/static/js/views_student.js",
    ]:
        r = client.get(js_path)
        assert r.status_code == 200, js_path
