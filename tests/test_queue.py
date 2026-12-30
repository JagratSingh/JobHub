"""The apply queue and the Side income screen."""
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

CV = (b"Jane Doe\nWORK EXPERIENCE\nAcme - Full Stack Engineer\nJan 2024 - Present\n"
      b"\xe2\x80\xa2 Built Django services that handle payments for every customer of the platform.\n"
      b"SKILLS\nPython, Django, PostgreSQL, Docker, Redis")
DESC = "We use Python, Django, PostgreSQL, Docker, Redis and Kubernetes every day. " * 8 + "2+ years of experience."


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fill(client, rows) -> dict[str, int]:
    from app import cache, db, matching, sync
    client.post("/api/resume", files={"file": ("cv.txt", CV, "text/plain")})
    client.put("/api/settings", json={"title_keywords": ["backend"]})
    with db.connect() as conn:
        for i, extra in enumerate(rows):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}", "title": "Backend Engineer",
                                  "location": "Pune", "description": DESC, "posted_at": _ago(1), **extra}, matching.profile())
        ids = {r["company"]: r["id"] for r in conn.execute("SELECT id, company FROM jobs ORDER BY id DESC")}
    cache.bump()
    return ids


def _queue(client) -> dict:
    return client.get("/api/queue").json()


def _names(q: dict) -> list[str]:
    return [i["job"]["company"] for i in q["items"]]


def test_queue_needs_a_resume(client):
    q = _queue(client)
    assert q["has_resume"] is False and q["items"] == []


def test_queue_is_ten_jobs_one_per_company_and_stays_put(client):
    ids = _fill(client, [{} for _ in range(14)] + [{"company": "C3", "title": "Backend Engineer II"},
                                                   {"company": "Parts", "job_type": "Part Time"}])
    first = _queue(client)
    assert len(first["items"]) == 10 and first["left"] == 10 and first["done"] == 0 and first["can_add"]
    assert len(set(_names(first))) == 10 and "Parts" not in _names(first)
    assert "description" not in first["items"][0]["job"]
    # a better job that arrives later waits for tomorrow, and an applied one stays on the list as done
    _fill(client, [{"external_id": "late", "company": "Late", "posted_at": _ago(0)}])
    client.patch(f"/api/jobs/{first['items'][0]['job']['id']}", json={"status": "applied"})
    after = _queue(client)
    assert _names(after) == _names(first) and after["done"] == 1 and after["left"] == 9
    assert ids  # the stored jobs


def test_queue_replaces_what_i_skip_or_hide(client):
    _fill(client, [{} for _ in range(13)])
    first = _names(_queue(client))
    items = {i["job"]["company"]: i["job"]["id"] for i in _queue(client)["items"]}
    after = client.post("/api/queue/skip", json={"job_id": items[first[0]]}).json()
    assert first[0] not in _names(after) and len(after["items"]) == 10
    client.patch(f"/api/jobs/{items[first[1]]}", json={"status": "hidden"})
    after = _names(_queue(client))
    assert first[1] not in after and len(after) == 10
    back = client.post("/api/queue/skip", json={"job_id": items[first[0]], "undo": True}).json()
    assert _names(back)[0] == first[0]
    more = client.post("/api/queue/more").json()
    assert more["size"] == 15 and len(more["items"]) == 12  # 13 jobs, one hidden
    assert more["can_add"] is False


def test_queue_starts_again_the_next_day(client, monkeypatch):
    from app import apply_queue, cache
    ids = _fill(client, [{} for _ in range(3)])
    client.patch(f"/api/jobs/{ids['C0']}", json={"status": "applied"})
    client.post("/api/queue/skip", json={"job_id": ids["C1"]})
    assert _names(_queue(client)) == ["C2"]
    monkeypatch.setattr(apply_queue, "today", lambda: "2099-01-01")
    cache.bump()
    assert sorted(_names(_queue(client))) == ["C1", "C2"]  # skipped is back, applied is gone


def test_queue_puts_saved_first_and_leaves_out_low_pay_and_companies_i_applied_to(client):
    ids = _fill(client, [{}, {}, {"salary": "INR 9000 monthly"}, {}, {"company": "C3", "title": "Backend Engineer II"}])
    client.put("/api/profile", json={"profile": {"current_ctc": "6 LPA"}})
    client.patch(f"/api/jobs/{ids['C1']}", json={"status": "saved"})
    from app import db
    with db.connect() as conn:
        other = conn.execute("SELECT id FROM jobs WHERE title LIKE '%II'").fetchone()["id"]
    client.patch(f"/api/jobs/{other}", json={"status": "applied"})
    assert _names(_queue(client)) == ["C1", "C0"]


