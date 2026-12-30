"""FastAPI app: JSON API under /api, built Angular frontend for everything else."""
import asyncio
import csv
import hashlib
import io
import json
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import alerts, apply_queue, cache, db, discover, drafts, events, facts, interviews, matching, money, \
    referrals, resume as resume_mod, side, sync, today, versions
from .skills import ALL_SKILLS, canonical
from .sources import capture

_PACKAGED = Path(__file__).parent / "static"            # inside the Docker image
_LOCAL = db.ROOT / "frontend" / "dist" / "frontend" / "browser"  # after `ng build` on the host
DIST = _PACKAGED if (_PACKAGED / "index.html").is_file() else _LOCAL
PAGE_SIZE = 30
FRESH_HOURS = 48
FOLLOW_UP_DAYS = 7
TRACKED = ("saved", "applied", "interview", "offer", "rejected")

NOT_BUILT = """<!doctype html><title>JobHub</title>
<body style="font-family:system-ui;max-width:40rem;margin:4rem auto;padding:0 1rem">
<h1>JobHub API is running</h1>
<p>The frontend is not built. Start the app with <code>docker compose up -d --build</code>.</p></body>"""


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    discover.load_seed()
    task = asyncio.create_task(sync.auto_sync_loop())
    # Set by a migration. Runs in a worker thread so the app stays usable; if the app stops
    # first, the flag is still set and it runs again on the next start.
    _upkeep = (asyncio.create_task(asyncio.to_thread(sync.maintenance))  # reference keeps it alive
               if db.kv_get("needs_recompute") else None)
    if _upkeep is None:
        cache.warm()  # first visitor after a start never pays for a cold disk
    yield
    task.cancel()


app = FastAPI(title="JobHub", lifespan=lifespan)

# Mutating requests that do not change any data a GET returns.
_NO_BUMP = {"/api/jobs/from-url", "/api/sync", "/api/sync/stop", "/api/alerts/test", "/api/alerts/find-chat",
            "/api/drafts/polish", "/api/profile/check", "/api/side/proposal"}


@app.middleware("http")
async def data_version(request: Request, call_next):
    """Every successful write under /api bumps the data version and reports it back."""
    response = await call_next(request)
    if (request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/")
            and response.status_code < 400):
        if request.url.path not in _NO_BUMP:
            cache.bump()
        response.headers["X-Data-Version"] = cache.version()
    return response


def conditional(request: Request, extra: str, build: Callable[[], Any]) -> Response:
    """JSON with a weak ETag tied to the data version: an unchanged refresh is a bodiless 304."""
    etag = f'W/"{cache.version()}:{extra}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, no-cache"})
    return JSONResponse(build(), headers={"ETag": etag, "Cache-Control": "private, no-cache",
                                          "X-Data-Version": cache.version()})


def _query_key(request: Request) -> str:
    items = sorted(request.query_params.multi_items())
    return hashlib.sha1(json.dumps(items).encode()).hexdigest()[:12]


# ---------- settings ----------

class JobSpySettings(BaseModel):
    sites: list[str] | None = None
    results_wanted: int | None = Field(default=None, ge=1, le=1000)
    hours_old: int | None = Field(default=None, ge=1, le=24 * 60)


class AdzunaSettings(BaseModel):
    app_id: str | None = None
    app_key: str | None = None


class ApplySettings(BaseModel):
    dry_run: bool | None = None
    skip_review: bool | None = None


class ExperienceSettings(BaseModel):
    max_over: float | None = Field(None, ge=0, le=10)
    show_over: bool | None = None


