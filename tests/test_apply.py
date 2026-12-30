"""One-click apply: mapping rules and the safety behaviour. The browser itself is faked here."""
import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from app import apply as ap

PROFILE = {**ap.PROFILE_DEFAULTS, "full_name": "Jane Q Doe", "email": "jane@example.com", "phone": "+91 99",
           "city": "Pune", "linkedin": "https://linkedin.com/in/jane", "current_company": "Acme",
           "notice_period": "30 days", "years_experience": "2", "work_authorization_india": "Yes",
           "need_sponsorship_india": "No"}


def field(label, kind="text", required=True, options=None):
    return {"i": 0, "label": label, "type": kind, "required": required, "options": options or []}


def test_supported_sources():
    assert ap.supported({"source": "greenhouse", "uid": "greenhouse:acme:123"}) == (
        "greenhouse", "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123")
    assert ap.supported({"source": "lever", "uid": "lever:globex:abc"})[1] == "https://jobs.lever.co/globex/abc/apply"
    assert ap.supported({"source": "ashby", "uid": "ashby:initech:a1"})[1].endswith("/initech/a1/application")
    direct = {"source": "linkedin", "uid": "linkedin:9", "url": "https://linkedin.com/jobs/view/9",
              "url_direct": "https://boards.greenhouse.io/acme/jobs/555?gh_src=x"}
    assert ap.supported(direct)[1].endswith("for=acme&token=555")
    assert ap.supported({"source": "linkedin", "uid": "linkedin:9", "url": "https://linkedin.com/jobs/view/9"}) is None
    assert ap.supported({"source": "workday", "uid": "workday:x:1", "url": "https://x.wd1.myworkdayjobs.com/a"}) is None


def test_plain_facts_come_from_my_details():
    a = lambda f: ap.answer(f, PROFILE, [])
    assert a(field("First Name"))["value"] == "Jane"
    assert a(field("Last Name"))["value"] == "Q Doe"
    assert a(field("Full name"))["value"] == "Jane Q Doe"
    assert a(field("Email", "email"))["value"] == "jane@example.com"
    assert a(field("LinkedIn Profile"))["value"].endswith("/in/jane")
    assert a(field("Current company"))["value"] == "Acme"
    assert a(field("What is your notice period?"))["value"] == "30 days"
    assert a(field("Company name of your referrer"))["status"] == "ask"


def test_unknown_required_question_asks_and_optional_is_skipped():
    assert ap.answer(field("Why do you want to work here?", "textarea"), PROFILE, [])["status"] == "ask"
    assert ap.answer(field("Anything else?", "textarea", required=False), PROFILE, [])["status"] == "skip"
    assert ap.answer(field("GitHub URL", required=False), PROFILE, [])["status"] == "skip"   # not set: left blank
    assert ap.answer(field("I agree to the privacy policy", "checkbox", options=["I agree to the privacy policy"]),
                     PROFILE, [])["status"] == "ask"


def test_work_authorisation_is_only_answered_for_india():
    us = field("Are you legally authorized to work in the United States?", "select", options=["Yes", "No"])
    assert ap.answer(us, PROFILE, [])["status"] == "ask"
    vague = field("Will you now or in the future require visa sponsorship?", "select", options=["Yes", "No"])
    assert ap.answer(vague, PROFILE, [])["status"] == "ask"
    india = field("Are you authorized to work in India?", "select", options=["Yes", "No"])
    assert ap.answer(india, PROFILE, [])["value"] == "Yes"
    spons = field("Do you require sponsorship to work in India?", "radio", options=["Yes", "No"])
    assert ap.answer(spons, PROFILE, [])["value"] == "No"


def test_diversity_defaults_to_decline():
    f = field("Gender", "select", required=False, options=["Male", "Female", "Decline To Self Identify"])
    got = ap.answer(f, PROFILE, [])
    assert got["value"] == "Decline To Self Identify" and got["source"] == "default"
    v = field("Veteran Status", "select", options=["I am a veteran", "I don't wish to answer"])
    assert ap.answer(v, PROFILE, [])["value"] == "I don't wish to answer"
    assert ap.answer(f, {**PROFILE, "gender": "Female"}, [])["value"] == "Female"
    no_decline = field("Gender", "select", options=["Male", "Female"])
    assert ap.answer(no_decline, PROFILE, [])["status"] == "ask"       # never pick one for me


