"""Sync orchestrator: runs each source in isolation, filters, de-duplicates, scores, reports progress."""
import asyncio
import random
import sqlite3
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

import httpx

from . import cache, db, discover, matching, money, ratelimit

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0 Safari/537.36")

LABELS = {
    "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workday": "Workday",
    "smartrecruiters": "SmartRecruiters", "linkedin": "LinkedIn", "indeed": "Indeed",
    "naukri": "Naukri", "google": "Google Jobs", "glassdoor": "Glassdoor", "remotive": "Remotive",
    "remoteok": "RemoteOK", "arbeitnow": "Arbeitnow", "jobicy": "Jobicy", "adzuna": "Adzuna",
    "mercor": "Mercor", "instahyre": "Instahyre", "manual": "Added by me",
    "hirist": "Hirist", "himalayas": "Himalayas", "workingnomads": "Working Nomads",
    "amazon": "Amazon Jobs", "landingjobs": "Landing.jobs", "hnhiring": "HN Who is hiring",
    "weworkremotely": "We Work Remotely", "jobspresso": "Jobspresso", "nodesk": "NoDesk",
    "rwfa": "Real Work From Anywhere", "hasjob": "Hasjob", "japandev": "Japan Dev",
    "wellfound": "Wellfound", "rocketship": "Remote Rocketship", "freehire": "freehire.me",
    "workable": "Workable", "arcdev": "Arc.dev", "pythonorg": "python.org Jobs",
    "improving": "Improving", "schwab": "Charles Schwab", "octave": "Octave", "anaptyss": "Anaptyss",
}

STATE: dict[str, Any] = {
    "running": False, "stopping": False, "source": "", "label": "", "done": 0, "total": 0,
    "step": 0, "steps": 0, "started": None, "finished": None, "new": 0, "discovered": 0,
    "results": [],
}
_task: asyncio.Task | None = None


class SourceUnavailable(Exception):
    """A source that cannot run (missing keys, optional package not installed)."""


class Stopped(Exception):
    pass


class SourcePaused(Exception):
    """Too many rate-limited requests in a row: stop this source for this sync."""


class SourceBlocked(SourcePaused):
    """The site answers with a "prove you are human" page. We take that as a no."""


PAUSED_MESSAGE = "Paused: the site asked us to slow down. Will retry next sync."
BLOCKED_MESSAGE = "This site does not let apps read it, so JobHub leaves it alone and looks again once a day."
BLOCKED_REST_HOURS = 24
PAUSED_REST_HOURS = 4  # after "slow down": longer than a second press of Sync, shorter than the 6-hourly auto-sync
CHALLENGE_STREAK = 6  # above boards.DETAIL_FAILS_TO_STOP: a guarded job page must not sink a readable list
LIMITED_STREAK = 5
BUMP_EVERY = 15.0  # seconds between data-version bumps while a long source is adding jobs


def title_wanted(title: str, settings: dict) -> bool:
    """The sync-time title rule: exclusions always apply, keywords only with the title filter on."""
    if matching.excluded(title, settings.get("exclude_title_keywords") or []):
        return False
    if not settings.get("title_filter", True):
        return True
    return matching.title_matches(title, settings["title_keywords"])


