"""Sources and the end-to-end flow against recorded-shape responses. No live network."""
import asyncio
import json
import sqlite3

import httpx

RESUME = b"""Jane Doe
jane@example.com | +91 98765 43210
SUMMARY
Backend developer building APIs.
WORK EXPERIENCE
Acme - Software Engineer
Mar 2022 - Present
Built services with Python, Django, FastAPI, PostgreSQL, Docker and Angular.
EDUCATION
Some University
Aug 2017 - Jul 2021
SKILLS
Python, Django, FastAPI, PostgreSQL, Docker, Angular, TypeScript
"""

DIRECTORY = ("ats_vendor,company_name,board_slug,last_crawled\n"
             "greenhouse,Acme,acme,2026-07-12\ngreenhouse,Dead Co,deadco,2026-07-12\n"
             "lever,Globex,globex,2026-07-12\nashby,Initech,initech,2026-07-12\n")

GH_JOBS = [
    {"id": 1, "title": "Backend Engineer", "location": {"name": "Bengaluru, India"},
     "absolute_url": "https://boards.greenhouse.io/acme/jobs/1", "first_published": "2026-11-01T10:00:00-04:00"},
    {"id": 2, "title": "Account Executive", "location": {"name": "Pune"}, "absolute_url": "https://x/2"},
    {"id": 3, "title": "Backend Engineer", "location": {"name": "Indianapolis, Indiana"}, "absolute_url": "https://x/3"},
]
GH_CONTENT = "&lt;p&gt;Python, Django &amp;amp; PostgreSQL.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;2+ years of experience&lt;/li&gt;&lt;/ul&gt;"


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "datahub.io":
        return httpx.Response(200, text=DIRECTORY)
    if host == "boards-api.greenhouse.io":
        if "/acme/" not in path:
            return httpx.Response(404, json={"status": 404})
        jobs = [dict(j) for j in GH_JOBS]
        if request.url.params.get("content") == "true":
            for j in jobs:
                j["content"] = GH_CONTENT
        return httpx.Response(200, json={"jobs": jobs, "meta": {"total": len(jobs)}})
    if host == "api.lever.co":
        return httpx.Response(200, json=[{
            "id": "l1", "text": "Senior Full Stack Developer", "workplaceType": "remote",
            "categories": {"location": "Remote", "allLocations": ["Remote"]},
            "descriptionPlain": "Node.js and Angular", "additionalPlain": "", "createdAt": 1790000000000,
            "lists": [{"text": "You have", "content": "<li>Docker</li>"}],
            "hostedUrl": "https://jobs.lever.co/globex/l1"}])
    if host == "api.ashbyhq.com":
        return httpx.Response(200, json={"jobs": [
            {"id": "a1", "title": "Python Developer", "location": "Hyderabad", "secondaryLocations": [],
             "isRemote": False, "isListed": True, "descriptionPlain": "Python FastAPI Docker Kafka",
             "jobUrl": "https://jobs.ashbyhq.com/initech/a1", "publishedAt": "2026-11-01T00:00:00Z"},
            {"id": "a2", "title": "Python Developer", "location": "Pune", "isListed": False}]})
    if host == "acme.wd1.myworkdayjobs.com":
        if request.method == "POST":
            body = json.loads(request.content)
            assert body["limit"] == 20
            return httpx.Response(200, json={
                "total": 1,
                "facets": [{"facetParameter": "locationCountry", "values": [{"descriptor": "India", "id": "IN1"}]}],
                "jobPostings": [{"title": "Software Engineer", "externalPath": "/job/Pune/Software-Engineer_R1",
                                 "locationsText": "2 Locations", "postedOn": "Posted Today"}]})
        return httpx.Response(200, json={"jobPostingInfo": {
            "title": "Software Engineer", "location": "Pune", "country": {"descriptor": "India"},
            "jobDescription": "<p>Java and <b>Python</b></p>", "startDate": "2026-11-01",
            "externalUrl": "https://acme.wd1.myworkdayjobs.com/Careers/job/Pune/Software-Engineer_R1"}})
    if host == "api.smartrecruiters.com":
        if path.endswith("/postings"):
            return httpx.Response(200, json={"totalFound": 1, "content": [{
                "id": "77", "name": "Backend Developer", "company": {"name": "Bosch Group"},
                "releasedDate": "2026-11-10T00:00:00.000Z",
                "location": {"city": "pune", "country": "in", "remote": False, "fullLocation": "pune, , India"}}]})
        return httpx.Response(200, json={
            "postingUrl": "https://jobs.smartrecruiters.com/Bosch/77",
            "jobAd": {"sections": {"jobDescription": {"title": "Job Description", "text": "<p>Python and SQL</p>"}}}})
    if host == "remotive.com":
        return httpx.Response(200, json={"jobs": [{
            "id": 9, "url": "https://remotive.com/j/9", "title": "Backend Engineer (Python)",
            "company_name": "Remote Co", "candidate_required_location": "Worldwide",
            "description": "<p>Django</p>", "publication_date": "2026-11-09T00:00:00", "salary": ""}]})
    return httpx.Response(503, text="down")  # every other source is broken on purpose