def test_question_bank_is_reused_with_fuzzy_match():
    bank = [{"q": "How did you hear about this job?", "a": "LinkedIn"}]
    assert ap.answer(field("How did you hear about this job"), PROFILE, bank)["value"] == "LinkedIn"
    assert ap.answer(field("How did you hear about this job??  "), PROFILE, bank)["source"] == "bank"
    assert ap.answer(field("How much do you know about our product?"), PROFILE, bank)["status"] == "ask"
    sel = field("How did you hear about this job?", "select", options=["Referral", "LinkedIn", "Other"])
    assert ap.answer(sel, PROFILE, bank)["value"] == "LinkedIn"
    bad = field("How did you hear about this job?", "select", options=["Referral", "Other"])
    assert ap.answer(bad, PROFILE, bank)["status"] == "ask"            # saved answer is not on offer


def test_pick_option_never_guesses():
    assert ap.pick_option("yes", ["Yes", "No"]) == "Yes"
    assert ap.pick_option("No", ["Yes, I do", "No, I do not"]) == "No, I do not"
    assert ap.pick_option("maybe", ["Yes", "No"]) is None
    assert ap.pick_option("Yes", ["Yes - citizen", "Yes - visa"]) is None


def test_resume_is_attached(env):
    (env / "resume.pdf").write_bytes(b"%PDF")
    got = ap.answer(field("Resume/CV", "file"), PROFILE, [])
    assert got["status"] == "ok" and got["value"].endswith("resume.pdf")
    assert ap.answer(field("Cover Letter", "file", required=False), PROFILE, [])["status"] == "skip"


FORM = [
    {"i": 0, "label": "Full name", "type": "text", "required": True, "options": []},
    {"i": 1, "label": "Email", "type": "email", "required": True, "options": []},
    {"i": 2, "label": "Resume", "type": "file", "required": True, "options": []},
    {"i": 3, "label": "Favourite database?", "type": "text", "required": True, "options": []},
]


@pytest.fixture()
def job(client, env):
    from app import db

    (env / "resume.pdf").write_bytes(b"%PDF")
    client.put("/api/profile", json={"profile": {"full_name": "Jane Doe", "email": "jane@example.com"}})
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO jobs(uid, source, company, title, url, first_seen, last_seen) "
            "VALUES ('greenhouse:acme:1', 'greenhouse', 'Acme', 'Backend Engineer', 'https://x/1', 'x', 'x')")
        return cur.lastrowid


def fake_drive(calls, fail=None, confirmed=True):
    async def drive(url, decide, submit, shot):
        calls.append({"url": url, "submit": submit, "shot": shot.name})
        if fail:
            raise ap.ApplyFailed(fail)
        plan = decide([dict(f) for f in FORM])
        ready = not any(f["status"] == "ask" for f in plan)
        return {"fields": plan, "filled": ready, "submitted": ready and submit and confirmed}
    return drive


def test_apply_flow_asks_reviews_then_dry_runs(client, job, monkeypatch):
    calls = []
    monkeypatch.setattr(ap, "drive", fake_drive(calls))

    r = client.post(f"/api/jobs/{job}/apply", json={}).json()
    assert r["outcome"] == "needs_answers"
    assert [q["label"] for q in r["questions"]] == ["Favourite database?"]
    assert calls[-1]["submit"] is False

    r = client.post(f"/api/jobs/{job}/apply", json={"answers": {"Favourite database?": "PostgreSQL"}}).json()
    assert r["outcome"] == "review"                                   # new answer, so I get to look first
    values = {f["label"]: f["value"] for f in r["fields"]}
    assert values == {"Full name": "Jane Doe", "Email": "jane@example.com", "Resume/CV": "resume.pdf",
                      "Favourite database?": "PostgreSQL"}
    assert {f["label"] for f in r["fields"] if f["status"] == "held"} == {"Resume/CV"}  # shown, not attached
    assert client.get("/api/profile").json()["question_bank"] == [{"q": "Favourite database?", "a": "PostgreSQL"}]

    r = client.post(f"/api/jobs/{job}/apply", json={"confirm": True}).json()
    assert r["outcome"] == "dry_run" and calls[-1]["submit"] is False  # dry-run is on by default
    assert client.get(f"/api/jobs/{job}").json()["status"] == "new"
    log = client.get("/api/applications").json()
    assert [a["outcome"] for a in log] == ["dry_run", "needs_answers"]
    assert {f["label"]: f["status"] for f in log[0]["fields"]}["Resume/CV"] == "held"
    assert "no file attached" in log[0]["reason"]