class Ctx:
    """What a source sees: the filter, the store and the progress reporter."""

    quick = False  # a quick sync: sources read less, the nightly full one covers the rest

    def __init__(self, source: str, conn: sqlite3.Connection, settings: dict, profile: dict):
        self.source = source
        self.conn = conn
        self.settings = settings
        self.profile = profile
        self.fetched = self.kept = self.new = 0
        self.limited = 0          # rate-limited requests in a row
        self.challenged = 0       # "prove you are human" pages in a row
        self.paused = False
        self._bumped_at = time.monotonic()
        self._bumped_new = 0
        self.muted = {matching.norm_company(c) for c in settings.get("muted_companies") or []} - {""}

    # -- filter --
    def wants_title(self, title: str) -> bool:
        return title_wanted(title, self.settings)

    def wants_location(self, location: str, remote: bool = False) -> bool:
        return matching.location_matches(location, remote, self.settings["locations"])

    def wants(self, title: str, location: str, remote: bool = False) -> bool:
        return self.wants_title(title) and self.wants_location(location, remote)

    @property
    def relocation(self) -> bool:
        return bool(self.settings.get("relocation", True))

    def saw(self, n: int = 1) -> None:
        self.fetched += n

    # -- store --
    def uid(self, external_id: Any, source: str | None = None) -> str:
        return f"{source or self.source}:{external_id}"

    def known(self, external_id: Any, source: str | None = None) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM jobs WHERE uid = ?", (self.uid(external_id, source),)).fetchone()
        return row is not None

    def needs_detail(self, external_id: Any, source: str | None = None) -> bool:
        """Not stored yet, or stored without the board's own experience figure."""
        row = self.conn.execute("SELECT exp_source FROM jobs WHERE uid = ?",
                                (self.uid(external_id, source),)).fetchone()
        return row is None or row["exp_source"] != "source"

    def board_seen(self, prefix: str, external_ids: list[str]) -> int:
        """After a full, successful board fetch: close stored jobs of this board that are gone.

        Only for boards that return a company's whole list (Greenhouse, Lever, Ashby). A failed
        or throttled fetch raises before reaching this, so it can never close jobs.
        """
        head = f"{self.source}:{prefix}"
        live = {f"{self.source}:{e}" for e in external_ids}
        rows = self.conn.execute(
            "SELECT id, uid FROM jobs WHERE substr(uid, 1, ?) = ? AND closed_at IS NULL",
            (len(head), head)).fetchall()
        gone = [r["id"] for r in rows if r["uid"] not in live]
        if gone:
            marks = ",".join(["?"] * len(gone))
            self.conn.execute(f"UPDATE jobs SET closed_at = ?, closed_reason = 'removed' WHERE id IN ({marks})",
                              (db.now(), *gone))
            self.conn.commit()
        return len(gone)

    def touch(self, external_id: Any, source: str | None = None) -> None:
        """Mark an already-stored job as still open without re-fetching its detail."""
        self.conn.execute("UPDATE jobs SET last_seen = ?, closed_at = NULL, closed_reason = NULL WHERE uid = ?",
                          (db.now(), self.uid(external_id, source)))
        self.conn.commit()
        self.kept += 1

    def add(self, job: dict[str, Any], relocation: bool = False) -> bool:
        """Store a job that passed the filter. Returns True when it is new.

        relocation=True marks an on-site job abroad that accepts overseas applicants
        (it skipped the location filter and is stored with region 'abroad').
        """
        if self.muted and matching.norm_company(job.get("company") or "") in self.muted:
            return False  # "Never show this company"
        if relocation:
            job = {**job, "relocation": True}
        new = store_job(self.conn, job, self.profile, default_source=self.source)
        self.kept += 1
        self.new += new
        self.maybe_bump()
        return new

    def maybe_bump(self) -> None:
        """Let open browsers see new jobs during a long source, at most every 15 seconds."""
        if self.new > self._bumped_new and time.monotonic() - self._bumped_at >= BUMP_EVERY:
            cache.bump()
            self._bumped_at, self._bumped_new = time.monotonic(), self.new

    # -- rate limits --
    def note_ok(self) -> None:
        self.limited = self.challenged = 0

    def note_challenge(self) -> None:
        self.challenged += 1
        if self.challenged >= CHALLENGE_STREAK:
            self.paused = True
            raise SourceBlocked(BLOCKED_MESSAGE)

    def note_limited(self) -> None:
        self.limited += 1
        if self.limited >= LIMITED_STREAK:
            self.paused = True
            raise SourcePaused(PAUSED_MESSAGE)

    # -- progress / stop --
    @property
    def stopped(self) -> bool:
        return STATE["stopping"] or self.paused

    def check(self) -> None:
        if STATE["stopping"]:
            raise Stopped()
        if self.paused:
            raise SourcePaused(PAUSED_MESSAGE)

    def progress(self, done: int, total: int, label: str | None = None) -> None:
        STATE.update(done=done, total=total)
        if label:
            STATE["label"] = label


_HINT_KEYS = ("exp_min", "exp_max", "level", "salary_min", "salary_max", "salary_currency",
              "salary_period", "relocation", "job_type")
_MERGE_COLUMNS = ("id, source, title, company, location, remote, description, salary, posted_at, "
                  "exp_min, exp_max, exp_source, level, region, salary_min, salary_max, "
                  "salary_currency, salary_period, job_type_hint")


def _hints(job: dict[str, Any]) -> dict[str, Any]:
    return {k: job[k] for k in _HINT_KEYS if job.get(k) is not None}


def _merge_into(conn: sqlite3.Connection, row: sqlite3.Row, job: dict[str, Any], profile: dict,
                stamp: str, description: str) -> None:
    """Fill what the stored row lacks from an incoming copy of the same job, then re-derive.

    Re-derives only when the incoming copy brings something new: a description at least
    40 characters longer (or any longer one when the stored text is a stub), a structured
    experience figure the row does not have from its source, a salary, a posting date or
    the board's own employment type.
    """
    old_desc = row["description"] or ""
    longer = len(description) >= len(old_desc) + 40 or (len(old_desc) < 40 and len(description) > len(old_desc))
    hints = _hints(job)
    new_exp = hints.get("exp_min") is not None and row["exp_source"] != "source"
    salary_text = (job.get("salary") or "").strip()
    new_salary = (not (row["salary"] or "").strip() and not row["salary_currency"]
                  and bool(salary_text or hints.get("salary_currency")))
    posted = job.get("posted_at") if not row["posted_at"] else None
    incoming_type = matching.job_type_from_words(hints.pop("job_type", None))
    type_hint = "" if row["job_type_hint"] else incoming_type
    if not (longer or new_exp or new_salary or posted or type_hint):
        return
    merged = {k: row[k] for k in ("title", "company", "location", "remote", "description", "salary")}
    if longer:
        merged["description"] = description
    if new_salary and salary_text:
        merged["salary"] = salary_text
    keep = matching.stored_hints(row)
    if not new_exp:  # stored structured experience wins over nothing
        hints = {k: v for k, v in hints.items() if k not in ("exp_min", "exp_max", "level")}
    if not new_salary:
        hints = {k: v for k, v in hints.items() if not k.startswith("salary_")}
    if type_hint:  # the first board that states it is kept
        hints["job_type"] = type_hint
    d = matching.derive({**merged, **keep, **hints}, profile)
    conn.execute(
        f"UPDATE jobs SET description = ?, salary = ?, posted_at = COALESCE(posted_at, ?), "
        f"last_seen = ?, job_type_hint = CASE WHEN job_type_hint = '' THEN ? ELSE job_type_hint END, "
        f"{matching.DERIVED_SET} WHERE id = ?",
        (merged["description"], merged["salary"] or None, posted, stamp, type_hint,
         *matching.derived_values(d), row["id"]))