def run_sync(only=None):
    from app import sync
    return asyncio.run(sync.run_sync(only, transport=httpx.MockTransport(handler)))


def add_company(ats, slug, name, origin="user"):
    from app import discover
    return discover.add_company(ats, slug, name, origin)[0]


def test_end_to_end(client, monkeypatch):
    from datetime import date

    from app import db, resume

    class Day(date):  # "Mar 2022 - Present" must stay 2.0 years whatever today is
        @classmethod
        def today(cls):
            return cls(2024, 3, 15)
    monkeypatch.setattr(resume, "date", Day)

    # 1. upload the resume
    r = client.post("/api/resume", files={"file": ("resume.txt", RESUME, "text/plain")})
    assert r.status_code == 200, r.text
    res = r.json()
    assert {"Python", "Django", "FastAPI", "PostgreSQL", "Docker", "Angular"} <= set(res["skills"])
    assert res["years"] == 2.0 and res["name"] == "Jane Doe"
    assert "backend developer" in res["roles"] and "backend" in res["title_keywords"]

    # 2. sync against mocks
    client.put("/api/settings", json={"sources": {"jobspy": False}})
    add_company("workday", "acme.wd1.myworkdayjobs.com/Careers", "Acme Corp")
    add_company("smartrecruiters", "Bosch", "Bosch Group")
    state = run_sync()
    results = {r["source"]: r for r in state["results"]}
    assert state["running"] is False
    assert results["greenhouse"]["new"] == 1 and results["greenhouse"]["error"] is None
    assert results["lever"]["new"] == 1 and results["ashby"]["new"] == 1
    assert results["workday"]["new"] == 1 and results["smartrecruiters"]["new"] == 1
    assert results["remotive"]["new"] == 1
    assert results["remoteok"]["error"] and results["mercor"]["error"]      # isolated failures
    assert "adzuna" not in results                                         # off by default

    # 3. query
    jobs = client.get("/api/jobs").json()
    titles = {(j["company"], j["title"]) for j in jobs["items"]}
    assert ("Acme", "Backend Engineer") in titles
    assert ("Initech", "Python Developer") in titles
    assert ("Acme Corp", "Software Engineer") in titles
    assert ("Bosch Group", "Backend Developer") in titles
    assert not any("Senior" in t for _, t in titles)                        # hidden by default
    assert jobs["total"] == 5 and all(j["is_new"] for j in jobs["items"])
    # the senior title implies 5 years: also above my experience, so both toggles bring it back
    assert client.get("/api/jobs?senior=true").json()["total"] == 5
    both = client.get("/api/jobs?senior=true&over=true").json()
    assert both["total"] == 6
    lead = next(j for j in both["items"] if "Senior" in j["title"])
    assert (lead["fit"], lead["exp_min"], lead["exp_source"], lead["level"]) == ("over", 5, "title", "senior")
    assert [j["title"] for j in client.get("/api/jobs?q=django+postgres").json()["items"]][0] == "Backend Engineer"
    assert client.get("/api/jobs?source=ashby").json()["total"] == 1
    assert client.get("/api/jobs?remote=true").json()["total"] == 1

    top = jobs["items"][0]
    assert top["title"] == "Backend Engineer" and top["company"] == "Acme" and top["score"] > 70
    detail = client.get(f"/api/jobs/{top['id']}").json()
    assert detail["description"].startswith("Python, Django & PostgreSQL.")
    assert "<" not in detail["description"]
    assert detail["matched"] == ["Django", "PostgreSQL", "Python"] and detail["auto_apply"] is True
    ashby_job = next(j for j in jobs["items"] if j["company"] == "Initech")
    assert client.get(f"/api/jobs/{ashby_job['id']}").json()["missing"] == ["Kafka"]

    # 4. dead board is counted, and disabled on the third miss
    with db.connect() as conn:
        assert conn.execute("SELECT fails, enabled FROM companies WHERE slug = 'deadco'").fetchone()[:] == (1, 1)
    run_sync(["greenhouse"])
    state = run_sync(["greenhouse"])
    assert state["results"][0]["new"] == 0                                  # nothing is stored twice
    with db.connect() as conn:
        assert conn.execute("SELECT fails, enabled FROM companies WHERE slug = 'deadco'").fetchone()[:] == (3, 0)
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 6

    # 5. track it
    r = client.patch(f"/api/jobs/{top['id']}", json={"status": "applied", "notes": "Referred by Sam"})
    assert r.json()["status"] == "applied" and r.json()["applied_at"]
    assert client.patch(f"/api/jobs/{top['id']}", json={"status": "interview"}).json()["status"] == "interview"
    assert client.patch(f"/api/jobs/{top['id']}", json={"status": "nope"}).status_code == 422
    stats = client.get("/api/stats").json()
    assert stats["by_status"]["interview"] == 1 and stats["applied_this_week"] == 1 and stats["streak"] == 1
    assert stats["name"] == "Jane"
    csv_text = client.get("/api/export.csv").text
    assert "interview,Acme,Backend Engineer" in csv_text and "Referred by Sam" in csv_text

    # 6. editing the resume re-scores
    r = client.put("/api/resume", json={"skills": ["Cooking"], "years": 2})
    assert r.json()["rescored"] == 6
    assert client.get(f"/api/jobs/{top['id']}").json()["score"] < 60


