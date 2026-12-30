"""Side income: remote contract and part-time work I can do next to a full-time job.

Pay is shown as rupees a month at the hours I can give, because "$20 an hour" and "₹12 L a year"
cannot be compared at a glance. The proposal draft is put together from my resume and never adds a
claim of its own; it is text to copy, nothing is sent to anyone.
"""
import json
import re
from typing import Any, Callable

from . import apply_queue, db, drafts, matching, money
from .skills import extract_skills

MIN_SCORE = 35.0
READ, LIMIT = 200, 60  # rows looked at, items shown
FULL_TIME_HOURS = 35  # asks for this many a week or more: not next to a job
WEEKS_A_MONTH = 52 / 12
_HOURS = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|\u2013|to)\s*(\d{1,2})\s*\+?\s*)?(?:work(?:ing)?\s+|billable\s+)?(?:hours?|hrs?|h)\s*"
                    r"(?:of work\s*)?(?:per|a|an|each|every|/)\s*(?:week|wk)\b", re.I)
_WEEKLY = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|\u2013|to)\s*(\d{1,2})\s*\+?\s*)?(?:hours?|hrs?)\s*(?:weekly|/\s*week)", re.I)
_TOTAL = re.compile(r"\bhours?\s*:?\s*(\d{1,2})\s*(?:(?:-|\u2013|to)\s*(\d{1,2})\s*)?(?:/|per|a)\s*week", re.I)  # "Total Hours: 20/week"
_LESS = re.compile(r"less than\s+(\d{1,2})\s*(?:hours?|hrs?)\s*(?:/|per|a)\s*week", re.I)
_MORE = re.compile(r"more than\s+(\d{1,2})\s*(?:hours?|hrs?)\s*(?:/|per|a)\s*week", re.I)
_MONTHLY = re.compile(r"(\d{2,3})\s*(?:hours?|hrs?)\s*(?:/|per|a)\s*month", re.I)

# "$50-$100 per hour" inside a description, for postings without a pay field.
_HOURLY = re.compile(r"\$\s?(\d{1,3}(?:\.\d+)?)(?:\s*(?:-|\u2013|\u2014|to)\s*\$?\s?(\d{1,3}(?:\.\d+)?))?\s*(?:USD\s*)?"
                     r"(?:/|per\s|an\s)\s*(?:hour|hr)\b", re.I)
_PER_TASK = re.compile(r"\bper (?:approved|completed|accepted) task|\bpa(?:id|y|yment)\b[^.\n]{0,30}\b(?:per|by) (?:the )?task", re.I)
_FULL_TIME = re.compile(r"\bfull[- ]?time (?:contract|contractor|hours|commitment|availability|engagement|freelance)|"
                        r"\bno second job|\b(?i:exclusive)(?:ly)? (?:contract|engagement|commitment)", re.I)
_FT_TITLE = re.compile(r"\bFT\b|\bfull[- ]?time\b", re.I)
# Work for whoever passes a test, by the task, with no client and no promised hours.
_POOL = re.compile(r"talent (?:network|pool)|not a specific job (?:posting|opening)|"
                   r"\b(?:paid|expert) (?:expert )?interview on behalf\b|\bevaluat\w+ AI[- ]generated\b|\bresponses the AI gives\b|"
                   r"\breinforcement learning environments?\b|\bAI (?:model )?train(?:ing|er)s?\b|"
                   r"\b(?:train|training|improv\w+|evaluat\w+|teach\w*|challeng\w+)\s+(?:(?:advanced|frontier|leading|generative|"
                   r"next-generation|cutting-edge|the|our)\s+)*(?:AI|LLMs?|large language|language)\s+(?:models?|systems?)", re.I)
_LOCKED = re.compile(r"\blocked for \d+ (?:months|years)\b|\b(?:paid|payment) in (?:crypto|tokens)\b", re.I)
SAME_JOB = 0.95  # one company's two adverts with the same text are one piece of work
SAME_GIG = 0.6  # a gig passed on by a referrer keeps its rate and most of its words, and adds some of its own


def hours_a_week(text: str) -> tuple[int, int] | None:
    """The weekly hours a posting asks for: '20-25 hours per week' gives (20, 25)."""
    text = text or ""
    m = _LESS.search(text)
    if m:
        return 1, int(m.group(1))
    m = _MORE.search(text)
    if m:
        return int(m.group(1)), 40
    for pattern in (_HOURS, _WEEKLY, _TOTAL):
        for m in pattern.finditer(text):
            low = int(m.group(1))
            high = int(m.group(2) or low)
            if 1 <= low <= high <= 80:
                return low, high
    m = _MONTHLY.search(text)
    if m:
        week = round(int(m.group(1)) / WEEKS_A_MONTH)
        return (week, week) if 1 <= week <= 80 else None
    return None