def find_twin(conn: sqlite3.Connection, key: str, company: str, title: str, location: str, remote: bool,
              source: str, url: str = "", url_direct: str = "", description: str = "") -> sqlite3.Row | None:
    """The stored row this job duplicates, if any.

    1. Same company|title|city key (any source).
    2. A row with the same link ("Abnormal Security" and "Abnormal" from two boards, or one
       SmartRecruiters posting reached through two spellings of the company).
    3. Another source's row with the same company and title whose place could be the same:
       "Remote (India)" or "India" against "Bengaluru", Indeed's "KA, India" against "Bangalore",
       "Bengaluru East" against "Bangalore". Two different cities stay two jobs.
    4. The same title, place and text under another company name.
    """
    if not company:
        return None
    twin = conn.execute(f"SELECT {_MERGE_COLUMNS} FROM jobs WHERE dedup_key = ? AND company != '' "
                        "ORDER BY id LIMIT 1", (key,)).fetchone()
    if twin:
        return twin
    links = [u for u in {url, url_direct} if u]
    if links:
        marks = ",".join("?" * len(links))
        twin = conn.execute(
            f"SELECT {_MERGE_COLUMNS} FROM jobs WHERE company != '' "
            f"AND (url IN ({marks}) OR url_direct IN ({marks})) ORDER BY id LIMIT 1",
            (*links, *links)).fetchone()
        if twin:
            return twin
    prefix = matching.dedup_prefix(company, title)
    here = matching.place(location, remote)
    for row in conn.execute(
            f"SELECT {_MERGE_COLUMNS} FROM jobs WHERE dedup_key >= ? AND dedup_key < ? AND source != ? "
            "AND company != '' ORDER BY id", (prefix, prefix + "￿", source)):
        if matching.same_place(here, matching.place(row["location"], bool(row["remote"]))):
            return row
    return _copy_of(conn, company, title, here, description)


COPY_TEXT = 0.9  # word for word the same advert, give or take a footer