def test_dedup_prefers_employer_link_and_keeps_status(env):
    from app import db, matching, sync

    conn = sqlite3.connect(db.db_path())
    conn.row_factory = sqlite3.Row
    profile = matching.profile()
    base = {"company": "Acme Technologies Pvt Ltd", "title": "Back-end Engineer", "location": "Bangalore, India"}
    assert sync.store_job(conn, {**base, "source": "linkedin", "external_id": "li1",
                                 "url": "https://linkedin.com/jobs/view/1", "description": "short"}, profile)
    conn.execute("UPDATE jobs SET status = 'saved', notes = 'mine'")
    conn.commit()
    assert not sync.store_job(conn, {"company": "Acme", "title": "Backend Engineer", "location": "Bengaluru",
                                     "source": "greenhouse", "external_id": "acme:1",
                                     "url": "https://boards.greenhouse.io/acme/jobs/1",
                                     "description": "A much longer description mentioning Python and Django " * 3},
                              profile)
    assert not sync.store_job(conn, {**base, "source": "remotive", "external_id": "r1",
                                     "url": "https://remotive.com/1"}, profile)
    rows = conn.execute("SELECT * FROM jobs").fetchall()
    conn.close()
    assert len(rows) == 1
    row = rows[0]
    assert row["source"] == "greenhouse" and "greenhouse.io" in row["url"]
    assert row["status"] == "saved" and row["notes"] == "mine"
    assert "Django" in row["description"]


def test_remote_job_listed_per_city_is_kept_once(env):
    from app import db, matching, sync

    conn = sqlite3.connect(db.db_path())
    conn.row_factory = sqlite3.Row
    profile = matching.profile()
    for i, city in enumerate(["Copenhagen", "Munich", "Paris"]):
        sync.store_job(conn, {"source": "ashby", "external_id": f"a{i}", "company": "Air Apps",
                              "title": "Backend Engineer", "location": city, "remote": True}, profile)
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    # rows stored under an older key are merged by the clean-up pass, tracked ones are never dropped
    conn.execute("INSERT INTO jobs(uid, dedup_key, source, company, title, location, remote, status, first_seen, last_seen) "
                 "VALUES ('ashby:old', 'old', 'ashby', 'Air Apps', 'Backend Engineer', 'Rome', 1, 'new', 'x', 'x'), "
                 "('ashby:mine', 'old2', 'ashby', 'Air Apps', 'Backend Engineer', 'Oslo', 1, 'applied', 'x', 'x')")
    conn.commit()
    conn.close()
    assert sync.compact() == 2
    with db.connect() as c:
        assert [r["status"] for r in c.execute("SELECT status FROM jobs")] == ["applied"]


