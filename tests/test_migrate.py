"""Schema v2: migration runner, backups, derive() and the store/recompute paths built on it."""
import json
import sqlite3

from app import db, matching, sync

V1_JOBS = """
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, dedup_key TEXT, source TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
    remote INTEGER NOT NULL DEFAULT 0, url TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
    salary TEXT, posted_at TEXT, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    score REAL NOT NULL DEFAULT 0, matched TEXT NOT NULL DEFAULT '[]', missing TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'new', notes TEXT NOT NULL DEFAULT '', applied_at TEXT, status_updated TEXT
);
CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

PROFILE = {"skills": ["Python", "Django", "PostgreSQL"], "years": 2.0, "keywords": ["backend"],
           "exclude": [], "max_over": 1.0, "fx": {}, "top_payers": set()}


def _old_database(path):
    conn = sqlite3.connect(path / "jobhub.db")
    conn.executescript(V1_JOBS)
    conn.execute("INSERT INTO jobs(uid, source, company, title, first_seen, last_seen, status, notes) "
                 "VALUES ('x:1', 'x', 'Acme', 'Backend Engineer', 'now', 'now', 'applied', 'called them')")
    settings = {"roles": ["backend engineer", "AI Engineer", "generative AI engineer"],
                "title_keywords": ["backend", "AI", "generative ai", "aiops"]}
    resume = {"skills": ["Python"], "roles": ["AI engineer", "backend engineer"],
              "title_keywords": ["ai", "python"]}
    conn.executemany("INSERT INTO kv VALUES (?, ?)",
                     [("settings", json.dumps(settings)), ("resume", json.dumps(resume))])
    conn.commit()
    conn.close()


def _columns(conn, table="jobs"):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_old_database_migrates_once_with_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    _old_database(tmp_path)
    db.init()

    conn = sqlite3.connect(tmp_path / "jobhub.db")
    assert {"exp_min", "fit", "region", "salary_inr_max", "top_payer"} <= _columns(conn)
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"jobs_facets", "jobs_list", "jobs_seen"} <= indexes
    row = conn.execute("SELECT status, notes, fit, region FROM jobs").fetchone()
    assert row == ("applied", "called them", "unknown", "unknown")  # tracker data untouched
    conn.close()

    assert db.kv_get("schema_version") == db.SCHEMA_VERSION
    assert db.kv_get("needs_recompute") is True
    settings = db.kv_get("settings")
    assert settings["roles"] == ["backend engineer"]
    assert settings["title_keywords"] == ["backend", "aiops"]
    assert db.kv_get("resume")["roles"] == ["backend engineer"]
    assert db.kv_get("resume")["title_keywords"] == ["python"]

    backups = list((tmp_path / "backups").glob("jobhub-v1-*.db"))
    assert len(backups) == 1
    copy = sqlite3.connect(backups[0])
    assert "fit" not in _columns(copy)  # taken before the migration
    assert json.loads(copy.execute("SELECT value FROM kv WHERE key='settings'").fetchone()[0])["roles"][1] == "AI Engineer"
    copy.close()

    db.init()  # second start: nothing to do
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_fresh_database_is_stamped_without_work(env):
    assert db.kv_get("schema_version") == db.SCHEMA_VERSION
    assert not db.kv_get("needs_recompute")
    assert not (env / "backups").exists()


def test_backup_keeps_three_newest(env):
    import os
    import time
    for i in range(5):  # same second, so the freshly written copy must never be the one pruned
        path = db.backup(f"t{i}")
        os.utime(path, (time.time() + i, time.time() + i))
        assert path.is_file()
    names = sorted(p.name.split("-")[1] for p in (env / "backups").glob("*.db"))
    assert names == ["t2", "t3", "t4"]


def test_maintenance_recomputes_and_clears_flag(env):
    with db.connect() as conn:
        sync.store_job(conn, {"source": "x", "external_id": "1", "company": "Acme",
                              "title": "Backend Engineer", "description": "Python"}, PROFILE)
        conn.execute("UPDATE jobs SET score = 0, fit = 'bogus'")
    db.kv_set("needs_recompute", True)
    out = sync.maintenance()
    assert out["recomputed"] == 1
    assert db.kv_get("needs_recompute") is False
    with db.connect() as conn:
        score, fit = conn.execute("SELECT score, fit FROM jobs").fetchone()
    assert score > 0 and fit == "unknown"


def test_derive_returns_every_column_and_is_pure():
    d = matching.derive({"title": "Backend Engineer", "description": "Python, Django"}, PROFILE)
    assert tuple(d) == matching.DERIVED_COLUMNS
    assert sorted(d["matched"]) == ["Django", "Python"] and d["fit"] == "unknown"
    assert matching.derive({"title": "Backend Engineer", "description": "Python, Django"}, PROFILE) == d


def test_fit_from_structured_years():
    def fit(exp_min, exp_max=None):
        return matching.derive({"title": "Backend Engineer", "exp_min": exp_min, "exp_max": exp_max},
                               PROFILE)["fit"]
    assert fit(2) == "good"           # "2+ years" with 2 years is a full fit, not a stretch
    assert fit(2, 5) == "good"        # only the low bound decides
    assert fit(0, 2) == "good"
    assert fit(3) == "stretch"
    assert fit(3.5) == "over"
    assert fit(8, 12) == "over"
    assert matching.derive({"title": "x", "exp_min": 9}, {**PROFILE, "years": None})["fit"] == "unknown"


def test_top_payer_flag():
    p = {**PROFILE, "top_payers": matching.top_payer_names(["Rippling", "Razorpay"])}
    assert matching.derive({"title": "x", "company": "rippling"}, p)["top_payer"] == 1
    assert matching.derive({"title": "x", "company": "Acme"}, p)["top_payer"] == 0
    assert matching.derive({"title": "x", "company": "Razorpay Software Private Limited"}, p)["top_payer"] == 1


def _row(conn, uid):
    return conn.execute("SELECT * FROM jobs WHERE uid = ?", (uid,)).fetchone()


def test_known_uid_is_rederived_when_it_brings_more(env):
    base = {"source": "instahyre", "external_id": "7", "company": "Jio", "title": "SDE 3",
            "location": "Bangalore", "description": "Skills: Python"}
    with db.connect() as conn:
        assert sync.store_job(conn, base, PROFILE)
        before = _row(conn, "instahyre:7")
        # SDE 3 reads as senior from the title: 5 years implied until the board says more
        assert (before["level"], before["exp_min"], before["exp_source"], before["fit"]) == ("senior", 5, "title", "over")

        # same copy again: only last_seen moves
        assert not sync.store_job(conn, base, PROFILE)
        assert _row(conn, "instahyre:7")["description"] == "Skills: Python"

        # detail page fetched: longer text plus structured years
        full = "Skills: Python\n" + "Build backend services in Python and Django. " * 3
        assert not sync.store_job(conn, {**base, "description": full, "exp_min": 8, "exp_max": 12,
                                         "posted_at": "2026-11-01"}, PROFILE)
        after = _row(conn, "instahyre:7")
        assert after["description"] == full.strip()
        assert (after["exp_min"], after["exp_max"], after["exp_source"], after["fit"]) == (8, 12, "source", "over")
        assert after["posted_at"] == "2026-11-01"
        assert after["matched"] != before["matched"]

        # a later bare copy must not wipe the structured years
        assert not sync.store_job(conn, base, PROFILE)
        assert _row(conn, "instahyre:7")["exp_source"] == "source"


def test_structured_salary_survives_merge_and_recompute(env):
    job = {"source": "himalayas", "external_id": "g1", "company": "Acme", "title": "Backend Engineer",
           "description": "Python", "salary_min": 100000, "salary_max": 150000,
           "salary_currency": "USD", "salary_period": "year", "exp_min": 2}
    db.kv_set("resume", {"skills": ["Python"], "years": 2.0})
    with db.connect() as conn:
        sync.store_job(conn, job, PROFILE)
    matching.recompute_all()
    with db.connect() as conn:
        row = _row(conn, "himalayas:g1")
    assert (row["salary_min"], row["salary_currency"], row["exp_min"], row["exp_source"], row["fit"]) == \
        (100000, "USD", 2, "source", "good")


def test_recompute_batches(env, monkeypatch):
    monkeypatch.setattr(matching, "RECOMPUTE_BATCH", 2)
    with db.connect() as conn:
        for i in range(5):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}",
                                  "title": "Backend Engineer", "description": "Python"}, PROFILE)
    assert matching.recompute_all() == 5
    assert matching.rescore_all is matching.recompute_all


def test_database_moves_into_db_dir_once(tmp_path, monkeypatch):
    data, vol = tmp_path / "data", tmp_path / "vol"
    data.mkdir()
    monkeypatch.setattr(db, "DATA_DIR", data)
    monkeypatch.setattr(db, "DB_DIR", None)
    db.kv_clear()
    db.init()
    db.kv_set("resume", {"years": 2.0})
    monkeypatch.setattr(db, "DB_DIR", vol)
    db.kv_clear()
    db.init()
    assert (vol / "jobhub.db").is_file() and not (data / "jobhub.db").exists()
    assert list(data.glob("jobhub.db.moved-*"))  # the original is kept, renamed
    assert db.kv_get("resume") == {"years": 2.0}
    db.init()  # second start: nothing to move
    assert len(list(data.glob("jobhub.db.moved-*"))) == 1