def _copy_of(conn: sqlite3.Connection, company: str, title: str, here: tuple[str, Any],
             description: str) -> sqlite3.Row | None:
    """The same advert under another company name: "BD" and "Becton Dickinson", an employer and its recruiter.

    One company's own adverts are left alone here: it may well post one text for two openings.
    """
    words = matching.text_words(description)
    if len(words) < 20:
        return None
    me = matching.norm_company(company)
    ids = [r["id"] for r in conn.execute(
        "SELECT id, company, location, remote FROM jobs WHERE title = ? COLLATE NOCASE AND closed_at IS NULL "
        "AND company != '' ORDER BY id", (title,))
        if matching.norm_company(r["company"]) != me
        and matching.same_place(here, matching.place(r["location"], bool(r["remote"])))]
    for job_id in ids:
        row = conn.execute(f"SELECT {_MERGE_COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if matching.text_overlap(words, matching.text_words(row["description"])) >= COPY_TEXT:
            return row
    return None


def drop_copies(conn: sqlite3.Connection) -> int:
    """Once, for jobs stored before find_twin() compared texts: delete untouched copies. Keeps the one
    I saved or applied to, else one with a real company name, else the first stored."""
    groups: dict[str, list] = {}
    for r in conn.execute("SELECT id, title, company, location, remote, status, source, description FROM jobs "
                          "WHERE closed_at IS NULL AND company != '' AND length(description) >= 200"):
        groups.setdefault(matching.normalize_title(r["title"]), []).append(r)
    gone = []
    for members in groups.values():
        kept: list[tuple] = []
        for r in sorted(members, key=lambda r: (r["status"] == "new", matching.poor_name(r["company"]), matching.source_rank(r["source"]), r["id"])) \
                if len(members) > 1 else []:
            me, here = matching.norm_company(r["company"]), matching.place(r["location"], bool(r["remote"]))
            words = matching.text_words(r["description"])
            if r["status"] == "new" and any(me != other and matching.same_place(here, there)
                                            and matching.text_overlap(words, text) >= COPY_TEXT
                                            for other, there, text in kept):
                gone.append(r["id"])
            else:
                kept.append((me, here, words))
    conn.executemany("DELETE FROM jobs WHERE id = ?", [(i,) for i in gone])
    return len(gone)


def store_job(conn: sqlite3.Connection, job: dict[str, Any], profile: dict,
              default_source: str = "manual") -> bool:
    """Insert or merge one job. De-duplicates on uid, then through find_twin()."""
    source = job.get("source") or default_source
    uid = f"{source}:{job['external_id']}"
    title = (job.get("title") or "").strip()
    company = (job.get("company") or "").strip()
    location = (job.get("location") or "").strip()
    remote = bool(job.get("remote")) or matching.looks_remote(location)
    description = (job.get("description") or "").strip()
    url = (job.get("url") or "").strip()
    url_direct = (job.get("url_direct") or "").strip()
    stamp = db.now()

    row = conn.execute(f"SELECT {_MERGE_COLUMNS} FROM jobs WHERE uid = ?", (uid,)).fetchone()
    if row:
        conn.execute(
            "UPDATE jobs SET last_seen = ?, closed_at = NULL, closed_reason = NULL, "
            "url = CASE WHEN url = '' THEN ? ELSE url END, "
            "url_direct = CASE WHEN url_direct = '' THEN ? ELSE url_direct END WHERE id = ?",
            (stamp, url, url_direct, row["id"]))
        _merge_into(conn, row, job, profile, stamp, description)
        conn.commit()
        return False

    key = matching.dedup_key(company, title, location, remote)
    twin = find_twin(conn, key, company, title, location, remote, source, url, url_direct, description)
    if twin:
        better_link = matching.source_rank(source) < matching.source_rank(twin["source"])
        if better_link:  # move the row to the employer's own link; status and notes stay
            conn.execute("UPDATE jobs SET uid = ?, source = ?, url = ?, last_seen = ?, closed_at = NULL, "
                         "closed_reason = NULL WHERE id = ?", (uid, source, url, stamp, twin["id"]))
        else:
            conn.execute(
                "UPDATE jobs SET last_seen = ?, closed_at = NULL, closed_reason = NULL, "
                "url = CASE WHEN url = '' THEN ? ELSE url END, "
                "url_direct = CASE WHEN url_direct = '' THEN ? ELSE url_direct END WHERE id = ?",
                (stamp, url, url_direct, twin["id"]))
        if matching.poor_name(twin["company"]) and not matching.poor_name(company):
            conn.execute("UPDATE jobs SET company = ?, dedup_key = ? WHERE id = ?", (company, key, twin["id"]))
            twin = {**dict(twin), "company": company}
        _merge_into(conn, twin, job, profile, stamp, description)
        conn.commit()
        return False

    type_hint = matching.job_type_from_words(job.get("job_type"))
    d = matching.derive({**job, "title": title, "company": company, "location": location,
                         "remote": remote, "description": description, "job_type": type_hint}, profile)
    columns = ("uid, dedup_key, source, company, title, location, remote, url, url_direct, "
               "description, salary, posted_at, first_seen, last_seen, status, notes, applied_at, "
               "status_updated, job_type_hint, " + ", ".join(matching.DERIVED_COLUMNS))
    values = (uid, key, source, company, title, location, int(remote), url, url_direct, description,
              job.get("salary") or None, job.get("posted_at") or None, stamp, stamp,
              job.get("status") or "new", job.get("notes") or "", job.get("applied_at"),
              stamp if job.get("status") else None, type_hint, *matching.derived_values(d))
    conn.execute(f"INSERT INTO jobs({columns}) VALUES ({', '.join('?' * len(values))})", values)
    conn.commit()
    return True


def compact() -> int:
    """Re-key every job and drop untouched duplicates. Keeps anything I have saved or applied to."""
    removed = 0

    def order(r: sqlite3.Row) -> tuple:  # tracked first, then the link closest to the employer
        return (r["status"] == "new", matching.source_rank(r["source"]), r["id"])

    def drop(members: list) -> set[int]:
        nonlocal removed
        gone = set()
        for r in sorted(members, key=order)[1:]:
            if r["status"] == "new":
                conn.execute("DELETE FROM jobs WHERE id = ?", (r["id"],))
                removed += 1
                gone.add(r["id"])
        return gone

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, company, title, location, remote, source, status, dedup_key, url, url_direct "
            "FROM jobs").fetchall()
        groups: dict[str, list] = {}
        for r in rows:
            key = matching.dedup_key(r["company"], r["title"], r["location"], bool(r["remote"]))
            if key != r["dedup_key"]:
                conn.execute("UPDATE jobs SET dedup_key = ? WHERE id = ?", (key, r["id"]))
            if r["company"]:
                groups.setdefault(key, []).append(r)
        gone: set[int] = set()
        for members in groups.values():
            if len(members) > 1:
                gone |= drop(members)
        live = [r for r in rows if r["company"] and r["id"] not in gone]

        # The same link (one posting), from any source.
        by_link: dict[str, list] = {}
        for r in live:
            for link in {r["url"] or "", r["url_direct"] or ""} - {""}:
                by_link.setdefault(link, []).append(r)
        for members in by_link.values():
            members = [r for r in members if r["id"] not in gone]
            if len(members) > 1:
                gone |= drop(members)

        # Same company and title from different sources, places that can be one posting
        # (see find_twin). Greedy clusters, so "India" never joins a Pune and a Bengaluru row.
        by_prefix: dict[str, list] = {}
        for r in live:
            if r["id"] not in gone:
                by_prefix.setdefault(matching.dedup_prefix(r["company"], r["title"]), []).append(r)
        for members in by_prefix.values():
            if len(members) < 2:
                continue
            clusters: list[list] = []
            for r in sorted(members, key=order):
                here = matching.place(r["location"], bool(r["remote"]))
                for cluster in clusters:
                    if r["source"] not in {c["source"] for c in cluster} and all(
                            matching.same_place(here, matching.place(c["location"], bool(c["remote"])))
                            for c in cluster):
                        cluster.append(r)
                        break
                else:
                    clusters.append([r])
            for cluster in clusters:
                if len(cluster) > 1:
                    gone |= drop(cluster)
    return removed


def prune(settings: dict | None = None) -> int:
    """Delete untracked rows whose title no longer passes the title rule (keyword miss or exclude hit).

    Never touches tracked or hidden rows, or jobs I added by hand.
    """
    settings = settings or db.get_settings()
    muted = {matching.norm_company(c) for c in settings.get("muted_companies") or []} - {""}
    removed = 0
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, company FROM jobs WHERE status = 'new' AND source != 'manual'").fetchall()
        gone = [r["id"] for r in rows if not title_wanted(r["title"], settings)
                or (muted and matching.norm_company(r["company"]) in muted)]
        for start in range(0, len(gone), 500):
            chunk = gone[start:start + 500]
            conn.execute(f"DELETE FROM jobs WHERE id IN ({','.join('?' * len(chunk))})", chunk)
            removed += len(chunk)
    return removed