def test_discovery_from_job_links(env):
    from app import db, discover, matching, sync

    conn = sqlite3.connect(db.db_path())
    conn.row_factory = sqlite3.Row
    profile = matching.profile()
    sync.store_job(conn, {"source": "indeed", "external_id": "1", "company": "Big Co", "title": "SDE",
                          "location": "Pune", "url": "https://in.indeed.com/viewjob?jk=1",
                          "url_direct": "https://bigco.wd3.myworkdayjobs.com/en-US/External/job/Pune/SDE_R1"}, profile)
    sync.store_job(conn, {"source": "linkedin", "external_id": "2", "company": "Small Co", "title": "SDE",
                          "location": "Pune", "url": "https://jobs.lever.co/smallco/abc"}, profile)
    conn.close()
    assert discover.harvest() == 2
    assert discover.harvest() == 0
    with db.connect() as conn:
        rows = {(r["ats"], r["slug"], r["origin"], r["name"]) for r in conn.execute("SELECT * FROM companies")}
    assert ("workday", "bigco.wd3.myworkdayjobs.com/External", "discovered", "Big Co") in rows
    assert ("lever", "smallco", "discovered", "Small Co") in rows


def test_stop_and_companies_api(client):
    r = client.post("/api/companies", json={"url": "https://jobs.lever.co/spotify/123"})
    assert r.status_code == 200 and r.json()["ats"] == "lever" and r.json()["created"] is True
    assert client.post("/api/companies", json={"url": "https://example.com/careers"}).status_code == 422
    listed = client.get("/api/companies?origin=user").json()
    assert listed["total"] == 1 and listed["items"][0]["slug"] == "spotify"
    assert client.delete(f"/api/companies/{r.json()['id']}").json()["ok"]
    assert client.get("/api/companies").json()["total"] == 0
    assert client.post("/api/sync/stop").json()["running"] is False


def test_manual_job_and_capture(client):
    from app.sources import capture

    page = """<html><head><title>x</title><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"JobPosting","title":"AI Engineer",
     "hiringOrganization":{"@type":"Organization","name":"Wellfound Co"},
     "jobLocation":{"@type":"Place","address":{"addressLocality":"Pune","addressCountry":"IN"}},
     "description":"&lt;p&gt;LLMs and Python&lt;/p&gt;","datePosted":"2026-11-01"}</script></head></html>"""
    job = capture.parse_page("https://wellfound.com/jobs/1", page)
    assert job["found"] and job["title"] == "AI Engineer" and job["company"] == "Wellfound Co"
    assert job["location"] == "Pune, IN" and job["description"] == "LLMs and Python"
    fallback = capture.parse_page("https://www.hirist.tech/j/1", "<title>Backend Dev at X</title>")
    assert not fallback["found"] and fallback["title"] == "Backend Dev at X"

    r = client.post("/api/jobs", json={**{k: job[k] for k in ("title", "company", "location", "url", "description")},
                                       "status": "applied"})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["source"] == "manual" and saved["status"] == "applied" and saved["applied_at"]
    assert client.get("/api/jobs?status=applied").json()["total"] == 1
    assert client.post("/api/jobs", json={"title": "x", "url": "javascript:alert(1)"}).status_code == 422


def test_resume_errors(client):
    r = client.post("/api/resume", files={"file": ("resume.png", b"x" * 200, "image/png")})
    assert r.status_code == 422 and "PDF, DOCX or TXT" in r.json()["detail"]
    r = client.post("/api/resume", files={"file": ("resume.txt", b"too short", "text/plain")})
    assert r.status_code == 422


