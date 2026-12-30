"""My details in the shape each form wants, and the hints shown while I type them."""
import pytest


@pytest.mark.parametrize("text, days", [
    ("60 days", 60), ("2 months", 60), ("1 month", 30), ("3 weeks", 21), ("Immediate joiner", 0),
    ("2", None), ("", None), ("serving notice till 15 Jan", None)])
def test_notice_days(text, days):
    from app import facts
    assert facts.notice_days(text) == days


@pytest.mark.parametrize("text, rupees", [
    ("6,43,210.00", 643210), ("8.5 LPA", 850000), ("50000 per month", 600000), ("12-15 LPA", 1500000),
    ("8.5", None), ("", None), ("negotiable", None)])
def test_annual_pay(env, text, rupees):
    from app import facts
    got = facts.annual_pay(text)
    assert got == (pytest.approx(rupees) if rupees else None)


def _answer(label, profile, kind="text", options=(), required=True):
    from app import apply
    return apply.answer({"label": label, "type": kind, "options": list(options), "required": required},
                        {**apply.PROFILE_DEFAULTS, **profile}, [])


@pytest.mark.parametrize("label, kind, options, value", [
    ("Notice period", "text", (), "60 days"),
    ("Notice period (in days)", "text", (), "60"),
    ("Notice Period in months", "number", (), "2"),
    ("Notice period", "select", ("Immediate", "0-15 days", "16-30 days", "31-60 days", "More than 60 days"), "31-60 days"),
    ("Notice period", "select", ("30 days", "60 days", "90 days"), "60 days"),
])
def test_notice_period_follows_the_form(env, label, kind, options, value):
    got = _answer(label, {"notice_period": "60 days"}, kind, options)
    assert (got["status"], got["value"]) == ("ok", value)


def test_unclear_details_are_asked_not_guessed(env):
    assert _answer("Notice period", {"notice_period": "2"})["status"] == "ask"
    assert _answer("Notice period (in days)", {"notice_period": "2"})["status"] == "ask"
    assert _answer("Notice period", {"notice_period": "60 days"}, "number")["status"] == "ask"  # days or months?
    assert _answer("Expected CTC", {"expected_ctc": "12"})["status"] == "ask"
    assert _answer("Expected salary (USD)", {"expected_ctc": "12 LPA"})["status"] == "ask"
    # two options could both mean 30 days
    assert _answer("Notice period", {"notice_period": "30 days"}, "select", ("0-30 days", "30-60 days"))["status"] == "ask"


def test_pay_follows_the_form(env):
    mine = {"current_ctc": "6,43,210.00", "expected_ctc": "12 LPA"}
    assert _answer("Current CTC", mine)["value"] == "6,43,210.00"
    assert _answer("Current CTC (in LPA)", mine)["value"] == "6.43"
    assert _answer("Current CTC", mine, "number")["value"] == "643210"
    assert _answer("Expected CTC in lakhs", mine)["value"] == "12"


def test_new_answers(env):
    mine = {"degree": "B.Tech, Mechanical", "grad_year": "2021", "hybrid_ok": "Yes", "heard_from": "LinkedIn",
            "college": "State University", "notice_period": "60 days", "shift_ok": "No"}
    assert _answer("Highest level of education", mine, "select", ("High School", "Bachelor's Degree", "Master's Degree"))["value"] == "Bachelor's Degree"
    assert _answer("Year of graduation", mine)["value"] == "2021"
    assert _answer("How did you hear about this job?", mine)["value"] == "LinkedIn"
    assert _answer("College name", mine)["value"] == "State University"
    assert _answer("Are you comfortable working in a hybrid setup in Bengaluru?", mine, "select", ("Yes", "No"))["value"] == "Yes"
    # my yes is about offices in India
    assert _answer("Are you able to work from our office in San Francisco?", mine, "select", ("Yes", "No"))["status"] == "ask"
    assert _answer("Are you willing to work in US hours?", mine, "radio", ("Yes", "No"))["value"] == "No"
    assert _answer("When can you start?", mine)["value"].startswith("60 days after")
    assert _answer("When can you start?", mine, "date")["status"] == "ask"


