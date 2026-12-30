"""When a job counts as closed, and when old closed jobs are deleted.

The rule: a job is closed only by evidence from this sync. Its source (and, for career pages, its
company) must have been read successfully and must no longer list it for 10+ days. A quick sync,
a failed source or a skipped one never closes anything; tracked jobs are never deleted.
One backstop: a full sync closes what no source has shown for 21 days (its site is off or refuses us).
"""
import asyncio
from datetime import datetime, timedelta, timezone

import httpx


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def store(conn, source, ext, title="Backend Engineer", company="Acme", last_seen_days=40, status=None):
    from app import matching, sync
    sync.store_job(conn, {"source": source, "external_id": ext, "company": company, "title": title,
                          "location": "Pune", "status": status}, matching.profile())
    conn.execute("UPDATE jobs SET last_seen = ?, first_seen = ? WHERE uid = ?",
                 (ago(last_seen_days), ago(last_seen_days + 1), f"{source}:{ext}"))


def closed(conn, uid):
    row = conn.execute("SELECT closed_at, closed_reason FROM jobs WHERE uid = ?", (uid,)).fetchone()
    return row["closed_reason"] if row and row["closed_at"] else None


def test_only_sources_that_ran_fine_close_jobs(env):
    from app import db, sync
    with db.connect() as conn:
        # different companies, or de-duplication would merge them into one job
        store(conn, "linkedin", "1", company="L1")                     # LinkedIn ran fine: old job closes
        store(conn, "naukri", "2", company="N2")                       # Naukri failed: nothing closes
        store(conn, "remotive", "3", company="R3")                     # skipped by the freshness guard
        store(conn, "linkedin", "4", company="L4", last_seen_days=3)   # seen 3 days ago: still open
        store(conn, "manual", "5", company="M5")                       # added by hand: never closed
    started = sync._iso(datetime.now(timezone.utc))
    results = [{"source": "linkedin", "error": None}, {"source": "naukri", "error": "HTTP 429"},
               {"source": "remotive", "error": "Checked 5 min ago.", "skipped": True}]
    assert sync.mark_unseen(started, results) == 1
    with db.connect() as conn:
        assert closed(conn, "linkedin:1") == "unseen"
        assert closed(conn, "naukri:2") is None
        assert closed(conn, "remotive:3") is None
        assert closed(conn, "linkedin:4") is None
        assert closed(conn, "manual:5") is None


def test_career_pages_close_only_for_companies_read_this_sync(env):
    """A quick sync reads seed and top-payer companies only: the rest must stay open."""
    from app import db, discover, sync
    started = sync._iso(datetime.now(timezone.utc) - timedelta(minutes=5))
    read = discover.add_company("workday", "acme.wd1.myworkdayjobs.com/Careers", "Acme", "seed")[0]
    discover.add_company("workday", "beta.wd1.myworkdayjobs.com/Jobs", "Beta", "directory")
    with db.connect() as conn:
        conn.execute("UPDATE companies SET last_ok = ? WHERE id = ?", (db.now(), read))
        store(conn, "workday", "acme.wd1.myworkdayjobs.com/Careers:R1", company="Acme")
        store(conn, "workday", "beta.wd1.myworkdayjobs.com/Jobs:R2", company="Beta")
    assert sync.mark_unseen(started, [{"source": "workday", "error": None}]) == 1
    with db.connect() as conn:
        assert closed(conn, "workday:acme.wd1.myworkdayjobs.com/Careers:R1") == "unseen"
        assert closed(conn, "workday:beta.wd1.myworkdayjobs.com/Jobs:R2") is None


def test_seen_again_reopens(env):
    from app import db, matching, sync
    with db.connect() as conn:
        store(conn, "linkedin", "9")
    sync.mark_unseen(sync._iso(datetime.now(timezone.utc)), [{"source": "linkedin", "error": None}])
    with db.connect() as conn:
        assert closed(conn, "linkedin:9") == "unseen"
        sync.store_job(conn, {"source": "linkedin", "external_id": "9", "company": "Acme",
                              "title": "Backend Engineer", "location": "Pune"}, matching.profile())
        assert closed(conn, "linkedin:9") is None


