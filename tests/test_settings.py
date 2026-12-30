def test_schema_created(client):
    from app import db

    with db.connect() as conn:
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"jobs", "jobs_fts", "companies", "kv", "sync_runs", "applications"} <= names


def test_fts_triggers_follow_jobs(client):
    from app import db

    with db.connect() as conn:
        conn.execute(
            "INSERT INTO jobs(uid, source, company, title, description, first_seen, last_seen) "
            "VALUES ('t:1', 't', 'Acme', 'Backend Engineer', 'python and django', 'x', 'x')"
        )
        hit = "SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH ?"
        assert conn.execute(hit, ("django",)).fetchone()[0] == 1
        conn.execute("UPDATE jobs SET description = 'golang' WHERE uid = 't:1'")
        assert conn.execute(hit, ("django",)).fetchone()[0] == 0
        assert conn.execute(hit, ("golang",)).fetchone()[0] == 1
        conn.execute("DELETE FROM jobs")
        assert conn.execute(hit, ("golang",)).fetchone()[0] == 0


def test_defaults(client):
    s = client.get("/api/settings").json()
    assert s["locations"] == ["India", "Remote"]
    assert "backend developer" in s["roles"]
    assert s["sources"]["adzuna"] is False
    assert s["apply"]["dry_run"] is True


def test_save_and_reload(client):
    r = client.put("/api/settings", json={
        "locations": ["  Remote ", "remote", "Germany", ""],
        "sources": {"lever": False},
        "jobspy": {"results_wanted": 20},
    })
    assert r.status_code == 200
    s = client.get("/api/settings").json()
    assert s["locations"] == ["Remote", "Germany"]
    assert s["sources"]["lever"] is False
    assert s["sources"]["greenhouse"] is True       # untouched keys survive
    assert s["jobspy"]["results_wanted"] == 20
    assert s["jobspy"]["hours_old"] == 168
    assert "backend developer" in s["roles"]


def test_rejects_bad_input(client):
    assert client.put("/api/settings", json={"sources": {"nope": True}}).status_code == 422
    assert client.put("/api/settings", json={"auto_sync_hours": -1}).status_code == 422


def test_unknown_api_route_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_v2_settings_round_trip(client):
    body = {"experience": {"max_over": 2, "show_over": True}, "exclude_title_keywords": [" ml ", "ML", "ai trainer"],
            "show_restricted_remote": True, "relocation": False, "top_payers": ["Stripe"],
            "muted_companies": ["Spam Staffing"], "auto_full_nightly": True,
            "filter_presets": [{"name": "Bangalore backend", "filters": {"q": "backend", "location": "Bangalore"}}]}
    got = client.put("/api/settings", json=body).json()
    assert got["experience"] == {"max_over": 2, "show_over": True}
    assert got["exclude_title_keywords"] == ["ml", "ai trainer"]
    assert got["relocation"] is False and got["top_payers"] == ["Stripe"] and got["auto_full_nightly"] is True
    assert got["filter_presets"][0]["name"] == "Bangalore backend"
    assert client.put("/api/settings", json={"experience": {"max_over": 11}}).status_code == 422
    assert client.get("/api/settings").json()["muted_companies"] == ["Spam Staffing"]


def test_defaults_have_no_ai_roles(env):
    from app import db
    s = db.DEFAULT_SETTINGS
    assert not {r for r in s["roles"] if "ai" in r.lower().split()}
    assert not {"ai", "generative ai"} & set(s["title_keywords"])
    assert "Stripe" in s["top_payers"] and "ml" in s["exclude_title_keywords"]


def test_prune_removes_only_untracked_excluded_rows(client):
    from app import db, matching, sync
    with db.connect() as conn:
        for i, (title, status) in enumerate([("AI Trainer - Marathi", "new"), ("Machine Learning Engineer", "saved"),
                                             ("Backend Engineer", "new"), ("Backend Engineer", "hidden")]):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}", "title": title,
                                  "status": status if status != "new" else None}, matching.profile())
    assert sync.prune() == 1
    with db.connect() as conn:
        left = sorted(r[0] for r in conn.execute("SELECT title FROM jobs"))
    assert left == ["Backend Engineer", "Backend Engineer", "Machine Learning Engineer"]
    # muting a company removes its untracked rows too
    client.put("/api/settings", json={"muted_companies": ["C2"]})
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM jobs WHERE company = 'C2'").fetchone()[0] == 0


def test_resume_reupload_keeps_ai_roles_out(client):
    text = b"Jane\nWORK EXPERIENCE\nAcme - Full Stack Engineer\nJan 2024 - Present\nSKILLS\nPython, Django, Angular, LLMs, OpenAI API, Gemini"
    r = client.post("/api/resume", files={"file": ("cv.txt", text, "text/plain")}).json()
    assert not [x for x in r["roles"] if "ai" in x.lower().split()]
    assert "ai" not in r["title_keywords"] and "LLMs" in r["skills"]


def test_undoing_applied_does_not_count(client):
    from app import db, matching, sync
    with db.connect() as conn:
        sync.store_job(conn, {"source": "x", "external_id": "1", "company": "Acme", "title": "Backend Engineer"},
                       matching.profile())
        job_id = conn.execute("SELECT id FROM jobs").fetchone()[0]
    assert client.patch(f"/api/jobs/{job_id}", json={"status": "applied"}).json()["applied_at"]
    assert client.get("/api/stats").json()["applied_this_week"] == 1
    undone = client.patch(f"/api/jobs/{job_id}", json={"status": "new"}).json()
    assert undone["applied_at"] is None
    stats = client.get("/api/stats").json()
    assert stats["applied_this_week"] == 0 and stats["streak"] == 0
    # a rejection keeps the date: I did apply
    client.patch(f"/api/jobs/{job_id}", json={"status": "applied"})
    assert client.patch(f"/api/jobs/{job_id}", json={"status": "rejected"}).json()["applied_at"]
    assert client.get("/api/stats").json()["applied_this_week"] == 1


def test_stamps_never_step_back_with_the_clock(monkeypatch):
    """Docker's clock on Windows jumps back a few seconds; a real correction is still followed."""
    from datetime import datetime, timedelta, timezone
    from app import db
    start = datetime(2026, 12, 23, 10, 0, 30, tzinfo=timezone.utc)
    at = iter([start, start - timedelta(seconds=11), start + timedelta(seconds=2), start - timedelta(hours=3)])
    monkeypatch.setattr(db, "_last_now", start - timedelta(days=1))
    monkeypatch.setattr(db, "_wall", lambda: next(at))
    assert [db.now()[11:19] for _ in range(4)] == ["10:00:30", "10:00:30", "10:00:32", "07:00:30"]