class FakePage:
    """The employer's page as far as drive() uses it. Notes what is typed, attached and pressed."""

    url = "https://x/1"

    def __init__(self, name="", did=None):
        self.name, self.did = name, [] if did is None else did
        self.first = self.last = self

    async def goto(self, *args, **kwargs):
        return None

    async def wait_for_selector(self, *args, **kwargs):
        return None

    async def wait_for_timeout(self, ms):
        return None

    async def evaluate(self, script):
        return [dict(f) for f in FORM]

    async def screenshot(self, **kwargs):
        self.did.append(("photo", ""))

    def locator(self, selector):
        return FakePage(selector, self.did)

    def get_by_role(self, role, name):
        return FakePage(role, self.did)

    async def fill(self, value):
        self.did.append(("type", value))

    async def set_input_files(self, value):
        self.did.append(("attach", Path(value).name))

    async def click(self):
        self.did.append(("press", self.name))

    async def count(self):
        return 1

    async def is_visible(self):
        return False

    async def inner_text(self):
        return "Thank you for applying"


def test_a_file_is_attached_only_when_the_application_is_really_sent(env, monkeypatch):
    """Forms upload a file the moment it is attached, so a dry run must leave it out."""
    (env / "resume.pdf").write_bytes(b"%PDF")
    page = FakePage()

    async def new_page(**kwargs):
        return page

    async def close():
        return None

    async def launch(**kwargs):
        return SimpleNamespace(new_page=new_page, close=close)

    @asynccontextmanager
    async def async_playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch=launch))

    fake = ModuleType("playwright.async_api")
    fake.async_playwright, fake.TimeoutError = async_playwright, TimeoutError
    monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake)

    def decide(fields):
        return [ap.answer(f, PROFILE, [{"q": "Favourite database?", "a": "PostgreSQL"}]) for f in fields]

    typed = [("type", "Jane Q Doe"), ("type", "jane@example.com"), ("type", "PostgreSQL")]
    result = asyncio.run(ap.drive("https://x/1", decide, submit=False, shot=env / "1-dryrun.png"))
    assert page.did == [*typed, ("photo", "")]
    assert result["filled"] and not result["submitted"]

    page.did.clear()
    result = asyncio.run(ap.drive("https://x/1", decide, submit=True, shot=env / "1.png"))
    assert page.did == [*typed[:2], ("attach", "resume.pdf"), typed[2], ("press", "button"), ("photo", "")]
    assert result["submitted"]


def test_real_submit_marks_applied_only_on_confirmation(client, job, monkeypatch):
    calls = []
    client.put("/api/settings", json={"apply": {"dry_run": False}})
    ap.bank_save({"Favourite database?": "PostgreSQL"})
    monkeypatch.setattr(ap, "drive", fake_drive(calls))
    r = client.post(f"/api/jobs/{job}/apply", json={"confirm": True}).json()
    assert r["outcome"] == "submitted" and calls[-1]["submit"] is True
    assert {f["status"] for f in r["fields"]} == {"ok"}  # the resume went along this time
    got = client.get(f"/api/jobs/{job}").json()
    assert got["status"] == "applied" and got["applied_at"]


def test_failure_leaves_status_alone_and_hands_back_the_page(client, job, monkeypatch):
    client.put("/api/settings", json={"apply": {"dry_run": False}})
    monkeypatch.setattr(ap, "drive", fake_drive([], fail="The site showed a CAPTCHA, which is yours to solve"))
    r = client.post(f"/api/jobs/{job}/apply", json={"confirm": True}).json()
    assert r["outcome"] == "failed" and "CAPTCHA" in r["reason"] and r["open_url"] == "https://x/1"
    assert client.get(f"/api/jobs/{job}").json()["status"] == "new"
    assert client.get("/api/applications").json()[0]["outcome"] == "failed"


def test_unsupported_source_opens_the_page(client, env):
    from app import db

    with db.connect() as conn:
        jid = conn.execute(
            "INSERT INTO jobs(uid, source, title, url, first_seen, last_seen) "
            "VALUES ('linkedin:1', 'linkedin', 'SDE', 'https://linkedin.com/jobs/view/1', 'x', 'x')").lastrowid
    r = client.post(f"/api/jobs/{jid}/apply", json={"confirm": True}).json()
    assert r["outcome"] == "unsupported" and r["open_url"].startswith("https://linkedin.com")