def _store(conn, profile, source, eid, company, title, location, remote=False, url=""):
    from app import sync
    return sync.store_job(conn, {"source": source, "external_id": eid, "company": company, "title": title,
                                 "location": location, "remote": remote, "url": url}, profile)


def test_same_job_with_a_vaguer_place_is_kept_once(env):
    """Real pairs from 2026-11-12: one posting, places written differently by each board."""
    from app import db, matching

    conn = sqlite3.connect(db.db_path())
    conn.row_factory = sqlite3.Row
    profile = matching.profile()
    assert _store(conn, profile, "linkedin", "1", "ClearGrid", "Backend Engineer", "India")
    assert not _store(conn, profile, "rocketship", "2", "ClearGrid", "Backend Engineer", "Remote (India)", True)
    assert _store(conn, profile, "workday", "3", "Q2ebanking", "Intermediate Software Engineer", "Bangalore, India")
    assert not _store(conn, profile, "indeed", "4", "Q2ebanking", "Intermediate Software Engineer", "KA, India")
    assert _store(conn, profile, "linkedin", "5", "Infosys", "Python Developer", "Bengaluru East, Karnataka, India")
    assert not _store(conn, profile, "instahyre", "6", "Infosys", "Python Developer", "Bangalore,Noida,Pune, India")
    # the same employer link under another company spelling
    link = "https://boards.greenhouse.io/abnormalsecurity/jobs/7"
    assert _store(conn, profile, "greenhouse", "7", "Abnormal", "Software Engineer I - Backend", "Bangalore, India", url=link)
    assert not _store(conn, profile, "freehire", "8", "Abnormal Security", "Software Engineer I - Backend",
                      "Hybrid - Bangalore, India", url=link)
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 4
    conn.close()


def test_different_cities_stay_separate_jobs(env):
    from app import db, matching

    conn = sqlite3.connect(db.db_path())
    conn.row_factory = sqlite3.Row
    profile = matching.profile()
    assert _store(conn, profile, "workday", "1", "Morningstar", "Software Engineer", "Mumbai, India")
    assert _store(conn, profile, "workday", "2", "Morningstar", "Software Engineer", "New Delhi, India")
    assert _store(conn, profile, "indeed", "3", "Ford Motor Company", "Software Engineer", "KA, India")
    assert _store(conn, profile, "adzuna", "4", "Ford Motor Company", "Software Engineer", "Chennai, Tamil Nadu, India")
    assert _store(conn, profile, "greenhouse", "5", "Acme", "Backend Engineer", "Pune, India")
    assert _store(conn, profile, "lever", "6", "Acme", "Backend Engineer", "Bengaluru, India")
    # a board's own two postings, one vague and one in a city, are not merged across the board
    assert _store(conn, profile, "greenhouse", "7", "Beta", "Backend Engineer", "India")
    assert _store(conn, profile, "greenhouse", "8", "Beta", "Backend Engineer", "Hyderabad, India")
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 8
    conn.close()