UNSEEN_DAYS = 10     # a job its source no longer lists for this long is probably closed
UNCONFIRMED_DAYS = 21  # a job whose source is off or refuses us: closed when nothing has shown it for this long
DELETE_AFTER_DAYS = 60  # untracked closed jobs are deleted after this long
COMPANY_SOURCES = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters")


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def mark_unseen(started: str, results: list[dict]) -> int:
    """Close jobs their source no longer lists, judging only what this sync really checked.

    A source counts only if it finished without error (not stopped, paused, skipped or failed).
    Career-page sources count per company: only companies read successfully in this sync.
    So a quick sync, a failed source or a skipped one never closes anything.
    """
    ok = {r["source"] for r in results if not r.get("error") and not r.get("skipped")}
    if not ok:
        return 0
    cutoff = _iso(datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ") - timedelta(days=UNSEEN_DAYS))
    stamp = db.now()
    closed = 0
    with db.connect() as conn:
        marks = ",".join("?" * len(ok))
        rows = conn.execute(
            f"SELECT id, uid, source FROM jobs WHERE closed_at IS NULL AND source != 'manual' "
            f"AND last_seen < ? AND source IN ({marks})", (cutoff, *ok)).fetchall()
        checked: dict[str, set[str]] = {}
        for ats in COMPANY_SOURCES:
            if ats in ok:
                checked[ats] = {r["slug"] for r in conn.execute(
                    "SELECT slug FROM companies WHERE ats = ? AND last_ok >= ?", (ats, started))}
        gone = []
        for r in rows:
            if r["source"] in checked:
                slug = r["uid"].split(":", 2)[1] if r["uid"].count(":") >= 2 else ""
                if slug not in checked[r["source"]]:
                    continue  # this company was not read in this sync: no judgement
            gone.append(r["id"])
        for start in range(0, len(gone), 500):
            chunk = gone[start:start + 500]
            conn.execute(f"UPDATE jobs SET closed_at = ?, closed_reason = 'unseen' "
                         f"WHERE id IN ({','.join('?' * len(chunk))})", (stamp, *chunk))
            closed += len(chunk)
    return closed


def close_unconfirmed(conn: sqlite3.Connection, finished: str) -> int:
    """Close jobs no source has shown for UNCONFIRMED_DAYS before this full sync.

    mark_unseen() judges only sources that could be read, so the jobs of one that is switched off or
    refuses us would stay "open" for ever. A job that turns up again is reopened.
    """
    cutoff = _iso(datetime.strptime(finished, "%Y-%m-%dT%H:%M:%SZ") - timedelta(days=UNCONFIRMED_DAYS))
    return conn.execute("UPDATE jobs SET closed_at = ?, closed_reason = 'unseen' WHERE closed_at IS NULL "
                        "AND source != 'manual' AND last_seen < ?", (finished, cutoff)).rowcount


def delete_old_closed(days: int = DELETE_AFTER_DAYS) -> int:
    """Delete jobs closed for `days`+ that I never tracked (new or hidden). Tracked jobs stay forever."""
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(days=days))
    with db.connect() as conn:
        return conn.execute("DELETE FROM jobs WHERE status IN ('new', 'hidden') AND closed_at IS NOT NULL "
                            "AND closed_at < ?", (cutoff,)).rowcount


def vacuum_once() -> bool:
    """Give back the space of pruned rows once, after the first v2 prune."""
    if db.kv_get("vacuumed_v2"):
        return False
    conn = sqlite3.connect(db.db_path(), timeout=60)
    try:
        conn.execute("VACUUM")
    finally:
        conn.close()
    db.kv_set("vacuumed_v2", db.now())
    return True


def maintenance() -> dict[str, Any]:
    """Background clean-up after a migration: re-derive, prune, de-duplicate, shrink, clear the flag.

    If it fails the flag stays set and it runs again on the next start.
    """
    out: dict[str, Any] = {"recomputed": matching.recompute_all(), "pruned": prune(),
                           "compacted": compact()}
    cache.bump()
    try:
        out["vacuumed"] = vacuum_once()
    except sqlite3.Error as exc:  # busy: try again next start
        out["vacuumed"] = f"skipped ({exc})"
    db.kv_set("needs_recompute", False)
    db.kv_set("last_maintenance", {"finished": db.now(), **out})
    cache.bump()
    cache.warm()
    return out


Runner = Callable[[Ctx, httpx.AsyncClient], Awaitable[None]]

# Minimum hours between two successful runs of a source.
MIN_HOURS = {"remotive": 6, "remoteok": 1, "arbeitnow": 1, "jobicy": 1, "workingnomads": 1,
             "weworkremotely": 1, "jobspresso": 1, "nodesk": 1, "rwfa": 1, "hasjob": 1,
             "himalayas": 1, "hnhiring": 6, "rocketship": 1, "wellfound": 6, "japandev": 6, "freehire": 3,
             "amazon": 3, "workable": 3, "arcdev": 3, "pythonorg": 3,
             "improving": 6, "schwab": 6, "octave": 6, "anaptyss": 6}


