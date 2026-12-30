"""Data version, memo, ETag/304 and version bumps on every write."""
import asyncio

import httpx


def _seed(n=3):
    from app import db, matching, sync
    with db.connect() as conn:
        for i in range(n):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}",
                                  "title": "Backend Engineer", "location": "Pune", "description": "Python"},
                           matching.profile())
    from app import cache
    cache.bump()  # a sync bumps after storing; this seed writes directly


def test_second_identical_list_makes_no_sql(client, monkeypatch):
    from app import cache, db
    _seed()
    cache.bump()
    client.get("/api/jobs")
    calls = {"n": 0}
    real = db.connect

    def counting():
        calls["n"] += 1
        return real()
    monkeypatch.setattr(db, "connect", counting)
    client.get("/api/jobs")
    client.get("/api/stats")
    assert calls["n"] == 1  # stats was cold, the list was not
    client.get("/api/stats")
    assert calls["n"] == 1


def test_etag_304_and_change_after_patch(client):
    _seed()
    first = client.get("/api/jobs")
    etag = first.headers["etag"]
    assert first.headers["cache-control"] == "private, no-cache"
    again = client.get("/api/jobs", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    job_id = first.json()["items"][0]["id"]
    r = client.patch(f"/api/jobs/{job_id}", json={"status": "saved"})
    assert r.headers["x-data-version"]
    after = client.get("/api/jobs", headers={"If-None-Match": etag})
    assert after.status_code == 200 and after.headers["etag"] != etag
    assert next(j for j in after.json()["items"] if j["id"] == job_id)["status"] == "saved"


def test_sync_end_bumps_and_status_reports_version(client):
    from app import cache, sync
    before = cache.version()
    asyncio.run(sync.run_sync(["remotive"], transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"jobs": []})), force=True))
    assert cache.version() != before
    assert client.get("/api/sync/status").json()["data_version"] == cache.version()


def test_every_mutating_route_bumps(client):
    from app import cache
    _seed(1)
    job_id = client.get("/api/jobs").json()["items"][0]["id"]
    routes = [
        ("patch", f"/api/jobs/{job_id}", {"json": {"notes": "x"}}),
        ("post", "/api/jobs", {"json": {"title": "Backend Engineer", "company": "Z", "status": "saved"}}),
        ("put", "/api/settings", {"json": {"show_senior": True}}),
        ("put", "/api/resume", {"json": {"years": 3}}),
        ("post", "/api/companies", {"json": {"url": "https://jobs.lever.co/acme"}}),
        ("put", "/api/profile", {"json": {"profile": {"full_name": "Jane Doe"}}}),
    ]
    for method, url, kwargs in routes:
        before = cache.version()
        r = getattr(client, method)(url, **kwargs)
        assert r.status_code < 400, (url, r.text)
        assert cache.version() != before, url
        assert r.headers.get("x-data-version") == cache.version(), url
    company = client.get("/api/companies?origin=user").json()["items"][0]["id"]
    before = cache.version()
    client.delete(f"/api/companies/{company}")
    assert cache.version() != before


def test_static_assets_cached_for_a_year(client, monkeypatch, tmp_path):
    from app import main
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "main-AB12CD34.js").write_text("x")
    (tmp_path / "favicon.ico").write_bytes(b"x")
    monkeypatch.setattr(main, "DIST", tmp_path)
    assert "immutable" in client.get("/main-AB12CD34.js").headers["cache-control"]
    assert client.get("/favicon.ico").headers["cache-control"] == "public, max-age=3600"
    assert client.get("/jobs").headers["cache-control"] == "no-cache"


def test_kv_reads_come_from_memory(env, monkeypatch):
    from app import db
    db.kv_set("thing", {"a": 1})
    calls = {"n": 0}
    real = db.connect
    monkeypatch.setattr(db, "connect", lambda: (calls.__setitem__("n", calls["n"] + 1), real())[1])
    value = db.kv_get("thing")
    value["a"] = 2  # a caller changing its copy must not change the store
    assert db.kv_get("thing") == {"a": 1} and calls["n"] == 0


def test_liveness_check(client, monkeypatch):
    import httpx
    from app import db, main, matching, sync
    with db.connect() as conn:
        sync.store_job(conn, {"source": "greenhouse", "external_id": "acme:42", "company": "Acme", "title": "Backend Engineer",
                              "url": "https://boards.greenhouse.io/acme/jobs/42"}, matching.profile())
        sync.store_job(conn, {"source": "x", "external_id": "p1", "company": "Beta", "title": "Backend Engineer",
                              "url": "https://beta.example/jobs/12345"}, matching.profile())
        ids = {r["uid"]: r["id"] for r in conn.execute("SELECT id, uid FROM jobs")}

    def handler(request):
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(404)
        return httpx.Response(200, text="<h1>Sorry, this position has been filled.</h1>")

    real = main.check_open
    monkeypatch.setattr(main, "check_open", lambda job: real(job, transport=httpx.MockTransport(handler)))
    gone = client.post(f"/api/jobs/{ids['greenhouse:acme:42']}/check").json()
    assert gone["open"] is False and "404" in gone["reason"] and gone["job"]["removed"] is True
    filled = client.post(f"/api/jobs/{ids['x:p1']}/check").json()
    assert filled["open"] is False and "closed" in filled["reason"]

    monkeypatch.setattr(main, "check_open", lambda job: real(job, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text="<h1>Backend Engineer</h1><button>Apply</button>"))))
    again = client.post(f"/api/jobs/{ids['x:p1']}/check").json()
    assert again["open"] is True and again["job"]["removed"] is False
    blocked = (lambda r: httpx.Response(403))
    monkeypatch.setattr(main, "check_open", lambda job: real(job, transport=httpx.MockTransport(blocked)))
    unknown = client.post(f"/api/jobs/{ids['x:p1']}/check").json()
    assert unknown["open"] is None and unknown["job"]["removed"] is False  # blocked is not closed
