"""Tracker: the follow-up list, the status history (job_events) and the reply insights built on it."""
import sqlite3
from datetime import datetime, timedelta, timezone


def _stamp(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _store(n: int, **extra) -> list[int]:
    from app import db, matching, sync
    with db.connect() as conn:
        for i in range(n):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}",
                                  "title": "Backend Engineer", "location": "Pune",
                                  "description": "Python " * (i + 1), **extra}, matching.profile())
        return [r[0] for r in conn.execute("SELECT id FROM jobs ORDER BY id")]


def test_follow_up_list_matches_the_tile(client):
    """40 applications, the 5 lowest-scored are 10 days old: all 5 must be on page 1."""
    from app import db
    ids = _store(40)
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET status = 'applied', applied_at = ?, status_updated = ?", (_stamp(1), _stamp(1)))
        old = [r[0] for r in conn.execute("SELECT id FROM jobs ORDER BY score, id LIMIT 5")]
        conn.execute(f"UPDATE jobs SET applied_at = ?, status_updated = ? WHERE id IN ({','.join('?' * 5)})",
                     (_stamp(10), _stamp(10), *old))
        # a follow-up date in the future wins over the age; one in the past makes it due
        conn.execute("UPDATE jobs SET follow_up_on = ? WHERE id = ?", ("2999-01-01", old[0]))
        conn.execute("UPDATE jobs SET follow_up_on = ? WHERE id = ?", ("2000-01-01", ids[-1]))
    from app import cache
    cache.bump()
    tile = client.get("/api/stats").json()["follow_ups"]
    listed = client.get("/api/jobs?status=follow_up").json()
    assert tile == listed["total"] == 5 and listed["pages"] == 1
    assert {j["id"] for j in listed["items"]} == {*old[1:], ids[-1]}
    assert all(j["follow_up"] for j in listed["items"])


def test_status_changes_are_logged_with_resume_and_score(client):
    from app import db
    cv = b"Jane\nWORK EXPERIENCE\nAcme - Full Stack Engineer\nJan 2024 - Present\nSKILLS\nPython, Django, Angular"
    assert client.post("/api/resume", files={"file": ("cv.txt", cv, "text/plain")}).status_code == 200
    job_id = _store(1)[0]
    for status in ("saved", "applied", "applied", "interview"):
        assert client.patch(f"/api/jobs/{job_id}", json={"status": status}).status_code == 200
    body = client.get(f"/api/jobs/{job_id}").json()
    assert [(e["old"], e["new"]) for e in body["events"]] == [("new", "saved"), ("saved", "applied"),
                                                              ("applied", "interview")]
    applied = body["events"][1]
    assert applied["resume"].startswith("cv.txt@") and applied["resume_label"].startswith("cv.txt (")
    with db.connect() as conn:
        score = conn.execute("SELECT score FROM job_events WHERE new = 'applied'").fetchone()[0]
    assert score == body["score"]
    # deleting the job takes its history with it
    with db.connect() as conn:
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        assert conn.execute("SELECT count(*) FROM job_events").fetchone()[0] == 0


def test_manual_add_logs_the_first_status(client):
    job = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Zed", "status": "applied"}).json()
    assert [(e["old"], e["new"], e["via"]) for e in job["events"]] == [(None, "applied", "manual")]
    assert job["applied_at"]


def test_insights_rates_and_breakdowns(client):
    from app import db
    ids = _store(5)
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET posted_at = ?", (_stamp(20),))
    statuses = ["applied", "applied", "applied", "applied", "saved"]
    for job_id, status in zip(ids, statuses):
        client.patch(f"/api/jobs/{job_id}", json={"status": status})
    client.patch(f"/api/jobs/{ids[0]}", json={"status": "interview"})
    client.patch(f"/api/jobs/{ids[0]}", json={"status": "offer"})
    client.patch(f"/api/jobs/{ids[1]}", json={"status": "rejected"})
    client.patch(f"/api/jobs/{ids[2]}", json={"status": "new"})  # undone: never counts
    got = client.get("/api/insights").json()
    assert (got["applied"], got["replied"], got["interviews"], got["offers"], got["rejected"], got["waiting"]) == \
        (3, 2, 1, 1, 1, 1)
    assert got["interview_rate"] == round(1 / 3, 3) and got["reply_rate"] == round(2 / 3, 3)
    assert got["median_days_to_interview"] == 0.0
    source = got["by_source"][0]
    assert (source["key"], source["applied"], source["interviews"]) == ("x", 3, 1)
    assert got["by_freshness"][0]["label"] == "8+ days after posting"
    assert got["by_resume"][0]["label"] == "Not recorded"  # no resume uploaded in this test
    assert got["history_since"]


def test_insights_hide_rates_below_three(client):
    job_id = _store(1)[0]
    client.patch(f"/api/jobs/{job_id}", json={"status": "applied"})
    got = client.get("/api/insights").json()
    assert got["applied"] == 1 and got["interview_rate"] is None and got["by_source"][0]["interview_rate"] is None


def test_step_8_backfills_history_from_stored_dates(tmp_path, monkeypatch):
    from app import db
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_DIR", None)
    db.kv_clear()
    db.init()
    with db.connect() as conn:
        rows = [("a", "applied", _stamp(9), _stamp(9)), ("b", "interview", _stamp(9), _stamp(3)),
                ("c", "rejected", _stamp(8), _stamp(2)), ("d", "saved", None, _stamp(5)), ("e", "new", None, None)]
        for uid, status, applied, updated in rows:
            conn.execute("INSERT INTO jobs(uid, source, company, title, first_seen, last_seen, status, applied_at, "
                         "status_updated, score) VALUES (?, 'x', 'Acme', 'Backend Engineer', 'now', 'now', ?, ?, ?, 50)",
                         (uid, status, applied, updated))
        conn.execute("UPDATE kv SET value = '7' WHERE key = 'schema_version'")
    db.kv_clear()
    db.init()  # runs steps 8 and 9
    assert db.kv_get("schema_version") == db.SCHEMA_VERSION and db.kv_get("needs_recompute") is True
    conn = sqlite3.connect(db.db_path())
    got = conn.execute("SELECT j.uid, e.old, e.new, e.via FROM job_events e JOIN jobs j ON j.id = e.job_id "
                       "ORDER BY j.uid, e.at").fetchall()
    conn.close()
    assert got == [("a", None, "applied", "backfill"), ("b", None, "applied", "backfill"),
                   ("b", "applied", "interview", "backfill"), ("c", None, "applied", "backfill"),
                   ("c", "applied", "rejected", "backfill"), ("d", None, "saved", "backfill")]
    assert list((tmp_path / "backups").glob("jobhub-v7-*.db"))  # backed up before migrating
