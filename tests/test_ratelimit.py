"""Per-host pacing, shared pauses, retries, strikes, circuit breaker, freshness guard.

The autouse fake_clock fixture replaces time inside the limiter, so nothing here waits for real.
"""
import asyncio

import httpx
import pytest

from app import ratelimit


def run(coro):
    return asyncio.run(coro)


def test_requests_to_one_host_are_spaced(fake_clock):
    starts = []

    async def go():
        limiter = ratelimit.HostLimiter(concurrency=4, interval=0.35, jitter=0)

        async def one():
            async with limiter.slot():
                starts.append(fake_clock.now)
        await asyncio.gather(*(one() for _ in range(3)))
    run(go())
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(g >= 0.35 - 1e-9 for g in gaps), gaps


def test_429_pauses_every_task_for_the_host(fake_clock):
    from app.sync import get_json
    calls = []

    def handler(request):
        calls.append(fake_clock.now)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={"ok": True})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await asyncio.gather(*(get_json(client, f"https://api.lever.co/v0/postings/x{i}") for i in range(3)))
    out = run(go())
    assert all(o == {"ok": True} for o in out)
    assert all(t >= calls[0] + 7 for t in calls[1:])  # nobody fired during the pause


def test_retry_after_http_date():
    assert ratelimit.retry_after_seconds("Wed, 21 Oct 2015 07:28:00 GMT") == 0
    assert ratelimit.retry_after_seconds("12") == 12
    assert ratelimit.retry_after_seconds(None) is None


def test_503_then_200_and_404_once(fake_clock):
    from app.sync import get_json
    seen = {"a": 0, "b": 0}

    def handler(request):
        key = "a" if "a" in request.url.path else "b"
        seen[key] += 1
        if key == "a":
            return httpx.Response(503) if seen["a"] == 1 else httpx.Response(200, json=[1])
        return httpx.Response(404)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await get_json(client, "https://example.com/a") == [1]
            with pytest.raises(httpx.HTTPStatusError):
                await get_json(client, "https://example.com/b")
    run(go())
    assert seen == {"a": 2, "b": 1}


def test_transport_errors_retry(fake_clock):
    from app.sync import get_json
    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        if n["c"] < 3:
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={"ok": 1})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await get_json(client, "https://example.com/x")
    assert run(go()) == {"ok": 1}


def _sync(only, handler):
    from app import sync
    return asyncio.run(sync.run_sync(only, transport=httpx.MockTransport(handler), force=True))


def _greenhouse_companies(n, origin="discovered"):
    from app import discover
    return [discover.add_company("greenhouse", f"co{i}", f"Co {i}", origin)[0] for i in range(n)]


def test_throttled_company_gets_no_strike(env):
    from app import db
    from app.sources import ats
    _greenhouse_companies(1)
    _sync(["greenhouse"], lambda r: httpx.Response(429) if r.url.host == "boards-api.greenhouse.io"
          else httpx.Response(200, text="ats_vendor,company_name,board_slug\n"))
    with db.connect() as conn:
        assert conn.execute("SELECT fails, enabled FROM companies WHERE slug = 'co0'").fetchone()[:] == (0, 1)
    assert ats.GONE == (404, 410)


def test_five_rate_limited_in_a_row_pause_the_source_and_the_next_runs(env):
    from app import sync
    _greenhouse_companies(8)

    def handler(request):
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(429)
        if request.url.host == "remotive.com":
            return httpx.Response(200, json={"jobs": []})
        return httpx.Response(200, text="ats_vendor,company_name,board_slug\n")
    from app import db
    db.save_settings({"sources": {"greenhouse": True, "remotive": True}})
    state = _sync(["remotive", "greenhouse"], handler)
    by = {r["source"]: r for r in state["results"]}
    assert by["greenhouse"]["error"] == sync.PAUSED_MESSAGE
    assert by["remotive"]["error"] is None


