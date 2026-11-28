from sqlalchemy.orm import Session

from app.deps import ensure_default_configs
from app.models import (
    ClassMembership,
    Grade,
    GroupGoal,
    MorningReadingPlan,
    SchoolClass,
    StudyGroup,
    StudyGroupMember,
    User,
    Word,
    WordSentence,
    Wordbook,
    WordbookVersion,
    Wordlist,
    WordlistItem,
)
from app.security import hash_password
from app.services.audio_service import ensure_default_voice_profiles, ensure_sentence_audio, ensure_word_audio, suggest_syllable_timestamps
from app.services.import_service import build_canonical_key


DEMO_WORDS = [
    {
        "spelling": "interaction",
        "pos": "n.",
        "meaning": "互动；相互作用",
        "phonetic": "/ˌɪntərˈækʃn/",
        "syllables": ["in", "ter", "ac", "tion"],
        "chunks": ["in", "ter", "action"],  # 演示朗读音节与选拼词块独立配置
        "transforms": [{"target_pos": "v.", "correct_form": "interact", "acceptable_answers": ["interact"]},
                       {"target_pos": "adj.", "correct_form": "interactive", "acceptable_answers": ["interactive"]}],
        "sentence_en": "Effective classroom interaction / helps students / remember new words naturally.",
        "sentence_zh": "高效的课堂互动帮助学生自然地记住新单词。",
    },
    {
        "spelling": "record",
        "pos": "n.",
        "meaning": "记录；唱片",
        "phonetic": "/ˈrekɔːd/",
        "variant": "noun_initial_stress",
        "syllables": ["re", "cord"],
        "chunks": ["re", "cord"],
        "transforms": [{"target_pos": "n.(人)", "correct_form": "recorder", "acceptable_answers": ["recorder"]}],
        "sentence_en": "She broke the school record / in the morning vocabulary challenge.",
        "sentence_zh": "她在早读词汇挑战中打破了学校记录。",
    },
    {
        "spelling": "record",
        "pos": "v.",
        "meaning": "记录；录制",
        "phonetic": "/rɪˈkɔːd/",
        "variant": "verb_second_stress",
        "syllables": ["re", "cord"],
        "chunks": ["re", "cord"],
        "transforms": [{"target_pos": "n.", "correct_form": "recording", "acceptable_answers": ["recording"]}],
        "sentence_en": "Teachers can record / natural British pronunciation / for classroom practice.",
        "sentence_zh": "教师可以为课堂练习录制自然的英式发音。",
    },
    {
        "spelling": "present",
        "pos": "v.",
        "meaning": "展示；颁发；提出",
        "phonetic": "/prɪˈzent/",
        "variant": "verb_second_stress",
        "syllables": ["pre", "sent"],
        "chunks": ["pre", "sent"],
        "transforms": [{"target_pos": "n.", "correct_form": "presentation", "acceptable_answers": ["presentation"]}],
        "sentence_en": "Each group will present / their weekly review plan / on Friday.",
        "sentence_zh": "每个小组将在周五展示他们的周复习计划。",
    },
    {
        "spelling": "independent",
        "pos": "adj.",
        "meaning": "独立的；自主的",
        "phonetic": "/ˌɪndɪˈpendənt/",
        "syllables": ["in", "de", "pen", "dent"],
        "chunks": ["in", "de", "pen", "dent"],
        "transforms": [{"target_pos": "n.", "correct_form": "independence", "acceptable_answers": ["independence"]},
                       {"target_pos": "adv.", "correct_form": "independently", "acceptable_answers": ["independently"]}],
        "sentence_en": "Senior high students / should develop / independent study habits.",
        "sentence_zh": "高中生应当养成自主学习的习惯。",
    },
    {
        "spelling": "remember",
        "pos": "v.",
        "meaning": "记得；牢记",
        "phonetic": "/rɪˈmembə(r)/",
        "syllables": ["re", "mem", "ber"],
        "chunks": ["re", "mem", "ber"],
        "transforms": [{"target_pos": "n.", "correct_form": "remembrance", "acceptable_answers": ["remembrance"]}],
        "sentence_en": "Reviewing mistakes across days / helps you remember / difficult vocabulary.",
        "sentence_zh": "跨日期复习错题能帮助你牢记难词。",
    },
    {
        "spelling": "banana",
        "pos": "n.",
        "meaning": "香蕉",
        "phonetic": "/bəˈnɑːnə/",
        "syllables": ["ba", "na", "na"],
        "chunks": ["ba", "na", "na"],  # 含重复词块 na / na，验证独立编号不混淆
        "transforms": [{"target_pos": "pl.", "correct_form": "bananas", "acceptable_answers": ["bananas"]}],
        "sentence_en": "He ate a banana / before the morning reading session.",
        "sentence_zh": "他在早读课前吃了一根香蕉。",
    },
    {
        "spelling": "self-control",
        "pos": "n.",
        "meaning": "自制力；自我控制",
        "phonetic": "/ˌself kənˈtrəʊl/",
        "syllables": ["self", "con", "trol"],
        "chunks": ["self-", "con", "trol"],  # 连字符保留示例
        "transforms": [{"target_pos": "adj.", "correct_form": "self-controlled", "acceptable_answers": ["self-controlled"]}],
        "sentence_en": "Consistent daily practice / builds strong self-control.",
        "sentence_zh": "持之以恒的每日练习能够培养强大的自制力。",
    },
    {
        "spelling": "challenge",
        "pos": "n.",
        "meaning": "挑战；艰巨任务",
        "phonetic": "/ˈtʃælɪndʒ/",
        "syllables": ["chal", "lenge"],
        "chunks": ["chal", "lenge"],
        "transforms": [{"target_pos": "adj.", "correct_form": "challenging", "acceptable_answers": ["challenging"]}],
        "sentence_en": "Facing a timed challenge / makes vocabulary review / more engaging.",
        "sentence_zh": "面对限时挑战让词汇复习更有吸引力。",
    },
    {
        "spelling": "determine",
        "pos": "v.",
        "meaning": "决定；下定决心",
        "phonetic": "/dɪˈtɜːmɪn/",
        "syllables": ["de", "ter", "mine"],
        "chunks": ["de", "ter", "mine"],
        "transforms": [{"target_pos": "n.", "correct_form": "determination", "acceptable_answers": ["determination"]},
                       {"target_pos": "adj.", "correct_form": "determined", "acceptable_answers": ["determined"]}],
        "sentence_en": "Your attitude will determine / how far you can go.",
        "sentence_zh": "你的态度将决定你能走多远。",
    },
    {
        "spelling": "environment",
        "pos": "n.",
        "meaning": "环境；周围状况",
        "phonetic": "/ɪnˈvaɪrənmənt/",
        "syllables": ["en", "vi", "ron", "ment"],
        "chunks": ["en", "viron", "ment"],
        "transforms": [{"target_pos": "adj.", "correct_form": "environmental", "acceptable_answers": ["environmental"]}],
        "sentence_en": "A supportive environment / encourages every student / to keep improving.",
        "sentence_zh": "积极支持的环境鼓励每一位学生持续进步。",
    },
    {
        "spelling": "opportunity",
        "pos": "n.",
        "meaning": "机会；时机",
        "phonetic": "/ˌɒpəˈtjuːnəti/",
        "syllables": ["op", "por", "tu", "ni", "ty"],
        "chunks": ["op", "por", "tunity"],
        "transforms": [{"target_pos": "pl.", "correct_form": "opportunities", "acceptable_answers": ["opportunities"]}],
        "sentence_en": "Every mistake is / a valuable opportunity / to strengthen memory.",
        "sentence_zh": "每一次错题都是巩固记忆的宝贵机会。",
    },
    {
        "spelling": "responsibility",
        "pos": "n.",
        "meaning": "责任；职责",
        "phonetic": "/rɪˌspɒnsəˈbɪləti/",
        "syllables": ["re", "spon", "si", "bi", "li", "ty"],
        "chunks": ["re", "spon", "sibility"],
        "transforms": [{"target_pos": "adj.", "correct_form": "responsible", "acceptable_answers": ["responsible"]}],
        "sentence_en": "Taking responsibility for learning / leads to steady progress.",
        "sentence_zh": "为自己的学习负责会带来稳步进步。",
    },
    {
        "spelling": "adapt",
        "pos": "v.",
        "meaning": "适应；改编",
        "phonetic": "/əˈdæpt/",
        "syllables": ["a", "dapt"],
        "chunks": ["a", "dapt"],
        "transforms": [{"target_pos": "n.", "correct_form": "adaptation", "acceptable_answers": ["adaptation"]},
                       {"target_pos": "adj.", "correct_form": "adaptable", "acceptable_answers": ["adaptable"]}],
        "sentence_en": "Students quickly adapt / to personal difficulty levels.",
        "sentence_zh": "学生们很快适应了个人难度设置。",
    },
    {
        "spelling": "confidence",
        "pos": "n.",
        "meaning": "信心；信任",
        "phonetic": "/ˈkɒnfɪdəns/",
        "syllables": ["con", "fi", "dence"],
        "chunks": ["con", "fi", "dence"],
        "transforms": [{"target_pos": "adj.", "correct_form": "confident", "acceptable_answers": ["confident"]}],
        "sentence_en": "Small daily victories / build lasting confidence / in English.",
        "sentence_zh": "每天小小的胜利能够建立持久的英语自信。",
    },
    {
        "spelling": "creative",
        "pos": "adj.",
        "meaning": "有创造力的",
        "phonetic": "/kriˈeɪtɪv/",
        "syllables": ["cre", "a", "tive"],
        "chunks": ["cre", "a", "tive"],
        "transforms": [{"target_pos": "v.", "correct_form": "create", "acceptable_answers": ["create"]},
                       {"target_pos": "n.", "correct_form": "creativity", "acceptable_answers": ["creativity"]}],
        "sentence_en": "Creative study methods / make memorizing words / much easier.",
        "sentence_zh": "富有创意的学习方法让记单词轻松得多。",
    },
    {
        "spelling": "efficient",
        "pos": "adj.",
        "meaning": "高效率的；有效的",
        "phonetic": "/ɪˈfɪʃnt/",
        "syllables": ["ef", "fi", "cient"],
        "chunks": ["ef", "fi", "cient"],
        "transforms": [{"target_pos": "n.", "correct_form": "efficiency", "acceptable_answers": ["efficiency"]},
                       {"target_pos": "adv.", "correct_form": "efficiently", "acceptable_answers": ["efficiently"]}],
        "sentence_en": "Short focused sessions / are more efficient / than cramming.",
        "sentence_zh": "短时专注的练习比临时抱佛脚更高效。",
    },
    {
        "spelling": "concentrate",
        "pos": "v.",
        "meaning": "集中注意力；专心",
        "phonetic": "/ˈkɒnsntreɪt/",
        "syllables": ["con", "cen", "trate"],
        "chunks": ["con", "cen", "trate"],
        "transforms": [{"target_pos": "n.", "correct_form": "concentration", "acceptable_answers": ["concentration"]}],
        "sentence_en": "Turn off distractions / and concentrate / on the audio prompt.",
        "sentence_zh": "关掉干扰，专注于音频提示。",
    },
    {
        "spelling": "achieve",
        "pos": "v.",
        "meaning": "实现；达到",
        "phonetic": "/əˈtʃiːv/",
        "syllables": ["a", "chieve"],
        "chunks": ["a", "chieve"],
        "transforms": [{"target_pos": "n.", "correct_form": "achievement", "acceptable_answers": ["achievement"]}],
        "sentence_en": "Working together as a team / helps everyone achieve / the weekly goal.",
        "sentence_zh": "团队协作帮助大家共同达成每周目标。",
    },
    {
        "spelling": "improve",
        "pos": "v.",
        "meaning": "改进；提高",
        "phonetic": "/ɪmˈpruːv/",
        "syllables": ["im", "prove"],
        "chunks": ["im", "prove"],
        "transforms": [{"target_pos": "n.", "correct_form": "improvement", "acceptable_answers": ["improvement"]}],
        "sentence_en": "Compare yourself with yesterday / and celebrate how much you improve.",
        "sentence_zh": "与昨天的自己对比，庆祝你的每一点进步。",
    },
    {
        "spelling": "explore",
        "pos": "v.",
        "meaning": "探索；探讨",
        "phonetic": "/ɪkˈsplɔː(r)/",
        "syllables": ["ex", "plore"],
        "chunks": ["ex", "plore"],
        "transforms": [{"target_pos": "n.", "correct_form": "exploration", "acceptable_answers": ["exploration"]}],
        "sentence_en": "Students love to explore / their unlocked word codex.",
        "sentence_zh": "学生们喜欢探索自己点亮的单词图鉴。",
    },
    {
        "spelling": "curious",
        "pos": "adj.",
        "meaning": "好奇的；求知欲强的",
        "phonetic": "/ˈkjʊəriəs/",
        "syllables": ["cu", "ri", "ous"],
        "chunks": ["cu", "ri", "ous"],
        "transforms": [{"target_pos": "n.", "correct_form": "curiosity", "acceptable_answers": ["curiosity"]}],
        "sentence_en": "Stay curious / about how words change / across different parts of speech.",
        "sentence_zh": "对单词在不同词性间的变化保持好奇心。",
    },
    {
        "spelling": "recognize",
        "pos": "v.",
        "meaning": "认出；识别；认可",
        "phonetic": "/ˈrekəɡnaɪz/",
        "syllables": ["re", "cog", "nize"],
        "chunks": ["re", "cog", "nize"],
        "acceptable": ["recognize", "recognise"],
        "transforms": [{"target_pos": "n.", "correct_form": "recognition", "acceptable_answers": ["recognition"]}],
        "sentence_en": "Listen closely / until you recognize / the British stress pattern.",
        "sentence_zh": "仔细聆听，直到你辨认出英式重音模式。",
    },
    {
        "spelling": "organize",
        "pos": "v.",
        "meaning": "组织；整理",
        "phonetic": "/ˈɔːɡənaɪz/",
        "syllables": ["or", "ga", "nize"],
        "chunks": ["or", "ga", "nize"],
        "acceptable": ["organize", "organise"],
        "transforms": [{"target_pos": "n.", "correct_form": "organization", "acceptable_answers": ["organization", "organisation"]}],
        "sentence_en": "Teachers organize / customized wordlists / for every unit.",
        "sentence_zh": "教师为每个单元组织定制词单。",
    },
    {
        "spelling": "volunteer",
        "pos": "n.",
        "meaning": "志愿者",
        "phonetic": "/ˌvɒlənˈtɪə(r)/",
        "syllables": ["vo", "lun", "teer"],
        "chunks": ["vol", "un", "teer"],
        "transforms": [{"target_pos": "adj.", "correct_form": "voluntary", "acceptable_answers": ["voluntary"]}],
        "sentence_en": "A student volunteer / led the morning reading / with great energy.",
        "sentence_zh": "一名学生志愿者充满活力地带领大家早读。",
    },
    {
        "spelling": "schedule",
        "pos": "n.",
        "meaning": "日程安排；计划表",
        "phonetic": "/ˈʃedjuːl/",
        "syllables": ["sche", "dule"],
        "chunks": ["sche", "dule"],
        "transforms": [{"target_pos": "adj.", "correct_form": "scheduled", "acceptable_answers": ["scheduled"]}],
        "sentence_en": "Check your weekly schedule / from Monday to Friday.",
        "sentence_zh": "查看你从周一到周五的每周计划表。",
    },
    {
        "spelling": "strategy",
        "pos": "n.",
        "meaning": "策略；战略",
        "phonetic": "/ˈstrætədʒi/",
        "syllables": ["stra", "te", "gy"],
        "chunks": ["stra", "te", "gy"],
        "transforms": [{"target_pos": "adj.", "correct_form": "strategic", "acceptable_answers": ["strategic"]}],
        "sentence_en": "Reviewing old mistakes first / is a smart memory strategy.",
        "sentence_zh": "优先复习旧错题是一种聪明的记忆策略。",
    },
    {
        "spelling": "graduate",
        "pos": "v.",
        "meaning": "毕业",
        "phonetic": "/ˈɡrædʒueɪt/",
        "syllables": ["gra", "du", "ate"],
        "chunks": ["gra", "du", "ate"],
        "transforms": [{"target_pos": "n.", "correct_form": "graduation", "acceptable_answers": ["graduation"]}],
        "sentence_en": "They hope to graduate / with strong language skills.",
        "sentence_zh": "他们希望带着扎实的语言能力毕业。",
    },
    {
        "spelling": "fluent",
        "pos": "adj.",
        "meaning": "流利的；流畅的",
        "phonetic": "/ˈfluːənt/",
        "syllables": ["flu", "ent"],
        "chunks": ["flu", "ent"],
        "transforms": [{"target_pos": "n.", "correct_form": "fluency", "acceptable_answers": ["fluency"]},
                       {"target_pos": "adv.", "correct_form": "fluently", "acceptable_answers": ["fluently"]}],
        "sentence_en": "Reading sense groups aloud / makes your English / more fluent.",
        "sentence_zh": "按意群大声朗读能让你的英语更加流利。",
    },
    {
        "spelling": "impress",
        "pos": "v.",
        "meaning": "使钦佩；给……留下深刻印象",
        "phonetic": "/ɪmˈpres/",
        "syllables": ["im", "press"],
        "chunks": ["im", "press"],
        "transforms": [{"target_pos": "n.", "correct_form": "impression", "acceptable_answers": ["impression"]},
                       {"target_pos": "adj.", "correct_form": "impressive", "acceptable_answers": ["impressive"]}],
        "sentence_en": "Her steady progress / began to impress / the entire class.",
        "sentence_zh": "她稳步的进步开始让全班刮目相看。",
    },
    {
        "spelling": "attract",
        "pos": "v.",
        "meaning": "吸引；引起注意",
        "phonetic": "/əˈtrækt/",
        "syllables": ["at", "tract"],
        "chunks": ["at", "tract"],
        "transforms": [{"target_pos": "adj.", "correct_form": "attractive", "acceptable_answers": ["attractive"]},
                       {"target_pos": "n.", "correct_form": "attraction", "acceptable_answers": ["attraction"]}],
        "sentence_en": "Seasonal badges / attract students / to practice voluntarily.",
        "sentence_zh": "赛季徽章吸引学生主动参与练习。",
    },
    {
        "spelling": "persuade",
        "pos": "v.",
        "meaning": "说服；劝说",
        "phonetic": "/pəˈsweɪd/",
        "syllables": ["per", "suade"],
        "chunks": ["per", "suade"],
        "transforms": [{"target_pos": "n.", "correct_form": "persuasion", "acceptable_answers": ["persuasion"]},
                       {"target_pos": "adj.", "correct_form": "persuasive", "acceptable_answers": ["persuasive"]}],
        "sentence_en": "Clear data helps / persuade students / to review mistakes regularly.",
        "sentence_zh": "清晰的数据有助于说服学生定期复习错题。",
    },
    {
        "spelling": "focus",
        "pos": "v.",
        "meaning": "集中；聚焦",
        "phonetic": "/ˈfəʊkəs/",
        "syllables": ["fo", "cus"],
        "chunks": ["fo", "cus"],
        "transforms": [{"target_pos": "adj.", "correct_form": "focused", "acceptable_answers": ["focused"]}],
        "sentence_en": "Focus on accuracy / rather than rushing through the list.",
        "sentence_zh": "专注于准确率，而不是匆忙刷完词表。",
    },
    {
        "spelling": "prefer",
        "pos": "v.",
        "meaning": "更喜欢；偏爱",
        "phonetic": "/prɪˈfɜː(r)/",
        "syllables": ["pre", "fer"],
        "chunks": ["pre", "fer"],
        "transforms": [{"target_pos": "n.", "correct_form": "preference", "acceptable_answers": ["preference"]}],
        "sentence_en": "Many teenagers prefer / interactive chunk spelling / on mobile phones.",
        "sentence_zh": "许多青少年更喜欢在手机上进行交互式词块选拼。",
    },
    {
        "spelling": "live",
        "pos": "adj.",
        "meaning": "现场直播的；活的",
        "phonetic": "/laɪv/",
        "variant": "adj_long_i",
        "syllables": ["live"],
        "chunks": ["live"],
        "transforms": [{"target_pos": "adj.(活泼的)", "correct_form": "lively", "acceptable_answers": ["lively"]}],
        "sentence_en": "The classroom screen shows / live reading highlights / for every syllable.",
        "sentence_zh": "教室大屏为每个音节展示实时朗读高亮。",
    },
]