def test_compact_merges_stored_cross_source_duplicates(env):
    from app import db, sync

    with db.connect() as conn:
        conn.execute(
            "INSERT INTO jobs(uid, dedup_key, source, company, title, location, remote, url, status, first_seen, last_seen) VALUES "
            "('linkedin:1', 'a', 'linkedin', 'Proofpoint', 'Backend Golang Developer', 'Bengaluru, Karnataka, India', 0, 'l1', 'new', 'x', 'x'), "
            "('himalayas:2', 'b', 'himalayas', 'Proofpoint', 'Backend Golang Developer', 'Remote (India)', 1, 'h2', 'new', 'x', 'x'), "
            "('hirist:3', 'c', 'hirist', 'Level AI', 'Senior Backend Engineer', 'Noida, India', 0, 'h3', 'applied', 'x', 'x'), "
            "('rocketship:4', 'd', 'rocketship', 'Level AI', 'Senior Backend Engineer', 'Remote (India)', 1, 'r4', 'new', 'x', 'x'), "
            "('ashby:5', 'e', 'ashby', 'Secfix', 'Backend Engineer - GTM Engineering (Fresh Grad)', 'Remote - India', 1, 'https://jobs.ashbyhq.com/secfix/5', 'new', 'x', 'x'), "
            "('rocketship:6', 'f', 'rocketship', 'Secfix', 'Backend Engineer - Fresh Grad', 'Remote (India)', 1, 'https://jobs.ashbyhq.com/secfix/5', 'new', 'x', 'x'), "
            "('linkedin:7', 'g', 'linkedin', 'Acme', 'Backend Engineer', 'Pune, India', 0, 'l7', 'new', 'x', 'x'), "
            "('indeed:8', 'h', 'indeed', 'Acme', 'Backend Engineer', 'India', 0, 'i8', 'new', 'x', 'x'), "
            "('lever:9', 'i', 'lever', 'Acme', 'Backend Engineer', 'Bengaluru, India', 0, 'v9', 'new', 'x', 'x')")
    assert sync.compact() == 4
    with db.connect() as conn:
        left = {r["uid"] for r in conn.execute("SELECT uid FROM jobs")}
    assert {"hirist:3", "ashby:5"} <= left  # the applied row and the employer's own link stay
    assert len([u for u in left if u.startswith(("linkedin:1", "himalayas:2"))]) == 1
    # "India" joins one of the two Acme cities, never both: Pune and Bengaluru stay apart
    assert {"linkedin:7", "lever:9"} <= left and "indeed:8" not in left


def test_same_link_or_city_abroad_is_one_job(env):
    from app import db, matching

    conn = sqlite3.connect(db.db_path())
    conn.row_factory = sqlite3.Row
    profile = matching.profile()
    link = "https://jobs.smartrecruiters.com/FusionConsulting/744000160860839-ai-full-stack-developer"
    assert _store(conn, profile, "smartrecruiters", "a", "fusionconsulting", "AI / Full-Stack Developer", "Remote (apac)", True, link)
    assert not _store(conn, profile, "smartrecruiters", "b", "Fusion Consulting", "AI, Full-Stack Developer", "Remote (India)", True, link)
    # Ashby flags the Tokyo role remote, Japan Dev lists it on site: still one posting
    assert _store(conn, profile, "japandev", "c", "Wayve AI", "Data Engineer, Application Software", "Tokyo, Japan")
    assert not _store(conn, profile, "ashby", "d", "Wayve AI", "Data Engineer, Application Software", "Tokyo, Japan", True)
    assert _store(conn, profile, "ashby", "e", "Wayve AI", "Application Software Engineer", "Leonberg, Germany", True)
    assert _store(conn, profile, "japandev", "f", "Wayve AI", "Application Software Engineer", "Tokyo, Japan")
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 4
    conn.close()


def test_trying_one_source_again_keeps_the_rest_of_the_last_sync(env):
    """Its line is replaced; "new since the last sync" and the auto-sync clock stay where they were."""
    from app import db, sync
    board = {"up": False}

    def handler(request):
        if request.url.host == "remotive.com":
            return httpx.Response(200, json={"jobs": [{
                "id": 1, "title": "Backend Engineer", "company_name": "Acme", "candidate_required_location": "Worldwide",
                "url": "https://remotive.com/1", "description": "Python", "publication_date": "2026-12-20T00:00:00"}]}
                if board["up"] else {"jobs": []}) if board["up"] else httpx.Response(404)
        if request.url.host == "remoteok.com":
            return httpx.Response(200, json=[])
        return httpx.Response(404)
    db.save_settings({"sources": {"remotive": True, "remoteok": True}, "title_keywords": ["backend"], "locations": ["Remote"]})
    asyncio.run(sync.run_sync(["remotive", "remoteok"], httpx.MockTransport(handler), force=True))
    first = db.kv_get("last_sync")
    assert [bool(r["error"]) for r in first["results"] if r["source"] == "remotive"] == [True]
    board["up"] = True
    asyncio.run(sync.run_sync(["remotive"], httpx.MockTransport(handler), force=True))
    again = db.kv_get("last_sync")
    assert [r["source"] for r in again["results"]] == [r["source"] for r in first["results"]]
    line = next(r for r in again["results"] if r["source"] == "remotive")
    assert line["error"] is None and line["new"] == 1 and again["new"] == first["new"] + 1
    assert (again["started"], again["finished"]) == (first["started"], first["finished"])