def monthly(low: float | None, high: float | None, period: str | None, hours: float) -> dict[str, Any] | None:
    """Annualised INR (the way jobs store pay) as rupees a month at my hours."""
    if low is None or high is None or period == "once":
        return None
    a, b = (v / 2080 * hours * WEEKS_A_MONTH for v in (low, high))
    text = money.format_inr(_round(a)) if _round(a) == _round(b) else f"{money.format_inr(_round(a))} – {money.format_inr(_round(b))}"
    return {"low": _round(a), "high": _round(b), "label": text}


def _inr_per_dollar() -> float:
    return money.current_rates().get("USD") or money.FALLBACK_INR_PER["USD"]


def _stated_pay(row: Any) -> tuple[float | None, float | None, str | None]:
    """Yearly rupees from the pay field, else from an hourly dollar rate in the text."""
    if row["salary_inr_max"] is not None:
        return row["salary_inr_min"], row["salary_inr_max"], row["salary_period"]
    m = _HOURLY.search(row["description"] or "")
    if not m:
        return None, None, None
    low = float(m.group(1))
    high = float(m.group(2) or low)
    if not 3 <= low <= high <= 300:
        return None, None, None
    return low * _inr_per_dollar() * 2080, high * _inr_per_dollar() * 2080, "hour"


def _quoted(row: Any) -> str | None:
    """The hourly rate as the posting states it, for work without promised hours."""
    if row["salary_period"] == "hour" and row["salary_max"] and row["salary_currency"] == "USD":
        low, high = row["salary_min"] or row["salary_max"], row["salary_max"]
    else:
        m = _HOURLY.search(row["description"] or "")
        if not m:
            return None
        low, high = float(m.group(1)), float(m.group(2) or m.group(1))
    return f"${low:g} an hour" if low == high else f"${low:g} to ${high:g} an hour"


def _is_gig(row: Any) -> bool:
    text = f"{row['title']}\n{row['description'] or ''}"
    return bool(_PER_TASK.search(text) or _POOL.search(text))


def _asks_full_time(row: Any, asks: tuple[int, int] | None) -> bool:
    if asks:
        return asks[0] >= FULL_TIME_HOURS
    return row["job_type"] != "part_time" and bool(_FT_TITLE.search(row["title"]) or _FULL_TIME.search(row["description"] or ""))


def _repeats(row: Any, kept: list[Any], quoted: str | None = None, rates: dict[int, str | None] | None = None) -> bool:
    """The same work again: a recruiter's copy under another name, or one company's second advert.

    For gigs (`quoted` is their hourly rate) the same rate and mostly the same words are enough.
    """
    words = matching.text_words(row["description"])
    for other in kept:
        if quoted and (rates or {}).get(other["id"]) == quoted:
            theirs = matching.text_words(other["description"])
            shorter = min(len(words), len(theirs))
            if shorter >= 20 and len(words & theirs) / shorter >= SAME_GIG:
                return True
        same_company = matching.norm_company(row["company"]) == matching.norm_company(other["company"])
        if apply_queue.overlap(row, other) >= (SAME_JOB if same_company else matching.SAME_TEXT):
            return True
    return False


def _round(value: float) -> int:
    return int(round(value, -3)) if value >= 10_000 else int(round(value, -2))


def body(view: Callable[[Any], dict]) -> dict[str, Any]:
    settings = db.get_settings()
    hours = float(settings.get("side_hours") or 25)
    hide, args = matching.visibility(settings, old=True)  # talent pools stay open for months; clients are checked below
    oldest = matching.oldest_shown(settings)
    where = " AND ".join(["status IN ('new', 'saved')", "job_type IN ('contract', 'part_time')", "score >= ?", "level != 'intern'",
                          # done from home, next to a full-time job in India
                          "(remote = 1 OR region IN ('remote_open', 'remote_unclear'))", *hide])
    found = []
    with db.connect() as conn:
        rows = conn.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY {matching.BEST_FIRST_SQL} DESC, id "
                            f"LIMIT {READ}", (MIN_SCORE, *args)).fetchall()
    for row in rows:
        asks = hours_a_week(f"{row['title']} {row['description'] or ''}")
        full = _asks_full_time(row, asks)
        # 15 hours a week of work never pays for 25, and a 40-hour contract is not to be had for 25
        at = (asks[0] if asks else 40) if full else min(hours, asks[1]) if asks else hours
        gig = _is_gig(row)  # nobody promises the hours, so a monthly figure would be made up
        if not gig and row["status"] == "new" and (row["posted_at"] or row["first_seen"])[:10] < oldest:
            continue  # a client who asked months ago has found someone
        found.append((row, {"monthly": None if gig else monthly(*_stated_pay(row), at), "at": at, "gig": gig,
                            "quoted": _quoted(row) if gig else None, "hours": list(asks) if asks else None,
                            "full_time": full, "locked": bool(_LOCKED.search(row["description"] or ""))}))
    # Real clients first, then what fits next to my job, then the best match.
    found.sort(key=lambda f: (f[1]["gig"], f[1]["full_time"], f[0]["job_type"] != "part_time" and not f[1]["hours"]))
    items, kept, rates = [], [], {}
    for row, facts in found:
        if row["status"] == "saved" or not _repeats(row, kept, facts["quoted"], rates):
            kept.append(row)
            rates[row["id"]] = facts["quoted"]
            items.append({"job": view(row), **facts})
    items = items[:LIMIT]
    return {"hours": hours, "items": items, "with_pay": sum(bool(i["monthly"]) for i in items)}


