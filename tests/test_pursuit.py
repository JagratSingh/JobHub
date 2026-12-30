"""Batch 2: implied skills, drafts, resume versions, referrals, interview rounds and prep sheets."""
import json
import re
from datetime import date, datetime, timedelta

import httpx
import pytest

RESUME = """Jane Doe
jane@example.com | +91 98765 43210
SUMMARY
Backend engineer building APIs.
WORK EXPERIENCE
Acme Corp \u2014 Software Engineer
Jan 2024 \u2013 Present
Billing Platform | NestJS, PostgreSQL, Docker
\x7f Built a billing service in NestJS and PostgreSQL that handles 2 million invoices a month for
enterprise customers.
\x7f Cut API latency by 40% with Redis caching and query tuning.
Data Pipelines | Python, FastAPI, Celery
\x7f Developed a FastAPI service with Celery workers to import partner data every night.
\x7f Wrote tests and docs for the import jobs.
TECHNICAL SKILLS
\x7f Python, FastAPI, NestJS, PostgreSQL, Redis, Docker, Celery
EDUCATION
State University \u2014 B.Tech
"""

JOB_TEXT = ("We need a Node.js and TypeScript engineer. You will build Node.js services on PostgreSQL, "
            "run them in Docker on Kubernetes, and keep Node.js APIs fast. Kubernetes experience is a plus.")


