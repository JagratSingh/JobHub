"""Telegram alerts: off by default, token never echoed, one message per sync, no repeats."""
import asyncio
import json

import httpx
import pytest

TOKEN = "123456789:AAH-fake_token_for_tests_only_xyz"


@pytest.fixture()
def telegram(monkeypatch, env):
    """A fake Bot API. Records every call; answers getUpdates with one private chat."""
    from app import alerts
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        calls.append((method, body))
        if TOKEN not in request.url.path:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": [
                {"update_id": 1, "message": {"chat": {"id": 555123, "type": "private", "first_name": "Jane"}}}]})
        return httpx.Response(200, json={"ok": True, "result": {}})

    monkeypatch.setattr(alerts, "TRANSPORT", httpx.MockTransport(handler))
    return calls


def _jobs(scores: list[float]) -> None:
    from app import db, matching, sync
    db.kv_set("resume", {"skills": ["Python", "Django", "PostgreSQL", "Docker", "FastAPI"], "years": 2.0})
    with db.connect() as conn:
        for i, score in enumerate(scores):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"Acme {i}",
                                  "title": "Backend Engineer", "location": "Pune", "url": f"https://acme.example/{i}",
                                  "description": "Python Django PostgreSQL Docker FastAPI. 2+ years of experience."},
                           matching.profile())
        conn.execute("UPDATE jobs SET score = 90 - id")  # deterministic scores: 89, 88, ...
        for i, score in enumerate(scores):
            conn.execute("UPDATE jobs SET score = ? WHERE uid = ?", (score, f"x:{i}"))


def _after_sync():
    from app import alerts
    return asyncio.run(alerts.after_sync())


def test_off_by_default_sends_nothing(telegram):
    _jobs([95, 90])
    assert _after_sync() is None and telegram == []


def test_token_is_masked_kept_and_cleared(client, telegram):
    assert client.put("/api/settings", json={"alerts": {"telegram_token": "nope"}}).status_code == 422
    assert client.put("/api/settings", json={"alerts": {"telegram_chat_id": "x y"}}).status_code == 422
    got = client.put("/api/settings", json={"alerts": {"telegram_token": TOKEN, "telegram_chat_id": "555123"}}).json()
    assert got["alerts"]["telegram_token"] == "" and got["alerts"]["token_set"] is True
    assert TOKEN not in client.get("/api/settings").text
    # the screen sends the blank it received back: the stored token stays
    again = client.put("/api/settings", json={"alerts": {"telegram_token": "", "min_score": 80}}).json()
    assert again["alerts"]["token_set"] is True and again["alerts"]["min_score"] == 80
    from app import db
    assert db.get_settings()["alerts"]["telegram_token"] == TOKEN
    cleared = client.put("/api/settings", json={"alerts": {"clear_token": True}}).json()
    assert cleared["alerts"]["token_set"] is False


def test_find_chat_and_test_message(client, telegram):
    assert client.post("/api/alerts/test", json={}).status_code == 422  # no token anywhere yet
    chats = client.post("/api/alerts/find-chat", json={"telegram_token": TOKEN}).json()["chats"]
    assert chats == [{"id": "555123", "name": "Jane", "type": "private"}]
    ok = client.post("/api/alerts/test", json={"telegram_token": TOKEN, "telegram_chat_id": "555123"})
    assert ok.status_code == 200 and telegram[-1][0] == "sendMessage" and telegram[-1][1]["chat_id"] == "555123"
    bad = client.post("/api/alerts/test", json={"telegram_token": "999999999:BBH-wrong_token_value_here_abc",
                                                "telegram_chat_id": "555123"})
    assert bad.status_code == 502 and "Unauthorized" in bad.json()["detail"]
    assert "wrong_token" not in bad.text  # the token never comes back in an error


def test_one_message_for_strong_new_matches_then_no_repeats(client, telegram):
    client.put("/api/settings", json={"alerts": {"enabled": True, "telegram_token": TOKEN,
                                                 "telegram_chat_id": "555123", "min_score": 75, "max_per_sync": 2}})
    _jobs([95, 88, 80, 60])
    out = _after_sync()
    assert out == {"at": out["at"], "sent": 3, "error": None}
    [(method, body)] = telegram
    text = body["text"]
    assert method == "sendMessage" and text.startswith("JobHub: 3 strong new matches")
    assert "95 · Backend Engineer" in text and "88 · Backend Engineer" in text and "80 · " not in text
    assert "https://acme.example/0" in text and "and 1 more in JobHub" in text
    assert "60 · " not in text
    assert _after_sync() is None and len(telegram) == 1  # already told about these
    assert client.get("/api/settings").json()["alerts"]["last"]["sent"] == 3


def test_jobs_found_before_switching_on_are_not_sent(client, telegram):
    _jobs([95])
    from app import db
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET first_seen = '2026-01-01T00:00:00Z'")
    client.put("/api/settings", json={"alerts": {"enabled": True, "telegram_token": TOKEN, "telegram_chat_id": "555123"}})
    assert _after_sync() is None and telegram == []


def test_telegram_failure_is_recorded_not_raised(client, telegram, monkeypatch):
    from app import alerts
    client.put("/api/settings", json={"alerts": {"enabled": True, "telegram_token": TOKEN, "telegram_chat_id": "555123"}})
    _jobs([95])
    monkeypatch.setattr(alerts, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(429, json={
        "ok": False, "description": "Too Many Requests: retry after 5"})))
    out = _after_sync()
    assert out["sent"] == 0 and "Too Many Requests" in out["error"]
    from app import db
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM jobs WHERE alerted_at IS NOT NULL").fetchone()[0] == 0


def test_sync_end_sends_the_alert(client, telegram):
    """run_sync calls the alert step; a source's new jobs end up in the message."""
    from app import sync
    client.put("/api/settings", json={"title_filter": False, "alerts": {
        "enabled": True, "telegram_token": TOKEN, "telegram_chat_id": "555123", "min_score": 0}})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.telegram.org":
            telegram.append(("sendMessage", json.loads(request.content)))
            return httpx.Response(200, json={"ok": True, "result": {}})
        return httpx.Response(200, json={"jobs": [{
            "id": 7, "title": "Backend Engineer", "company_name": "Acme", "candidate_required_location": "India",
            "url": "https://remotive.example/7", "description": "Python", "job_type": "contract"}]})

    asyncio.run(sync.run_sync(["remotive"], transport=httpx.MockTransport(handler), force=True))
    assert telegram and "Backend Engineer" in telegram[-1][1]["text"] and "Contract" in telegram[-1][1]["text"]