def test_old_closed_untracked_jobs_are_deleted(env):
    from app import db, sync
    with db.connect() as conn:
        for i, status in enumerate(["new", "hidden", "saved", "applied", "rejected"]):
            store(conn, "linkedin", f"old{i}", company=f"C{i}", status=None if status == "new" else status)
        store(conn, "linkedin", "recent", company="R")
        conn.execute("UPDATE jobs SET closed_at = ?, closed_reason = 'unseen' WHERE uid != 'linkedin:recent'", (ago(61),))
        conn.execute("UPDATE jobs SET closed_at = ?, closed_reason = 'unseen' WHERE uid = 'linkedin:recent'", (ago(5),))
    assert sync.delete_old_closed() == 2  # the new and the hidden one closed 61 days ago
    with db.connect() as conn:
        left = {r[0] for r in conn.execute("SELECT status FROM jobs")}
    assert left == {"saved", "applied", "rejected", "new"}  # tracked kept; the recently closed one too


def test_quick_sync_after_two_months_keeps_unchecked_jobs(env):
    """Away two months, then a quick sync."""
    from app import db, discover, sync
    discover.add_company("greenhouse", "acme", "Acme", "directory")  # not part of a quick sync
    with db.connect() as conn:
        store(conn, "greenhouse", "acme:1", company="Acme", last_seen_days=60)
        store(conn, "remotive", "77", company="Remote Co", last_seen_days=60)

    def handler(request):
        if request.url.host == "remotive.com":
            return httpx.Response(200, json={"jobs": []})  # Remotive no longer lists job 77
        return httpx.Response(200, text="ats_vendor,company_name,board_slug\n")
    db.save_settings({"sources": {"greenhouse": True, "remotive": True}})
    state = asyncio.run(sync.run_sync(["remotive", "greenhouse"], transport=httpx.MockTransport(handler),
                                      force=True, mode="quick"))
    assert {r["source"]: r["error"] for r in state["results"]} == {"remotive": None, "greenhouse": None}
    with db.connect() as conn:
        assert closed(conn, "remotive:77") == "unseen"       # its source ran and no longer lists it
        assert closed(conn, "greenhouse:acme:1") is None     # Acme's board was not read: still open
    assert (db.kv_get("last_sync") or {})["closed"] == 1


def test_full_sync_closes_what_no_source_could_confirm_for_weeks(env):
    from app import db, sync
    with db.connect() as conn:
        store(conn, "adzuna", "1", company="Off", last_seen_days=30)       # its source is switched off
        store(conn, "workday", "t:1", company="Refused", last_seen_days=30)
        store(conn, "adzuna", "2", company="Lately", last_seen_days=15)
        store(conn, "manual", "3", company="Mine", last_seen_days=90)      # I added it by hand

    def run(status: int, mode: str) -> set[str]:
        db.save_settings({"sources": {k: k == "remotive" for k in db.get_settings()["sources"]}})
        asyncio.run(sync.run_sync(transport=httpx.MockTransport(
            lambda r: httpx.Response(status, json={"jobs": []})), force=True, mode=mode))
        with db.connect() as conn:
            return {r["company"] for r in conn.execute("SELECT company FROM jobs WHERE closed_at IS NOT NULL")}
    assert run(200, "quick") == set()
    assert run(404, "full") == set()  # nothing could be read, no judgement
    assert run(200, "full") == {"Off", "Refused"}


def test_api_shows_reason(client):
    from app import db, sync
    with db.connect() as conn:
        store(conn, "linkedin", "a", company="A")
        store(conn, "linkedin", "b", company="B", last_seen_days=1)
        conn.execute("UPDATE jobs SET closed_at = ?, closed_reason = 'removed' WHERE uid = 'linkedin:b'", (db.now(),))
    sync.mark_unseen(sync._iso(datetime.now(timezone.utc)), [{"source": "linkedin", "error": None}])
    from app import cache
    cache.bump()
    assert client.get("/api/jobs").json()["total"] == 0  # both hidden by default
    items = {j["company"]: j for j in client.get("/api/jobs?closed=true").json()["items"]}
    assert items["A"]["closed"] and not items["A"]["removed"]   # "Probably closed"
    assert items["B"]["closed"] and items["B"]["removed"]       # "Posting removed"
