"""SQLite schema, connection helper, key/value store and settings."""
import copy
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("JOBHUB_DATA", ROOT / "data"))
# Where the database lives when it should not sit in DATA_DIR (Docker: a named volume, since
# SQLite on a Windows bind mount is unreliable). None means DATA_DIR.
DB_DIR: Path | None = Path(os.environ["JOBHUB_DB_DIR"]) if os.environ.get("JOBHUB_DB_DIR") else None

STATUSES = ["new", "saved", "applied", "interview", "offer", "rejected", "hidden"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id             INTEGER PRIMARY KEY,
    uid            TEXT NOT NULL UNIQUE,      -- "{source}:{external_id}"
    dedup_key      TEXT,
    source         TEXT NOT NULL,
    company        TEXT NOT NULL DEFAULT '',
    title          TEXT NOT NULL DEFAULT '',
    location       TEXT NOT NULL DEFAULT '',
    remote         INTEGER NOT NULL DEFAULT 0,
    url            TEXT NOT NULL DEFAULT '',
    url_direct     TEXT NOT NULL DEFAULT '',  -- employer's own link when a board gives one
    description    TEXT NOT NULL DEFAULT '',  -- plain text, HTML stripped
    salary         TEXT,
    posted_at      TEXT,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    score          REAL NOT NULL DEFAULT 0,
    matched        TEXT NOT NULL DEFAULT '[]', -- JSON array of skills
    missing        TEXT NOT NULL DEFAULT '[]', -- JSON array of skills
    senior         INTEGER NOT NULL DEFAULT 0,
    intern         INTEGER NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'new',
    notes          TEXT NOT NULL DEFAULT '',
    applied_at     TEXT,
    status_updated TEXT,
    exp_min        REAL,                      -- lowest years asked, null if unknown
    exp_max        REAL,                      -- upper bound when the posting gives a range
    exp_source     TEXT NOT NULL DEFAULT '',  -- source | text | title | ''
    level          TEXT NOT NULL DEFAULT '',  -- intern | junior | mid | senior | lead | ''
    fit            TEXT NOT NULL DEFAULT 'unknown',   -- good | stretch | over | unknown
    region         TEXT NOT NULL DEFAULT 'unknown',   -- india | remote_open | remote_restricted | abroad | unknown
    salary_min     REAL,                      -- original currency and period
    salary_max     REAL,
    salary_currency TEXT,                     -- ISO code
    salary_period  TEXT,                      -- year | month | week | day | hour | once
    salary_inr_min REAL,                      -- annualised INR
    salary_inr_max REAL,
    top_payer      INTEGER NOT NULL DEFAULT 0,
    closed_at      TEXT,                      -- when the job was found closed
    closed_reason  TEXT,                      -- removed (gone from the board) | unseen (10+ days)
    follow_up_on   TEXT,                      -- date to follow up an application
    job_type       TEXT NOT NULL DEFAULT '',  -- full_time | contract | part_time | '' (derived)
    job_type_hint  TEXT NOT NULL DEFAULT '',  -- the board's own employment type, when it gives one
    alerted_at     TEXT                       -- when a Telegram alert named this job
);
CREATE INDEX IF NOT EXISTS jobs_dedup  ON jobs(dedup_key);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_score  ON jobs(score DESC);
CREATE INDEX IF NOT EXISTS jobs_source ON jobs(source);

