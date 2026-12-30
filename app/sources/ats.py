"""Greenhouse, Lever and Ashby job boards, plus the open company directory that feeds them."""
import asyncio
import csv
import io
from datetime import datetime, timezone
from typing import Any

import httpx

from .. import db
from ..sync import Ctx, RateLimited, SourcePaused, company_scope, get_json
from ..text import html_to_text, s

DIRECTORY_URL = (
    "https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/_r/-/ats-directory/"
    "lastroundai-ats-company-directory-2026-08.csv")
CHUNK = 24  # Stop is checked between chunks; the per-host limiter sets the real pace


async def load_directory(client: httpx.AsyncClient) -> int:
    """First sync only: download the ATS Company Directory (LastRound AI, CC BY 4.0) and load it."""
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM companies WHERE origin = 'directory' LIMIT 1").fetchone():
            return 0
    cache = db.DATA_DIR / "ats_directory.csv"
    if not cache.is_file():
        response = await client.get(DIRECTORY_URL, timeout=60)
        response.raise_for_status()
        cache.write_bytes(response.content)
    rows = []
    for row in csv.DictReader(io.StringIO(cache.read_text(encoding="utf-8", errors="replace"))):
        ats, slug = s(row.get("ats_vendor")).lower(), s(row.get("board_slug"))
        if ats in ("greenhouse", "lever", "ashby") and slug:
            rows.append((ats, slug, s(row.get("company_name")) or slug))
    with db.connect() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO companies(ats, slug, name, origin) VALUES (?, ?, ?, 'directory')",
            rows)
    return len(rows)


GONE = (404, 410)


def record(company_id: int, ok: bool, count: int = 0, dead: bool = False) -> None:
    """Track board health. Three "gone" answers in a row disable the company.

    Only a 404/410 (and 422 on Workday/SmartRecruiters) is a strike. Throttling (429/503),
    server errors and timeouts say nothing about the board, so they never count.
    """
    with db.connect() as conn:
        if ok:
            conn.execute("UPDATE companies SET fails = 0, last_ok = ?, job_count = ? WHERE id = ?",
                         (db.now(), count, company_id))
        elif dead:
            conn.execute(
                "UPDATE companies SET fails = fails + 1, "
                "enabled = CASE WHEN fails + 1 >= 3 THEN 0 ELSE enabled END WHERE id = ?",
                (company_id,))