def test_queue_puts_the_jobs_i_want_first(client):
    """Same match, same day: good payers and no move come first, beginners' jobs and low offers last."""
    _fill(client, [
        {"company": "Plain"}, {"company": "Home", "location": "Chennai"}, {"company": "Postman"},
        {"company": "Cheap", "salary": "INR 800000 - 1000000 yearly"}, {"company": "Fresh", "title": "Fresher Backend Engineer"},
        {"company": "Stack", "title": "Backend Engineer Java"}])
    client.put("/api/settings", json={"top_payers": ["Postman"]})
    client.put("/api/profile", json={"profile": {"current_ctc": "6 LPA", "expected_ctc": "12 LPA", "city": "Chennai"}})
    from app import cache, matching
    matching.recompute_all()
    cache.bump()
    names = _names(_queue(client))
    assert names[:3] == ["Postman", "Home", "Plain"] and set(names[3:]) == {"Stack", "Cheap", "Fresh"}
    # I would move anywhere: my own city is worth nothing extra, the first found wins the tie
    client.put("/api/profile", json={"profile": {"willing_to_relocate": "Yes"}})
    from app import apply_queue, db
    db.kv_set(apply_queue.KEY, {})
    cache.bump()
    assert _names(_queue(client))[:3] == ["Postman", "Plain", "Home"]


def test_forms_get_no_reserved_place(client):
    """A form saves minutes, which is worth a few points once it is really sent, not a much weaker job."""
    form = {"url": "https://jobs.lever.co/c1/00000000-0000-0000-0000-000000000001"}
    _fill(client, [{} for _ in range(10)] + [{**form, "company": "OldForm", "posted_at": _ago(40)}, {**form, "company": "NewForm",
          "url": "https://jobs.lever.co/c2/00000000-0000-0000-0000-000000000002"}])
    from app import apply_queue, cache, db
    client.put("/api/settings", json={"apply": {"dry_run": True}})
    assert _names(_queue(client))[0] != "NewForm" and "OldForm" not in _names(_queue(client))
    client.put("/api/settings", json={"apply": {"dry_run": False}})
    db.kv_set(apply_queue.KEY, {})
    cache.bump()
    assert _names(_queue(client))[0] == "NewForm" and "OldForm" not in _names(_queue(client))