def seed_demo_data(db: Session) -> dict:
    ensure_default_configs(db)
    profiles = ensure_default_voice_profiles(db)
    default_profile = profiles[0]

    if db.query(User).filter(User.username == "admin").first():
        return {"seeded": False, "message": "数据已存在"}

    # 1. 年级
    g10 = Grade(name="高一年级", code="G10")
    g11 = Grade(name="高二年级", code="G11")
    db.add_all([g10, g11])
    db.flush()

    # 2. 用户（管理员、3位教师、10位学生）
    admin = User(
        username="admin",
        password_hash=hash_password("admin123"),
        display_name="教务管理员",
        role="admin",
    )
    teacher1 = User(
        username="teacher1",
        password_hash=hash_password("teacher123"),
        display_name="林老师",
        role="teacher",
        grade_id=g10.id,
    )
    teacher2 = User(
        username="teacher2",
        password_hash=hash_password("teacher123"),
        display_name="周老师",
        role="teacher",
        grade_id=g10.id,
    )
    teacher3 = User(
        username="teacher3",
        password_hash=hash_password("teacher123"),
        display_name="陈老师（高二）",
        role="teacher",
        grade_id=g11.id,
    )
    db.add_all([admin, teacher1, teacher2, teacher3])
    db.flush()

    students = []
    student_names = [
        ("stu01", "张明远"),
        ("stu02", "李思琪"),
        ("stu03", "王浩然"),
        ("stu04", "赵梓涵"),
        ("stu05", "陈宇轩"),
        ("stu06", "刘语桐"),
        ("stu07", "杨晨曦"),
        ("stu08", "黄子墨"),
        ("stu09", "吴若曦"),
        ("stu10", "徐嘉豪"),
    ]
    for uname, dname in student_names:
        s = User(
            username=uname,
            password_hash=hash_password("student123"),
            display_name=dname,
            role="student",
            grade_id=g10.id,
        )
        db.add(s)
        students.append(s)
    db.flush()

    # 3. 班级与成员（stu01 同时在林老师1班与林老师拓展班，验证多班数据隔离）
    cls1 = SchoolClass(name="高一(1)班", grade_id=g10.id, owner_teacher_id=teacher1.id)
    cls2 = SchoolClass(name="高一(2)班", grade_id=g10.id, owner_teacher_id=teacher2.id)
    cls_ext = SchoolClass(name="高一英语培优班", grade_id=g10.id, owner_teacher_id=teacher1.id)
    db.add_all([cls1, cls2, cls_ext])
    db.flush()

    for s in students[:8]:
        db.add(ClassMembership(class_id=cls1.id, student_id=s.id))
    for s in students[8:]:
        db.add(ClassMembership(class_id=cls2.id, student_id=s.id))
    db.add(ClassMembership(class_id=cls_ext.id, student_id=students[0].id))
    db.add(ClassMembership(class_id=cls_ext.id, student_id=students[1].id))
    db.flush()

    # 4. 课本单词表（管理员维护，全员只读） + 教师自定义词库（年级共享）
    tb_book = Wordbook(
        name="人教版高中英语 必修一 Unit 1-2",
        book_type="textbook",
        owner_teacher_id=None,
        grade_id=g10.id,
        visibility="public_readonly",
        textbook_edition="人教版(PEP)",
        volume="必修第一册",
        unit="Unit 1-2",
        voice_profile_id=default_profile.id,
        current_version=1,
    )
    teacher_book = Wordbook(
        name="林老师 · Unit 1 高频易错补充词",
        book_type="teacher",
        owner_teacher_id=teacher1.id,
        grade_id=g10.id,
        visibility="grade_shared",
        textbook_edition="校本补充",
        volume="高一上",
        unit="Unit 1 拓展",
        voice_profile_id=default_profile.id,
        current_version=1,
    )
    db.add_all([tb_book, teacher_book])
    db.flush()
    db.add(WordbookVersion(wordbook_id=tb_book.id, version_number=1, change_note="初始发布", published_by=admin.id))
    db.add(WordbookVersion(wordbook_id=teacher_book.id, version_number=1, change_note="初始创建", published_by=teacher1.id))

    created_words: list[Word] = []
    for idx, item in enumerate(DEMO_WORDS):
        book = tb_book if idx < 30 else teacher_book
        syls = [{"text": s, "order": i + 1, "start_ms": None, "end_ms": None} for i, s in enumerate(item["syllables"])]
        chunks = [{"chunk_id": f"c{i + 1}", "text": c, "order": i + 1} for i, c in enumerate(item["chunks"])]
        w = Word(
            wordbook_id=book.id,
            version_number=1,
            canonical_key=build_canonical_key(item["spelling"], item["pos"], item["meaning"]),
            spelling=item["spelling"],
            meaning=item["meaning"],
            pos=item["pos"],
            phonetic=item["phonetic"],
            pronunciation_variant=item.get("variant", "default"),
            textbook_edition=book.textbook_edition,
            volume=book.volume,
            unit=book.unit,
            reading_syllables_json=syls,
            spelling_chunks_json=chunks,
            acceptable_answers_json=item.get("acceptable", [item["spelling"]]),
            pos_transforms_json=item.get("transforms", []),
            owner_teacher_id=book.owner_teacher_id,
            is_active=True,
            review_status="approved",
        )
        db.add(w)
        db.flush()
        asset = ensure_word_audio(
            db,
            w,
            voice_profile_id=default_profile.id,
            pronunciation_variant=w.pronunciation_variant,
            source_type="textbook_authorized" if book.book_type == "textbook" else "tts_fallback",
            created_by=admin.id if book.book_type == "textbook" else teacher1.id,
        )
        w.reading_syllables_json = suggest_syllable_timestamps(w.reading_syllables_json, asset.duration_ms)

        sg_parts = [p.strip() for p in item["sentence_en"].split("/") if p.strip()]
        clean_en = " ".join(sg_parts)
        sent = WordSentence(
            word_id=w.id,
            english_text=clean_en,
            chinese_translation=item["sentence_zh"],
            sense_groups_json=[{"text": p, "order": i + 1, "start_ms": None, "end_ms": None} for i, p in enumerate(sg_parts)],
        )
        db.add(sent)
        db.flush()
        ensure_sentence_audio(db, sent, voice_profile_id=default_profile.id, created_by=admin.id)
        created_words.append(w)

    # 5. 默认统一词单（包含 30 词，满足 20/30 轮次）
    wl = Wordlist(
        name="高一(1)班 · 必修一核心30词词单",
        owner_teacher_id=teacher1.id,
        class_id=cls1.id,
        purpose="general",
        source_scope_json={"wordbook_ids": [tb_book.id, teacher_book.id]},
        is_open_for_self_checkin=True,
        allowed_difficulty_json={
            "word_counts": [20, 30],
            "seconds_per_question": [3, 5, 8, 10],
            "question_types": ["en_to_zh", "zh_to_en", "chunk_spelling", "listen_to_zh", "pos_transform"],
        },
        version=1,
    )
    db.add(wl)
    db.flush()
    for order_idx, w in enumerate(created_words[:30], start=1):
        db.add(WordlistItem(wordlist_id=wl.id, word_id=w.id, sort_order=order_idx, is_highlighted=(order_idx <= 5)))

    # 6. 默认早读方案
    plan = MorningReadingPlan(
        name="高一(1)班 · 周一早读领读方案",
        owner_teacher_id=teacher1.id,
        class_id=cls1.id,
        wordlist_id=wl.id,
        mode="word_and_sentence",
        speed=1.0,
        pause_ms=1400,
        loop_count=1,
        show_meaning=True,
        show_phonetic=True,
        show_translation=True,
        projection_skin="classroom_dark",
    )
    db.add(plan)

    # 7. 默认学习小组（4人异质小组）
    grp = StudyGroup(name="星辰词汇一队", owner_teacher_id=teacher1.id, class_id=cls1.id)
    db.add(grp)
    db.flush()
    for s in students[:4]:
        db.add(StudyGroupMember(group_id=grp.id, student_id=s.id))
    db.add(
        GroupGoal(
            group_id=grp.id,
            week_start_date="2026-11-23",
            goal_type="mastered_words",
            title="全组本周累计掌握 40 个核心词",
            target_value=40,
            current_value=12,
        )
    )

    db.commit()
    return {
        "seeded": True,
        "accounts": {
            "admin": "admin / admin123",
            "teacher1": "teacher1 / teacher123",
            "teacher2": "teacher2 / teacher123",
            "students": "stu01~stu10 / student123",
        },
    }
