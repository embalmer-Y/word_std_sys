# 词跃 · 高中英语单词复习巩固系统

严格依据《单词复习巩固系统产品与技术设计方案.md》（V1.0）与需求追踪表（[docs/开发计划与需求追踪表.md](docs/开发计划与需求追踪表.md)）实现的全功能模块化单体 Web 应用，涵盖统一词库、统一词单、统一练习引擎、早读课堂投屏、自助打卡、周清过关、双轨成长激励体系、自然音频中心及教师/管理员后台。

## 快速启动

```bash
# 1. 安装依赖（需 uv 与 Python 3.11+）
uv sync

# 2. 启动系统（自动初始化数据库并灌入演示数据）
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

启动后在电脑、平板或手机浏览器打开：`http://localhost:8000`

### 预置演示账号

| 角色 | 账号 | 密码 | 说明 |
|---|---|---|---|
| 管理员 | `admin` | `admin123` | 平台工作台、账号班级、课本词库维护、全局参数与审计 |
| 教师（高一） | `teacher1` | `teacher123` | 林老师：执教高一(1)班与高一英语培优班 |
| 教师（高一） | `teacher2` | `teacher123` | 周老师：执教高一(2)班（可验证同年级共享词库与班级隔离） |
| 教师（高二） | `teacher3` | `teacher123` | 陈老师：跨年级隔离测试 |
| 学生 | `stu01` ~ `stu10` | `student123` | 高一学生（`stu01`/`stu02` 同属两班，展示多班数据隔离） |

## 自动化验收测试（A01–A28）

```bash
uv run pytest -v
```

测试套件 [tests/test_acceptance_a01_a28.py](tests/test_acceptance_a01_a28.py) 完整覆盖设计方案第 19 章全部 28 项核心验收标准（A01–A28）。

## 目录结构

```text
app/
├── main.py                  # FastAPI 主入口、生命周期初始化与静态前端托管
├── config.py                # 系统配置与附录 A 首版默认参数基线
├── database.py              # SQLAlchemy 2.0 数据库连接（默认 SQLite，支持 PostgreSQL/MySQL）
├── security.py              # PBKDF2-SHA256 密码摘要与 HMAC-SHA256 JWT 签发校验
├── models.py                # 32 张核心业务、快照、激励与审计数据表模型
├── deps.py                  # 鉴权、RBAC、服务端数据隔离守卫、学校时区权威时钟与审计日志
├── seed.py                  # 演示账号、35 个高中核心词（含一词多音与独立音节/词块）与默认方案
├── services/
│   ├── audio_service.py     # 自然音频中心（4级音源优先级、英式教学兜底、版本锁定与时间戳建议）
│   ├── import_service.py    # Excel / Word / 截图 OCR 解析、校验、去重与教师确认发布流
│   ├── practice_service.py  # 统一练习引擎（5题型、混合加权D、错题回流、听音播完计时、全对过关、掌握度）
│   ├── weekly_service.py    # 周清子系统（自然周时段限制、手动排除+加权随机不放回、递增冷却、四级排名）
│   ├── growth_service.py    # 双轨 XP 防刷递减、6 首批徽章、外观奖励与小组目标推进
│   └── pk_service.py        # 异步单词 PK（共享冻结题目快照）
└── routers/                 # auth / admin / wordbooks / wordlists / audio / practice / morning_reading / weekly / growth / analytics
frontend/
├── index.html               # 响应式单页应用入口（适配电脑/平板/手机）
├── styles.css               # 现代教育 UI 样式、手机端大触控词块与早读全屏投屏皮肤
└── js/                      # api / app / practice_ui / morning_reading_ui / views_admin / views_teacher / views_student
docs/
└── 开发计划与需求追踪表.md   # 章节 → 数据表 → API → 页面 → 验收用例追踪矩阵
tests/
└── test_acceptance_a01_a28.py
```