def test_asking_for_a_referral_holds_the_job_for_two_days(client, monkeypatch):
    from app import apply_queue, cache, db
    ids = _fill(client, [{}, {}])
    assert _queue(client)["left"] == 2
    r = client.post("/api/referrals", json={"job_id": ids["C0"], "name": "Asha", "status": "asked"}).json()
    q = _queue(client)
    held = next(i for i in q["items"] if i["job"]["id"] == ids["C0"])
    assert held["step"] == "waiting" and held["apply_on"] == (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    assert (q["left"], q["waiting"]) == (1, 1)
    # tomorrow it is not picked again; once two days have passed it comes first
    monkeypatch.setattr(apply_queue, "today", lambda: "2099-01-01")
    cache.bump()
    assert _names(_queue(client)) == ["C1"]
    with db.connect() as conn:
        conn.execute("UPDATE referrals SET asked_at = ? WHERE id = ?", (_ago(2.1), r["id"]))
    monkeypatch.setattr(apply_queue, "today", lambda: "2099-01-02")
    cache.bump()
    assert _names(_queue(client)) == ["C0", "C1"]
    # an answer ends the wait at once
    client.patch(f"/api/referrals/{r['id']}", json={"status": "referred"})
    assert _queue(client)["items"][0]["step"] == "todo"


def test_one_posting_under_two_company_names_is_listed_once(client):
    words = ("travel booking platform engineers build reliable services using python django postgresql docker redis "
             "deploy kubernetes clusters monitor latency improve search pricing checkout payments customers agents ")
    text = words * 6 + "2+ years of experience."
    other = ("hospital records scheduling clinics nurses patients insurance claims audit privacy python django docker "
             "postgresql redis reporting exports integrations mobile backend maintain upgrade document mentor review ") * 6
    _fill(client, [{"company": "Flight Co", "location": "Noida", "description": text},
                   {"company": "Product and Technology", "location": "Noida, Uttar Pradesh", "description": text + " Apply today."},
                   {"company": "Clinic Co", "location": "Noida", "description": other + "2+ years of experience."}])
    names = _names(_queue(client))
    assert len(names) == 2 and "Clinic Co" in names  # same title, another job: stays


@pytest.mark.parametrize("name, short", [
    ("Acme Software Solutions Private Limited", "Acme"), ("Tata Consultancy Services", "Tata Consultancy"),
    ("Technologies", "Technologies"), ("Globex, Inc.", "Globex"), ("Acme", "Acme")])
def test_short_company(name, short):
    from app import referrals
    assert referrals.short_company(name) == short


def test_people_links_are_searches_for_this_company(client):
    ids = _fill(client, [{"company": "Globex & Co"}])
    client.put("/api/profile", json={"profile": {"current_company": "Acme", "college": "State University, Pune"}})
    links = client.get(f"/api/referrals/people?job_id={ids['Globex & Co']}").json()
    assert [x["relation"] for x in links] == ["friend", "colleague", "alumni", "cold", "recruiter"]
    assert all(x["url"].startswith("https://www.linkedin.com/search/results/people/?keywords=Globex%20%26%20Co") for x in links)
    assert links[2]["url"].endswith("State%20University") and "network=" in links[0]["url"]


# ---------- side income ----------

@pytest.mark.parametrize("text, expected", [
    ("About 20-25 hours per week", (20, 25)), ("40 hours a week", (40, 40)), ("10+ hrs/week", (10, 10)),
    ("Less than 30 hrs/week", (1, 30)), ("More than 30 hrs/week", (30, 40)), ("20 hours weekly", (20, 20)),
    ("80 hours per month", (18, 18)), ("40 h/week, exclusive", (40, 40)), ("Total Hours: 20/week", (20, 20)),
    ("40 work hours per week", (40, 40)), ("30h per week", (30, 30)), ("24/7 support", None), ("respond within 24 hours", None), ("", None),
])
def test_weekly_hours(text, expected):
    from app import side
    assert side.hours_a_week(text) == expected


def test_side_lists_remote_contract_work_with_monthly_pay(client):
    _fill(client, [
        {"company": "Hourly", "job_type": "Contractor", "remote": True, "location": "Remote (Worldwide)",
         "salary_min": 20, "salary_max": 20, "salary_currency": "USD", "salary_period": "hour"},
        {"company": "Heavy", "job_type": "Contractor", "remote": True, "location": "Remote (Worldwide)",
         "description": DESC + " This is 40 hours per week."},
        {"company": "Few", "job_type": "Part Time", "remote": True, "location": "Remote (India)",
         "description": DESC + " About 20 hours per week."},
        {"company": "Office", "job_type": "Contractor"},
        {"company": "Staff", "job_type": "Full Time", "remote": True, "location": "Remote (Worldwide)"}])
    s = client.get("/api/side").json()
    by = {i["job"]["company"]: i for i in s["items"]}
    assert set(by) == {"Hourly", "Heavy", "Few"} and s["hours"] == 25 and s["with_pay"] == 1
    assert _order(s)[0] == "Few" and _order(s)[-1] == "Heavy"
    assert by["Heavy"]["full_time"] and by["Few"]["hours"] == [20, 20] and by["Few"]["monthly"] is None
    from app import money
    expected = 20 * money.current_rates()["USD"] * 25 * 52 / 12
    assert abs(by["Hourly"]["monthly"]["low"] - expected) <= 500 and by["Hourly"]["monthly"]["label"].startswith("₹")
    client.put("/api/settings", json={"side_hours": 10})
    ten = {i["job"]["company"]: i for i in client.get("/api/side").json()["items"]}
    assert abs(ten["Hourly"]["monthly"]["low"] - expected * 0.4) <= 500


def _order(s: dict) -> list[str]:
    return [i["job"]["company"] for i in s["items"]]


POSTING = """Django developer for a booking API

We need someone to add PostgreSQL search to a Django booking API and deploy it on AWS Lambda.
Less than 30 hrs/week
$15.00-$30.00
Hourly
"""


def test_proposal_uses_only_what_my_resume_says(client):
    _fill(client, [])
    p = client.post("/api/side/proposal", json={"text": POSTING}).json()
    assert p["title"] == "Django developer for a booking API"
    assert {"Django", "PostgreSQL"} <= set(p["matched"]) and "AWS" in p["missing"]
    text = p["proposal"]
    assert "Django" in text and "AWS" not in text and "about 25 hours a week" in text
    assert "I built Django services that handle payments" in text and text.endswith("Jane")
    assert text.count("[") == 2  # what only I can write
    assert p["rate"]["kind"] == "hourly" and p["rate"]["shown"] == "$15.00-$30.00" and p["rate"]["monthly"]["low"] > 100_000
    assert p["hours"] == [1, 30] and p["full_time"] is False
    fixed = client.post("/api/side/proposal", json={"text": POSTING.replace("Hourly", "Fixed-price").replace("$15.00-$30.00", "$500")}).json()
    assert fixed["rate"]["kind"] == "fixed" and fixed["rate"]["inr"].startswith("₹")
    assert client.post("/api/side/proposal", json={"text": "too short"}).status_code == 422


def test_proposal_leads_with_real_skills_not_basics(client):
    from app import db
    _fill(client, [])
    db.kv_set("resume", {**db.kv_get("resume"), "skills": ["HTML", "CSS", "Git", "Django", "PostgreSQL"]})
    p = client.post("/api/side/proposal", json={"text": "Backend work\n\nHTML, CSS, HTML, CSS and Git. Some Django and PostgreSQL too."}).json()
    assert "needs Django, PostgreSQL and " in p["proposal"] or "needs PostgreSQL, Django and " in p["proposal"]


def test_proposal_for_a_job_in_the_list_stores_nothing(client):
    from app import cache
    ids = _fill(client, [{"job_type": "Contractor", "remote": True, "location": "Remote"}])
    before = cache.version()
    p = client.post("/api/side/proposal", json={"job_id": ids["C0"]}).json()
    assert p["title"] == "Backend Engineer" and p["rate"] is None and "Kubernetes" in p["missing"]
    assert "Kubernetes" not in p["proposal"] and cache.version() == before
    assert client.post("/api/side/proposal", json={"job_id": 9999}).status_code == 404


# ---------- the Naukri experience filter ----------

def test_naukri_is_asked_for_my_years_only(monkeypatch):
    from app.sources import jobspy_src

    class Naukri:
        def _search_params(self):
            return {"keyword": "python"}
    module = types.ModuleType("jobspy.naukri")
    module.Naukri = Naukri
    monkeypatch.setitem(sys.modules, "jobspy", types.ModuleType("jobspy"))
    monkeypatch.setitem(sys.modules, "jobspy.naukri", module)
    assert jobspy_src.naukri_experience(2.1) and Naukri()._search_params() == {"keyword": "python", "experience": 2}
    assert jobspy_src.naukri_experience(3) and Naukri()._search_params() == {"keyword": "python", "experience": 3}
    assert jobspy_src.naukri_experience(None) is False and Naukri()._search_params() == {"keyword": "python"}
    assert jobspy_src.naukri_text() is False  # no such method: JobSpy changed shape
    del module.Naukri  # JobSpy changed shape: carry on without the filter
    assert jobspy_src.naukri_experience(2) is False


# ---------- reading Naukri and LinkedIn gently ----------

def _jobspy(monkeypatch, site: str, cls: type, name: str):
    module = types.ModuleType(f"jobspy.{site}")
    setattr(module, name, cls)
    monkeypatch.setitem(sys.modules, "jobspy", types.ModuleType("jobspy"))
    monkeypatch.setitem(sys.modules, f"jobspy.{site}", module)


class _Post:
    def __init__(self, description=None):
        self.description = description

    def model_copy(self, update):
        return _Post(update["description"])


def test_naukri_text_comes_from_the_search_result(monkeypatch):
    from app.sources import jobspy_src

    class Naukri:
        def _process_job(self, raw):
            return _Post(raw.get("page"))
    _jobspy(monkeypatch, "naukri", Naukri, "Naukri")
    assert jobspy_src.naukri_text() and jobspy_src.naukri_text()  # twice: every sync sets it
    assert Naukri()._process_job({"jobDescription": "<p>Django</p>"}).description == "<p>Django</p>"
    assert Naukri()._process_job({"jobDescription": "short", "page": "long"}).description == "long"
    assert Naukri()._process_job({}).description is None
    job = jobspy_src.to_job({"title": "Dev", "job_url": "https://n/1", "description": "<p>Build APIs</p>",
                             "skills": "Python, Django"}, "naukri")
    assert job["description"] == "Build APIs\n\nKey skills: Python, Django"


def test_stop_ends_the_linkedin_search_without_another_request(monkeypatch):
    """JobSpy swallows errors raised for one job, so raising there made it search on."""
    from app import sync
    from app.sources import jobspy_src
    opened = []

    class LinkedIn:
        scraper_input = types.SimpleNamespace(results_wanted=50)

        def _fetch_details(self, job_id):
            opened.append(job_id)
            return {"description": "text"}
    _jobspy(monkeypatch, "linkedin", LinkedIn, "LinkedIn")

    def check():
        raise sync.Stopped()
    assert jobspy_src.linkedin_pages(set(), check)
    assert LinkedIn()._fetch_details("a") == {} and opened == []
    assert LinkedIn.scraper_input.results_wanted == 0  # this is what ends JobSpy's own loop


def test_linkedin_pages_wait_skip_known_jobs_and_stop_when_refused(monkeypatch):
    from app.sources import jobspy_src
    opened, waits = [], []

    class LinkedIn:
        def _fetch_details(self, job_id):
            opened.append(job_id)
            return {} if job_id.startswith("no") else {"description": "text"}
    _jobspy(monkeypatch, "linkedin", LinkedIn, "LinkedIn")
    monkeypatch.setattr(jobspy_src.time, "sleep", waits.append)
    assert jobspy_src.linkedin_pages({"old"}, lambda: None)
    for job_id in ("old", "a", "a", "no1", "b", "no2", "no3", "no4", "c"):
        LinkedIn()._fetch_details(job_id)
    assert opened == ["a", "no1", "b", "no2", "no3", "no4"]  # "c" came after three refusals in a row
    assert len(waits) == len(opened) and min(waits) >= 1


def test_quiet_refusals_are_noticed():
    from app.sources.jobspy_src import trouble

    class Frame(list):
        attrs: dict = {}
    frame = Frame([1] * 50)
    assert trouble(None, "naukri") == ("", False) and trouble(frame, "naukri") == ("", False)
    frame.attrs = {"errors": {"linkedin": "response status code 429 (blocked: use a proxy)"}}
    assert trouble(frame, "linkedin")[1] and trouble(frame, "indeed") == ("", False)
    frame.attrs = {"errors": {"indeed": "response status code 500"}}
    assert trouble(frame, "indeed") == ("response status code 500", False)
    frame.attrs = {"warnings": {"linkedin": ["job 1: response status code 429"]}}
    assert trouble(frame, "linkedin") == ("", False)  # one of fifty
    frame.attrs = {"warnings": {"linkedin": ["job 1: response status code 429"] * 3}}
    assert trouble(frame, "linkedin")[1]


# ---------- side work: honest pay, no repeats ----------

def test_side_pay_counts_only_the_hours_on_offer_and_reposts_are_listed_once(client):
    from app import money
    task = ("Contractor role. Pay: $50\u2013$100 per hour. About 15 hours per week. Create challenging "
            "coding problems from real repositories, review solutions, write verifiers, document environments, fix subtle bugs. " + DESC)
    base = {"job_type": "Contractor", "remote": True, "location": "Remote (Worldwide)"}
    _fill(client, [
        {**base, "company": "Lab", "description": task},
        {**base, "company": "Recruiter", "title": "Backend Developer", "description": task + " Apply through me."},
        {**base, "company": "Other", "description": "Unrelated words about gardens, rivers, mountains, bridges, castles, "
         "forests, islands, deserts, harbours, villages, meadows, valleys, glaciers, volcanoes, canyons, beaches, lagoons, "
         "prairies, orchards, vineyards. Python Django PostgreSQL Docker Redis."}])
    items = {i["job"]["company"]: i for i in client.get("/api/side").json()["items"]}
    assert len({"Lab", "Recruiter"} & set(items)) == 1 and "Other" in items
    lab = items.get("Lab") or items["Recruiter"]
    assert lab["gig"] is False and lab["at"] == 15 and items["Other"]["at"] == 25
    usd = money.current_rates()["USD"]
    assert abs(lab["monthly"]["low"] - 50 * usd * 15 * 52 / 12) <= 500 and items["Other"]["monthly"] is None


def test_side_keeps_gigs_apart_leaves_out_interns_and_sees_full_time(client):
    from app import money
    base = {"job_type": "Contractor", "remote": True, "location": "Remote (Worldwide)"}
    _fill(client, [
        {**base, "company": "Pool", "description": DESC + " Pay: $70-$150 per hour. This is not a specific job posting."},
        {**base, "company": "Tasks", "description": DESC + " $400 per accepted task, upto $85/hr."},
        {**base, "company": "Interns", "description": DESC + " Acme is hiring Full Stack Development Interns. Stipend: Based on skills."},
        {**base, "company": "Away", "location": "Remote (APAC)", "description": DESC + " 100% remote from Indonesia."},
        {**base, "company": "Exclusive", "description": DESC + " Full-time contract (40 h/week, exclusive: no second job). $10 per hour."},
        {**base, "company": "Coins", "description": DESC + " Total Hours: 20/week. Pay: $20/Hour (half locked for 18 months)."}])
    items = {i["job"]["company"]: i for i in client.get("/api/side").json()["items"]}
    assert set(items) == {"Pool", "Tasks", "Exclusive", "Coins"}
    assert [items[n]["gig"] for n in ("Pool", "Tasks", "Exclusive", "Coins")] == [True, True, False, False]
    assert items["Pool"]["monthly"] is None and items["Pool"]["quoted"] == "$70 to $150 an hour"
    assert items["Exclusive"]["full_time"] and items["Exclusive"]["at"] == 40
    usd = money.current_rates()["USD"]
    assert items["Coins"]["hours"] == [20, 20] and items["Coins"]["locked"]
    assert abs(items["Coins"]["monthly"]["low"] - 20 * usd * 20 * 52 / 12) <= 500


# ---------- freehire.me links ----------

def test_freehire_job_opens_through_its_apply_link(client):
    from app import db, matching, sync
    from app.sources import boards
    raw = {"public_slug": "backend-acme-1", "company": "Acme", "title": "Backend Engineer", "location": "Pune", "url": "",
           "apply_url": "https://freehire.me/api/v1/go/backend-acme-1?src=web", "description": DESC}
    job = {**boards.freehire_job(raw), "source": "freehire"}
    assert job["url"] == raw["apply_url"]
    with db.connect() as conn:
        sync.store_job(conn, {**job, "url": ""}, matching.profile())
        sync.store_job(conn, job, matching.profile())  # seen again: the missing link is filled in
        assert conn.execute("SELECT url FROM jobs").fetchone()["url"] == raw["apply_url"]
        conn.execute("UPDATE jobs SET url = ''")
        db._step_11(conn)
        assert conn.execute("SELECT url FROM jobs").fetchone()["url"] == raw["apply_url"]


def test_freehire_check_reads_its_record_not_the_redirect():
    import asyncio
    import httpx
    from app import main
    row = {"uid": "freehire:backend-acme-1", "source": "freehire", "url": "https://freehire.me/api/v1/go/backend-acme-1?src=web", "url_direct": ""}
    asked = []

    def answer(closed):
        def reply(request):
            asked.append(str(request.url))
            return httpx.Response(200, json={"data": {"closed_at": closed, "description": "this job is closed"}})
        return httpx.MockTransport(reply)
    assert asyncio.run(main.check_open(row, answer(None)))[0] is True
    assert asyncio.run(main.check_open(row, answer("2026-12-22T00:00:00Z")))[0] is False
    assert set(asked) == {"https://freehire.me/api/v1/jobs/backend-acme-1"}


def test_messages_use_the_name_people_know():
    from app import drafts
    name = drafts.company_name
    assert name({"company": "orioninnovation", "description": "Join Orion Innovation, a global firm."}) == "Orion Innovation"
    assert name({"company": "orioninnovation", "description": ""}) == "Orioninnovation"
    assert name({"company": "Berry Virtual | MedVirtual | AI Virtual"}) == "Berry Virtual"
    assert name({"company": "Scopely"}) == "Scopely" and name({}) == ""


def test_proposal_never_offers_more_hours_than_the_job_has(client):
    _fill(client, [])
    small = client.post("/api/side/proposal", json={"text": "Django developer\nWe need Django help. About 15 hours per week, long term."}).json()
    assert "about 15 hours a week" in small["proposal"]


# ---------- old postings, copies, titles in another stack ----------

def test_old_postings_are_not_offered(client):
    """Is it too old to apply? Then it is not on the list, not counted and not in the usual view."""
    ids = _fill(client, [{"company": "Fresh"}, {"company": "Old", "posted_at": _ago(45)},
                         {"company": "Kept", "posted_at": _ago(45)}, {"company": "Undated", "posted_at": None}])
    client.put("/api/settings", json={"max_age_days": 30})
    client.patch(f"/api/jobs/{ids['Kept']}", json={"status": "saved"})
    items = {i["job"]["company"]: i["job"] for i in _queue(client)["items"]}
    assert set(items) == {"Kept", "Fresh", "Undated"}  # one I saved stays, and says so
    assert items["Kept"]["is_old"] and not items["Fresh"]["is_old"]
    listed = lambda query: {j["company"] for j in client.get(f"/api/jobs{query}").json()["items"]}  # noqa: E731
    assert listed("") == {"Fresh", "Kept", "Undated"} and client.get("/api/stats").json()["visible"] == 3
    assert "Old" in listed("?old=true") and "Old" in listed("?days=60") and "Old" not in listed("?days=7")
    client.put("/api/settings", json={"max_age_days": 0})
    assert "Old" in listed("")


def test_one_advert_under_two_company_names_is_one_job(client):
    from app import db, sync
    text = " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26)}x" for i in range(120))
    other = " ".join(f"else{chr(97 + i % 26)}{chr(97 + i // 26)}x" for i in range(120))
    ids = _fill(client, [{"company": "BD", "description": text},
                         {"company": "Becton Dickinson", "description": text + " extra footer"},
                         {"company": "Someone", "description": other},
                         {"company": "Elsewhere", "description": text, "location": "Chennai"}])
    assert set(ids) == {"BD", "Someone", "Elsewhere"}
    # an account name gives way to the company's own name
    _fill(client, [{"company": "bdx", "description": other + " bdx", "external_id": "poor", "title": "Backend Developer"},
                   {"company": "Becton", "description": other + " bdx", "external_id": "named", "title": "Backend Developer"}])
    with db.connect() as conn:
        assert [r["company"] for r in conn.execute("SELECT company FROM jobs WHERE title = 'Backend Developer'")] == ["Becton"]
        conn.execute("DELETE FROM jobs WHERE company = 'Becton'")
    # copies stored before texts were compared go once; one I saved wins over an older one
    with db.connect() as conn:
        for name, status in (("Copy", "new"), ("Mine", "saved")):
            conn.execute("INSERT INTO jobs(uid, dedup_key, source, company, title, location, description, first_seen, last_seen, status) "
                         "SELECT 'y:' || ?, ?, 'y', ?, title, location, description, first_seen, last_seen, ? FROM jobs WHERE id = ?",
                         (name, name, name, status, ids["BD"]))
        assert sync.drop_copies(conn) == 2
        left = {r["company"] for r in conn.execute("SELECT company FROM jobs")}
    assert left == {"Mine", "Someone", "Elsewhere"}