# ---------- who referred me ----------

def test_a_referral_fills_the_referrer_questions():
    extra = {"referred_by": "Asha Rao"}
    a = lambda f, **kw: ap.answer(f, PROFILE, kw.get("bank", []), extra)
    assert a(field("If you were referred, please give the employee's name"))["value"] == "Asha Rao"
    assert a(field("Referred by"))["source"] == "referral"
    assert a(field("Were you referred by a current employee?", "radio", options=["Yes", "No"]))["value"] == "Yes"
    heard = field("How did you hear about us?", "select", options=["LinkedIn", "Employee referral", "Other"])
    assert a(heard, bank=[{"q": "How did you hear about us?", "a": "LinkedIn"}])["value"] == "Employee referral"
    assert a(field("How did you hear about this job?"))["value"] == "Referred by Asha Rao"
    # things I do not know about them are asked, and look-alike words are left alone
    assert a(field("Email of the person who referred you"))["status"] == "ask"
    assert a(field("Company name of your referrer"))["status"] == "ask"
    assert a(field("Preferred name", required=False))["status"] == "skip"


def test_a_referrer_never_comes_from_another_job():
    bank = [{"q": "Referred by", "a": "Asha Rao"}, {"q": "Employee referral name", "a": "N/A"},
            {"q": "Were you referred by an employee?", "a": "No"}]
    assert ap.answer(field("Referred by"), PROFILE, bank)["status"] == "ask"
    assert ap.answer(field("Employee referral name"), PROFILE, bank)["value"] == "N/A"
    yes_no = field("Were you referred by an employee?", "radio", options=["Yes", "No"])
    assert ap.answer(yes_no, PROFILE, bank)["value"] == "No"


@pytest.mark.parametrize("answer, name", [
    ("Asha Rao", "Asha Rao"), ("Yes, Asha Rao", "Asha Rao"), ("Dr. J. O'Neil", "Dr. J. O'Neil"), ("yes", ""),
    ("No, I was not referred", ""), ("Yes, by a current employee", ""), ("LinkedIn", ""), ("I don't have one", ""), ("No referral", ""),
    ("asha@acme.example", ""), ("", "")])
def test_only_a_name_becomes_a_referrer(answer, name):
    assert ap.referrer_name(answer) == name


def test_saying_nobody_referred_me_adds_nobody(client):
    job = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Acme"}).json()
    for answer in ("No, I was not referred", "I don't have one", "No referral", "Yes, by a current employee", "LinkedIn"):
        ap.keep_referrer(job, {"Were you referred by a current employee?": answer})
    assert client.get(f"/api/jobs/{job['id']}").json()["referrals"] == []


def test_a_typed_referrer_stays_with_the_job(client, monkeypatch):
    from app import db
    one = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Acme",
                                         "url": "https://jobs.lever.co/acme/00000000-0000-0000-0000-000000000001"}).json()["id"]
    two = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Globex",
                                         "url": "https://jobs.lever.co/globex/00000000-0000-0000-0000-000000000002"}).json()["id"]
    form = [field("Resume/CV", "file", required=False), field("Referred by"), field("Email of the person who referred you")]

    async def fake(url, decide, submit, shot):
        return {"fields": decide([dict(f) for f in form]), "submitted": False, "filled": False}
    monkeypatch.setattr(ap, "drive", fake)
    asks = client.post(f"/api/jobs/{one}/apply", json={}).json()
    assert asks["outcome"] == "needs_answers" and len(asks["questions"]) == 2
    typed = {"Referred by": "Asha Rao", "Email of the person who referred you": "asha@acme.example"}
    done = client.post(f"/api/jobs/{one}/apply", json={"answers": typed}).json()
    assert done["outcome"] == "review" and {f["label"]: f["value"] for f in done["fields"] if f["value"]}.items() >= typed.items()
    assert [(r["name"], r["status"]) for r in client.get(f"/api/jobs/{one}").json()["referrals"]] == [("Asha Rao", "referred")]
    assert not db.kv_get("question_bank")
    assert client.post(f"/api/jobs/{two}/apply", json={}).json()["outcome"] == "needs_answers"  # nothing leaked
    client.post(f"/api/jobs/{one}/apply", json={"answers": typed})
    assert len(client.get(f"/api/jobs/{one}").json()["referrals"]) == 1