def _upload(client, text: str = RESUME, name: str = "jane.txt") -> dict:
    r = client.post("/api/resume", files={"file": (name, text.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    return r.json()


def _job(title: str = "Backend Developer", company: str = "Acme", description: str = JOB_TEXT,
         status: str = "new", url: str = "") -> int:
    from app import db, matching, sync
    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        url = url or f"https://jobs.example/{n + 1}"
        sync.store_job(conn, {"source": "x", "external_id": f"j{n}", "company": company, "title": title,
                              "location": "Pune", "url": url, "description": description}, matching.profile())
        job_id = conn.execute("SELECT MAX(id) FROM jobs").fetchone()[0]
        conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
    from app import cache
    cache.bump()
    return job_id


# ---------- implied skills ----------

def test_nestjs_on_the_resume_covers_a_node_job(client):
    from app import db
    view = _upload(client)
    assert "Node.js" not in view["skills"] and "Node.js" in view["implied"] and "TypeScript" in view["implied"]
    job_id = _job()
    with db.connect() as conn:
        matched = json.loads(conn.execute("SELECT matched FROM jobs WHERE id = ?", (job_id,)).fetchone()[0])
        missing = json.loads(conn.execute("SELECT missing FROM jobs WHERE id = ?", (job_id,)).fetchone()[0])
    assert {"Node.js", "TypeScript", "PostgreSQL", "Docker"} <= set(matched)
    assert missing == ["Kubernetes"]


def test_implied_never_inflates_a_job():
    from app.skills import implied
    assert implied(["Django REST Framework"]) == ["Django", "Python", "REST APIs"]
    assert implied(["Python"]) == []
    assert implied(["NestJS", "Node.js"]) == ["TypeScript"]


# ---------- resume lines ----------

def test_bullets_join_wrapped_lines_and_skip_skills():
    from app import drafts
    got = drafts.bullets(RESUME)
    assert [b["context"] for b in got] == ["Billing Platform", "Billing Platform", "Data Pipelines", "Data Pipelines"]
    assert got[0]["text"].endswith("invoices a month for enterprise customers")
    assert all("Python, FastAPI, NestJS" not in b["text"] for b in got)


def test_bullets_inline_layout():
    from app import drafts
    text = ("WORK EXPERIENCE Acme - Engineer\nJan 2023 - Present Ticket Desk - (Python + FastAPI) "
            "\u25cf Built a ticket desk that sorts requests by topic and age. \u25cf Added weekly reports "
            "and reminders sent by email.\nSKILLS\nPython")
    got = drafts.bullets(text)
    assert [b["text"] for b in got] == ["Built a ticket desk that sorts requests by topic and age",
                                       "Added weekly reports and reminders sent by email"]
    assert got[0]["context"] == "Ticket Desk"


def test_first_person():
    from app.drafts import first_person
    assert first_person("Built a thing.") == "built a thing"
    assert first_person("Cut latency by 40%") == "cut latency by 40%"
    assert first_person("Responsible for APIs") == "responsible for APIs"
    assert first_person("AWS migration of the core") == "AWS migration of the core"


# ---------- drafts ----------

def test_drafts_for_a_job(client):
    _upload(client)
    client.put("/api/profile", json={"profile": {"full_name": "Jane Doe", "current_title": "Software Engineer",
                                                 "current_company": "Acme Corp", "notice_period": "30 days"}})
    job_id = _job(company="Globex")
    d = client.get(f"/api/jobs/{job_id}/drafts").json()
    t = d["tailor"]
    assert t["lead_with"][0] == "Node.js" and t["add_if_true"] == ["Kubernetes"]
    assert (t["covers"], t["of"]) == (len(t["lead_with"]), len(t["lead_with"]) + 1)
    assert "NestJS" in t["stories"][0]["text"] or "Node.js" in t["stories"][0]["skills"]
    assert re.match(r"Backend developer with \d\+? years? building Node\.js", t["summary"])
    letter = d["cover_letter"]["draft"]
    assert letter.startswith("Dear Globex hiring team,") and "Backend Developer" in letter
    assert re.search(r"I'm a Software Engineer at Acme Corp with \d\+? years? of experience", letter)
    assert "Recently I built a billing service" in letter and "[One line on why Globex" in letter
    assert letter.rstrip().endswith("Jane Doe")
    keys = [a["key"] for a in d["answers"]]
    assert keys == ["why_company", "fit", "about", "project", "facts"]
    assert "Notice period: 30 days" in d["answers"][-1]["answer"]
    assert d["cover_letter"]["saved"] == "" and d["llm"] is False and d["has_resume"] is True
    assert [r["label"] for r in d["resumes"]] == ["Main resume"]


def test_drafts_without_a_resume_still_work(client):
    job_id = _job()
    d = client.get(f"/api/jobs/{job_id}/drafts").json()
    assert d["has_resume"] is False and d["tailor"]["stories"] == []
    assert "Dear Acme hiring team" in d["cover_letter"]["draft"]


def test_cover_letter_is_saved_and_used_only_when_finished(client, env):
    from app import apply as ap, db
    _upload(client)
    job_id = _job()
    draft = client.get(f"/api/jobs/{job_id}/drafts").json()["cover_letter"]["draft"]
    client.patch(f"/api/jobs/{job_id}", json={"cover_letter": draft})
    with db.connect() as conn:
        job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())
    assert ap.job_extra(job) == {}  # a [bracket] is still in it: never sent
    client.patch(f"/api/jobs/{job_id}", json={"cover_letter": "Dear Acme team, I build Node.js services."})
    with db.connect() as conn:
        job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())
    extra = ap.job_extra(job)
    assert extra["cover_letter"].startswith("Dear Acme") and extra["cover_path"].read_text().startswith("Dear Acme")
    profile = ap.get_profile()
    file = ap.answer({"label": "Cover Letter", "type": "file", "required": False, "options": []}, profile, [], extra)
    text = ap.answer({"label": "Cover letter", "type": "textarea", "required": True, "options": []}, profile,
                     [{"q": "Cover letter", "a": "A letter for another company"}], extra)
    assert file["status"] == "ok" and file["value"].endswith(f"cover-letter-{job_id}.txt")
    assert text["value"].startswith("Dear Acme") and text["source"] == "cover letter"
    # without a letter for this job, the bank's letter (another company's) is never used
    bare = ap.answer({"label": "Cover letter", "type": "textarea", "required": True, "options": []}, profile,
                     [{"q": "Cover letter", "a": "A letter for another company"}], {})
    assert bare["status"] == "ask"


def test_cover_letter_typed_in_the_dialog_stays_with_the_job(client, env, monkeypatch):
    from app import apply as ap
    (env / "resume.pdf").write_bytes(b"%PDF")
    client.put("/api/profile", json={"profile": {"full_name": "Jane Doe", "email": "jane@example.com"}})
    from app import db
    with db.connect() as conn:
        job_id = conn.execute(
            "INSERT INTO jobs(uid, source, company, title, url, first_seen, last_seen) "
            "VALUES ('greenhouse:acme:1', 'greenhouse', 'Acme', 'Backend Engineer', 'https://x/1', 'x', 'x')").lastrowid
    form = [{"i": 0, "label": "Full name", "type": "text", "required": True, "options": []},
            {"i": 1, "label": "Cover letter", "type": "textarea", "required": True, "options": []}]

    async def drive(url, decide, submit, shot):
        plan = decide([dict(f) for f in form])
        return {"fields": plan, "filled": True, "submitted": False}
    monkeypatch.setattr(ap, "drive", drive)
    r = client.post(f"/api/jobs/{job_id}/apply", json={}).json()
    assert [q["label"] for q in r["questions"]] == ["Cover letter"]
    r = client.post(f"/api/jobs/{job_id}/apply", json={"answers": {"Cover letter": "Dear Acme, hello."}}).json()
    assert r["outcome"] == "review"
    assert {f["label"]: f["value"] for f in r["fields"]}["Cover letter"] == "Dear Acme, hello."
    assert client.get(f"/api/jobs/{job_id}").json()["cover_letter"] == "Dear Acme, hello."
    assert client.get("/api/profile").json()["question_bank"] == []


# ---------- resume versions ----------

def test_resume_versions_pick_record_and_remove(client, env):
    from app import db
    _upload(client, "Jane Doe\nWORK EXPERIENCE\nAcme Corp - Software Engineer\nJan 2024 - Present\n"
                    "Built internal tools and reporting dashboards for the finance team.\nSKILLS\nPython, Django", "main.txt")
    job_id = _job(description="Python, FastAPI, Docker and Kubernetes. FastAPI daily.")
    other = ("Jane Doe\nWORK EXPERIENCE\nAcme Corp - Software Engineer\nJan 2024 - Present\n"
             "Built FastAPI services in Docker on Kubernetes for the data team.\nSKILLS\nPython, FastAPI, Docker, Kubernetes")
    r = client.post("/api/resume/versions", data={"label": "Backend"},
                    files={"file": ("backend.txt", other.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    version = r.json()["versions"][0]
    assert version["label"] == "Backend" and (env / "resumes").is_dir()
    fit = client.get(f"/api/jobs/{job_id}/drafts").json()["resumes"]
    assert fit[0]["label"] == "Backend" and fit[0]["best"] is True and fit[0]["covers"] == 4
    assert client.patch(f"/api/jobs/{job_id}", json={"resume_choice": "nope"}).status_code == 422
    client.patch(f"/api/jobs/{job_id}", json={"resume_choice": version["id"]})
    body = client.patch(f"/api/jobs/{job_id}", json={"status": "applied"}).json()
    assert body["events"][-1]["resume_label"].startswith("backend.txt (")
    assert client.delete(f"/api/resume/versions/{version['id']}").json()["versions"] == []
    with db.connect() as conn:
        assert conn.execute("SELECT resume_choice FROM jobs WHERE id = ?", (job_id,)).fetchone()[0] == ""
    assert client.delete(f"/api/resume/versions/{version['id']}").status_code == 404


# ---------- referrals ----------

def test_referral_flow(client):
    _upload(client)
    client.put("/api/profile", json={"profile": {"full_name": "Jane Doe", "college": "State University"}})
    job_id = _job(company="Globex")
    r = client.post("/api/referrals", json={"job_id": job_id, "name": "Ravi Kumar", "relation": "alumni"}).json()
    assert r["status"] == "to_ask" and r["title"] == "Backend Developer" and r["due"] is False
    assert "Hi Ravi," in r["message"] and "Globex" in r["message"] and "fellow State University alum" in r["message"]
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "saved" and job["referrals"][0]["name"] == "Ravi Kumar"

    asked = client.patch(f"/api/referrals/{r['id']}", json={"status": "asked"}).json()
    assert asked["asked_at"] and asked["follow_up_on"] == (date.today() + timedelta(days=4)).isoformat()
    due = client.patch(f"/api/referrals/{r['id']}", json={"follow_up_on": "2000-01-01"}).json()
    assert due["due"] is True
    done = client.patch(f"/api/referrals/{r['id']}", json={"status": "referred"}).json()
    assert done["follow_up_on"] is None and done["due"] is False

    client.patch(f"/api/jobs/{job_id}", json={"status": "applied"})
    other = _job(company="Initech")
    client.patch(f"/api/jobs/{other}", json={"status": "applied"})
    groups = {g["label"]: g["applied"] for g in client.get("/api/insights").json()["by_referral"]}
    assert groups == {"With a referral": 1, "Without a referral": 1}

    assert client.post("/api/referrals", json={"job_id": job_id, "relation": "boss"}).status_code == 422
    assert client.delete(f"/api/referrals/{r['id']}").json() == {"deleted": True}
    assert client.delete(f"/api/referrals/{r['id']}").status_code == 404
    assert client.get("/api/insights").json()["by_referral"] == []


def test_referral_notes_fit_linkedin(env):
    from app import drafts
    long_job = {"title": "Senior Principal Distinguished Full Stack Software Engineer, Payments Platform " * 3,
                "company": "An Extremely Long Company Name Private Limited " * 2, "matched": "[]",
                "missing": "[]", "description": ""}
    for relation in drafts.RELATIONS:
        out = drafts.referral_message(long_job, "Someone With A Long Name", relation)
        assert len(out["note"]) <= drafts.LINKEDIN_NOTE_MAX and out["note"].startswith("Hi Someone")


def test_referral_draft_endpoint(client):
    job_id = _job(company="Globex")
    ask = f"/api/referrals/draft?job_id={job_id}&name=Asha&relation=recruiter"
    out = client.get(ask).json()  # not applied yet, so the note must not say so
    assert out["note"].startswith("Hi Asha, I am applying for the Backend Developer role at Globex")
    assert "applied" not in out["message"] and "https://jobs.example/1" in out["message"]
    client.patch(f"/api/jobs/{job_id}", json={"status": "applied"})
    out = client.get(ask).json()
    assert out["note"].startswith("Hi Asha, I applied for the Backend Developer role at Globex")
    assert "I applied for the Backend Developer role" in out["message"]


# ---------- interviews ----------

def test_interview_rounds_and_calendar(client):
    from app import db
    job_id = _job(company="Globex", status="applied")
    when = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT10:30")
    r = client.post("/api/interviews", json={"job_id": job_id, "round": "Technical 1", "at": when,
                                             "mode": "video", "with_whom": "Priya, engineering manager",
                                             "notes": "Ask about the on-call rota, and the team; bring examples"})
    assert r.status_code == 200, r.text
    rnd = r.json()
    assert rnd["moved_to_interview"] is True and rnd["tip"].startswith("Expect questions")
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "interview" and job["interviews"][0]["round"] == "Technical 1"
    assert [e["new"] for e in job["events"]][-1] == "interview"
    assert [x["id"] for x in client.get("/api/interviews?upcoming=true").json()] == [rnd["id"]]

    ics = client.get(f"/api/interviews/{rnd['id']}/calendar.ics")
    assert ics.headers["content-type"].startswith("text/calendar")
    body = ics.text
    assert f"DTSTART:{when.replace('-', '').replace(':', '')}00" in body.replace("\r\n ", "")
    assert "SUMMARY:Technical 1: Globex" in body and "Ask about the on-call rota\\, and the team\\; bring" in body.replace("\r\n ", "")
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))

    client.patch(f"/api/interviews/{rnd['id']}", json={"outcome": "passed"})
    assert client.get("/api/interviews?upcoming=true").json() == []
    assert client.post("/api/interviews", json={"job_id": job_id, "at": "tomorrow"}).status_code == 422
    bare = client.post("/api/interviews", json={"job_id": job_id, "round": "HR"}).json()
    assert bare["moved_to_interview"] is False and bare["tip"].startswith("Have your notice period")
    assert client.get(f"/api/interviews/{bare['id']}/calendar.ics").status_code == 409

    with db.connect() as conn:  # a deleted job takes its rounds and referrals with it
        conn.execute("INSERT INTO referrals(job_id, created_at, updated_at) VALUES (?, 'x', 'x')", (job_id,))
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        assert conn.execute("SELECT COUNT(*) FROM interviews").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM referrals").fetchone()[0] == 0


def test_prep_sheet(client):
    _upload(client)
    client.put("/api/profile", json={"profile": {"notice_period": "30 days", "expected_ctc": "12 LPA"}})
    job_id = _job(company="Globex")
    client.post("/api/interviews", json={"job_id": job_id, "round": "System design round",
                                         "at": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT15:00")})
    p = client.get(f"/api/jobs/{job_id}/prep").json()
    assert p["job"]["company"] == "Globex" and p["brush_up"] == ["Kubernetes"] and "Node.js" in p["have"]
    skills = [q["skill"] for q in p["questions"]]
    assert skills[0] == "Node.js" and "Kubernetes" in skills
    assert sum(len(q["questions"]) for q in p["questions"]) <= 18
    assert p["stories"] and p["next_round"]["round"] == "System design round"
    assert p["next_round"]["tip"].startswith("Clarify requirements")
    assert {f["label"] for f in p["facts"]} == {"Notice period", "Expected CTC"}
    assert any("linkedin.com/search/results/people" in link["url"] for link in p["links"])
    assert client.get("/api/jobs/999999/prep").status_code == 404


# ---------- optional local model ----------

def test_polish_needs_the_switch_and_a_valid_address(client):
    job_id = _job()
    assert client.post("/api/drafts/polish", json={"job_id": job_id, "text": "Hi"}).status_code == 409
    bad = client.put("/api/settings", json={"llm": {"enabled": True, "url": "localhost 11434"}})
    assert bad.status_code == 422


def test_polish_with_a_fake_ollama(client, monkeypatch):
    from app import drafts
    _upload(client)
    job_id = _job()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"response": "  A better letter.  "})
    monkeypatch.setattr(drafts, "TRANSPORT", httpx.MockTransport(handler))
    client.put("/api/settings", json={"llm": {"enabled": True, "url": "http://ollama.test:11434/", "model": "qwen2.5:7b"}})
    r = client.post("/api/drafts/polish", json={"job_id": job_id, "kind": "cover_letter", "text": "Dear Acme"})
    assert r.status_code == 200 and r.json() == {"text": "A better letter.", "warnings": []}
    assert seen["url"] == "http://ollama.test:11434/api/generate"
    assert seen["body"]["model"] == "qwen2.5:7b" and seen["body"]["stream"] is False
    assert "Add no new facts" in seen["body"]["prompt"] and "Dear Acme" in seen["body"]["prompt"]
    assert "billing service" not in seen["body"]["prompt"]  # the resume would invite made-up mixes

    def down(request):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(drafts, "TRANSPORT", httpx.MockTransport(down))
    r = client.post("/api/drafts/polish", json={"job_id": job_id, "text": "Dear Acme"})
    assert r.status_code == 502 and "Is Ollama running?" in r.json()["detail"]


def test_polish_does_not_bump_the_data_version(client, monkeypatch):
    from app import drafts
    job_id = _job()
    monkeypatch.setattr(drafts, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json={"response": "x"})))
    client.put("/api/settings", json={"llm": {"enabled": True}})
    before = client.get("/api/stats").headers["x-data-version"]
    client.post("/api/drafts/polish", json={"job_id": job_id, "text": "Hi"})
    assert client.get("/api/stats").headers["x-data-version"] == before


