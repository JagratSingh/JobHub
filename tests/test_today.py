"""The Today screen's one request, and the drafts for after applying."""
import json
from datetime import datetime, timedelta, timezone

CV = (b"Jane Doe\nWORK EXPERIENCE\nAcme - Full Stack Engineer\nJan 2024 - Present\n"
      b"\xe2\x80\xa2 Built Django services that handle payments for every customer of the platform.\n"
      b"SKILLS\nPython, Django, PostgreSQL, Docker, Redis")
DESC = "We use Python, Django, PostgreSQL, Docker, Redis and Kubernetes every day. " * 8 + "2+ years of experience."


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _setup(client, rows) -> dict[str, int]:
    from app import cache, db, matching, sync
    client.post("/api/resume", files={"file": ("cv.txt", CV, "text/plain")})
    client.put("/api/settings", json={"title_keywords": ["backend"]})
    with db.connect() as conn:
        for i, extra in enumerate(rows):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}", "title": "Backend Engineer",
                                  "location": "Pune", "description": DESC, "posted_at": _ago(1), **extra}, matching.profile())
        ids = {r["company"] + r["title"]: r["id"] for r in conn.execute("SELECT id, company, title FROM jobs")}
    cache.bump()
    return ids


def test_today_lists_what_needs_me(client):
    from app import db
    ids = _setup(client, [{}, {}, {}, {}, {"company": "C3", "title": "Backend Engineer II"}, {"salary": "INR 9000 monthly"}])
    client.put("/api/profile", json={"profile": {"current_ctc": "6 LPA"}})
    applied, saved, talk = ids["C0Backend Engineer"], ids["C1Backend Engineer"], ids["C2Backend Engineer"]
    client.patch(f"/api/jobs/{applied}", json={"status": "applied"})
    client.patch(f"/api/jobs/{saved}", json={"status": "saved"})
    soon = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    gone = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    client.post("/api/interviews", json={"job_id": talk, "round": "Technical 1", "at": soon})
    client.post("/api/interviews", json={"job_id": talk, "round": "HR", "at": gone, "with_whom": "Priya Nair, HR"})
    client.post("/api/referrals", json={"job_id": saved, "name": "Asha"})
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET status_updated = ? WHERE id = ?", (_ago(9), applied))
    from app import cache
    cache.bump()
    t = client.get("/api/today").json()
    assert [r["round"] for r in t["interviews"]] == ["Technical 1"] and [r["round"] for r in t["past_interviews"]] == ["HR"]
    assert [j["id"] for j in t["follow_ups"]] == [applied] and t["follow_ups_total"] == 1
    assert [j["id"] for j in t["saved"]] == [saved] and [r["name"] for r in t["asks"]] == ["Asha"]
    # one per company, nothing below my pay, nothing already on the Tracker
    assert [j["company"] for j in t["matches"]] == ["C3"]
    assert "description" not in t["matches"][0] and t["matches"][0]["auto_apply"] is False
    assert t["week"] == {"applied": 2, "goal": 10, "streak": 1} and t["visible"] == client.get("/api/stats").json()["visible"]
    # sending the nudge moves it a week on
    later = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    client.patch(f"/api/jobs/{applied}", json={"follow_up_on": later})
    assert client.get("/api/today").json()["follow_ups"] == []


def test_today_setup_tips_can_be_dismissed_but_problems_cannot(client):
    first = client.get("/api/today").json()
    assert [s["key"] for s in first["setup"]] == ["resume"] and first["sync"]["stale"] is True
    _setup(client, [])
    client.put("/api/profile", json={"profile": {"notice_period": "2"}})
    keys = lambda: [s["key"] for s in client.get("/api/today").json()["setup"]]  # noqa: E731
    assert keys() == ["notice_period", "details", "auto_sync", "alerts"]
    client.put("/api/settings", json={"setup_dismissed": ["alerts", "notice_period"], "auto_sync_hours": 6})
    assert keys() == ["notice_period", "details"]
    client.put("/api/profile", json={"profile": {"notice_period": "2 months"}})
    assert keys() == ["details"]


def test_today_is_cached_until_something_changes(client):
    _setup(client, [{}])
    first = client.get("/api/today")
    again = client.get("/api/today", headers={"if-none-match": first.headers["etag"]})
    assert again.status_code == 304
    client.put("/api/settings", json={"weekly_goal": 15})
    changed = client.get("/api/today", headers={"if-none-match": first.headers["etag"]})
    assert changed.status_code == 200 and changed.json()["week"]["goal"] == 15