def plan(settings: dict, only: list[str] | None = None) -> list[tuple[str, Runner]]:
    """The ordered list of (source name, runner) for this sync."""
    from .sources import ats, boards, employers, enterprise, feeds, japan, jobspy_src, worldwide

    on = settings["sources"]
    relocation = bool(settings.get("relocation", True))
    units: list[tuple[str, Runner]] = []

    def unit(name: str, toggle: str, runner: Runner, group_on: bool = True) -> None:
        if on.get(toggle) and group_on and (not only or name in only or toggle in only):
            units.append((name, runner))

    # Quick sources first so there is something to look at within a minute.
    unit("remotive", "remotive", boards.remotive)
    unit("remoteok", "remoteok", boards.remoteok)
    unit("arbeitnow", "arbeitnow", boards.arbeitnow)
    unit("jobicy", "jobicy", boards.jobicy)
    unit("mercor", "mercor", boards.mercor)
    unit("workingnomads", "workingnomads", boards.workingnomads)
    for name in feeds.FEEDS:
        unit(name, name, feeds.runner(name))
    unit("himalayas", "himalayas", boards.himalayas)
    unit("hirist", "hirist", boards.hirist)
    unit("instahyre", "instahyre", boards.instahyre)
    unit("amazon", "amazon", boards.amazon)
    unit("improving", "improving", boards.improving)
    for name in employers.EMPLOYERS:
        unit(name, name, employers.runner(name))
    unit("landingjobs", "landingjobs", boards.landingjobs, relocation)
    unit("freehire", "freehire", boards.freehire)
    unit("wellfound", "wellfound", boards.wellfound)
    unit("rocketship", "rocketship", boards.rocketship)
    unit("workable", "workable", worldwide.workable)
    unit("arcdev", "arcdev", worldwide.arcdev)
    unit("hnhiring", "hnhiring", boards.hnhiring)
    for name, runner in japan.RUNNERS.items():
        unit(name, name, runner, relocation)
    unit("adzuna", "adzuna", boards.adzuna)
    unit("workday", "workday", enterprise.workday)
    unit("smartrecruiters", "smartrecruiters", enterprise.smartrecruiters)
    for site in settings["jobspy"]["sites"]:
        unit(site, "jobspy", jobspy_src.runner(site))
    for name in ("ashby", "lever", "greenhouse"):
        unit(name, name, ats.runner(name))
    return units