@pytest.mark.parametrize("title,expected", [
    ("Backend Developer (Python)", "Backend developer"),
    ("Senior Software Engineer - Payments", "Software engineer"),
    ("SDE II", "SDE"),
    ("AI Engineer", "AI Engineer"),
])
def test_role_from_title(title, expected):
    from app.drafts import _role
    assert _role({"title": title}) == expected


def test_referral_split_waits_for_a_real_referral(client):
    _upload(client)
    job_id = _job(company="Hooli")
    r = client.post("/api/referrals", json={"job_id": job_id, "name": "Mia", "relation": "friend"}).json()
    client.patch(f"/api/referrals/{r['id']}", json={"status": "asked"})
    client.patch(f"/api/jobs/{job_id}", json={"status": "applied"})
    # Asked but not referred: one "without" row would compare nothing.
    assert client.get("/api/insights").json()["by_referral"] == []


# ---------- wording ----------

def test_articles_and_role_wording():
    from app import drafts
    assert drafts._a("Associate Software Engineer") == "an Associate Software Engineer"
    assert drafts._a("software engineer") == "a software engineer"
    assert drafts._a("SDE") == "an SDE"
    assert drafts._a("ML Engineer") == "an ML Engineer"
    assert drafts._a("QA Engineer") == "a QA Engineer"
    assert drafts._a("University intern") == "a University intern"
    assert drafts._the_role({"title": "Software Engineer"}) == "Software Engineer role"
    assert drafts._the_role({"title": "Open role"}) == "Open role"