def test_title_in_another_stack_or_role_scores_lower():
    from app import matching
    mine = {"python", "angular", "node.js", "typescript"}
    factor = lambda title: matching.title_factor(title, mine)[0]  # noqa: E731
    assert factor("Full Stack Developer") == factor("Python Developer") == factor("AI & Security Backend Engineer") == 1
    assert factor("Java Full Stack Developer") == factor("Golang Backend Engineer") == 0.7
    assert factor("Java + Angular Developer") == 0.85
    assert factor("React Developer") == 0.85 and factor("React and Node.js Developer") == 0.95
    assert factor("Software Engineer in Test") == factor("SDET - Python") == 0.8
    scored = matching.score_job("Java Backend Engineer", DESC, ["Python", "Django"], ["backend"], 2)
    plain = matching.score_job("Backend Engineer", DESC, ["Python", "Django"], ["backend"], 2)
    assert scored["score"] < plain["score"] * 0.75


def test_a_job_without_a_text_is_unknown_not_unfit(client):
    """Naukri refused its job pages: 'Python Developer, 2-7 years' scored as if it asked for nothing I know."""
    from app import matching
    score = lambda title, text: matching.score_job(title, text, ["Python", "Django"], ["python", "backend"], 2)["score"]  # noqa: E731
    assert score("Python Developer", "") > score("Backend Developer", "") > 0
    assert score("Python Developer", "") < score("Python Developer", "Python and Django. " * 30)
    assert score("Chef", "") < 15
    ids = _fill(client, [{"company": "Empty", "description": ""}, {"company": "Read"}])
    items = {j["company"]: j for j in client.get("/api/jobs").json()["items"]}
    assert items["Empty"]["no_text"] and not items["Read"]["no_text"]
    assert "no description" in " ".join(client.get(f"/api/jobs/{ids['Empty']}").json()["breakdown"]["multipliers"])