def _parse(stamp: str | None) -> datetime | None:
    try:
        return datetime.strptime(stamp or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def recently_checked(conn: sqlite3.Connection, source: str) -> float | None:
    """Minutes since the last error-free run of a source when that is inside its MIN_HOURS."""
    hours = MIN_HOURS.get(source)
    if not hours:
        return None
    row = conn.execute("SELECT finished FROM sync_runs WHERE source = ? AND error IS NULL "
                       "AND finished IS NOT NULL ORDER BY id DESC LIMIT 1", (source,)).fetchone()
    then = _parse(row["finished"] if row else None)
    if not then:
        return None
    minutes = (datetime.now(timezone.utc) - then).total_seconds() / 60
    return minutes if minutes < hours * 60 else None


def paused_lately(conn: sqlite3.Connection, source: str) -> float | None:
    """Minutes since a site asked us to slow down, while that is inside PAUSED_REST_HOURS."""
    row = conn.execute("SELECT finished, error FROM sync_runs WHERE source = ? AND finished IS NOT NULL "
                       "ORDER BY id DESC LIMIT 1", (source,)).fetchone()
    then = _parse(row["finished"]) if row and row["error"] == PAUSED_MESSAGE else None
    minutes = (datetime.now(timezone.utc) - then).total_seconds() / 60 if then else None
    return minutes if minutes is not None and minutes < PAUSED_REST_HOURS * 60 else None


def blocked_lately(conn: sqlite3.Connection, source: str) -> float | None:
    """Minutes since a site refused us, while that is inside BLOCKED_REST_HOURS."""
    row = conn.execute("SELECT finished, error FROM sync_runs WHERE source = ? AND finished IS NOT NULL "
                       "ORDER BY id DESC LIMIT 1", (source,)).fetchone()
    then = _parse(row["finished"]) if row and row["error"] == BLOCKED_MESSAGE else None
    minutes = (datetime.now(timezone.utc) - then).total_seconds() / 60 if then else None
    return minutes if minutes is not None and minutes < BLOCKED_REST_HOURS * 60 else None


def explain_code(code: int) -> str:
    if code in (401, 403):
        return BLOCKED_MESSAGE
    if code in (404, 410):
        return f"The site moved its job list (HTTP {code}). JobHub needs an update for it."
    if code in (429, 503):
        return PAUSED_MESSAGE
    return f"The site had a problem (HTTP {code}). Will retry next sync."


def explain_stored(error: str | None) -> str | None:
    """The same for errors kept from before they were put in plain words."""
    m = re.match(r"HTTPStatusError: \w+ error '(\d{3})", error or "")
    return explain_code(int(m.group(1))) if m else error


def explain(exc: Exception) -> str:
    """A source's failure in words I can act on."""
    if isinstance(exc, httpx.HTTPStatusError):
        return BLOCKED_MESSAGE if isinstance(exc, Challenged) else explain_code(exc.response.status_code)
    if isinstance(exc, httpx.TimeoutException):
        return "The site did not answer in time. Will retry next sync."
    if isinstance(exc, httpx.TransportError):
        return "Could not reach the site. Will retry next sync."
    return f"{type(exc).__name__}: {exc}"[:300]


def _ago_iso(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago_text(minutes: float) -> str:
    if minutes < 60:
        return f"{max(1, round(minutes))} min ago"
    return f"{minutes / 60:.1f} h ago"


def company_scope(ctx: "Ctx") -> tuple[str, list]:
    """Extra SQL on companies: in a quick sync only seed, user and top-payer companies."""
    if not ctx.quick:
        return "", []
    names = sorted(matching.top_payer_names(ctx.settings.get("top_payers", [])))
    marks = ",".join("?" * len(names)) or "''"
    return f" AND (origin IN ('seed', 'user') OR lower(name) IN ({marks}))", names


async def run_sync(only: list[str] | None = None,
                   transport: httpx.AsyncBaseTransport | None = None, *, force: bool = False,
                   mode: str = "full") -> dict[str, Any]:
    """Run every enabled source once. Never raises; errors land in the per-source results."""
    db.init()
    settings = db.get_settings()
    units = plan(settings, only)
    started = db.now()
    quick = mode == "quick"
    STATE.update(running=True, stopping=False, started=started, finished=None, new=0, discovered=0,
                 results=[], step=0, steps=len(units), done=0, total=0, source="", label="Starting",
                 mode=mode)
    ratelimit.reset()
    discover.load_seed()
    conn = sqlite3.connect(db.db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    limits = httpx.Limits(max_connections=40, max_keepalive_connections=20)
    pruned = unseen = deleted = 0
    try:
        async with httpx.AsyncClient(
                headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"},
                timeout=httpx.Timeout(25, connect=10), follow_redirects=True, limits=limits,
                transport=transport) as client:
            try:
                STATE["label"] = "Updating exchange rates"
                await money.refresh_rates(client)
            except Exception:
                pass  # rates are a nicety; stored or shipped rates still work
            profile = matching.profile()
            for index, (name, runner) in enumerate(units):
                if STATE["stopping"]:
                    break
                label = LABELS.get(name, name)
                ago = None if force else recently_checked(conn, name)
                if ago is not None:
                    STATE["results"].append({
                        "source": name, "label": label, "fetched": 0, "kept": 0, "new": 0,
                        "skipped": True, "started": db.now(), "finished": db.now(),
                        "error": f"Checked {_ago_text(ago)}. Skipped to respect the site's limits."})
                    continue
                rest = None if force else blocked_lately(conn, name)
                if rest is not None:
                    STATE["results"].append({
                        "source": name, "label": label, "fetched": 0, "kept": 0, "new": 0,
                        "skipped": True, "blocked": True, "started": db.now(), "finished": db.now(),
                        "error": f"Does not let apps read it. Last tried {_ago_text(rest)}; JobHub looks again once a day."})
                    continue
                slow = None if force else paused_lately(conn, name)
                if slow is not None:
                    STATE["results"].append({
                        "source": name, "label": label, "fetched": 0, "kept": 0, "new": 0,
                        "skipped": True, "started": db.now(), "finished": db.now(),
                        "error": f"Asked us to slow down {_ago_text(slow)}. JobHub leaves it alone for {PAUSED_REST_HOURS} hours."})
                    continue
                ctx = Ctx(name, conn, settings, profile)
                ctx.quick = quick
                STATE.update(source=name, label=f"Checking {label}", step=index, done=0, total=0)
                t0, error = db.now(), None
                try:
                    await runner(ctx, client)
                except Stopped:
                    error = "Stopped"
                except SourceBlocked:
                    error = BLOCKED_MESSAGE
                except SourcePaused:
                    error = PAUSED_MESSAGE
                except SourceUnavailable as exc:
                    error = str(exc)
                except Exception as exc:  # one bad source never stops the others
                    error = explain(exc)
                    print(f"{name}: {type(exc).__name__}: {exc}"[:400], flush=True)
                conn.commit()
                result = {"source": name, "label": label, "fetched": ctx.fetched, "kept": ctx.kept,
                          "new": ctx.new, "error": error, "blocked": error == BLOCKED_MESSAGE,
                          "started": t0, "finished": db.now()}
                conn.execute(
                    "INSERT INTO sync_runs(source, started, finished, fetched, kept, new, error) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (name, t0, result["finished"], ctx.fetched, ctx.kept, ctx.new, error))
                conn.commit()
                STATE["results"].append(result)
                STATE["new"] += ctx.new
                if ctx.new:
                    cache.bump()
    finally:
        conn.close()
        try:
            STATE["discovered"] = discover.harvest()
            pruned = prune()
            unseen = mark_unseen(started, STATE["results"])
            if not quick and not only and not STATE["stopping"] and any(not r["error"] for r in STATE["results"]):
                with db.connect() as own:
                    unseen += close_unconfirmed(own, started)
            deleted = delete_old_closed()
            compact()
            trim_history()
            await asyncio.to_thread(db.weekly_backup)
        except Exception:
            pass
        finished = db.now()
        prev = db.kv_get("last_sync") or {}
        db.kv_set("last_sync", _merged(prev, finished) if only and prev.get("results") else {
            "started": started, "finished": finished, "new": STATE["new"],
            "discovered": STATE["discovered"], "stopped": STATE["stopping"], "pruned": pruned,
            "closed": unseen, "deleted": deleted,
            "results": STATE["results"], "previous_started": prev.get("started"), "mode": mode,
        })
        if not quick and not only and not STATE["stopping"]:
            db.kv_set("last_full_sync", finished)
        try:  # off unless switched on; never lets a Telegram problem fail the sync
            from . import alerts
            STATE["label"] = "Sending alerts"
            await alerts.after_sync(transport)
        except Exception:
            pass
        STATE.update(running=False, stopping=False, finished=finished, source="", label="",
                     step=len(units))
        cache.bump()
        cache.warm()
    return dict(STATE)


def _merged(prev: dict[str, Any], finished: str) -> dict[str, Any]:
    """One source tried again: its line is replaced, the rest of the last sync stands.

    The last sync keeps its times, so "new since the last sync" and auto-sync are not thrown off.
    """
    again = {r["source"]: r for r in STATE["results"]}
    results = [again.pop(r["source"], r) for r in prev["results"]] + list(again.values())
    return {**prev, "results": results, "new": (prev.get("new") or 0) + STATE["new"], "retried": finished}


def trim_history(days: int = 90) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect() as conn:
        return conn.execute("DELETE FROM sync_runs WHERE started < ?", (cutoff,)).rowcount


def start(only: list[str] | None = None, force: bool = False, mode: str = "full") -> bool:
    """Kick off a background sync on the running event loop. False if one is already running."""
    global _task
    if STATE["running"]:
        return False
    STATE["running"] = True
    _task = asyncio.get_running_loop().create_task(run_sync(only, force=force, mode=mode))
    return True


def stop() -> None:
    if STATE["running"]:
        STATE["stopping"] = True
        STATE["label"] = "Stopping"


def status() -> dict[str, Any]:
    out = dict(STATE)
    out["last"] = db.kv_get("last_sync")
    out["data_version"] = cache.version()
    return out


def _due(stamp: str | None, hours: float) -> bool:
    then = _parse(stamp)
    return then is None or datetime.now(timezone.utc) - then >= timedelta(hours=hours)


FULL_SYNC_DAYS = 3


def auto_mode(settings: dict[str, Any], hour: int) -> str | None:
    """Which sync is due by itself now: 'full', 'quick' or None.

    With auto_full_nightly on: a quick sync every auto_sync_hours, and a full sync once a night
    (02:00 to 06:00 local time) when the last full one is over 20 hours old. A computer that sleeps
    at night still gets its full one: after FULL_SYNC_DAYS without, the next sync that is due is full.
    """
    hours = float(settings.get("auto_sync_hours") or 0)
    nightly = bool(settings.get("auto_full_nightly"))
    last_full = db.kv_get("last_full_sync")
    if nightly and 2 <= hour < 6 and _due(last_full, 20):
        return "full"
    if hours > 0 and _due((db.kv_get("last_sync") or {}).get("finished"), hours):
        return "quick" if nightly and not _due(last_full, 24 * FULL_SYNC_DAYS) else "full"
    return None


async def auto_sync_loop() -> None:
    """Runs inside the app, so no host cron is needed. Checks once a minute."""
    while True:
        await asyncio.sleep(60)
        try:
            if STATE["running"]:
                continue
            mode = auto_mode(db.get_settings(), datetime.now().astimezone().hour)
            if mode:
                start(mode=mode)
        except Exception as exc:
            print(f"auto sync check failed: {type(exc).__name__}", flush=True)


# ---------- requests ----------

class RateLimited(httpx.HTTPStatusError):
    """The host kept answering 429/503 after every retry."""


class Challenged(RateLimited):
    """The host wants a human in a browser. Never retried and never worked around."""


async def _request(client: httpx.AsyncClient, url: str, ctx: Ctx | None, method: str, retries: int,
                   kwargs: dict) -> httpx.Response:
    limiter = ratelimit.limiter_for(url)
    check = ctx.check if ctx else None
    if ctx:
        ctx.check()
    for attempt in range(retries + 1):
        try:
            async with limiter.slot(check):
                response = await client.request(method, url, **kwargs)
        except httpx.TransportError:
            if attempt < retries:
                await ratelimit.pause(2 ** attempt + random.random(), check)
                continue
            raise
        code = response.status_code
        if code in (403, 429, 503) and response.headers.get("cf-mitigated") == "challenge":
            if ctx:
                ctx.note_challenge()
            raise Challenged(f"{response.request.url.host} asks for a human", request=response.request, response=response)
        if code in (429, 503):
            limiter.penalise(ratelimit.retry_after_seconds(response.headers.get("Retry-After")))
            if attempt < retries:
                continue
            if ctx:
                ctx.note_limited()
            raise RateLimited(f"HTTP {code} from {response.request.url.host} after {retries + 1} tries",
                              request=response.request, response=response)
        if code in (500, 502, 504) and attempt < retries:
            await ratelimit.pause(2 ** attempt + random.random(), check)
            continue
        response.raise_for_status()  # other 4xx at once: 404 means a dead board
        limiter.reward()
        if ctx:
            ctx.note_ok()
        return response
    raise RuntimeError("unreachable")


async def get_json(client: httpx.AsyncClient, url: str, ctx: Ctx | None = None, *,
                   method: str = "GET", retries: int = 3, **kwargs) -> Any:
    """JSON through the host's rate limiter, with retries on 429/503/5xx and network errors."""
    return (await _request(client, url, ctx, method, retries, kwargs)).json()


async def get_text(client: httpx.AsyncClient, url: str, ctx: Ctx | None = None, *,
                   method: str = "GET", retries: int = 2, **kwargs) -> str:
    """Text (HTML, XML) through the host's rate limiter."""
    kwargs.setdefault("headers", {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
    return (await _request(client, url, ctx, method, retries, kwargs)).text