def test_letter_and_answers_read_naturally(client):
    _upload(client)
    client.put("/api/profile", json={"profile": {"full_name": "Jane Doe", "current_title": "Associate Engineer",
                                                 "current_company": "Acme"}})
    job_id = _job()
    d = client.get(f"/api/jobs/{job_id}/drafts").json()
    letter = d["cover_letter"]["draft"]
    assert "I'm applying for the Backend Developer role." in letter
    assert "I'm an Associate Engineer at Acme" in letter
    answers = {a["key"]: a["answer"] for a in d["answers"]}
    assert answers["why_company"].startswith("The Backend Developer role lines up")
    assert answers["fit"].count("For example") == 1
    note = client.get("/api/referrals/draft", params={"job_id": job_id, "name": "Ravi", "relation": "alumni"}).json()
    assert "fellow alum" in note["note"] and "college" not in note["message"]


def test_round_tips_match_word_starts():
    from app.prep_bank import round_tip
    hr = round_tip("HR screen")
    assert "notice period" in hr
    assert round_tip("Technical round three") != hr  # "three" holds "hr"
    assert "trade-offs" in round_tip("System design")
    assert round_tip("Managerial round") == round_tip("Hiring manager")
    assert round_tip("Screening call") == hr
    assert round_tip("") == ""