def test_side_lists_a_gig_once_and_drops_clients_from_months_ago(client):
    words = [f"gig{chr(97 + i % 26)}{chr(97 + i // 26)}x" for i in range(100)]
    pay = " Paid per approved task, $50 - $100 per hour."
    gig = {"job_type": "Contract", "remote": True, "location": "Remote (Worldwide)"}
    _fill(client, [
        {**gig, "company": "Platform", "description": " ".join(words) + pay},
        {**gig, "company": "Referrer", "title": "Python Backend Engineer", "description": " ".join(words[:75] + ["more"] * 3) + " joinme quickly" + pay},
        {**gig, "company": "Other rate", "description": " ".join(words) + " Paid per approved task, $20 per hour."},
        {**gig, "company": "Pool", "posted_at": _ago(200), "description": "Talent network for later projects. " + DESC},
        {**gig, "company": "Client"}, {**gig, "company": "Gone", "title": "Backend Engineer API", "posted_at": _ago(60)}])
    client.put("/api/settings", json={"max_age_days": 30})
    items = {i["job"]["company"]: i for i in client.get("/api/side").json()["items"]}
    assert "Gone" not in items and "Client" in items and items["Pool"]["gig"]
    assert len({"Platform", "Referrer"} & set(items)) == 1 and "Other rate" not in {"Platform", "Referrer"} & set(items)