def test_check_names_the_problem_and_shows_what_forms_see(env):
    from app import facts
    got = facts.check({"notice_period": "2", "current_ctc": "6,43,210.00", "expected_ctc": "6 LPA", "email": "a@b",
                       "phone": "9876543210", "linkedin": "https://example.com/me", "years_experience": "4",
                       "grad_year": "24"}, 2.1)
    by = {i["field"]: i for i in got["issues"]}
    assert "2 days" in by["notice_period"]["message"] and by["notice_period"]["level"] == "fix"
    assert by["expected_ctc"]["level"] == "tip" and by["phone"]["level"] == "tip" and by["years_experience"]["level"] == "tip"
    assert {"email", "linkedin", "grad_year"} <= {f for f, i in by.items() if i["level"] == "fix"}
    assert "6.43" in got["preview"]["current_ctc"] and "notice_period" in got["missing"]
    fine = facts.check({"notice_period": "60 days"})
    assert fine["issues"] == [] and fine["preview"]["notice_period"] == "Forms see 60 days, or 2 months"


def test_profile_saves_clean_urls_and_offers_education(client):
    cv = (b"Jane Doe\nSKILLS\nPython, Django\nEDUCATION\nSome University\n Aug 2017 - Jul 2021\n"
          b"Some College - B.Tech, Computer Science\n CGPA: 8/10")
    assert client.post("/api/resume", files={"file": ("cv.txt", cv, "text/plain")}).status_code == 200
    body = client.put("/api/profile", json={"profile": {"linkedin": "linkedin.com/in/jane", "city": "  New   Delhi "}}).json()
    assert body["profile"]["linkedin"] == "https://linkedin.com/in/jane" and body["profile"]["city"] == "New Delhi"
    assert body["suggestions"] == {"degree": "B.Tech, Computer Science", "grad_year": "2021"}
    version = client.get("/api/health").json()["data_version"]
    hint = client.post("/api/profile/check", json={"profile": {"notice_period": "2"}}).json()
    assert [i["field"] for i in hint["issues"]] == ["notice_period"]
    assert client.get("/api/health").json()["data_version"] == version  # typing never empties the cache
    assert client.get("/api/profile").json()["profile"]["notice_period"] == ""  # and never stores


# ---------- pay in the score ----------

DESC = "We use Python, Django, PostgreSQL, Docker and Redis every day. " * 10 + "2+ years of experience."


def _jobs(rows):
    from app import db, matching, sync
    with db.connect() as conn:
        for i, extra in enumerate(rows):
            sync.store_job(conn, {"source": "x", "external_id": str(i), "company": f"C{i}", "title": "Backend Engineer",
                                  "location": "Pune", "description": DESC, **extra}, matching.profile())
    from app import cache
    cache.bump()


def test_pay_below_mine_sinks_and_follows_my_ctc(client):
    from app import db
    db.save_settings({"title_keywords": ["backend"]})
    db.kv_set("resume", {"skills": ["Python", "Django", "PostgreSQL", "Docker", "Redis"], "years": 2})
    _jobs([{"salary": "INR 20000 monthly"}, {"salary": "15-20 LPA"}, {}, {"salary": "INR 20000 monthly", "job_type": "part_time"}])
    score = lambda: {j["company"]: j["score"] for j in client.get("/api/jobs").json()["items"]}  # noqa: E731
    assert set(score().values()) == {100}
    client.put("/api/profile", json={"profile": {"current_ctc": "6,43,210"}})  # re-scores by itself
    assert score() == {"C0": 60, "C1": 100, "C2": 100, "C3": 100}
    low = next(j for j in client.get("/api/jobs").json()["items"] if j["company"] == "C0")
    assert low["below_pay"] is True
    detail = client.get(f"/api/jobs/{low['id']}").json()
    assert any("less than you earn" in m for m in detail["breakdown"]["multipliers"])


def test_best_first_prefers_fresh_postings(client):
    from datetime import datetime, timedelta, timezone
    day = lambda n: (datetime.now(timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    from app import db
    _jobs([{"posted_at": day(90)}, {"posted_at": day(1)}, {"posted_at": day(20)}, {}])
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET score = 90 WHERE company = 'C0'")
        conn.execute("UPDATE jobs SET score = 70 WHERE company IN ('C1', 'C2')")
        conn.execute("UPDATE jobs SET score = 10 WHERE company = 'C3'")
    from app import cache
    cache.bump()
    order = lambda sort: [j["company"] for j in client.get(f"/api/jobs?sort={sort}").json()["items"]]  # noqa: E731
    assert order("best") == ["C1", "C2", "C0", "C3"]
    assert order("score")[0] == "C0"
    assert client.get("/api/jobs").json()["items"][0]["company"] == "C1"  # the default


def test_degree_from_the_resume_leaves_the_marks_out():
    from app import facts
    text = "EDUCATION\nSome College of Engineering\nB.Tech, Electrical & Mechanical Engineering CGPA: 8.1\n2017 - 2021\n"
    assert facts.education_from(text) == {"degree": "B.Tech, Electrical & Mechanical Engineering", "grad_year": "2021"}