CREATE VIRTUAL TABLE IF NOT EXISTS jobs_fts USING fts5(
    title, company, location, description,
    content='jobs', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS jobs_ai AFTER INSERT ON jobs BEGIN
    INSERT INTO jobs_fts(rowid, title, company, location, description)
    VALUES (new.id, new.title, new.company, new.location, new.description);
END;
CREATE TRIGGER IF NOT EXISTS jobs_ad AFTER DELETE ON jobs BEGIN
    INSERT INTO jobs_fts(jobs_fts, rowid, title, company, location, description)
    VALUES ('delete', old.id, old.title, old.company, old.location, old.description);
END;
CREATE TRIGGER IF NOT EXISTS jobs_au
AFTER UPDATE OF title, company, location, description ON jobs BEGIN
    INSERT INTO jobs_fts(jobs_fts, rowid, title, company, location, description)
    VALUES ('delete', old.id, old.title, old.company, old.location, old.description);
    INSERT INTO jobs_fts(rowid, title, company, location, description)
    VALUES (new.id, new.title, new.company, new.location, new.description);
END;

CREATE TABLE IF NOT EXISTS companies (
    id        INTEGER PRIMARY KEY,
    ats       TEXT NOT NULL,
    slug      TEXT NOT NULL,              -- Workday: "{host}/{site}"
    name      TEXT NOT NULL DEFAULT '',
    enabled   INTEGER NOT NULL DEFAULT 1,
    fails     INTEGER NOT NULL DEFAULT 0,
    last_ok   TEXT,
    job_count INTEGER NOT NULL DEFAULT 0,
    origin    TEXT NOT NULL DEFAULT 'directory',  -- directory | user | seed | discovered
    UNIQUE(ats, slug)
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id       INTEGER PRIMARY KEY,
    source   TEXT NOT NULL,
    started  TEXT NOT NULL,
    finished TEXT,
    fetched  INTEGER NOT NULL DEFAULT 0,
    kept     INTEGER NOT NULL DEFAULT 0,
    new      INTEGER NOT NULL DEFAULT 0,
    error    TEXT
);

CREATE TABLE IF NOT EXISTS applications (
    id          INTEGER PRIMARY KEY,
    job_id      INTEGER NOT NULL,
    started     TEXT NOT NULL,
    finished    TEXT,
    outcome     TEXT,                     -- dry_run | submitted | needs_answers | failed
    reason      TEXT,
    fields_json TEXT NOT NULL DEFAULT '[]',
    screenshot  TEXT
);

-- Every status change of a job, so replies can be counted later (what works, what does not).
CREATE TABLE IF NOT EXISTS job_events (
    id      INTEGER PRIMARY KEY,
    job_id  INTEGER NOT NULL,
    at      TEXT NOT NULL,
    kind    TEXT NOT NULL DEFAULT 'status',
    old     TEXT,                     -- status before ('' or NULL when unknown)
    new     TEXT,                     -- status after
    resume  TEXT,                     -- on 'applied': resume file and short hash sent
    score   REAL,                     -- on 'applied': the match score at that moment
    via     TEXT NOT NULL DEFAULT ''  -- app | manual | auto-apply | backfill
);
CREATE INDEX IF NOT EXISTS job_events_job ON job_events(job_id, at);
CREATE TRIGGER IF NOT EXISTS jobs_events_ad AFTER DELETE ON jobs BEGIN
    DELETE FROM job_events WHERE job_id = old.id;
END;

-- People I asked (or mean to ask) for a referral to a job.
CREATE TABLE IF NOT EXISTS referrals (
    id           INTEGER PRIMARY KEY,
    job_id       INTEGER NOT NULL,
    name         TEXT NOT NULL DEFAULT '',
    link         TEXT NOT NULL DEFAULT '',          -- LinkedIn profile, email or phone
    relation     TEXT NOT NULL DEFAULT 'cold',      -- friend | colleague | alumni | recruiter | cold
    status       TEXT NOT NULL DEFAULT 'to_ask',    -- to_ask | asked | replied | referred | declined | no_reply
    message      TEXT NOT NULL DEFAULT '',
    notes        TEXT NOT NULL DEFAULT '',
    asked_at     TEXT,
    follow_up_on TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS referrals_job ON referrals(job_id);
CREATE TRIGGER IF NOT EXISTS jobs_referrals_ad AFTER DELETE ON jobs BEGIN
    DELETE FROM referrals WHERE job_id = old.id;
END;

-- Interview rounds of a job. 'at' is local wall-clock time as typed: 2026-12-30T11:00.
CREATE TABLE IF NOT EXISTS interviews (
    id         INTEGER PRIMARY KEY,
    job_id     INTEGER NOT NULL,
    round      TEXT NOT NULL DEFAULT '',            -- HR screen, Technical 1, System design, ...
    at         TEXT,
    minutes    INTEGER NOT NULL DEFAULT 60,
    mode       TEXT NOT NULL DEFAULT '',            -- video | phone | onsite | assignment
    with_whom  TEXT NOT NULL DEFAULT '',
    outcome    TEXT NOT NULL DEFAULT '',            -- '' (to come or waiting) | passed | failed | cancelled
    notes      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS interviews_job ON interviews(job_id);
CREATE INDEX IF NOT EXISTS interviews_at ON interviews(at);
CREATE TRIGGER IF NOT EXISTS jobs_interviews_ad AFTER DELETE ON jobs BEGIN
    DELETE FROM interviews WHERE job_id = old.id;
END;
"""

# Columns added after the first release: (table, column, definition).
MIGRATIONS = [
    ("jobs", "url_direct", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "senior", "INTEGER NOT NULL DEFAULT 0"),
    ("jobs", "intern", "INTEGER NOT NULL DEFAULT 0"),
    # schema v2
    ("jobs", "exp_min", "REAL"),
    ("jobs", "exp_max", "REAL"),
    ("jobs", "exp_source", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "level", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "fit", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("jobs", "region", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("jobs", "salary_min", "REAL"),
    ("jobs", "salary_max", "REAL"),
    ("jobs", "salary_currency", "TEXT"),
    ("jobs", "salary_period", "TEXT"),
    ("jobs", "salary_inr_min", "REAL"),
    ("jobs", "salary_inr_max", "REAL"),
    ("jobs", "top_payer", "INTEGER NOT NULL DEFAULT 0"),
    ("jobs", "closed_at", "TEXT"),
    ("jobs", "closed_reason", "TEXT"),
    ("jobs", "follow_up_on", "TEXT"),
    # schema v8: employment type, Telegram alerts
    ("jobs", "job_type", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "job_type_hint", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "alerted_at", "TEXT"),
    # schema v9: per-job cover letter and which resume version goes with the application
    ("jobs", "cover_letter", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "resume_choice", "TEXT NOT NULL DEFAULT ''"),
]

# Indexes on migrated columns. Run after MIGRATIONS: on an old database the
# columns do not exist yet when SCHEMA runs.
INDEXES = """
CREATE INDEX IF NOT EXISTS jobs_facets ON jobs(source, status, senior, intern, fit, region);
CREATE INDEX IF NOT EXISTS jobs_list   ON jobs(status, score DESC);
CREATE INDEX IF NOT EXISTS jobs_seen   ON jobs(first_seen);
CREATE INDEX IF NOT EXISTS jobs_closed ON jobs(closed_at);
CREATE INDEX IF NOT EXISTS jobs_url    ON jobs(url);
CREATE INDEX IF NOT EXISTS jobs_title  ON jobs(title COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS jobs_url_direct ON jobs(url_direct);
"""

SCHEMA_VERSION = 14
BACKUPS_KEPT = 3

# Starting values. The resume upload overwrites roles and keywords later; nothing here is
# treated as a constant.
DEFAULT_SETTINGS: dict[str, Any] = {
    "roles": [
        "full stack developer", "full stack engineer", "backend developer",
        "backend engineer", "software engineer", "Node.js developer",
        "Python developer", "Angular developer",
    ],
    "title_keywords": [
        "fullstack", "backend", "software engineer", "node", "nestjs",
        "python", "angular", "sde",
    ],
    # Titles never wanted, whatever else matches. Whole words only.
    "exclude_title_keywords": [
        "machine learning", "ml", "mlops", "data scientist", "data science", "research scientist",
        "applied scientist", "research engineer", "deep learning", "computer vision", "nlp",
        "ai researcher", "ai research", "ai trainer", "ai training", "ai tutor", "annotator",
        "annotation", "linguist", "language specialist",
    ],
    "title_filter": True,
    "locations": ["India", "Remote"],
    "show_senior": False,
    "show_intern": False,
    "hide_closed": True,
    "max_age_days": 30,  # postings older than this are not shown, counted or put on the Apply list; 0 = no limit
    "experience": {"max_over": 1.0, "show_over": False},
    "show_restricted_remote": False,
    "relocation": True,
    "top_payers": [],  # filled from app/seed/top_payers.csv below
    "muted_companies": [],
    "filter_presets": [],
    "sources": {
        "greenhouse": True, "lever": True, "ashby": True,
        "workday": True, "smartrecruiters": True,
        "jobspy": True,
        "remotive": True, "remoteok": True, "arbeitnow": True, "jobicy": True,
        "adzuna": False, "mercor": True, "instahyre": True,
        "hirist": True, "himalayas": True, "workingnomads": True, "amazon": True, "improving": True,
        "schwab": True, "octave": True, "anaptyss": True,
        "weworkremotely": True, "jobspresso": True, "nodesk": True, "rwfa": True, "hasjob": True,
        "freehire": True, "wellfound": True, "rocketship": True, "japandev": True,
        "workable": True, "arcdev": True, "pythonorg": True,
        "landingjobs": False, "hnhiring": False,
    },
    "jobspy": {
        "sites": ["linkedin", "indeed", "naukri", "google"],
        "results_wanted": 50,
        "hours_old": 168,
    },
    "adzuna": {"app_id": "", "app_key": ""},
    "auto_sync_hours": 0,  # 0 = off
    "auto_full_nightly": False,  # with auto sync on: quick syncs by day, one full sync at night
    "apply": {"dry_run": True, "skip_review": False},
    # Extra searches for contract and freelance roles on boards that can filter by it (Himalayas).
    "contract_search": True,
    # Telegram message after a sync when strong new matches arrive. Off until switched on.
    "alerts": {"enabled": False, "telegram_token": "", "telegram_chat_id": "", "min_score": 75,
               "max_per_sync": 10, "enabled_at": ""},
    # Optional local model (Ollama) that rewrites drafts. Off: drafts come from templates.
    "llm": {"enabled": False, "url": "", "model": "llama3.2:3b"},
    "weekly_goal": 10,  # applications a week, shown on Today
    "side_hours": 25,  # hours a week I can give to side work: pay on Side income is shown at this
    "setup_dismissed": [],  # optional setup tips I said no to
}


def _seed_top_payers() -> list[str]:
    path = Path(__file__).parent / "seed" / "top_payers.csv"
    if not path.is_file():
        return []
    import csv
    with path.open(newline="", encoding="utf-8") as fh:
        return [r["name"].strip() for r in csv.DictReader(fh) if (r.get("name") or "").strip()]


DEFAULT_SETTINGS["top_payers"] = _seed_top_payers()


_last_now = datetime.min.replace(tzinfo=timezone.utc)
CLOCK_STEP = timedelta(minutes=2)


def _wall() -> datetime:
    return datetime.now(timezone.utc)


def now() -> str:
    """UTC time for a stored stamp, never earlier than the one before it.

    Docker's clock on Windows steps back a few seconds now and then (10.7 s seen on 2026-12-23), and a
    job stored "before" the sync that found it is not counted as new and sends no alert. A bigger step
    is a real correction of the clock, and is followed.
    """
    global _last_now
    t = _wall()
    if timedelta(0) < _last_now - t <= CLOCK_STEP:
        t = _last_now
    _last_now = t
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def db_path() -> Path:
    return (DB_DIR or DATA_DIR) / "jobhub.db"


def move_into_db_dir() -> Path | None:
    """First start with DB_DIR set: copy DATA_DIR/jobhub.db there (SQLite backup API, WAL-safe),
    check it, then rename the old file to jobhub.db.moved-<stamp>. Nothing is deleted."""
    if not DB_DIR:
        return None
    old, new = DATA_DIR / "jobhub.db", DB_DIR / "jobhub.db"
    if new.exists() or not old.is_file():
        return None
    DB_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DB_DIR / "jobhub.db.copying"
    tmp.unlink(missing_ok=True)
    src, dst = sqlite3.connect(old, timeout=60), sqlite3.connect(tmp)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("copied database failed its integrity check; the original is untouched")
    finally:
        dst.close()
        src.close()
    tmp.rename(new)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        part = DATA_DIR / f"jobhub.db{suffix}"
        if part.exists():
            part.rename(DATA_DIR / f"jobhub.db.moved-{stamp}{suffix}")
    return new


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open a connection, commit on success, roll back on error, always close."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path(), timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        # journal_mode=WAL is persistent: set once in init(), not on every connection.
        # No mmap: the data folder is a Docker bind mount on Windows, where mapped I/O is unsafe.
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-65536")
    except Exception:
        conn.close()  # never leak a connection that failed to set up
        raise
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _pending_version() -> int | None:
    """Stored schema version of an existing database that still needs migrating, else None.

    Read before any schema change so the backup is a true pre-migration copy.
    A database with no jobs and no stored settings is fresh and needs nothing.
    """
    if not db_path().is_file():
        return None
    with connect() as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "jobs" not in tables or "kv" not in tables:
            return None
        row = conn.execute("SELECT value FROM kv WHERE key = 'schema_version'").fetchone()
        version = json.loads(row["value"]) if row else 1
        if version >= SCHEMA_VERSION:
            return None
        has_data = (conn.execute("SELECT 1 FROM jobs LIMIT 1").fetchone() or conn.execute(
            "SELECT 1 FROM kv WHERE key IN ('settings', 'resume')").fetchone())
        return version if has_data else None


def init() -> None:
    move_into_db_dir()
    pending = _pending_version()
    if pending is not None:
        backup(f"v{pending}")
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        for table, column, definition in MIGRATIONS:
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        conn.executescript(INDEXES)
    migrate()


# ---------- versioned data migrations ----------

def backup(label: str) -> Path | None:
    """Copy the database to data/backups/ (WAL-safe) and keep the newest BACKUPS_KEPT copies."""
    src_path = db_path()
    if not src_path.is_file():
        return None
    folder = DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target, n = folder / f"jobhub-{label}-{stamp}.db", 1
    while target.exists():
        n += 1
        target = folder / f"jobhub-{label}-{stamp}-{n}.db"
    src = sqlite3.connect(src_path, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    others = sorted((p for p in folder.glob("jobhub-*.db") if p != target),
                    key=lambda p: p.stat().st_mtime)
    for old in others[:max(0, len(others) - (BACKUPS_KEPT - 1))]:
        old.unlink(missing_ok=True)
    return target


def weekly_backup(days: int = 7) -> Path | None:
    """A copy of my applications, notes and history at most once a week (called after a sync)."""
    newest = max((p.stat().st_mtime for p in (DATA_DIR / "backups").glob("jobhub-*.db")), default=0.0)
    if datetime.now().timestamp() - newest < days * 86400:
        return None
    return backup("weekly")


_AI_ROLES = {"ai engineer", "generative ai engineer"}
_AI_KEYWORDS = {"ai", "generative ai"}


def _without(values: Any, drop: set[str]) -> Any:
    if not isinstance(values, list):
        return values
    return [v for v in values if not (isinstance(v, str) and v.strip().lower() in drop)]


def _step_2(conn: sqlite3.Connection) -> None:
    """Stop targeting AI/ML roles in stored settings and resume; ask for a full recompute."""
    for key in ("settings", "resume"):
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        if not row:
            continue
        data = json.loads(row["value"])
        if not isinstance(data, dict):
            continue
        if "roles" in data:
            data["roles"] = _without(data["roles"], _AI_ROLES)
        if "title_keywords" in data:
            data["title_keywords"] = _without(data["title_keywords"], _AI_KEYWORDS)
        _kv_put(conn, key, data)
    _kv_put(conn, "needs_recompute", True)


def _step_3(conn: sqlite3.Connection) -> None:
    """v2 rules landed (experience, exclusions, region, salary): re-derive, prune and vacuum once."""
    _kv_put(conn, "needs_recompute", True)


def _step_4(conn: sqlite3.Connection) -> None:
    """Region rule refined (a remote job tied to a named place abroad is restricted): re-derive."""
    _kv_put(conn, "needs_recompute", True)


def _step_5(conn: sqlite3.Connection) -> None:
    """Short postings with no stated years rank lower: re-derive."""
    _kv_put(conn, "needs_recompute", True)


def _step_6(conn: sqlite3.Connection) -> None:
    """Internships recognised from the description and the board's job type: re-derive."""
    _kv_put(conn, "needs_recompute", True)


def _step_7(conn: sqlite3.Connection) -> None:
    """Closed is now stored per job. Mark what the old read-time rule hid, so nothing reappears:
    board removals keep their date, jobs unseen for 10+ days before the last sync become 'unseen'."""
    conn.execute("UPDATE jobs SET closed_reason = 'removed' WHERE closed_at IS NOT NULL AND closed_reason IS NULL")
    row = conn.execute("SELECT value FROM kv WHERE key = 'last_sync'").fetchone()
    finished = (json.loads(row["value"]) or {}).get("finished") if row else None
    if finished:
        cutoff = (datetime.strptime(finished, "%Y-%m-%dT%H:%M:%SZ") - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute("UPDATE jobs SET closed_at = ?, closed_reason = 'unseen' WHERE closed_at IS NULL "
                     "AND source != 'manual' AND last_seen < ?", (finished, cutoff))


def _step_8(conn: sqlite3.Connection) -> None:
    """Status history starts: rebuild what the stored dates already say (via 'backfill').
    Region (bare "Remote" is now 'remote_unclear') and job type are new rules: re-derive."""
    if not conn.execute("SELECT 1 FROM job_events LIMIT 1").fetchone():
        events = []
        for r in conn.execute("SELECT id, status, applied_at, status_updated, score FROM jobs "
                              "WHERE status IN ('saved', 'applied', 'interview', 'offer', 'rejected')"):
            applied = r["applied_at"] or (r["status_updated"] if r["status"] == "applied" else None)
            if r["status"] == "saved":
                if r["status_updated"]:
                    events.append((r["id"], r["status_updated"], None, "saved", None))
                continue
            if applied:
                events.append((r["id"], applied, None, "applied", r["score"]))
            if r["status"] != "applied" and r["status_updated"] and r["status_updated"] != applied:
                events.append((r["id"], r["status_updated"], "applied" if applied else None, r["status"], None))
        conn.executemany("INSERT INTO job_events(job_id, at, kind, old, new, score, via) "
                         "VALUES (?, ?, 'status', ?, ?, ?, 'backfill')", events)
    _kv_put(conn, "needs_recompute", True)


def _step_9(conn: sqlite3.Connection) -> None:
    """Skills my resume implies count now (NestJS covers a job asking for Node.js): re-score."""
    _kv_put(conn, "needs_recompute", True)


def _step_10(conn: sqlite3.Connection) -> None:
    """The score now weighs a posting's stated pay against what I earn: re-score.

    Sync errors are now in plain words, the ones already in the history too.
    """
    _kv_put(conn, "needs_recompute", True)
    from .sync import BLOCKED_MESSAGE, explain_stored
    for row in conn.execute("SELECT id, error FROM sync_runs WHERE error LIKE 'HTTPStatusError%'").fetchall():
        conn.execute("UPDATE sync_runs SET error = ? WHERE id = ?", (explain_stored(row["error"]), row["id"]))
    row = conn.execute("SELECT value FROM kv WHERE key = 'last_sync'").fetchone()
    last = json.loads(row["value"]) if row else None
    if last:
        for r in last.get("results") or []:
            r["error"] = explain_stored(r.get("error"))
            r["blocked"] = r["error"] == BLOCKED_MESSAGE
        _kv_put(conn, "last_sync", last)


def _step_11(conn: sqlite3.Connection) -> None:
    """freehire.me stopped sending the posting's own link, so its jobs were stored without one.

    Its redirect to the employer's page is made of the same id the job is stored under.
    """
    conn.execute("UPDATE jobs SET url = 'https://freehire.me/api/v1/go/' || substr(uid, 10) || '?src=web' "
                 "WHERE source = 'freehire' AND url = '' AND uid LIKE 'freehire:_%'")


def _step_12(conn: sqlite3.Connection) -> None:
    """More ways to state years ("3-5 years of backend development") and internships are read: re-score."""
    _kv_put(conn, "needs_recompute", True)


def _step_13(conn: sqlite3.Connection) -> None:
    """Jobs nobody could confirm for weeks are closed, copies under another company name go, and
    titles in another stack score lower: re-score."""
    from . import sync
    row = conn.execute("SELECT value FROM kv WHERE key = 'last_sync'").fetchone()
    finished = (json.loads(row["value"]) or {}).get("finished") if row else None
    if finished:
        sync.close_unconfirmed(conn, finished)
    sync.drop_copies(conn)
    _kv_put(conn, "needs_recompute", True)


def _step_14(conn: sqlite3.Connection) -> None:
    """The season "spring" (and Spring Health) is no longer read as the Java framework: re-score."""
    _kv_put(conn, "needs_recompute", True)


STEPS = {2: _step_2, 3: _step_3, 4: _step_4, 5: _step_5, 6: _step_6, 7: _step_7, 8: _step_8, 9: _step_9,
         10: _step_10, 11: _step_11, 12: _step_12, 13: _step_13, 14: _step_14}


def _kv_put(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute("INSERT INTO kv(key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))


def migrate() -> int:
    """Run each pending data step once, in order, in one transaction. Returns the version reached.

    init() has already backed up an existing database before touching its schema. A fresh
    database (no jobs, no stored settings) has nothing to migrate and is stamped directly.
    """
    with connect() as conn:
        row = conn.execute("SELECT value FROM kv WHERE key = 'schema_version'").fetchone()
        version = json.loads(row["value"]) if row else 1
        if version >= SCHEMA_VERSION:
            return version
        fresh = (not row
                 and conn.execute("SELECT 1 FROM jobs LIMIT 1").fetchone() is None
                 and conn.execute("SELECT 1 FROM kv WHERE key IN ('settings', 'resume')").fetchone() is None)
        if not fresh:
            for step in range(version + 1, SCHEMA_VERSION + 1):
                STEPS[step](conn)
        _kv_put(conn, "schema_version", SCHEMA_VERSION)
    kv_clear()  # steps wrote kv rows directly
    return SCHEMA_VERSION


# Raw JSON per (database file, key). The sync runs in the same process, so every write goes
# through kv_set and the copy stays true. None means "no row".
_KV: dict[tuple[str, str], str | None] = {}
_KV_LOCK = threading.Lock()
_KV_WRITES = 0  # bumped by every write; a read only caches what it saw if no write came between


def kv_clear() -> None:
    global _KV_WRITES
    with _KV_LOCK:
        _KV.clear()
        _KV_WRITES += 1


def kv_get(key: str, default: Any = None) -> Any:
    """Parsed value, read from memory after the first call (a fresh object each time)."""
    slot = (str(db_path()), key)
    with _KV_LOCK:
        raw = _KV.get(slot, _MISSING)
        seen = _KV_WRITES
    if raw is _MISSING:
        with connect() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        raw = row["value"] if row else None
        with _KV_LOCK:
            if _KV_WRITES == seen:  # a save that landed meanwhile wins over this older read
                _KV[slot] = raw
    return json.loads(raw) if raw is not None else default


def kv_set(key: str, value: Any) -> None:
    global _KV_WRITES
    raw = json.dumps(value)
    with connect() as conn:
        conn.execute(
            "INSERT INTO kv(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, raw),
        )
    with _KV_LOCK:
        _KV[(str(db_path()), key)] = raw
        _KV_WRITES += 1


_MISSING = object()


def _merge(base: dict, override: dict) -> dict:
    """Overlay stored values on defaults so new default keys appear after upgrades."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def get_settings() -> dict[str, Any]:
    return _merge(DEFAULT_SETTINGS, kv_get("settings", {}) or {})


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Merge a partial update into stored settings. Unknown top-level keys are dropped."""
    known = {k: v for k, v in patch.items() if k in DEFAULT_SETTINGS}
    merged = _merge(get_settings(), known)
    kv_set("settings", merged)
    return merged


def adzuna_keys(settings: dict[str, Any]) -> tuple[str, str]:
    """Keys from Settings, falling back to the .env file passed into the container."""
    a = settings.get("adzuna", {})
    return (a.get("app_id") or os.environ.get("ADZUNA_APP_ID", ""),
            a.get("app_key") or os.environ.get("ADZUNA_APP_KEY", ""))