def test_queue_says_when_the_form_is_sent_without_a_look(client):
    _fill(client, [{}])
    assert _queue(client)["skip_review"] is False
    client.put("/api/settings", json={"apply": {"skip_review": True, "dry_run": False}})
    q = _queue(client)
    assert q["skip_review"] is True and q["dry_run"] is False


def test_a_check_i_did_not_press_needs_a_clear_answer(client, monkeypatch):
    from app import main
    ids = _fill(client, [{"company": "Vague"}, {"company": "Gone"}])

    async def answer(job):
        return False, main.SAYS_CLOSED if job["id"] == ids["Vague"] else "The posting is gone (the site answers 404)"
    monkeypatch.setattr(main, "check_open", answer)
    vague = client.post(f"/api/jobs/{ids['Vague']}/check?auto=true").json()
    assert vague["open"] is None and "may say" in vague["reason"] and not vague["job"]["closed"]
    assert client.post(f"/api/jobs/{ids['Gone']}/check?auto=true").json()["job"]["closed"]
    assert client.post(f"/api/jobs/{ids['Vague']}/check").json()["job"]["closed"]  # my own press is taken at its word
    assert _names(_queue(client)) == []


def test_a_site_that_said_slow_down_is_left_alone(env):
    import asyncio
    import httpx
    from app import db, sync
    asked = []

    def handler(request):
        asked.append(request.url.host)
        return httpx.Response(200, json={"jobs": []})
    db.save_settings({"sources": {k: k == "remotive" for k in db.get_settings()["sources"]}})

    def run(hours: float, force: bool = False) -> str | None:
        asked.clear()
        with db.connect() as conn:
            conn.execute("DELETE FROM sync_runs")
            conn.execute("INSERT INTO sync_runs(source, started, finished, fetched, kept, new, error) VALUES "
                         "('remotive', ?, ?, 0, 0, 0, ?)", (_ago(hours / 24), _ago(hours / 24), sync.PAUSED_MESSAGE))
        return asyncio.run(sync.run_sync(transport=httpx.MockTransport(handler), force=force))["results"][0]["error"]
    assert "slow down" in run(0.2) and "remotive.com" not in asked
    assert run(0.2, force=True) is None and "remotive.com" in asked
    assert run(5) is None and "remotive.com" in asked


def test_linkedin_pages_of_unwanted_titles_stay_closed(monkeypatch):
    from app.sources import jobspy_src
    opened = []

    class Card:
        def __init__(self, title):
            self.title = title

        def find(self, tag, class_):
            return types.SimpleNamespace(get_text=lambda strip: self.title)

    class LinkedIn:
        def _process_job(self, card, job_id):
            return self._fetch_details(job_id)

        def _fetch_details(self, job_id):
            opened.append(job_id)
            return {"description": "text"}
    _jobspy(monkeypatch, "linkedin", LinkedIn, "LinkedIn")
    monkeypatch.setattr(jobspy_src.time, "sleep", lambda s: None)
    for _ in range(2):  # every sync sets it again
        assert jobspy_src.linkedin_pages(set(), lambda: None, lambda title: "Python" in title)
    site = LinkedIn()
    assert site._process_job(Card("Sales Manager"), "1") == {} and site._process_job(Card("Python Developer"), "2")
    assert opened == ["2"]
