import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.deps import set_clock_override
from app.main import app
from app.seed import seed_demo_data


class FakeClock:
    def __init__(self, dt_shanghai: datetime):
        self.tz = ZoneInfo("Asia/Shanghai")
        if dt_shanghai.tzinfo is None:
            dt_shanghai = dt_shanghai.replace(tzinfo=self.tz)
        self.current = dt_shanghai

    def now_utc(self) -> datetime:
        return self.current.astimezone(timezone.utc).replace(tzinfo=None)

    def set_shanghai(self, year, month, day, hour=9, minute=0, second=0):
        self.current = datetime(year, month, day, hour, minute, second, tzinfo=self.tz)

    def advance(self, **kwargs):
        from datetime import timedelta

        self.current = self.current + timedelta(**kwargs)


@pytest.fixture()
def test_env(tmp_path: Path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)

    # 固定测试初始时间为 2026-11-23（周一）09:00 北京时间
    clock = FakeClock(datetime(2026, 11, 23, 9, 0, 0))
    set_clock_override(clock.now_utc)

    db = TestingSessionLocal()
    seed_demo_data(db)
    db.close()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    yield {"client": client, "clock": clock, "session_factory": TestingSessionLocal}

    app.dependency_overrides.clear()
    set_clock_override(None)
    engine.dispose()


def login_headers(client: TestClient, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
