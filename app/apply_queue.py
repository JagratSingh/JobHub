"""The apply queue: the day's best jobs, one at a time, from "ask for a referral" to "applied".

The list is picked once a day and stays put, so it is a list I can finish. A job I skip or hide is
replaced by the next best one. Nothing here applies to anything: every application is still sent by
my own click, in the one-click dialog or on the employer's page.
"""
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from . import apply as apply_mod
from . import db, matching, referrals

KEY = "apply_queue"
SIZE, MORE, MAX_SIZE = 10, 5, 40
MIN_SCORE = 50.0
# What the match score cannot see, in points. They order the day's list and change no score.
TOP_PAYER = 8           # on my list of companies that pay well
NEAR = 4                # remote, or in the city in My details: no move needed. Nothing extra when I would move
ONE_CLICK = 6           # JobHub fills the form; nothing extra while dry run is on, the form is not sent then
BELOW_HOPE = -15        # states its pay, and even the top is under what I ask for
FRESHER = -15           # written for people without experience
JUNIOR = -6             # a junior title that asks for no years
RULES = 5               # raise it when the picking changes: the day's list is then picked again
APPLIED_WITHIN = 90     # days: one application per company, then leave them alone
WAIT_DAYS = 2           # a referral counts most before applying: give the person two days
DONE = ("applied", "interview", "offer", "rejected")
_lock = threading.Lock()


def today() -> str:
    return datetime.now().astimezone().date().isoformat()


def _state() -> dict[str, Any]:
    state = db.kv_get(KEY) or {}
    if state.get("day") != today() or state.get("rules") != RULES:
        state = {"day": today(), "rules": RULES, "size": SIZE, "ids": [], "skipped": []}
    return state