def _iso_ms(value: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return None


async def greenhouse(ctx: Ctx, client: httpx.AsyncClient, company: dict) -> int:
    slug = company["slug"]
    base = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    jobs = (await get_json(client, base, ctx)).get("jobs") or []
    ctx.saw(len(jobs))
    ctx.board_seen(f"{slug}:", [f"{slug}:{j['id']}" for j in jobs if j.get("id") is not None])
    wanted = []
    for job in jobs:
        location = s((job.get("location") or {}).get("name"))
        if not ctx.wants(s(job.get("title")), location):
            continue
        ext = f"{slug}:{job['id']}"
        if ctx.known(ext):
            ctx.touch(ext)
        else:
            wanted.append((ext, job, location))
    if wanted:  # only now pay for the heavy call with descriptions
        full = (await get_json(client, base, ctx, params={"content": "true"})).get("jobs") or []
        content = {j["id"]: j.get("content") for j in full}
        for ext, job, location in wanted:
            ctx.add({
                "external_id": ext, "company": company["name"] or s(job.get("company_name")),
                "title": s(job.get("title")), "location": location,
                "url": s(job.get("absolute_url")),
                "description": html_to_text(content.get(job["id"])),
                "posted_at": s(job.get("first_published") or job.get("updated_at")) or None,
            })
    return len(jobs)


async def lever(ctx: Ctx, client: httpx.AsyncClient, company: dict) -> int:
    slug = company["slug"]
    jobs = await get_json(client, f"https://api.lever.co/v0/postings/{slug}", ctx,
                          params={"mode": "json"})
    if not isinstance(jobs, list):
        return 0
    ctx.saw(len(jobs))
    ctx.board_seen(f"{slug}:", [f"{slug}:{j['id']}" for j in jobs if j.get("id")])
    for job in jobs:
        cats = job.get("categories") or {}
        places = [s(x) for x in (cats.get("allLocations") or [cats.get("location")]) if s(x)]
        location = "; ".join(dict.fromkeys(places))
        remote = s(job.get("workplaceType")).lower() == "remote"
        intern = "intern" in s(cats.get("commitment")).lower()
        title = s(job.get("text"))
        if not ctx.wants(title, location, remote):
            continue
        parts = [s(job.get("descriptionPlain"))]
        for block in job.get("lists") or []:
            parts.append(f"{s(block.get('text'))}\n{html_to_text(block.get('content'))}")
        parts.append(s(job.get("additionalPlain")))
        ctx.add({
            "external_id": f"{slug}:{job['id']}", "company": company["name"], "title": title,
            "location": location, "remote": remote, "url": s(job.get("hostedUrl")),
            "description": "\n\n".join(p for p in parts if p.strip()),
            "posted_at": _iso_ms(job.get("createdAt")),
            "level": "intern" if intern else None,
            "salary": s((job.get("salaryRange") or {}).get("text")) if job.get("salaryRange") else None,
            "job_type": s(cats.get("commitment")) or None,  # Full-time | Contract | Part-time
        })
    return len(jobs)


async def ashby(ctx: Ctx, client: httpx.AsyncClient, company: dict) -> int:
    slug = company["slug"]
    data = await get_json(client, f"https://api.ashbyhq.com/posting-api/job-board/{slug}", ctx,
                          params={"includeCompensation": "true"})
    jobs = [j for j in (data.get("jobs") or []) if j.get("isListed", True)]
    ctx.saw(len(jobs))
    ctx.board_seen(f"{slug}:", [f"{slug}:{j['id']}" for j in jobs if j.get("id")])
    for job in jobs:
        places = [s(job.get("location"))]
        places += [s(x.get("location")) for x in job.get("secondaryLocations") or []]
        location = "; ".join(dict.fromkeys(p for p in places if p))
        remote = bool(job.get("isRemote"))
        intern = "intern" in s(job.get("employmentType")).lower()
        title = s(job.get("title"))
        if not ctx.wants(title, location, remote):
            continue
        comp = job.get("compensation") or {}
        ctx.add({
            "external_id": f"{slug}:{job['id']}", "company": company["name"], "title": title,
            "location": location, "remote": remote, "url": s(job.get("jobUrl")),
            "description": s(job.get("descriptionPlain")) or html_to_text(job.get("descriptionHtml")),
            "posted_at": s(job.get("publishedAt")) or None,
            "level": "intern" if intern else None,
            "salary": s(comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary")) or None,
            "job_type": s(job.get("employmentType")) or None,  # FullTime | PartTime | Contract | Temporary
        })
    return len(jobs)


FETCHERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby}


async def fetch_company(ctx: Ctx, client: httpx.AsyncClient, fetcher, company: dict) -> None:
    if ctx.stopped:
        return
    try:
        count = await fetcher(ctx, client, company)
        record(company["id"], True, count)
    except SourcePaused:
        raise
    except RateLimited:
        record(company["id"], False)  # throttled: not the board's fault
    except httpx.HTTPStatusError as exc:
        record(company["id"], False, dead=exc.response.status_code in GONE)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        record(company["id"], False)


def runner(name: str):
    async def run(ctx: Ctx, client: httpx.AsyncClient) -> None:
        ctx.progress(0, 0, "Loading the company directory")
        await load_directory(client)
        scope, args = company_scope(ctx)
        with db.connect() as conn:
            companies = [dict(r) for r in conn.execute(
                "SELECT id, slug, name, origin FROM companies WHERE ats = ? AND enabled = 1"
                f"{scope} ORDER BY (origin = 'directory'), id", (name, *args))]
        total = len(companies)
        label = f"Checking {name.capitalize()} career pages"
        for start in range(0, total, CHUNK):
            ctx.check()  # Stop button is honoured between chunks
            ctx.progress(start, total, label)
            await asyncio.gather(*(
                fetch_company(ctx, client, FETCHERS[name], c) for c in companies[start:start + CHUNK]))
        ctx.progress(total, total, label)
    return run
