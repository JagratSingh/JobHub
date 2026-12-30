"""Status history per job, and what it says about my applications: who replies, and to what.

Every status change is one row in job_events. An 'applied' row also records the resume file
that went out and the match score at that moment, so the insights can compare resumes,
score bands, sources and how fresh a posting was when I applied.
"""
import hashlib
import sqlite3
from datetime import datetime
from statistics import median
from typing import Any

from . import db

REPLIED = ("interview", "offer", "rejected")
MIN_FOR_RATE = 3  # below this many applications a percentage says nothing


def resume_version(choice: str = "") -> str | None:
    """'cv.pdf@1a2b3c4d': the resume's file name and a short hash of its bytes.

    choice names another version from the Resume screen (blank: the main resume).
    Read only (no writes), so it is safe to call before a write transaction opens.
    """
    if choice:
        from . import versions
        tag = versions.tag(choice)
        if tag:
            return tag
    data = db.kv_get("resume") or {}
    name = data.get("filename")
    if not name:
        return None
    digest = data.get("sha1")
    if not digest:  # uploaded before hashes were stored: hash the file on disk
        files = sorted(db.DATA_DIR.glob("resume.*"))
        if not files:
            return name
        digest = hashlib.sha1(files[0].read_bytes()).hexdigest()
    return f"{name}@{digest[:8]}"


def record(conn: sqlite3.Connection, job_id: int, old: str | None, new: str, via: str,
           resume: str | None = None, score: float | None = None) -> None:
    """Log one status change. resume and score only matter on 'applied'."""
    if old == new:
        return
    applied = new == "applied"
    conn.execute(
        "INSERT INTO job_events(job_id, at, kind, old, new, resume, score, via) VALUES (?, ?, 'status', ?, ?, ?, ?, ?)",
        (job_id, db.now(), old, new, resume if applied else None, score if applied else None, via))