# ---------- a proposal ----------

_BUDGET = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?(?:\s*(?:-|\u2013|to)\s*\$?\s?\d[\d,]*(?:\.\d+)?)?", re.I)


def _title_of(text: str) -> str:
    """The first line of a pasted posting, when it reads like a title."""
    for line in (text or "").splitlines():
        line = " ".join(line.split()).strip(" -*#")
        if line:
            return line if 3 <= len(line) <= 120 and not line.endswith((".", ":", "!")) else ""
    return ""


def rate(text: str, hours: float) -> dict[str, Any] | None:
    """'$15.00-$30.00 Hourly' as rupees a month at my hours. Fixed prices are shown as they are."""
    found = _BUDGET.search(text or "")
    if not found:
        return None
    near = text[max(0, found.start() - 40):found.end() + 40]
    figures = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", found.group(0))]
    low, high = min(figures), max(figures)
    inr = _inr_per_dollar()
    shown = " ".join(found.group(0).split())
    if re.search(r"hour|/\s*hr|\bhr\b", near, re.I) and high <= 500:
        return {"kind": "hourly", "shown": shown, "monthly": monthly(low * inr * 2080, high * inr * 2080, "hour", hours)}
    return {"kind": "fixed", "shown": shown, "inr": money.format_inr(high * inr)}


def pseudo_job(title: str, text: str) -> dict[str, Any]:
    """A pasted posting in the shape the drafts read."""
    asks = extract_skills(f"{title} {text}")
    mine = {s.lower() for s in matching.profile()["skills"]}
    return {"title": title, "company": "", "description": text,
            "matched": json.dumps([s for s in asks if s.lower() in mine]),
            "missing": json.dumps([s for s in asks if s.lower() not in mine])}


# True, but no reason to hire anyone: named only when nothing better matches.
_BASICS = {"HTML", "CSS", "Git", "GitHub", "GitLab", "Agile", "Scrum", "Jira", "JSON", "Postman", "Bootstrap", "Linux", "SQL"}


def proposal(job: dict[str, Any], hours: float) -> dict[str, Any]:
    """A short proposal: what they need, proof from my resume, availability, one question."""
    who, text = drafts.me(), drafts.resume_text(job.get("resume_choice") or "")
    mine = sorted(drafts._mine(job), key=lambda s: s in _BASICS)  # stable: most-mentioned first otherwise
    asks = drafts.job_skills(job)
    stories = drafts.ranked_bullets(job, text, 2)
    title = (job.get("title") or "").strip()
    first = f'Your "{title}" posting' if title else "Your posting"
    if mine:
        first += f" needs {drafts._join(mine[:3])}, which I work with."
    else:
        first += " caught my eye. [Say in one line which part of it you can do.]"
    years = f" with {who['years']} of experience" if who["years"] else ""
    parts = ["Hi,", first]
    if stories:
        lines = [f"I'm {drafts._a(who['title'])}{years}. Recently I {drafts.first_person(stories[0]['text'])}."]
        if len(stories) > 1:
            lines.append(f"I also {drafts.first_person(stories[1]['text'])}.")
        parts.append(" ".join(lines))
    else:
        parts.append(f"I'm {drafts._a(who['title'])}{years}.")
    parts.append("How I'd start: [two short steps for this job, such as the first thing you would check or build].")
    wanted = hours_a_week(job.get("description") or "")
    parts.append(f"I can give this about {min(hours, wanted[1]) if wanted else hours:g} hours a week.")
    parts.append("One question before I estimate: [ask about the one thing in the posting that is unclear].")
    parts.append(f"Thanks,\n{who['first']}" if who["first"] else "Thanks")
    return {"title": title, "proposal": "\n\n".join(parts), "matched": mine,
            "missing": [s for s in asks if s not in mine], "covers": len(mine), "of": len(asks),
            "hours": list(wanted) if wanted else None,
            "full_time": bool(wanted and wanted[0] >= FULL_TIME_HOURS), "has_resume": bool(text)}