def test_a_prove_you_are_human_page_is_a_no(env):
    """Workday since 2026-12: every career site answers 429 with a Cloudflare challenge."""
    from app import db, sync
    _greenhouse_companies(8)
    asked = []

    def handler(request):
        if request.url.host == "boards-api.greenhouse.io":
            asked.append(1)
            return httpx.Response(429, headers={"cf-mitigated": "challenge"}, text="Security Check")
        return httpx.Response(200, text="ats_vendor,company_name,board_slug\n")
    db.save_settings({"sources": {"greenhouse": True}})
    first = _sync(["greenhouse"], handler)["results"][0]
    assert first["error"] == sync.BLOCKED_MESSAGE and first["blocked"] is True
    assert len(asked) <= 8                       # never retried
    with db.connect() as conn:
        assert conn.execute("SELECT max(fails), min(enabled) FROM companies").fetchone()[:] == (0, 1)
    count = len(asked)
    again = asyncio.run(sync.run_sync(["greenhouse"], httpx.MockTransport(handler)))["results"][0]
    assert again["skipped"] is True and again["blocked"] is True and len(asked) == count


def test_source_failures_are_explained(env):
    from app import sync
    request = httpx.Request("GET", "https://x.test/")
    said = lambda code: sync.explain(httpx.HTTPStatusError("x", request=request, response=httpx.Response(code, request=request)))  # noqa: E731
    assert said(403) == sync.BLOCKED_MESSAGE and "moved" in said(404) and "HTTP 502" in said(502)
    assert "in time" in sync.explain(httpx.ReadTimeout("x")) and "reach" in sync.explain(httpx.ConnectError("x"))
    assert sync.explain(KeyError("jobs")) == "KeyError: 'jobs'"


def test_freshness_guard(env):
    from app import db, sync
    with db.connect() as conn:
        conn.execute("INSERT INTO sync_runs(source, started, finished, fetched, kept, new, error) "
                     "VALUES ('remotive', ?, ?, 1, 1, 1, NULL)", (sync._ago_iso(10), sync._ago_iso(10)))
    handler = lambda r: httpx.Response(200, json={"jobs": []})
    state = asyncio.run(sync.run_sync(["remotive"], transport=httpx.MockTransport(handler)))
    res = state["results"][0]
    assert res["skipped"] and res["error"].startswith("Checked 10 min ago")
    state = asyncio.run(sync.run_sync(["remotive"], transport=httpx.MockTransport(handler), force=True))
    assert not state["results"][0].get("skipped") and state["results"][0]["error"] is None


def test_pace_table():
    assert ratelimit.pace_for("api.lever.co") == ratelimit.Pace(3, 0.35)
    assert ratelimit.pace_for("acme.wd5.myworkdayjobs.com") == ratelimit.Pace(2, 0.40)
    assert ratelimit.pace_for("unknown.example") == ratelimit.DEFAULT


def test_google_without_jobs_is_not_asked_for_every_role(env, monkeypatch):
    import sys
    import types
    from app import db, ratelimit, sync
    asked = []
    monkeypatch.setitem(sys.modules, "jobspy", types.SimpleNamespace(scrape_jobs=lambda **kw: asked.append(kw["search_term"])))

    async def no_wait(seconds, check=None):
        return None
    monkeypatch.setattr(ratelimit, "pause", no_wait)
    settings = db.get_settings()
    db.save_settings({"roles": ["a", "b", "c", "d"], "jobspy": {**settings["jobspy"], "sites": ["google"]},
                      "sources": {"jobspy": True}})
    got = _sync(["jobspy"], lambda r: httpx.Response(404))["results"]
    assert [(r["source"], r["error"], r["blocked"]) for r in got] == [("google", sync.BLOCKED_MESSAGE, True)]
    assert asked == ["a", "b"]


@pytest.mark.parametrize("answer, roles, message", [
    ("response status code 429", ["a", "b"], "PAUSED_MESSAGE"),
    ("response status code 406 (recaptcha required)", ["a"], "BLOCKED_MESSAGE")])  # it wants a person: once a day