class FilterPreset(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    filters: dict[str, Any] = Field(default_factory=dict)


class AlertSettings(BaseModel):
    enabled: bool | None = None
    telegram_token: str | None = Field(None, max_length=200)  # blank keeps the stored token
    telegram_chat_id: str | None = Field(None, max_length=70)
    min_score: float | None = Field(None, ge=0, le=100)
    max_per_sync: int | None = Field(None, ge=1, le=30)
    clear_token: bool | None = None


class LlmSettings(BaseModel):
    enabled: bool | None = None
    url: str | None = Field(None, max_length=200)  # blank: Ollama on this computer
    model: str | None = Field(None, max_length=100)


class SettingsPatch(BaseModel):
    """Partial settings update. Omitted fields keep their stored value."""
    roles: list[str] | None = None
    title_keywords: list[str] | None = None
    exclude_title_keywords: list[str] | None = None
    title_filter: bool | None = None
    locations: list[str] | None = None
    show_senior: bool | None = None
    show_intern: bool | None = None
    hide_closed: bool | None = None
    max_age_days: int | None = Field(None, ge=0, le=365)
    experience: ExperienceSettings | None = None
    show_restricted_remote: bool | None = None
    relocation: bool | None = None
    top_payers: list[str] | None = None
    muted_companies: list[str] | None = None
    filter_presets: list[FilterPreset] | None = None
    sources: dict[str, bool] | None = None
    jobspy: JobSpySettings | None = None
    adzuna: AdzunaSettings | None = None
    auto_sync_hours: float | None = Field(default=None, ge=0, le=24 * 30)
    auto_full_nightly: bool | None = None
    apply: ApplySettings | None = None
    contract_search: bool | None = None
    alerts: AlertSettings | None = None
    llm: LlmSettings | None = None
    weekly_goal: int | None = Field(None, ge=1, le=100)
    side_hours: float | None = Field(None, ge=1, le=60)
    setup_dismissed: list[str] | None = None


def _clean_list(values: list[str]) -> list[str]:
    """Trim, drop blanks and case-insensitive duplicates, keep order."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        value = " ".join(value.split())
        if value and value.lower() not in seen:
            seen.add(value.lower())
            out.append(value)
    return out


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "frontend_built": (DIST / "index.html").is_file(), "data_version": cache.version()}


def _settings_view() -> dict[str, Any]:
    settings = db.get_settings()
    app_id, app_key = db.adzuna_keys(settings)
    settings["adzuna_ready"] = bool(app_id and app_key)
    fx = db.kv_get("fx") or {}
    settings["fx"] = {"source": fx.get("source"), "fetched": fx.get("fetched")}
    # The bot token is a password: never sent back, only whether one is set.
    a = settings["alerts"]
    settings["alerts"] = {**a, "telegram_token": "", "token_set": bool(a.get("telegram_token")),
                          "token_env": bool(os.environ.get("TELEGRAM_BOT_TOKEN")),
                          "last": db.kv_get("last_alert")}
    return settings


@app.get("/api/settings")
def get_settings(request: Request) -> Response:
    return conditional(request, "settings", _settings_view)


_RECOMPUTE_KEYS = ("title_keywords", "exclude_title_keywords", "top_payers")
_PRUNE_KEYS = ("title_keywords", "exclude_title_keywords", "title_filter", "muted_companies")


@app.put("/api/settings")
def put_settings(patch: SettingsPatch) -> dict[str, Any]:
    data = patch.model_dump(exclude_none=True)
    for key in ("roles", "title_keywords", "exclude_title_keywords", "locations", "top_payers",
                "muted_companies", "setup_dismissed"):
        if key in data:
            data[key] = _clean_list(data[key])
    if "sources" in data:
        unknown = set(data["sources"]) - set(db.DEFAULT_SETTINGS["sources"])
        if unknown:
            raise HTTPException(422, f"Unknown source(s): {', '.join(sorted(unknown))}")
    before = db.get_settings()
    if "alerts" in data:
        a = data["alerts"]
        token = (a.pop("telegram_token", "") or "").strip()
        if a.pop("clear_token", False):
            a["telegram_token"] = ""
        elif token:  # blank keeps the stored one: the screen never receives it
            if not alerts.TOKEN_RE.fullmatch(token):
                raise HTTPException(422, "That does not look like a bot token (it should be like 123456789:AA...).")
            a["telegram_token"] = token
        if "telegram_chat_id" in a:
            a["telegram_chat_id"] = a["telegram_chat_id"].strip()
            if a["telegram_chat_id"] and not alerts.CHAT_RE.fullmatch(a["telegram_chat_id"]):
                raise HTTPException(422, "The chat id is a number like 123456789 (Find my chat fills it in).")
        if a.get("enabled") and not before["alerts"].get("enabled"):
            a["enabled_at"] = db.now()  # only jobs found from now on: no flood of old matches
    if "llm" in data:
        url = (data["llm"].get("url") or "").strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[^\s/]+(?::\d+)?(?:/\S*)?", url):
            raise HTTPException(422, "The model address must look like http://localhost:11434.")
        if "url" in data["llm"]:
            data["llm"]["url"] = url
        if "model" in data["llm"]:
            data["llm"]["model"] = data["llm"]["model"].strip() or "llama3.2:3b"
    db.save_settings(data)
    after = db.get_settings()
    if any(after.get(k) != before.get(k) for k in _RECOMPUTE_KEYS) or \
            after["experience"]["max_over"] != before["experience"]["max_over"]:
        matching.recompute_all()
    if any(after.get(k) != before.get(k) for k in _PRUNE_KEYS):
        sync.prune(after)
    cache.bump()
    return _settings_view()


# ---------- resume ----------

class ResumeEdit(BaseModel):
    skills: list[str] | None = None
    years: float | None = Field(default=None, ge=0, le=60)
    roles: list[str] | None = None
    title_keywords: list[str] | None = None
    name: str | None = None


def _resume_view() -> dict[str, Any]:
    data = db.kv_get("resume") or {}
    settings = db.get_settings()
    return {
        "uploaded": bool(data.get("filename")), "filename": data.get("filename"),
        "uploaded_at": data.get("uploaded_at"), "name": data.get("name", ""),
        "skills": data.get("skills", []), "years": data.get("years"),
        "roles": settings["roles"], "title_keywords": settings["title_keywords"],
        "exclude_title_keywords": settings.get("exclude_title_keywords", []),
        "max_over": settings["experience"]["max_over"],
        "chars": len(data.get("text", "")), "all_skills": ALL_SKILLS,
        "implied": drafts.implied_skills(),
        "versions": [versions.public(v) for v in versions.all_versions()],
    }


@app.get("/api/resume")
def get_resume(request: Request) -> Response:
    return conditional(request, "resume", _resume_view)


@app.post("/api/resume")
async def upload_resume(file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "That file is over 10 MB.")
    name = Path(file.filename or "resume").name
    try:
        parsed = await asyncio.to_thread(resume_mod.parse, name, data)
    except resume_mod.ResumeError as exc:
        raise HTTPException(422, str(exc)) from exc
    ext = name.rsplit(".", 1)[-1].lower()
    for old in db.DATA_DIR.glob("resume.*"):
        old.unlink(missing_ok=True)
    (db.DATA_DIR / f"resume.{ext}").write_bytes(data)
    previous = db.kv_get("resume") or {}
    parsed["uploaded_at"] = db.now()
    parsed["sha1"] = hashlib.sha1(data).hexdigest()  # tells resume versions apart in the reply stats
    parsed["name"] = parsed.get("name") or previous.get("name", "")
    db.kv_set("resume", parsed)
    db.save_settings({"roles": parsed["roles"], "title_keywords": parsed["title_keywords"]})
    rescored = await asyncio.to_thread(matching.recompute_all)
    cache.bump()
    return {**_resume_view(), "rescored": rescored}


@app.post("/api/resume/versions")
async def add_resume_version(file: UploadFile = File(...), label: str = Form("")) -> dict[str, Any]:
    """Another version of my resume, to pick per job. The main resume still drives the scores."""
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "That file is over 10 MB.")
    try:
        await asyncio.to_thread(versions.add, label, Path(file.filename or "resume").name, data)
    except (resume_mod.ResumeError, versions.VersionError) as exc:
        raise HTTPException(422, str(exc)) from exc
    cache.bump()
    return _resume_view()


@app.delete("/api/resume/versions/{version_id}")
def delete_resume_version(version_id: str) -> dict[str, Any]:
    if not versions.remove(version_id):
        raise HTTPException(404, "That version is no longer here.")
    cache.bump()
    return _resume_view()


@app.put("/api/resume")
async def edit_resume(edit: ResumeEdit) -> dict[str, Any]:
    data = db.kv_get("resume") or {}
    if edit.skills is not None:
        data["skills"] = _clean_list([canonical(x) for x in edit.skills])
    if edit.years is not None:
        data["years"] = edit.years
    if edit.name is not None:
        data["name"] = edit.name.strip()
    db.kv_set("resume", data)
    patch: dict[str, Any] = {}
    if edit.roles is not None:
        patch["roles"] = _clean_list(edit.roles)
    if edit.title_keywords is not None:
        patch["title_keywords"] = _clean_list(edit.title_keywords)
    if patch:
        db.save_settings(patch)
    rescored = await asyncio.to_thread(matching.recompute_all)
    if "title_keywords" in patch:
        await asyncio.to_thread(sync.prune)
    cache.bump()
    return {**_resume_view(), "rescored": rescored}


# ---------- jobs ----------

LIST_COLUMNS = ("id, source, company, title, location, remote, url, salary, posted_at, first_seen, "
                "last_seen, score, status, senior, intern, applied_at, notes, status_updated, "
                "exp_min, exp_max, exp_source, level, fit, region, salary_inr_min, salary_inr_max, "
                "salary_currency, salary_period, top_payer, closed_at, closed_reason, follow_up_on, job_type")
NO_TEXT_SQL = f"length(jobs.description) < {matching.NO_TEXT} AS no_text"


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()


def _follow_up_cutoff() -> str:
    """Applications older than this date (UTC) with no follow-up date set are due a nudge."""
    return (datetime.now(timezone.utc) - timedelta(days=FOLLOW_UP_DAYS)).strftime("%Y-%m-%d")


def _day_stamp() -> str:
    """Part of every memo key whose answer moves with the calendar (follow-ups, "this week")."""
    return f"{_today()}|{_follow_up_cutoff()}"


def _follow_up_due(job: dict[str, Any], today: str) -> bool:
    if job["status"] != "applied":
        return False
    if job.get("follow_up_on"):
        return job["follow_up_on"][:10] <= today
    since = job.get("status_updated") or job.get("applied_at")
    return bool(since) and since[:10] <= _follow_up_cutoff()


def _follow_up_sql() -> tuple[str, list[str]]:
    """_follow_up_due() in SQL, so the list filters before paging and the tile counts the same rows."""
    return ("(status = 'applied' AND CASE WHEN COALESCE(follow_up_on, '') != '' "
            "THEN substr(follow_up_on, 1, 10) <= ? "
            "ELSE substr(COALESCE(NULLIF(status_updated, ''), NULLIF(applied_at, ''), '9999'), 1, 10) <= ? END)",
            [_today(), _follow_up_cutoff()])


def _job(row, last_started: str | None, full: bool = False) -> dict[str, Any]:
    job = dict(row)
    job["remote"] = bool(job["remote"])
    job["senior"], job["intern"] = bool(job["senior"]), bool(job["intern"])
    job["top_payer"] = bool(job.get("top_payer"))
    job["source_label"] = sync.LABELS.get(job["source"], job["source"])
    # Stored by the sync: removed = gone from the employer's board; unseen = its source stopped
    # listing it 10+ days ago (judged only from sources and companies the sync really checked).
    job["closed"] = bool(job.get("closed_at"))
    job["removed"] = job["closed"] and job.get("closed_reason") != "unseen"
    job["is_new"] = bool(last_started and job["first_seen"] >= last_started and job["status"] == "new")
    posted = job.get("posted_at") or job["first_seen"]
    job["is_fresh"] = posted >= _ago(FRESH_HOURS / 24)
    job["is_old"] = job["status"] in ("new", "saved") and posted[:10] < (matching.oldest_shown(db.get_settings()) or "")
    job["no_text"] = bool(job["no_text"]) if "no_text" in job else len(job.get("description") or "") < matching.NO_TEXT
    job["follow_up"] = _follow_up_due(job, _today())
    if job.get("salary_inr_max") is not None:
        job["salary_inr"] = money.inr_label(job) if job.get("salary_currency") != "INR" else None
        job["salary_inr_lpa"] = (round(job["salary_inr_max"] / 1e5, 1)
                                 if job.get("salary_period") != "once" else None)
    else:
        job["salary_inr"], job["salary_inr_lpa"] = None, None
    job["below_pay"] = matching.below_pay(job, facts.my_pay())
    if full:
        job["matched"] = json.loads(job.get("matched") or "[]")
        job["missing"] = json.loads(job.get("missing") or "[]")
        from . import apply as apply_mod
        job["auto_apply"] = apply_mod.supported(job) is not None
    return job


def _fts_query(q: str) -> str:
    words = re.findall(r"[\w+#.]+", q, re.UNICODE)[:8]
    return " ".join(f'"{w}"*' for w in words)


visibility = matching.visibility  # the default hides; shared with the stats tiles and the alerts


_REGIONS = {"india": ("india",), "remote": ("remote_open", "remote_unclear", "remote_restricted"),
            "remote_open": ("remote_open",), "remote_unclear": ("remote_unclear",), "abroad": ("abroad",)}
JOB_TYPE_LABELS = {"full_time": "Full-time", "contract": "Contract or freelance", "part_time": "Part-time",
                   "": "Not stated"}


def _list_body(q: str = "", status: str = "", source: str = "", location: str = "",
               remote: bool | None = None, min_score: float = 0, days: int = 0, sort: str = "best",
               page: int = 1, senior: bool | None = None, intern: bool | None = None,
               closed: bool | None = None, only_new: bool = False, over: bool | None = None,
               region: str = "", restricted: bool | None = None, top: bool = False,
               min_lpa: float = 0, job_type: str = "", old: bool | None = None) -> dict[str, Any]:
    settings = db.get_settings()
    last = db.kv_get("last_sync") or {}
    last_started = last.get("started")
    where, args = [], []
    join = ""
    if q.strip():
        match = _fts_query(q)
        if match:
            join = "JOIN jobs_fts ON jobs_fts.rowid = jobs.id"
            where.append("jobs_fts MATCH ?")
            args.append(match)
    tracked = status in db.STATUSES and status not in ("new",)
    if status == "all":
        pass
    elif status == "tracked":
        where.append(f"status IN ({','.join(repr(s) for s in TRACKED)})")
        tracked = True
    elif status == "follow_up":
        due, due_args = _follow_up_sql()
        where.append(due)
        args += due_args
        tracked = True
    elif status in db.STATUSES:
        where.append("status = ?")
        args.append(status)
    else:
        where.append("status != 'hidden'")
    if source:
        where.append("source = ?")
        args.append(source)
    if location.strip():
        where.append("location LIKE ?")
        args.append(f"%{location.strip()}%")
    if remote is not None:
        where.append("remote = ?")
        args.append(int(remote))
    if region in _REGIONS:
        where.append(f"region IN ({','.join('?' * len(_REGIONS[region]))})")
        args.extend(_REGIONS[region])
    if job_type in matching.JOB_TYPES:
        where.append("job_type = ?")
        args.append(job_type)
    if top:
        where.append("top_payer = 1")
    if min_lpa > 0:
        where.append("salary_inr_max >= ? AND salary_period != 'once'")
        args.append(min_lpa * 1e5)
    if min_score > 0:
        where.append("score >= ?")
        args.append(min_score)
    if days > 0:
        where.append("COALESCE(posted_at, first_seen) >= ?")
        args.append(_ago(days))
    if sort == "fresh":
        where.append("COALESCE(posted_at, first_seen) >= ?")
        args.append(_ago(3))
    if only_new and last_started:
        where.append("first_seen >= ? AND status = 'new'")
        args.append(last_started)
    if not tracked:  # things I am already tracking are never filtered away
        hide, hide_args = visibility(settings, senior=senior, intern=intern, over=over,
                                     restricted=restricted, closed=closed,
                                     # "last 60 days" asks for more than the usual limit shows
                                     old=old or (days > int(settings.get("max_age_days") or 0)) or None)
        where += hide
        args += hide_args
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    order = {"date": "COALESCE(posted_at, first_seen) DESC, score DESC",
             "salary": "salary_inr_max IS NULL, salary_inr_max DESC, score DESC",
             # what is still open to me first; jobs I already applied to or lost after them
             "best": f"jobs.status IN ('new', 'saved') DESC, {matching.BEST_FIRST_SQL} DESC, jobs.id"}.get(
        sort, "score DESC, COALESCE(posted_at, first_seen) DESC")
    cols = ", ".join([*(f"jobs.{c.strip()}" for c in LIST_COLUMNS.split(",")), NO_TEXT_SQL])
    with db.connect() as conn:
        total = conn.execute(f"SELECT count(*) FROM jobs {join} {clause}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT {cols} FROM jobs {join} {clause} ORDER BY {order} LIMIT ? OFFSET ?",
            (*args, PAGE_SIZE, (page - 1) * PAGE_SIZE)).fetchall()
    items = [_job(r, last_started) for r in rows]
    return {"items": items, "total": total, "page": page, "pages": max(1, -(-total // PAGE_SIZE))}


def _list_key(params: dict[str, Any]) -> tuple:
    """Memo key of one list request. The day is part of it: follow-ups and "fresh" move with the date."""
    return ("jobs", _day_stamp(), tuple(sorted(params.items())))


DEFAULT_LIST = dict(q="", status="", source="", location="", remote=None, min_score=0, days=0, sort="best",
                    page=1, senior=None, intern=None, closed=None, only_new=False, over=None, region="",
                    restricted=None, top=False, min_lpa=0, job_type="", old=None)


@app.get("/api/jobs")
def list_jobs(
    request: Request,
    q: str = "", status: str = "", source: str = "", location: str = "",
    remote: bool | None = None, min_score: float = 0, days: int = 0,
    sort: str = "best", page: int = Query(1, ge=1),
    senior: bool | None = None, intern: bool | None = None, closed: bool | None = None,
    only_new: bool = False, over: bool | None = None, region: str = "",
    restricted: bool | None = None, top: bool = False, min_lpa: float = Query(0, ge=0, le=1000),
    job_type: str = "", old: bool | None = None,
) -> Response:
    params = dict(q=q, status=status, source=source, location=location, remote=remote,
                  min_score=min_score, days=days, sort=sort, page=page, senior=senior, intern=intern,
                  closed=closed, only_new=only_new, over=over, region=region, restricted=restricted,
                  top=top, min_lpa=min_lpa, job_type=job_type, old=old)
    key = _list_key(params)
    return conditional(request, f"{_query_key(request)}:{_day_stamp()}",
                       lambda: cache.memo(key, lambda: _list_body(**params)))


def _applied_here(conn, row) -> list[dict[str, Any]]:
    """Other jobs at the same company I applied to in the last 90 days."""
    me = matching.norm_company(row["company"])
    if not me:
        return []
    rows = conn.execute(
        "SELECT id, title, company, status, applied_at FROM jobs WHERE id != ? AND applied_at >= ? "
        "AND status IN ('applied', 'interview', 'offer')", (row["id"], _ago(90))).fetchall()
    return [{"id": r["id"], "title": r["title"], "status": r["status"], "applied_at": r["applied_at"]}
            for r in rows if matching.norm_company(r["company"]) == me]


def _job_body(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "That job is no longer here.")
        applied_here = _applied_here(conn, row)
        history = events.for_job(conn, job_id)
        asks = referrals.for_job(conn, job_id)
        rounds = interviews.for_job(conn, job_id)
    last = db.kv_get("last_sync") or {}
    job = _job(row, last.get("started"), full=True)
    job["breakdown"] = matching.breakdown(row)
    job["applied_here"] = applied_here
    job["events"] = [{**e, "resume_label": events.resume_label(e["resume"]) if e["resume"] else None}
                     for e in history]
    job["referrals"] = asks
    job["interviews"] = rounds
    return job


@app.get("/api/jobs/{job_id}")
def get_job(request: Request, job_id: int) -> Response:
    return conditional(request, f"job{job_id}", lambda: cache.memo(("job", job_id), lambda: _job_body(job_id)))


class JobPatch(BaseModel):
    status: str | None = None
    notes: str | None = Field(default=None, max_length=20000)
    applied_at: str | None = None
    follow_up_on: str | None = Field(default=None, max_length=10)
    cover_letter: str | None = Field(default=None, max_length=20000)
    resume_choice: str | None = Field(default=None, max_length=20)  # '' = the main resume


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: int, patch: JobPatch) -> dict[str, Any]:
    if patch.status is not None and patch.status not in db.STATUSES:
        raise HTTPException(422, f"Status must be one of: {', '.join(db.STATUSES)}")
    if patch.follow_up_on and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", patch.follow_up_on):
        raise HTTPException(422, "Follow-up date must look like 2026-11-20")
    if patch.resume_choice and not versions.get(patch.resume_choice):
        raise HTTPException(422, "That resume version is no longer here.")
    resume = None
    if patch.status == "applied":  # read before the write lock
        choice = patch.resume_choice
        if choice is None:
            with db.connect() as conn:
                found = conn.execute("SELECT resume_choice FROM jobs WHERE id = ?", (job_id,)).fetchone()
            choice = found["resume_choice"] if found else ""
        resume = events.resume_version(choice or "")
    with db.connect() as conn:
        row = conn.execute("SELECT status, applied_at, score FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "That job is no longer here.")
        if patch.status is not None and patch.status != row["status"]:
            conn.execute("UPDATE jobs SET status = ?, status_updated = ? WHERE id = ?",
                         (patch.status, db.now(), job_id))
            events.record(conn, job_id, row["status"], patch.status, "app", resume, row["score"])
            if patch.status in ("applied", "interview", "offer") and not row["applied_at"]:
                conn.execute("UPDATE jobs SET applied_at = ? WHERE id = ?", (db.now(), job_id))
            elif patch.status in ("new", "saved", "hidden") and patch.applied_at is None:
                # "Mark applied" undone: it no longer counts as an application
                conn.execute("UPDATE jobs SET applied_at = NULL, follow_up_on = NULL WHERE id = ?", (job_id,))
        if patch.notes is not None:
            conn.execute("UPDATE jobs SET notes = ? WHERE id = ?", (patch.notes, job_id))
        if patch.applied_at is not None:
            conn.execute("UPDATE jobs SET applied_at = ? WHERE id = ?", (patch.applied_at or None, job_id))
        if patch.follow_up_on is not None:
            conn.execute("UPDATE jobs SET follow_up_on = ? WHERE id = ?", (patch.follow_up_on or None, job_id))
        if patch.cover_letter is not None:
            conn.execute("UPDATE jobs SET cover_letter = ? WHERE id = ?", (patch.cover_letter.strip(), job_id))
        if patch.resume_choice is not None:
            conn.execute("UPDATE jobs SET resume_choice = ? WHERE id = ?", (patch.resume_choice, job_id))
    cache.bump()
    return _job_body(job_id)


class ManualJob(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    company: str = Field(default="", max_length=200)
    location: str = Field(default="", max_length=300)
    remote: bool = False
    url: str = Field(default="", max_length=2000)
    description: str = Field(default="", max_length=100000)
    salary: str | None = None
    posted_at: str | None = None
    status: str = "saved"


@app.post("/api/jobs")
def add_job(job: ManualJob) -> dict[str, Any]:
    if job.status not in db.STATUSES:
        raise HTTPException(422, "Unknown status")
    if job.url and not job.url.lower().startswith(("http://", "https://")):
        raise HTTPException(422, "The link must start with http:// or https://")
    import sqlite3
    data = job.model_dump()
    data.update(source="manual", external_id=job.url or f"{job.company}:{job.title}:{time.time_ns()}")
    if job.status in ("applied", "interview", "offer"):
        data["applied_at"] = db.now()
    resume = events.resume_version() if job.status == "applied" else None
    conn = sqlite3.connect(db.db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        created = sync.store_job(conn, data, matching.profile())
        row = conn.execute("SELECT id, score FROM jobs WHERE uid = ?", (f"manual:{data['external_id']}",)).fetchone()
        if row and created:
            events.record(conn, row["id"], None, job.status, "manual", resume, row["score"])
            conn.commit()
        if not row:  # merged into a job that was already stored
            key = matching.dedup_key(job.company, job.title, job.location, job.remote)
            row = conn.execute("SELECT id, score FROM jobs WHERE dedup_key = ?", (key,)).fetchone()
            if row:
                moved = conn.execute(
                    "UPDATE jobs SET status = ?, status_updated = ?, "
                    "applied_at = CASE WHEN ? IN ('applied', 'interview', 'offer') THEN COALESCE(applied_at, ?) "
                    "ELSE applied_at END WHERE id = ? AND status = 'new'",
                    (job.status, db.now(), job.status, db.now(), row["id"])).rowcount
                if moved:
                    events.record(conn, row["id"], "new", job.status, "manual", resume, row["score"])
                conn.commit()
    finally:
        conn.close()
    if not row:
        raise HTTPException(500, "Could not save that job.")
    cache.bump()
    return _job_body(row["id"])


_CLOSED_TEXT = re.compile(
    r"no longer (?:accepting applications|available|open|active)|position has been filled|"
    r"job (?:is|has been) (?:closed|filled|removed)|this (?:job|position|posting) (?:has )?(?:expired|closed)|"
    r"(?:job|posting|position) (?:is )?no longer (?:exists|listed)|couldn'?t find (?:that|this) job|"
    r"job not found|the page you are looking for", re.I)


SAYS_CLOSED = "The page says the job is closed or no longer accepting applications"


def _api_check_url(job: dict[str, Any]) -> str | None:
    """A per-job API URL that says when the posting is gone (Greenhouse, Lever, freehire.me)."""
    _, _, ext = job["uid"].partition(":")
    slug, _, jid = ext.partition(":")
    if job["source"] == "greenhouse" and slug and jid:
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}"
    if job["source"] == "lever" and slug and jid:
        return f"https://api.lever.co/v0/postings/{slug}/{jid}"
    if job["source"] == "freehire" and ext:
        return f"https://freehire.me/api/v1/jobs/{ext}"
    return None


async def check_open(job: dict[str, Any], transport: Any = None) -> tuple[bool | None, str]:
    """(open?, why). None when the site could not be read (blocked, timeout): unknown, not closed."""
    import httpx
    url = _api_check_url(job) or job.get("url_direct") or job.get("url")
    if not url:
        return None, "No link to check"
    async with httpx.AsyncClient(headers={"User-Agent": sync.UA, "Accept": "text/html,application/json,*/*"},
                                 timeout=20, follow_redirects=True, transport=transport) as client:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            return None, f"Could not reach the site ({type(exc).__name__})"
    if response.status_code in (404, 410):
        return False, "The posting is gone (the site answers 404)"
    if response.status_code in (401, 403, 429) or response.status_code >= 500:
        return None, f"The site would not show the page (HTTP {response.status_code}). Open it to check."
    if job["source"] == "freehire":  # its record says so in a field; the text is the job's own
        try:
            closed = (response.json().get("data") or {}).get("closed_at")
        except (ValueError, AttributeError):
            return None, "freehire.me gave no clear answer. Open it to check."
        return (False, "freehire.me lists it as closed") if closed else (True, "Still open")
    final = str(response.url)
    if final.rstrip("/") != url.rstrip("/"):
        start, end = re.findall(r"\d{4,}", url), re.findall(r"\d{4,}", final)
        if start and not set(start) & set(end):
            return False, "The link now redirects away from the job (usually the careers home page)"
    if _CLOSED_TEXT.search(response.text[:400_000]):
        return False, SAYS_CLOSED
    return True, "Still open"


@app.post("/api/jobs/{job_id}/check")
async def check_job(job_id: int, auto: bool = False) -> dict[str, Any]:
    """Liveness check right before applying (idea from career-ops). A closed posting is marked removed.

    auto: the Apply list checks a job by itself when no sync has confirmed it for a day. A page can hold
    the words "job not found" in its code, so a check I did not ask for only acts on a clear answer.
    """
    with db.connect() as conn:
        row = conn.execute("SELECT id, uid, source, url, url_direct FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "That job is no longer here.")
    is_open, why = await check_open(dict(row))
    if auto and why == SAYS_CLOSED:
        is_open, why = None, "The page may say this job is closed. Open it to check before you write anything."
    with db.connect() as conn:
        if is_open is False:
            conn.execute("UPDATE jobs SET closed_at = COALESCE(closed_at, ?), closed_reason = 'removed' WHERE id = ?",
                         (db.now(), job_id))
        elif is_open:
            conn.execute("UPDATE jobs SET closed_at = NULL, closed_reason = NULL, last_seen = ? WHERE id = ?",
                         (db.now(), job_id))
    cache.bump()
    return {"open": is_open, "reason": why, "job": _job_body(job_id)}


class FromUrl(BaseModel):
    url: str = Field(min_length=4, max_length=2000)


@app.post("/api/jobs/from-url")
async def job_from_url(body: FromUrl) -> dict[str, Any]:
    """Read the page and hand back editable fields. Nothing is stored until POST /api/jobs."""
    url = body.url.strip()
    if "//" not in url:
        url = "https://" + url
    try:
        return await capture.fetch(url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# ---------- stats ----------

def _streak(days_with_applications: set[str]) -> int:
    today = datetime.now().astimezone().date()
    day = today if today.isoformat() in days_with_applications else today - timedelta(days=1)
    streak = 0
    while day.isoformat() in days_with_applications:
        streak += 1
        day -= timedelta(days=1)
    return streak


REGION_LABELS = {"india": "India", "remote_open": "Remote, open to India",
                 "remote_unclear": "Remote, eligibility not stated",
                 "remote_restricted": "Remote, other countries", "abroad": "Abroad with relocation",
                 "unknown": "Other"}


def _stats_body() -> dict[str, Any]:
    last = db.kv_get("last_sync") or {}
    settings = db.get_settings()
    hide, hide_args = visibility(settings)
    visible = " AND ".join(["status != 'hidden'", *hide])
    # Region counts always include remote jobs limited to other countries: the Jobs screen's
    # toggle can show them without saving the setting, and leaves them out of "Remote" otherwise.
    region_hide, region_args = visibility(settings, restricted=True)
    region_visible = " AND ".join(["status != 'hidden'", *region_hide])
    due, due_args = _follow_up_sql()
    with db.connect() as conn:
        by_status = {r[0]: r[1] for r in conn.execute("SELECT status, count(*) FROM jobs GROUP BY status")}
        by_source = [{"source": r[0], "label": sync.LABELS.get(r[0], r[0]), "count": r[1]}
                     for r in conn.execute(
                         f"SELECT source, count(*) FROM jobs WHERE {visible} GROUP BY source ORDER BY 2 DESC",
                         hide_args)]
        by_region = [{"region": r[0], "label": REGION_LABELS.get(r[0], r[0]), "count": r[1]}
                     for r in conn.execute(
                         f"SELECT region, count(*) FROM jobs WHERE {region_visible} GROUP BY region ORDER BY 2 DESC",
                         region_args)]
        by_job_type = [{"job_type": r[0], "label": JOB_TYPE_LABELS.get(r[0], r[0]), "count": r[1]}
                       for r in conn.execute(
                           f"SELECT job_type, count(*) FROM jobs WHERE {visible} GROUP BY job_type ORDER BY 2 DESC",
                           hide_args)]
        follow_ups = conn.execute(f"SELECT count(*) FROM jobs WHERE {due}", due_args).fetchone()[0]
        new = conn.execute(
            f"SELECT count(*) FROM jobs WHERE {visible} AND status = 'new' AND first_seen >= ?",
            (*hide_args, last.get("started") or "9999")).fetchone()[0]
        applied_rows = conn.execute(
            "SELECT applied_at FROM jobs WHERE applied_at IS NOT NULL "
            "AND status IN ('applied', 'interview', 'offer', 'rejected')").fetchall()
        companies = conn.execute("SELECT count(*) FROM companies WHERE enabled = 1").fetchone()[0]
        top = conn.execute(f"SELECT count(*) FROM jobs WHERE {visible} AND top_payer = 1", hide_args).fetchone()[0]
        fits = conn.execute(f"SELECT count(*) FROM jobs WHERE {visible}", hide_args).fetchone()[0]
    local_days, this_week = set(), 0
    now_local = datetime.now().astimezone()
    week_start = (now_local - timedelta(days=now_local.weekday())).date()
    for r in applied_rows:
        stamp = r["applied_at"]
        try:
            when = datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).astimezone()
        except ValueError:
            continue
        local_days.add(when.date().isoformat())
        this_week += when.date() >= week_start
    resume = db.kv_get("resume") or {}
    name = (resume.get("name") or (db.kv_get("profile") or {}).get("full_name") or "").split(" ")[0]
    return {
        "name": name, "total": sum(v for k, v in by_status.items() if k != "hidden"), "visible": fits,
        "by_status": {s: by_status.get(s, 0) for s in db.STATUSES}, "by_source": by_source,
        "by_region": by_region, "by_job_type": by_job_type, "new_since_sync": new, "applied_this_week": this_week,
        "streak": _streak(local_days), "follow_ups": follow_ups, "top_payers": top,
        "companies": companies,
        "last_sync": {k: last.get(k) for k in ("started", "finished", "new", "discovered", "mode")},
        "has_resume": bool(resume.get("skills")),
    }


def stats_cached() -> dict[str, Any]:
    # "applied this week", the streak and the follow-ups depend on the date
    return cache.memo(("stats", _day_stamp()), _stats_body)


@app.get("/api/stats")
def stats(request: Request) -> Response:
    return conditional(request, "stats" + _day_stamp(), stats_cached)


def _card_view() -> Callable[[Any], dict[str, Any]]:
    """A job row as the Today, Apply queue and Side income cards need it."""
    started = (db.kv_get("last_sync") or {}).get("started")
    drop = ("description", "matched", "missing", "notes", "cover_letter", "uid", "dedup_key")

    def view(row: Any) -> dict[str, Any]:
        job = _job(row, started)
        job["auto_apply"] = _apply.supported(job) is not None
        return {k: v for k, v in job.items() if k not in drop}

    return view


def _today_body() -> dict[str, Any]:
    return today.body(_card_view(), _follow_up_sql(), stats_cached())


def _hour_stamp() -> str:
    return f"{_day_stamp()}|{datetime.now().hour}"


def today_cached() -> dict[str, Any]:
    return cache.memo(("today", _hour_stamp()), _today_body)  # by the hour: interviews pass, syncs age


@app.get("/api/today")
def today_screen(request: Request) -> Response:
    """Everything the Today screen shows, in one request."""
    return conditional(request, "today" + _hour_stamp(), today_cached)


# ---------- the apply queue and side income ----------

@app.get("/api/queue")
def queue(request: Request) -> Response:
    """Today's list of jobs to apply to. Picked once a day; every application is still my click."""
    return conditional(request, "queue" + _hour_stamp(),
                       lambda: cache.memo(("queue", _hour_stamp()), lambda: apply_queue.body(_card_view())))


class QueueSkip(BaseModel):
    job_id: int
    undo: bool = False


@app.post("/api/queue/skip")
def queue_skip(body: QueueSkip) -> dict[str, Any]:
    apply_queue.skip(body.job_id, body.undo)
    cache.bump()
    return apply_queue.body(_card_view())


@app.post("/api/queue/more")
def queue_more() -> dict[str, Any]:
    apply_queue.more()
    cache.bump()
    return apply_queue.body(_card_view())


@app.get("/api/side")
def side_income(request: Request) -> Response:
    return conditional(request, "side" + _day_stamp(),
                       lambda: cache.memo(("side", _day_stamp()), lambda: side.body(_card_view())))


class ProposalBody(BaseModel):
    """Either a job JobHub already has, or the text of a posting I paste."""
    job_id: int | None = None
    title: str = Field("", max_length=300)
    text: str = Field("", max_length=30000)


@app.post("/api/side/proposal")
def side_proposal(body: ProposalBody) -> dict[str, Any]:
    """A draft to copy. Nothing is stored and nothing is sent."""
    hours = float(db.get_settings().get("side_hours") or 25)
    if body.job_id:
        return {**side.proposal(drafts._load_job(body.job_id), hours), "rate": None}
    text = body.text.strip()
    if len(text) < 40:
        raise HTTPException(422, "Paste the whole posting: the description is what the draft is built from.")
    title = body.title.strip() or side._title_of(text)
    return {**side.proposal(side.pseudo_job(title, text), hours), "rate": side.rate(text, hours)}


@app.get("/api/insights")
def insights(request: Request) -> Response:
    """Reply and interview rates: overall, by source, resume, score band and posting freshness."""
    return conditional(request, "insights", lambda: cache.memo(("insights",), lambda: events.insights(sync.LABELS)))


# ---------- alerts ----------

class AlertTry(BaseModel):
    """Values typed on the screen but not saved yet. Blank means the saved one."""
    telegram_token: str | None = Field(None, max_length=200)
    telegram_chat_id: str | None = Field(None, max_length=70)


def _alert_credentials(body: AlertTry | None) -> tuple[str, str]:
    token, chat = alerts.credentials()
    if body and (body.telegram_token or "").strip():
        token = body.telegram_token.strip()
    if body and (body.telegram_chat_id or "").strip():
        chat = body.telegram_chat_id.strip()
    if not token:
        raise HTTPException(422, "Paste the bot token from @BotFather first.")
    return token, chat


@app.post("/api/alerts/test")
async def alerts_test(body: AlertTry | None = None) -> dict[str, Any]:
    token, chat = _alert_credentials(body)
    if not chat:
        raise HTTPException(422, "Set the chat id first: send your bot a message, then press Find my chat.")
    try:
        await alerts.send(token, chat, "JobHub test message: alerts work. Strong new matches will arrive here after a sync.")
    except alerts.AlertError as exc:
        raise HTTPException(502, f"Telegram said: {exc}") from None
    return {"ok": True}


@app.post("/api/alerts/find-chat")
async def alerts_find_chat(body: AlertTry | None = None) -> dict[str, Any]:
    token, _ = _alert_credentials(body)
    try:
        chats = await alerts.find_chats(token)
    except alerts.AlertError as exc:
        raise HTTPException(502, f"Telegram said: {exc}") from None
    return {"chats": chats}


def _skill_gap_body() -> dict[str, Any]:
    """Skills most often missing from jobs I otherwise fit (good or stretch, default-visible)."""
    settings = db.get_settings()
    hide, args = visibility(settings)
    where = " AND ".join(["status = 'new'", "fit IN ('good', 'stretch', 'unknown')", *hide])
    counts: dict[str, int] = {}
    with db.connect() as conn:
        total = 0
        for (missing,) in conn.execute(f"SELECT missing FROM jobs WHERE {where} AND score >= 40", args):
            total += 1
            for skill in json.loads(missing or "[]"):
                counts[skill] = counts.get(skill, 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:15]
    return {"jobs": total, "skills": [{"skill": k, "count": v} for k, v in top]}


@app.get("/api/skill-gap")
def skill_gap(request: Request) -> Response:
    return conditional(request, "gap", lambda: cache.memo(("gap",), _skill_gap_body))


# ---------- sync ----------

class SyncRequest(BaseModel):
    sources: list[str] | None = None
    force: bool = False
    mode: str = Field("full", pattern="^(quick|full)$")


@app.post("/api/sync")
async def start_sync(body: SyncRequest | None = None) -> dict[str, Any]:
    body = body or SyncRequest()
    accepted = sync.start(body.sources, force=body.force, mode=body.mode)
    # "started" in the status is the run's start time; "accepted" says whether this call began one
    return {**sync.status(), "accepted": accepted}


@app.get("/api/sync/status")
def sync_status() -> dict[str, Any]:
    return sync.status()


@app.post("/api/sync/stop")
def sync_stop() -> dict[str, Any]:
    sync.stop()
    return sync.status()


@app.get("/api/sync/history")
def sync_history(per_source: int = Query(10, ge=1, le=50)) -> dict[str, Any]:
    """The last runs of every source, to notice one that quietly went to zero."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT source, started, finished, fetched, kept, new, error FROM ("
            " SELECT *, row_number() OVER (PARTITION BY source ORDER BY id DESC) AS n FROM sync_runs"
            ") WHERE n <= ? ORDER BY source, started DESC", (per_source,)).fetchall()
    out: dict[str, list] = {}
    for r in rows:
        item = dict(r)
        try:
            a = datetime.strptime(r["started"], "%Y-%m-%dT%H:%M:%SZ")
            b = datetime.strptime(r["finished"], "%Y-%m-%dT%H:%M:%SZ")
            item["seconds"] = int((b - a).total_seconds())
        except (TypeError, ValueError):
            item["seconds"] = None
        out.setdefault(r["source"], []).append(item)
    return {"sources": [{"source": k, "label": sync.LABELS.get(k, k), "runs": v} for k, v in out.items()]}


# ---------- companies ----------

def _companies_body(q: str, origin: str, ats: str, limit: int) -> dict[str, Any]:
    where, args = [], []
    if q.strip():
        where.append("(name LIKE ? OR slug LIKE ?)")
        args += [f"%{q.strip()}%"] * 2
    if origin:
        where.append("origin = ?")
        args.append(origin)
    if ats:
        where.append("ats = ?")
        args.append(ats)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM companies {clause} ORDER BY (origin = 'directory'), id DESC LIMIT ?",
            (*args, limit)).fetchall()
        total = conn.execute(f"SELECT count(*) FROM companies {clause}", args).fetchone()[0]
        counts = {r[0]: r[1] for r in conn.execute("SELECT origin, count(*) FROM companies GROUP BY origin")}
        by_ats = {r[0]: r[1] for r in conn.execute(
            "SELECT ats, count(*) FROM companies WHERE enabled = 1 GROUP BY ats")}
        disabled = conn.execute("SELECT count(*) FROM companies WHERE enabled = 0").fetchone()[0]
    items = [{**dict(r), "enabled": bool(r["enabled"]), "ats_label": sync.LABELS.get(r["ats"], r["ats"])}
             for r in rows]
    return {"items": items, "total": total, "by_origin": counts, "by_ats": by_ats, "disabled": disabled}


@app.get("/api/companies")
def list_companies(request: Request, q: str = "", origin: str = "", ats: str = "",
                   limit: int = Query(100, le=500)) -> Response:
    key = ("companies", q, origin, ats, limit)
    return conditional(request, _query_key(request),
                       lambda: cache.memo(key, lambda: _companies_body(q, origin, ats, limit)))


class CompanyUrl(BaseModel):
    url: str = Field(min_length=4, max_length=2000)


@app.post("/api/companies")
def add_company(body: CompanyUrl) -> dict[str, Any]:
    hit = discover.parse_company_url(body.url)
    if not hit:
        raise HTTPException(
            422, "That link is not a Greenhouse, Lever, Ashby, Workday or SmartRecruiters careers page.")
    ats, slug, name = hit
    company_id, created = discover.add_company(ats, slug, name, "user")
    cache.bump()
    return {"id": company_id, "ats": ats, "ats_label": sync.LABELS[ats], "slug": slug, "name": name,
            "created": created}


@app.delete("/api/companies/{company_id}")
def delete_company(company_id: int) -> dict[str, Any]:
    """Directory and seed rows are disabled rather than deleted, or the next load would re-add them."""
    with db.connect() as conn:
        row = conn.execute("SELECT origin FROM companies WHERE id = ?", (company_id,)).fetchone()
        if not row:
            raise HTTPException(404, "No such company")
        if row["origin"] == "user":
            conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
        else:
            conn.execute("UPDATE companies SET enabled = 0 WHERE id = ?", (company_id,))
    cache.bump()
    return {"ok": True}


# ---------- export ----------

@app.get("/api/export.csv")
def export_csv() -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["status", "company", "title", "location", "source", "match", "applied_at",
                     "status_updated", "salary", "salary_inr", "url", "notes"])
    with db.connect() as conn:
        for r in conn.execute(
                "SELECT * FROM jobs WHERE status IN ('saved','applied','interview','offer','rejected') "
                "ORDER BY COALESCE(applied_at, status_updated) DESC"):
            cells = [r["status"], r["company"], r["title"], r["location"],
                     sync.LABELS.get(r["source"], r["source"]), round(r["score"]), r["applied_at"] or "",
                     r["status_updated"] or "", r["salary"] or "",
                     (money.inr_label(r) or "") if r["salary_currency"] != "INR" else "", r["url"], r["notes"]]
            # A leading = + - @ would run as a formula when the file is opened in a spreadsheet.
            writer.writerow([f"'{c}" if isinstance(c, str) and c[:1] in "=+-@" else c for c in cells])
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="jobhub-applications.csv"'})


# ---------- one-click apply ----------

from . import apply as _apply  # noqa: E402

app.include_router(_apply.router)
app.include_router(drafts.router)
app.include_router(referrals.router)
app.include_router(interviews.router)


# ---------- cache warm-up ----------

cache.warmers[:] = [stats_cached, today_cached, lambda: cache.memo(_list_key(DEFAULT_LIST), lambda: _list_body(**DEFAULT_LIST))]


# ---------- frontend ----------

_HASHED = re.compile(r"-[A-Za-z0-9_-]{8}\.(?:js|mjs|css)$")  # main-JTVVVOJ7.js, chunk-B9ig_nvt.js

@app.get("/api/{rest:path}", include_in_schema=False)
def api_not_found(rest: str):
    raise HTTPException(404, f"No such endpoint: /api/{rest}")


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    """Serve a built file if it exists, otherwise index.html (client-side routes).

    Built files carry a content hash in their name, so they are cached for a year;
    index.html is always revalidated.
    """
    index = DIST / "index.html"
    if not index.is_file():
        return HTMLResponse(NOT_BUILT)
    if path:
        target = (DIST / path).resolve()
        if target.is_file() and target.is_relative_to(DIST.resolve()):
            if target.name == "index.html":
                return FileResponse(target, headers={"Cache-Control": "no-cache"})
            if _HASHED.search(target.name):
                return FileResponse(target, headers={"Cache-Control": "public, max-age=31536000, immutable"})
            return FileResponse(target, headers={"Cache-Control": "public, max-age=3600"})
        if Path(path).suffix:  # missing asset: 404, not the HTML shell
            raise HTTPException(404)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
