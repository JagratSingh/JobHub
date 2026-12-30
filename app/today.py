"""The Today screen: what needs me now, in one request.

Interviews coming up, follow-ups and nudges due, saved jobs still waiting for an application, the
best fresh matches, how the week is going, and the few setup gaps that cost me replies.
"""
import re
from datetime import datetime, timedelta
from typing import Any, Callable

from . import db, facts, interviews, matching, referrals

MATCHES = 6
MIN_SCORE = 50.0


def _matches(conn, settings: dict[str, Any], view: Callable[[Any], dict]) -> list[dict[str, Any]]:
    """Best fresh matches, one per company, leaving out pay below mine."""
    hide, args = matching.visibility(settings)
    where = " AND ".join(["status = 'new'", "score >= ?", *hide])
    rows = conn.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY {matching.BEST_FIRST_SQL} DESC, id LIMIT 80",
                        (MIN_SCORE, *args)).fetchall()
    out, seen = [], set()
    for row in rows:
        job = view(row)
        company = matching.norm_company(job["company"]) or f"#{job['id']}"
        if company in seen or job["below_pay"]:
            continue
        seen.add(company)
        out.append(job)
        if len(out) == MATCHES:
            break
    return out


def setup(settings: dict[str, Any], resume: dict[str, Any], check: dict[str, Any]) -> list[dict[str, Any]]:
    """Gaps worth a minute of my time. 'fix' items hold applications up; 'tip' items can be dismissed."""
    items: list[dict[str, Any]] = []

    def add(key: str, level: str, title: str, detail: str, link: str, query: dict[str, str] | None = None) -> None:
        if level == "tip" and key in (settings.get("setup_dismissed") or []):
            return
        items.append({"key": key, "level": level, "title": title, "detail": detail, "link": link,
                      "query": query or {}})

    if not resume.get("skills"):
        add("resume", "fix", "Upload your resume", "Matching, drafts and one-click apply all start from it.", "/resume")
        return items
    titles = {"notice_period": "Say how long your notice period is", "current_ctc": "Fix your current CTC",
              "expected_ctc": "Fix your expected CTC", "email": "Fix your email", "phone": "Fix your phone number",
              "linkedin": "Fix your LinkedIn address", "github": "Fix your GitHub address",
              "portfolio": "Fix your portfolio address", "years_experience": "Fix your years of experience",
              "grad_year": "Fix your graduation year"}
    for issue in check["issues"]:
        if issue["level"] == "fix":
            add(issue["field"], "fix", titles.get(issue["field"], "Fix one of your details"), issue["message"],
                "/details", {"field": issue["field"]})
    broken = {i["field"] for i in check["issues"]}
    blank = [f for f in check["missing"] if f not in broken]
    if blank:
        n = len(blank)
        add("details", "tip", f"{n} common form question{'s' if n != 1 else ''} without an answer",
            "One-click apply stops at each one. Answer once, use everywhere.", "/details", {"field": blank[0]})
    if not float(settings.get("auto_sync_hours") or 0) and not settings.get("auto_full_nightly"):
        add("auto_sync", "tip", "Jobs only refresh when you press Sync",
            "Early applications get more replies. Let it check by itself while this app is running.", "/settings",
            {"tab": "automation"})
    alerts = settings.get("alerts") or {}
    if not alerts.get("enabled"):
        add("alerts", "tip", "Get strong matches on your phone",
            "A free Telegram bot can message you after each sync. About two minutes to set up.", "/settings",
            {"tab": "automation"})
    return items


def body(view: Callable[[Any], dict], due: tuple[str, list[Any]], stats: dict[str, Any]) -> dict[str, Any]:
    settings, resume = db.get_settings(), db.kv_get("resume") or {}
    from . import apply as apply_mod
    check = facts.check(apply_mod.get_profile(), resume.get("years"))
    since = (interviews.local_now() - timedelta(hours=interviews.UPCOMING_GRACE_HOURS)).strftime("%Y-%m-%dT%H:%M")
    now = interviews.local_now().strftime("%Y-%m-%dT%H:%M")
    where, args = due
    with db.connect() as conn:
        rounds = interviews._rows(conn, "i.outcome = '' AND i.at IS NOT NULL AND i.at >= ?", (since,))
        # rounds that happened and still have no outcome: thank them, then note how it went
        past = interviews._rows(conn, "i.outcome = '' AND i.at IS NOT NULL AND i.at < ? AND i.at >= ? "
                                      "AND j.status = 'interview'",
                                (since, (interviews.local_now() - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M")))
        follow = conn.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY COALESCE(follow_up_on, applied_at) LIMIT 12",
                              args).fetchall()
        asks = [r for r in referrals._rows(conn, "r.status IN ('to_ask', 'asked')", ())
                if r["due"] or r["status"] == "to_ask"][:12]
        saved = conn.execute("SELECT * FROM jobs WHERE status = 'saved' ORDER BY closed_at IS NOT NULL, "
                             f"{matching.BEST_FIRST_SQL} DESC LIMIT 12").fetchall()
        matches = _matches(conn, settings, view)
    last = db.kv_get("last_sync") or {}
    return {
        "name": stats["name"], "has_resume": stats["has_resume"], "visible": stats["visible"],
        "new_since_sync": stats["new_since_sync"], "top_payers": stats["top_payers"],
        "by_status": stats["by_status"],
        "week": {"applied": stats["applied_this_week"], "goal": int(settings.get("weekly_goal") or 10),
                 "streak": stats["streak"]},
        "interviews": [{**r, "started": r["at"] < now} for r in rounds], "past_interviews": past,
        "follow_ups": [view(r) for r in follow], "follow_ups_total": stats["follow_ups"],
        "asks": asks, "saved": [view(r) for r in saved], "saved_total": stats["by_status"].get("saved", 0),
        "matches": matches, "setup": setup(settings, resume, check),
        "details": {"done": check["done"], "of": check["of"]},
        "sync": {"finished": last.get("finished"), "new": last.get("new"), "stale": stale(last.get("finished")),
                 "auto_hours": settings.get("auto_sync_hours") or 0, "nightly": bool(settings.get("auto_full_nightly"))},
    }


def stale(finished: str | None, hours: float = 36) -> bool:
    if not finished or not re.match(r"\d{4}-\d{2}-\d{2}T", finished):
        return True
    then = datetime.strptime(finished[:19], "%Y-%m-%dT%H:%M:%S")
    return datetime.strptime(db.now()[:19], "%Y-%m-%dT%H:%M:%S") - then > timedelta(hours=hours)
