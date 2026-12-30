"""People I ask for a referral, per job: a drafted message, when I asked, when to nudge.

Referrals beat cold applications by a wide margin, so asking is tracked like applying: the
Tracker lists asks waiting for a reply and nudges due today, and the reply stats compare jobs
with a referral against jobs without.
"""
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import db, drafts, events, matching

router = APIRouter(prefix="/api")

STATUSES = ("to_ask", "asked", "replied", "referred", "declined", "no_reply")
FOLLOW_UP_DAYS = 4  # a nudge after four quiet days is polite, not pushy
_DONE = ("replied", "referred", "declined", "no_reply")


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()


class ReferralBody(BaseModel):
    job_id: int | None = None
    name: str | None = Field(None, max_length=120)
    link: str | None = Field(None, max_length=500)
    relation: str | None = Field(None, max_length=20)
    status: str | None = Field(None, max_length=20)
    message: str | None = Field(None, max_length=5000)
    notes: str | None = Field(None, max_length=5000)
    follow_up_on: str | None = Field(None, max_length=10)


def _check(body: ReferralBody) -> None:
    if body.relation is not None and body.relation not in drafts.RELATIONS:
        raise HTTPException(422, f"Relation must be one of: {', '.join(drafts.RELATIONS)}.")
    if body.status is not None and body.status not in STATUSES:
        raise HTTPException(422, f"Status must be one of: {', '.join(STATUSES)}.")
    if body.follow_up_on and not (len(body.follow_up_on) == 10 and body.follow_up_on[4] == "-"):
        raise HTTPException(422, "The follow-up date must look like 2026-12-30.")


def _rows(conn, where: str, args: tuple) -> list[dict[str, Any]]:
    today = _today()
    rows = conn.execute(
        "SELECT r.*, j.title, j.company, j.status AS job_status FROM referrals r JOIN jobs j ON j.id = r.job_id "
        f"WHERE {where} ORDER BY r.status = 'asked' AND COALESCE(r.follow_up_on, '9999') <= ? DESC, "
        "r.updated_at DESC, r.id DESC", (*args, today)).fetchall()
    return [{**dict(r), "due": r["status"] == "asked" and bool(r["follow_up_on"]) and r["follow_up_on"] <= today}
            for r in rows]


def for_job(conn, job_id: int) -> list[dict[str, Any]]:
    return _rows(conn, "r.job_id = ?", (job_id,))


_PEOPLE = "https://www.linkedin.com/search/results/people/?keywords="
_FIRST_DEGREE = "&network=" + quote('["F"]')


_GENERIC = {"private", "pvt", "limited", "ltd", "llp", "llc", "inc", "corp", "corporation", "co", "company", "software",
            "solutions", "technologies", "technology", "services", "systems", "india"}


def short_company(name: str) -> str:
    """'Acme Software Solutions Private Limited' -> 'Acme': the name people put on their profile."""
    words = re.sub(r"[.,()]", " ", name).split()
    while len(words) > 1 and words[-1].lower() in _GENERIC:
        words.pop()
    return " ".join(words)


def people_links(job: dict[str, Any]) -> list[dict[str, str]]:
    """LinkedIn people searches for this company, the likeliest to say yes first.

    Only links: I open them signed in as myself and send every message by hand. LinkedIn does not
    allow apps to message people, and a note I sent myself gets more answers anyway.
    """
    who, company = drafts.me(), drafts.company_name(job)
    if not company:
        return []
    out = [{"relation": "friend", "label": "People I know", "hint": "First-degree connections: ask these first",
            "url": _PEOPLE + quote(company) + _FIRST_DEGREE}]

    def add(relation: str, label: str, hint: str, extra: str) -> None:
        out.append({"relation": relation, "label": label, "hint": hint, "url": _PEOPLE + quote(f"{company} {extra}")})

    if who["company"] and matching.norm_company(who["company"]) != matching.norm_company(company):
        mine = short_company(who["company"])
        add("colleague", f"Ex-{mine}", f"People who also worked at {mine}", mine)
    if who["college"]:
        add("alumni", "My college", f"People from {who['college']}", who["college"].split(",")[0])
    add("cold", "Same team", "Engineers who would work with you", drafts._role(job))
    add("recruiter", "Recruiters", "They can move your application to the top", "recruiter")
    return out


@router.get("/referrals/people")
def people(job_id: int) -> list[dict[str, str]]:
    return people_links(drafts._load_job(job_id))


@router.get("/referrals")
def list_referrals(job_id: int | None = None) -> list[dict[str, Any]]:
    with db.connect() as conn:
        return for_job(conn, job_id) if job_id is not None else _rows(conn, "1 = 1", ())


@router.get("/referrals/draft")
def draft(job_id: int, name: str = "", relation: str = "cold") -> dict[str, str]:
    return drafts.referral_message(drafts._load_job(job_id), name, relation)


@router.post("/referrals")
def add_referral(body: ReferralBody) -> dict[str, Any]:
    if not body.job_id:
        raise HTTPException(422, "Which job is this referral for?")
    _check(body)
    job = drafts._load_job(body.job_id)
    relation = body.relation or "cold"
    message = body.message if body.message is not None else drafts.referral_message(job, body.name or "", relation)["message"]
    status = body.status or "to_ask"
    now = db.now()
    asked_at = now if status == "asked" else None
    follow_up = body.follow_up_on or (
        (datetime.now().astimezone().date() + timedelta(days=FOLLOW_UP_DAYS)).isoformat() if status == "asked" else None)
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO referrals(job_id, name, link, relation, status, message, notes, asked_at, follow_up_on, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (body.job_id, (body.name or "").strip(), (body.link or "").strip(), relation, status, message,
             body.notes or "", asked_at, follow_up, now, now))
        if job["status"] == "new":  # asking someone means I am after this job: keep it on the Tracker
            events.set_status(conn, body.job_id, "saved", "app")
        return _rows(conn, "r.id = ?", (cur.lastrowid,))[0]


@router.patch("/referrals/{referral_id}")
def edit_referral(referral_id: int, body: ReferralBody) -> dict[str, Any]:
    _check(body)
    fields = body.model_dump(exclude_none=True, exclude={"job_id"})
    for key in ("name", "link"):
        if key in fields:
            fields[key] = fields[key].strip()
    with db.connect() as conn:
        row = conn.execute("SELECT status, asked_at, follow_up_on FROM referrals WHERE id = ?", (referral_id,)).fetchone()
        if not row:
            raise HTTPException(404, "That referral is no longer here.")
        if fields.get("status") == "asked" and row["status"] != "asked":
            if not row["asked_at"]:
                fields["asked_at"] = db.now()
            if "follow_up_on" not in fields:
                fields["follow_up_on"] = (datetime.now().astimezone().date()
                                          + timedelta(days=FOLLOW_UP_DAYS)).isoformat()
        elif fields.get("status") in _DONE and "follow_up_on" not in fields:
            fields["follow_up_on"] = None  # nothing left to chase
        if "follow_up_on" in fields and fields["follow_up_on"] == "":
            fields["follow_up_on"] = None
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE referrals SET {sets}, updated_at = ? WHERE id = ?",
                         (*fields.values(), db.now(), referral_id))
        return _rows(conn, "r.id = ?", (referral_id,))[0]


@router.delete("/referrals/{referral_id}")
def delete_referral(referral_id: int) -> dict[str, bool]:
    with db.connect() as conn:
        gone = conn.execute("DELETE FROM referrals WHERE id = ?", (referral_id,)).rowcount
    if not gone:
        raise HTTPException(404, "That referral is no longer here.")
    return {"deleted": True}