def set_status(conn: sqlite3.Connection, job_id: int, new: str, via: str, resume: str | None = None) -> str | None:
    """Move a job to a status the way the job pane does (history row, applied date).

    Returns the status before, or None when the job is gone.
    """
    row = conn.execute("SELECT status, applied_at, score FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        return None
    if row["status"] != new:
        conn.execute("UPDATE jobs SET status = ?, status_updated = ? WHERE id = ?", (new, db.now(), job_id))
        if new in ("applied", "interview", "offer") and not row["applied_at"]:
            conn.execute("UPDATE jobs SET applied_at = ? WHERE id = ?", (db.now(), job_id))
        record(conn, job_id, row["status"], new, via, resume, row["score"])
    return row["status"]


def for_job(conn: sqlite3.Connection, job_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT at, old, new, resume, via FROM job_events WHERE job_id = ? ORDER BY at, id", (job_id,))]


def _when(stamp: str | None) -> datetime | None:
    try:
        return datetime.strptime((stamp or "")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime((stamp or "")[:10], "%Y-%m-%d")
        except ValueError:
            return None


def _days(start: str | None, end: str | None) -> float | None:
    a, b = _when(start), _when(end)
    return None if a is None or b is None else max(0.0, (b - a).total_seconds() / 86400)


def _score_band(score: float | None) -> tuple[str, str]:
    if score is None:
        return "unknown", "Score unknown"
    if score >= 75:
        return "75", "Score 75+"
    if score >= 60:
        return "60", "Score 60-74"
    return "0", "Score under 60"


def _fresh_band(days: float | None) -> tuple[str, str]:
    if days is None:
        return "unknown", "Posting date unknown"
    if days <= 2:
        return "2", "Within 2 days of posting"
    if days <= 7:
        return "7", "3-7 days after posting"
    return "8", "8+ days after posting"


def resume_label(version: str | None) -> str:
    if not version:
        return "Not recorded"
    name, _, digest = version.rpartition("@")
    return f"{name} ({digest[:6]})" if name else version


def _group(items: list[dict[str, Any]], key: str, label: str) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        row = out.setdefault(item[key], {"key": item[key], "label": item[label], "applied": 0,
                                         "replied": 0, "interviews": 0, "offers": 0})
        row["applied"] += 1
        row["replied"] += item["replied"]
        row["interviews"] += item["interview"]
        row["offers"] += item["offer"]
    rows = sorted(out.values(), key=lambda r: (-r["applied"], r["label"]))
    for row in rows:
        row["interview_rate"] = round(row["interviews"] / row["applied"], 3) if row["applied"] >= MIN_FOR_RATE else None
        row["reply_rate"] = round(row["replied"] / row["applied"], 3) if row["applied"] >= MIN_FOR_RATE else None
    return rows


def insights(labels: dict[str, str]) -> dict[str, Any]:
    """Reply and interview rates overall and by source, resume, score band and freshness.

    An application is a job with an applied date that is still applied, interviewing,
    offered or rejected (the same rule as "applied this week"), so an undone "applied" never counts.
    """
    with db.connect() as conn:
        jobs = conn.execute(
            "SELECT id, source, status, score, applied_at, status_updated, posted_at, first_seen FROM jobs "
            "WHERE applied_at IS NOT NULL AND status IN ('applied', 'interview', 'offer', 'rejected')").fetchall()
        rows = conn.execute("SELECT job_id, at, new, resume, score, via FROM job_events ORDER BY at, id").fetchall()
        referred = {r[0] for r in conn.execute("SELECT DISTINCT job_id FROM referrals WHERE status = 'referred'")}
    by_job: dict[int, list[sqlite3.Row]] = {}
    first_live = None
    for r in rows:
        by_job.setdefault(r["job_id"], []).append(r)
        if r["via"] != "backfill" and first_live is None:
            first_live = r["at"]

    items, to_interview, to_reply = [], [], []
    for job in jobs:
        evs = by_job.get(job["id"], [])
        applied_ev = next((e for e in reversed(evs) if e["new"] == "applied"), None)
        interview_ev = next((e for e in evs if e["new"] in ("interview", "offer")), None)
        reply_ev = next((e for e in evs if e["new"] in REPLIED), None)
        interview = job["status"] in ("interview", "offer") or interview_ev is not None
        offer = job["status"] == "offer" or any(e["new"] == "offer" for e in evs)
        replied = interview or job["status"] == "rejected"
        if interview:
            waited = _days(job["applied_at"], interview_ev["at"] if interview_ev else job["status_updated"])
            if waited is not None:
                to_interview.append(waited)
        if replied:
            waited = _days(job["applied_at"], reply_ev["at"] if reply_ev else job["status_updated"])
            if waited is not None:
                to_reply.append(waited)
        score = applied_ev["score"] if applied_ev and applied_ev["score"] is not None else job["score"]
        resume = applied_ev["resume"] if applied_ev else None
        band, band_label = _score_band(score)
        fresh, fresh_label = _fresh_band(_days(job["posted_at"] or job["first_seen"], job["applied_at"]))
        items.append({
            "source": job["source"], "source_label": labels.get(job["source"], job["source"]),
            "resume": resume or "", "resume_label": resume_label(resume),
            "band": band, "band_label": band_label, "fresh": fresh, "fresh_label": fresh_label,
            "replied": int(replied), "interview": int(interview), "offer": int(offer),
            "ref": "referred" if job["id"] in referred else "direct",
            "ref_label": "With a referral" if job["id"] in referred else "Without a referral",
        })

    applied = len(items)
    totals = {
        "applied": applied, "replied": sum(i["replied"] for i in items),
        "interviews": sum(i["interview"] for i in items), "offers": sum(i["offer"] for i in items),
        "rejected": sum(1 for j in jobs if j["status"] == "rejected"),
    }
    totals["waiting"] = applied - totals["replied"]
    enough = applied >= MIN_FOR_RATE
    return {
        **totals,
        "reply_rate": round(totals["replied"] / applied, 3) if enough else None,
        "interview_rate": round(totals["interviews"] / applied, 3) if enough else None,
        "median_days_to_reply": round(median(to_reply), 1) if to_reply else None,
        "median_days_to_interview": round(median(to_interview), 1) if to_interview else None,
        "min_for_rate": MIN_FOR_RATE,
        "history_since": first_live,
        "by_source": _group(items, "source", "source_label"),
        "by_resume": _group(items, "resume", "resume_label"),
        "by_score": _group(items, "band", "band_label"),
        "by_freshness": _group(items, "fresh", "fresh_label"),
        # Only once I have asked someone: before that it would be one row saying "Without".
        # Only once a referral has actually led to an application: one "without" row compares nothing.
        "by_referral": _group(items, "ref", "ref_label") if any(i["ref"] == "referred" for i in items) else [],
    }
