"""Interview rounds per job, a calendar file for each, and a prep sheet.

Adding a round to a job I had only saved or applied to moves it to Interview (with a history
row), so the reply stats count it. Times are local wall-clock time as typed, and the calendar
file uses the same floating time, so the phone shows it at the hour I typed.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote_plus

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from . import db, drafts, events, prep_bank

router = APIRouter(prefix="/api")

OUTCOMES = ("", "waiting", "passed", "failed", "cancelled")  # waiting = done, no news yet
MODES = ("", "video", "phone", "onsite", "assignment")
_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
UPCOMING_GRACE_HOURS = 3  # a round from this morning still shows as today's


def local_now() -> datetime:
    return datetime.now().astimezone().replace(tzinfo=None)


class RoundBody(BaseModel):
    job_id: int | None = None
    round: str | None = Field(None, max_length=80)
    at: str | None = Field(None, max_length=16)
    minutes: int | None = Field(None, ge=5, le=600)
    mode: str | None = Field(None, max_length=20)
    with_whom: str | None = Field(None, max_length=200)
    outcome: str | None = Field(None, max_length=20)
    notes: str | None = Field(None, max_length=20000)


def _check(body: RoundBody) -> None:
    if body.at and not _AT.fullmatch(body.at):
        raise HTTPException(422, "The time must look like 2026-12-30T11:00.")
    if body.mode is not None and body.mode not in MODES:
        raise HTTPException(422, f"Mode must be one of: {', '.join(m for m in MODES if m)}.")
    if body.outcome is not None and body.outcome not in OUTCOMES:
        raise HTTPException(422, "Outcome must be waiting, passed, failed, cancelled or blank.")


def _rows(conn, where: str, args: tuple) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT i.*, j.title, j.company FROM interviews i JOIN jobs j ON j.id = i.job_id "
        f"WHERE {where} ORDER BY COALESCE(i.at, '9999'), i.id", args).fetchall()
    return [{**dict(r), "tip": prep_bank.round_tip(r["round"])} for r in rows]


def for_job(conn, job_id: int) -> list[dict[str, Any]]:
    return _rows(conn, "i.job_id = ?", (job_id,))


@router.get("/interviews")
def list_rounds(job_id: int | None = None, upcoming: bool = False) -> list[dict[str, Any]]:
    with db.connect() as conn:
        if job_id is not None:
            return for_job(conn, job_id)
        if upcoming:
            since = (local_now() - timedelta(hours=UPCOMING_GRACE_HOURS)).strftime("%Y-%m-%dT%H:%M")
            return _rows(conn, "i.outcome = '' AND i.at IS NOT NULL AND i.at >= ?", (since,))
        return _rows(conn, "1 = 1", ())


@router.post("/interviews")
def add_round(body: RoundBody) -> dict[str, Any]:
    if not body.job_id:
        raise HTTPException(422, "Which job is this round for?")
    _check(body)
    now = db.now()
    with db.connect() as conn:
        job = conn.execute("SELECT status FROM jobs WHERE id = ?", (body.job_id,)).fetchone()
        if not job:
            raise HTTPException(404, "That job is no longer here.")
        cur = conn.execute(
            "INSERT INTO interviews(job_id, round, at, minutes, mode, with_whom, outcome, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (body.job_id, (body.round or "").strip() or "Interview", body.at or None, body.minutes or 60,
             body.mode or "", (body.with_whom or "").strip(), body.outcome or "", body.notes or "", now, now))
        moved = job["status"] in ("new", "saved", "applied")
        if moved:
            events.set_status(conn, body.job_id, "interview", "app")
        row = _rows(conn, "i.id = ?", (cur.lastrowid,))[0]
    return {**row, "moved_to_interview": moved}


@router.patch("/interviews/{round_id}")
def edit_round(round_id: int, body: RoundBody) -> dict[str, Any]:
    _check(body)
    fields = body.model_dump(exclude_none=True, exclude={"job_id"})
    if "round" in fields:
        fields["round"] = fields["round"].strip() or "Interview"
    if "with_whom" in fields:
        fields["with_whom"] = fields["with_whom"].strip()
    if "at" in fields:
        fields["at"] = fields["at"] or None
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM interviews WHERE id = ?", (round_id,)).fetchone():
            raise HTTPException(404, "That round is no longer here.")
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE interviews SET {sets}, updated_at = ? WHERE id = ?",
                         (*fields.values(), db.now(), round_id))
        return _rows(conn, "i.id = ?", (round_id,))[0]


@router.delete("/interviews/{round_id}")
def delete_round(round_id: int) -> dict[str, bool]:
    with db.connect() as conn:
        gone = conn.execute("DELETE FROM interviews WHERE id = ?", (round_id,)).rowcount
    if not gone:
        raise HTTPException(404, "That round is no longer here.")
    return {"deleted": True}


# ---------- calendar file ----------

def _ics_text(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """RFC 5545: lines over 75 octets continue on the next line after a space."""
    out, part = [], ""
    for ch in line:
        if len((part + ch).encode("utf-8")) > 74:
            out.append(part)
            part = " " + ch
        else:
            part += ch
    out.append(part)
    return out


@router.get("/interviews/{round_id}/calendar.ics")
def calendar_file(round_id: int) -> Response:
    with db.connect() as conn:
        rows = _rows(conn, "i.id = ?", (round_id,))
        job = conn.execute("SELECT j.url, j.url_direct FROM jobs j JOIN interviews i ON i.job_id = j.id "
                           "WHERE i.id = ?", (round_id,)).fetchone()
    if not rows:
        raise HTTPException(404, "That round is no longer here.")
    r = rows[0]
    if not r["at"]:
        raise HTTPException(409, "Set the date and time of this round first.")
    start = datetime.strptime(r["at"], "%Y-%m-%dT%H:%M")
    end = start + timedelta(minutes=r["minutes"] or 60)
    stamp = "%Y%m%dT%H%M%S"
    summary = f"{r['round'] or 'Interview'}: {r['company'] or r['title']}"
    details = [r["title"]]
    if r["with_whom"]:
        details.append(f"With {r['with_whom']}")
    if job and (job["url_direct"] or job["url"]):
        details.append(job["url_direct"] or job["url"])
    if r["notes"]:
        details.append(r["notes"])
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JobHub//Interviews//EN", "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT", f"UID:jobhub-interview-{round_id}@localhost",
        f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{start.strftime(stamp)}", f"DTEND:{end.strftime(stamp)}",
        f"SUMMARY:{_ics_text(summary)}", f"DESCRIPTION:{_ics_text(chr(10).join(details))}",
    ]
    if r["mode"]:
        lines.append(f"LOCATION:{_ics_text(r['mode'].capitalize())}")
    lines += ["BEGIN:VALARM", "TRIGGER:-PT60M", "ACTION:DISPLAY", "DESCRIPTION:Interview in one hour",
              "END:VALARM", "END:VEVENT", "END:VCALENDAR"]
    body = "\r\n".join(part for line in lines for part in _fold(line)) + "\r\n"
    return Response(body, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="interview-{round_id}.ics"'})


# ---------- prep sheet ----------

@router.get("/jobs/{job_id}/prep")
def prep_sheet(job_id: int) -> dict[str, Any]:
    job = drafts._load_job(job_id)
    text = drafts.resume_text(job.get("resume_choice") or "")
    asks = drafts.job_skills(job)
    matched = {s.lower() for s in json.loads(job.get("matched") or "[]")}
    with db.connect() as conn:
        rounds = for_job(conn, job_id)
        asked = conn.execute("SELECT name, status FROM referrals WHERE job_id = ? ORDER BY id", (job_id,)).fetchall()
    now = local_now().strftime("%Y-%m-%dT%H:%M")
    upcoming = [r for r in rounds if not r["outcome"] and r["at"] and r["at"] >= now]
    next_round = upcoming[0] if upcoming else next((r for r in reversed(rounds) if not r["outcome"]), None)
    who = drafts.me()
    company = job.get("company") or ""
    role = drafts._role(job)
    links = [{"label": "The job posting", "url": job.get("url_direct") or job.get("url") or ""}]
    if company:
        links += [
            {"label": f"People at {company} on LinkedIn",
             "url": f"https://www.linkedin.com/search/results/people/?keywords={quote_plus(company)}"},
            {"label": f"{company} interview questions on Glassdoor (web search)",
             "url": f"https://www.google.com/search?q={quote_plus(f'{company} {role} interview questions glassdoor')}"},
            {"label": f"{company} interviews on AmbitionBox (web search)",
             "url": f"https://www.google.com/search?q={quote_plus(f'site:ambitionbox.com {company} interview')}"},
        ]
    facts = [{"label": "Notice period", "value": who["notice"]}, {"label": "Current CTC", "value": who["current_ctc"]},
             {"label": "Expected CTC", "value": who["expected"]}]
    return {
        "job": {k: job.get(k) for k in ("id", "title", "company", "location", "status", "salary", "job_type",
                                         "url", "url_direct", "notes", "score")},
        "have": [s for s in asks if s.lower() in matched],
        "brush_up": [s for s in asks if s.lower() not in matched],
        "questions": prep_bank.questions_for(asks),
        "behavioral": prep_bank.BEHAVIORAL,
        "stories": drafts.ranked_bullets(job, text, 4),
        "ask_them": prep_bank.ASK_THEM,
        "rounds": rounds,
        "next_round": next_round,
        "facts": [f for f in facts if f["value"]],
        "referrals": [dict(r) for r in asked],
        "links": [link for link in links if link["url"]],
    }