def _utc_ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def waiting(asks: list[dict[str, Any]]) -> str | None:
    """The date to apply by when someone was asked in the last two days and has not answered."""
    fresh = [r["asked_at"] for r in asks if r["status"] == "asked" and r["asked_at"] and r["asked_at"] > _utc_ago(WAIT_DAYS)]
    if not fresh or any(r["status"] == "referred" for r in asks):
        return None
    then = datetime.strptime(max(fresh)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return (then.astimezone() + timedelta(days=WAIT_DAYS)).date().isoformat()


def _busy_companies(conn) -> set[str]:
    rows = conn.execute("SELECT company FROM jobs WHERE status IN ('applied', 'interview', 'offer') "
                        "AND COALESCE(applied_at, status_updated, '') >= ?", (_utc_ago(APPLIED_WITHIN),))
    return {matching.norm_company(r["company"]) for r in rows} - {""}


def _candidates(conn, settings: dict[str, Any], pay: float | None) -> list[Any]:
    """Saved jobs first (I already said yes to those), then the best fresh matches.

    Postings older than the limit in Settings are left out, unless I saved them.
    Part-time roles stay out: they are on the Side income screen.
    """
    hide, args = matching.visibility(settings)
    where = " AND ".join(["job_type != 'part_time'", "(status = 'saved' OR (status = 'new' AND score >= ?))", *hide])
    rows = conn.execute(f"SELECT *, {matching.BEST_FIRST_SQL} AS rank FROM jobs WHERE {where} "
                        "ORDER BY status = 'saved' DESC, rank DESC, id LIMIT 400", (MIN_SCORE, *args)).fetchall()
    return [r for r in rows if r["status"] == "saved" or not matching.below_pay(dict(r), pay)]


def overlap(a: Any, b: Any) -> float:
    return matching.text_overlap(matching.text_words(a["description"]), matching.text_words(b["description"]))


def same_posting(a: Any, b: Any) -> bool:
    """One job listed twice under two company names: LinkedIn has the employer, an aggregator its department."""
    return (matching.normalize_title(a["title"]) == matching.normalize_title(b["title"])
            and overlap(a, b) >= matching.SAME_TEXT)


def _one_click(row: Any) -> bool:
    return apply_mod.supported(dict(row)) is not None


_FRESHER = re.compile(r"\b(?:freshers?|graduates?|trainee|entry[- ]level|campus|no experience)\b", re.I)


def _worth(settings: dict[str, Any]) -> Callable[[Any], float]:
    """How much a job deserves one of today's places: its match and freshness, then what I want from a job."""
    from . import facts
    details = db.kv_get("profile") or {}
    hope, home = facts.annual_pay(details.get("expected_ctc")), matching.first_city(details.get("city") or "")
    moves = (details.get("willing_to_relocate") or "").strip().lower().startswith("yes")
    sends = not settings["apply"]["dry_run"]

    def worth(row: Any) -> float:
        points = row["rank"]
        points += TOP_PAYER * bool(row["top_payer"])
        points += NEAR * bool(not moves and (row["remote"] or (home and matching.first_city(row["location"]) == home)))
        points += ONE_CLICK * bool(sends and _one_click(row))
        if hope and row["salary_inr_max"] is not None and row["salary_inr_max"] < hope and row["salary_period"] != "once":
            points += BELOW_HOPE
        if _FRESHER.search(row["title"]) or (row["exp_max"] is not None and row["exp_max"] <= 1):
            points += FRESHER
        elif row["level"] == "junior" and not row["exp_min"]:
            points += JUNIOR
        return points
    return worth


def _fill(conn, state: dict[str, Any]) -> dict[int, Any]:
    """Top the list up to its size. Returns the rows by id."""
    from . import facts

    def load(ids: list[int]) -> dict[int, Any]:
        if not ids:
            return {}
        rows = conn.execute(f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
        return {r["id"]: r for r in rows}

    rows, skipped = load(state["ids"]), set(state["skipped"])
    # gone for good, put away, or closed by the employer before I got to it
    state["ids"] = [i for i in state["ids"] if i in rows and i not in skipped and rows[i]["status"] != "hidden"
                    and not (rows[i]["closed_at"] and rows[i]["status"] not in DONE)]
    if len(state["ids"]) < state["size"]:
        taken = {matching.norm_company(rows[i]["company"]) for i in state["ids"]} | _busy_companies(conn)
        have = set(state["ids"])
        settings = db.get_settings()
        candidates, worth = _candidates(conn, settings, facts.my_pay()), _worth(settings)
        points = {r["id"]: worth(r) for r in candidates}
        candidates.sort(key=lambda r: (r["status"] != "saved", -points[r["id"]], r["id"]))
        listed, picked = [rows[i] for i in state["ids"]], []

        for r in candidates:
            if len(state["ids"]) + len(picked) >= state["size"]:
                break
            company = matching.norm_company(r["company"]) or f"#{r['id']}"
            if r["id"] in have or r["id"] in skipped or company in taken:
                continue
            if r["status"] == "saved" and waiting(referrals.for_job(conn, r["id"])):
                continue  # asked yesterday: it comes back when the two days are up
            if any(same_posting(r, other) for other in (*listed, *picked)):
                continue
            taken.add(company)
            have.add(r["id"])
            picked.append(r)
        state["ids"] += [r["id"] for r in picked]
        rows = load(state["ids"])
    return rows


def _sending() -> dict[str, bool]:
    conf = db.get_settings()["apply"]
    return {"dry_run": bool(conf["dry_run"]), "skip_review": bool(conf["skip_review"])}


def body(view: Callable[[Any], dict]) -> dict[str, Any]:
    if not (db.kv_get("resume") or {}).get("skills"):
        return {"day": today(), "size": SIZE, "items": [], "done": 0, "left": 0, "waiting": 0, "can_add": False,
                "has_resume": False, **_sending()}
    with _lock:
        state = _state()
        before = {**state, "ids": list(state["ids"])}
        with db.connect() as conn:
            rows = _fill(conn, state)
            items = []
            for job_id in state["ids"]:
                row = rows[job_id]
                asks = referrals.for_job(conn, job_id)
                apply_on = waiting(asks)
                step = "done" if row["status"] in DONE else "waiting" if apply_on else "todo"
                items.append({"job": view(row), "step": step, "apply_on": apply_on if step == "waiting" else None,
                              "referrals": [{k: r[k] for k in ("id", "name", "status", "asked_at")} for r in asks],
                              "letter": bool((row["cover_letter"] or "").strip())})
        if state != before or not db.kv_get(KEY):
            db.kv_set(KEY, state)
    count = {s: sum(i["step"] == s for i in items) for s in ("todo", "waiting", "done")}
    return {"day": state["day"], "size": state["size"], "items": items, "done": count["done"], "left": count["todo"],
            "waiting": count["waiting"], "can_add": state["size"] < MAX_SIZE and len(items) >= state["size"],
            "has_resume": True, **_sending()}


def skip(job_id: int, undo: bool = False) -> None:
    """Not today. The job keeps its status and can come back another day."""
    with _lock:
        state = _state()
        state["skipped"] = [i for i in state["skipped"] if i != job_id] + ([] if undo else [job_id])
        if undo:
            state["ids"] = [job_id, *(i for i in state["ids"] if i != job_id)]
        db.kv_set(KEY, state)


def more() -> None:
    with _lock:
        state = _state()
        state["size"] = min(MAX_SIZE, state["size"] + MORE)
        db.kv_set(KEY, state)
