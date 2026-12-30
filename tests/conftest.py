import asyncio
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

# Inside the app's container these name the real data folder, database and keys. No test may see
# them, and app.db reads them on import, so they go before any test file imports the app.
_scratch = tempfile.TemporaryDirectory(prefix="jobhub-tests-", ignore_cleanup_errors=True)
os.environ["JOBHUB_DATA"] = _scratch.name
for _name in ("JOBHUB_DB_DIR", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ.pop(_name, None)


class FakeClock:
    """Monotonic time that only moves when the rate limiter sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    """No test waits for real: limiter spacing, 429 pauses and back-off advance a fake clock."""
    from app import ratelimit
    clock = FakeClock()
    monkeypatch.setattr(ratelimit, "clock", clock)
    monkeypatch.setattr(ratelimit, "sleep", clock.sleep)
    ratelimit.reset()
    return clock


@pytest.fixture(autouse=True)
def warm_in_the_foreground(monkeypatch):
    """A warm-up thread left over from one test would open the next test's database in the middle of its setup."""
    from app import cache
    real = cache.warm
    monkeypatch.setattr(cache, "warm", lambda background=True: real(background=False))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A fresh, empty data folder. No seed list, no network."""
    from app import cache, db, discover

    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_DIR", None)
    monkeypatch.setattr(discover, "SEED_CSV", tmp_path / "no-seed.csv")
    monkeypatch.setattr(discover, "COMPANIES_CSV", tmp_path / "no-companies.csv", raising=False)
    # Fixtures carry fixed posting dates; the age limit has its own tests, which switch it on.
    monkeypatch.setitem(db.DEFAULT_SETTINGS, "max_age_days", 0)
    db.kv_clear()
    cache.clear()
    db.init()
    return tmp_path


@pytest.fixture()
def client(env):
    from app import main

    with TestClient(main.app) as c:
        yield c