def test_a_site_that_quietly_refuses_is_left_alone(env, monkeypatch, answer, roles, message):
    """JobSpy 1.5 does not raise on a refusal: it returns the first page and notes the error on the side."""
    import sys
    import types
    from app import db, ratelimit, sync
    asked, waits = [], []

    class Frame(list):
        attrs = {"errors": {"naukri": answer}}

        def to_dict(self, kind):
            return list(self)

    def scrape(**kw):
        asked.append(kw)
        return Frame([{"title": "Backend Engineer", "job_url": f"https://n/{len(asked)}", "company": "Acme", "location": "Pune"}])
    monkeypatch.setitem(sys.modules, "jobspy", types.SimpleNamespace(scrape_jobs=scrape))

    async def no_wait(seconds, check=None):
        waits.append(seconds)
    monkeypatch.setattr(ratelimit, "pause", no_wait)
    settings = db.get_settings()
    db.save_settings({"roles": ["a", "b", "c", "d"], "jobspy": {**settings["jobspy"], "sites": ["naukri"]},
                      "sources": {"jobspy": True}})
    got = _sync(["jobspy"], lambda r: httpx.Response(404))["results"]
    assert [(r["source"], r["fetched"], r["error"]) for r in got] == [("naukri", len(roles), getattr(sync, message))]
    assert [k["search_term"] for k in asked] == roles and waits == [60] * (len(roles) - 1)
    assert not any(k["fetch_description"] for k in asked)  # never one request per Naukri job
    asked.clear()  # the next run starts with the next role
    _sync(["jobspy"], lambda r: httpx.Response(404))
    assert asked[0]["search_term"] == "b"


def test_a_half_read_source_says_so(env, monkeypatch):
    """One search worked, the rest failed: the jobs stay, and the run does not count as a full reading."""
    import sys
    import types
    from app import db, ratelimit
    asked = []

    class Frame(list):
        def to_dict(self, kind):
            return list(self)

    def scrape(**kw):
        asked.append(kw)
        frame = Frame([{"title": "Backend Engineer", "job_url": "https://n/1", "company": "Acme", "location": "Pune"}] if len(asked) == 1 else [])
        frame.attrs = {} if len(asked) == 1 else {"errors": {"indeed": "response status code 500"}}
        return frame
    monkeypatch.setitem(sys.modules, "jobspy", types.SimpleNamespace(scrape_jobs=scrape))

    async def no_wait(seconds, check=None):
        return None
    monkeypatch.setattr(ratelimit, "pause", no_wait)
    settings = db.get_settings()
    db.save_settings({"roles": ["a", "b", "c", "d"], "jobspy": {**settings["jobspy"], "sites": ["indeed"]}, "sources": {"jobspy": True}})
    got = _sync(["jobspy"], lambda r: httpx.Response(404))["results"]
    assert [(r["fetched"], r["error"]) for r in got] == [(1, "3 of 4 searches failed. Jobs from the others were added.")]


def test_old_raw_errors_become_plain_words(env):
    from app import db, sync
    raw = "HTTPStatusError: Client error '404 Not Found' for url 'https://x.test/api'\nFor more information check: y"
    with db.connect() as conn:
        conn.execute("INSERT INTO sync_runs(source, started, finished, fetched, kept, new, error) VALUES ('x', '', '', 0, 0, 0, ?)", (raw,))
        db._kv_put(conn, "last_sync", {"results": [{"source": "x", "error": raw.replace("404", "403")}, {"source": "y", "error": None}]})
        db._kv_put(conn, "settings", {})
        db._kv_put(conn, "schema_version", 9)
    assert db.migrate() == db.SCHEMA_VERSION
    with db.connect() as conn:
        assert "moved its job list" in conn.execute("SELECT error FROM sync_runs").fetchone()[0]
    last = db.kv_get("last_sync")["results"]
    assert [(r["error"], r["blocked"]) for r in last] == [(sync.BLOCKED_MESSAGE, True), (None, False)]