def test_follow_up_and_thank_you_drafts(client):
    ids = _setup(client, [{}])
    job = ids["C0Backend Engineer"]
    client.patch(f"/api/jobs/{job}", json={"status": "applied"})
    client.patch(f"/api/jobs/{job}", json={"applied_at": "2026-12-05T10:00:00Z"})
    f = client.get(f"/api/jobs/{job}/message?kind=follow_up").json()
    assert "on 5 December" in f["message"] and "Kubernetes" not in f["message"] and len(f["note"]) <= 300
    assert f["message"].startswith("Hi there,") and f["message"].endswith("Jane Doe")
    r = client.post("/api/interviews", json={"job_id": job, "round": "Technical", "at": "2026-12-20T11:00",
                                              "with_whom": "Priya Nair, Engineering Manager"}).json()
    t = client.get(f"/api/jobs/{job}/message?kind=thank_you&round_id={r['id']}").json()
    assert t["message"].startswith("Hi Priya,") and "on 20 December" in t["message"] and "[One thing" in t["message"]
    assert client.get(f"/api/jobs/{job}/message?kind=other").status_code == 422


def test_drafts_only_claim_skills_i_have(client):
    ids = _setup(client, [{"description": "Kubernetes and Terraform, Kubernetes, Terraform, Kubernetes. Some Python. " * 8}])
    d = client.get(f"/api/jobs/{ids['C0Backend Engineer']}/drafts").json()
    text = d["cover_letter"]["draft"] + json.dumps(d["answers"])
    assert "Kubernetes" not in text and "Terraform" not in text and "Python" in text


def test_rewrite_keeps_brackets_names_and_flags_inventions(client, monkeypatch):
    import httpx
    from app import drafts
    ids = _setup(client, [{}])
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"response": "Here is the rewritten body:\n\nDear Sir,\n\nI cut costs by 45% with Kubernetes."
                                                     "\n\nI would like to talk.\n\nBest regards,\nBob"})
    monkeypatch.setattr(drafts, "TRANSPORT", httpx.MockTransport(handler))
    client.put("/api/settings", json={"llm": {"enabled": True}})
    text = "Dear C0 hiring team,\n\nI build Django services.\n\n[One line on why C0.]\n\nThank you for reading.\n\nBest regards,\nJane Doe"
    got = client.post("/api/drafts/polish", json={"job_id": ids["C0Backend Engineer"], "kind": "cover_letter", "text": text}).json()
    assert got["text"].split("\n\n") == ["Dear C0 hiring team,", "I cut costs by 45% with Kubernetes.",
                                          "[One line on why C0.]", "I would like to talk.", "Best regards,\nJane Doe"]
    assert any("45" in w for w in got["warnings"]) and any("Kubernetes" in w for w in got["warnings"])
    assert seen["options"]["num_ctx"] == 4096 and "[One line" not in seen["prompt"]


def test_rewrite_check_catches_made_up_projects(env):
    """What a 4B model really wrote on 2026-12-23 for a two-line follow-up."""
    from app import drafts
    out = "Specifically, I worked on the Phoenix project using Node.js. I also built the Voyager project."
    got = drafts.check_rewrite(out, "I have worked with Node.js.", "Node.js", {"title": "Engineer", "company": "Acme"})
    assert got == ["Names that are not in your draft or resume: Phoenix, Voyager"]


def test_weekly_backup_runs_once_a_week(env):
    import os
    from app import db
    first = db.weekly_backup()
    assert first and db.weekly_backup() is None
    os.utime(first, (0, 0))
    assert db.weekly_backup()


def test_auto_sync_picks_quick_full_or_nothing(env):
    from app import db, sync
    on = {"auto_sync_hours": 6, "auto_full_nightly": True}
    db.kv_set("last_sync", {"finished": _ago(0.5)})
    db.kv_set("last_full_sync", _ago(0.5))
    assert sync.auto_mode({}, 12) is None
    assert sync.auto_mode(on, 12) == "quick"
    db.kv_set("last_sync", {"finished": _ago(0.1)})
    assert sync.auto_mode(on, 12) is None and sync.auto_mode(on, 3) is None
    db.kv_set("last_full_sync", _ago(1))
    assert sync.auto_mode(on, 3) == "full"          # night, and the last full one is a day old
    db.kv_set("last_sync", {"finished": _ago(0.5)})
    db.kv_set("last_full_sync", _ago(4))
    assert sync.auto_mode(on, 12) == "full"         # slept through three nights
    db.kv_set("last_full_sync", _ago(0.5))
    assert sync.auto_mode({"auto_sync_hours": 6}, 12) == "full"


def test_best_sort_puts_jobs_already_applied_to_last(client):
    ids = _setup(client, [{"posted_at": _ago(1)}, {"posted_at": _ago(40)}])
    client.patch(f"/api/jobs/{ids['C0Backend Engineer']}", json={"status": "applied"})
    order = lambda sort: [j["company"] for j in client.get(f"/api/jobs?sort={sort}").json()["items"]]  # noqa: E731
    assert order("best") == ["C1", "C0"] and order("date") == ["C0", "C1"]


def test_a_round_can_wait_for_news(client):
    ids = _setup(client, [{}])
    gone = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    r = client.post("/api/interviews", json={"job_id": ids["C0Backend Engineer"], "round": "HR", "at": gone}).json()
    assert len(client.get("/api/today").json()["past_interviews"]) == 1
    assert client.patch(f"/api/interviews/{r['id']}", json={"outcome": "waiting"}).status_code == 200
    assert client.get("/api/today").json()["past_interviews"] == []
