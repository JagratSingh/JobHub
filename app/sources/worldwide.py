"""Remote jobs from foreign companies and startups: Workable job search and Arc.dev.

Both shapes were checked against the live sites on 2026-11-12:

- Workable: GET https://jobs.workable.com/api/v1/jobs?query=..&workplace=remote returns
  {title, totalSize, nextPageToken, jobs[]}, 20 a page. The next page is asked for with
  `pageToken` (`nextPageToken` and `page_token` are ignored: they return page 1 again).
  Nearly every remote job is tied to one country (`location.countryName`), so the location is
  written as "Remote (<country>)" and the region classifier sorts it out.
- Arc.dev: the role pages embed __NEXT_DATA__ with `arcJobs` and `externalJobs`.
  `?countryCode=IN` (where /en-in/ redirects) keeps only jobs open to India. No paging:
  ?page=2 redirects back to the first page. /remote-jobs/backend and /node redirect to
  /back-end and /nodejs.
"""
from typing import Any

import httpx

from .. import matching
from ..sync import Ctx, SourceUnavailable, get_json, get_text
from ..text import html_to_text, s
from .boards import _epoch, _next_data

# ---------- Workable ----------

WORKABLE_SEARCH = "https://jobs.workable.com/api/v1/jobs"
WORKABLE_PAGES = 3
WORKABLE_INDIA_ROLES = 3


def workable_location(job: dict) -> tuple[str, bool]:
    """('Remote (Greece)', True), ('Remote (India)', True), ('Mumbai, Maharashtra, India (Hybrid)', False)."""
    workplace = s(job.get("workplace")).lower()
    place = job.get("location") or {}
    country = s(place.get("countryName"))
    city = s(place.get("city"))
    named = [s(x) for x in job.get("locations") or [] if s(x) and s(x).upper() != "TELECOMMUTE"]
    if workplace == "remote":
        if not country:
            return "Remote", True
        if matching._INDIA.search(country):
            return (f"Remote ({city}, India)" if city else "Remote (India)"), True
        return f"Remote ({country})", True
    where = named[0] if named else ", ".join(x for x in (city, country) if x)
    if country and country not in where:
        where = f"{where}, {country}" if where else country
    return (f"{where} (Hybrid)" if workplace == "hybrid" and where else where), False


def workable_job(job: dict) -> dict[str, Any] | None:
    title = s(job.get("title"))
    if not title or not job.get("id") or s(job.get("state")) not in ("", "published"):
        return None
    location, remote = workable_location(job)
    # requirementsSection is where "available only for Greek residents" lives: keep it in the
    # description so the region classifier can read it.
    parts = [html_to_text(job.get(k)) for k in ("description", "requirementsSection", "benefitsSection")]
    employment = s(job.get("employmentType"))
    company = job.get("company") or {}
    return {
        "external_id": s(job["id"]), "company": s(company.get("title")), "title": title,
        "location": location, "remote": remote, "url": s(job.get("url")),
        "description": "\n\n".join(p for p in parts if p) + (f"\n\nEmployment: {employment}" if employment else ""),
        "posted_at": s(job.get("created")) or None,
        "level": "intern" if "intern" in employment.lower() else None,
        "job_type": employment or None,  # Full-time | Contract | Part-time
    }


async def workable(ctx: Ctx, client: httpx.AsyncClient) -> None:
    roles = ctx.settings["roles"][:6] or ["software engineer"]
    searches: list[dict[str, str]] = []
    if any(l.lower() == "remote" for l in ctx.settings["locations"]):
        searches += [{"query": r, "workplace": "remote"} for r in roles]
    if any(l.lower() == "india" for l in ctx.settings["locations"]):
        searches += [{"query": r, "location": "India"} for r in roles[:WORKABLE_INDIA_ROLES]]
    seen: set[str] = set()
    for index, params in enumerate(searches):
        ctx.progress(index, len(searches))
        token = ""
        for _ in range(WORKABLE_PAGES):
            ctx.check()
            data = await get_json(client, WORKABLE_SEARCH, ctx,
                                  params={**params, **({"pageToken": token} if token else {})})
            jobs = data.get("jobs") or []
            ctx.saw(len(jobs))
            for raw in jobs:
                job = workable_job(raw)
                if not job or job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                if ctx.wants(job["title"], job["location"], job["remote"]):
                    ctx.add(job)
            token = s(data.get("nextPageToken"))
            if not token or not jobs:
                break


# ---------- Arc.dev ----------

ARC_ROLES = ("back-end", "python", "full-stack", "nodejs")  # verified slugs
ARC_MANY = 20  # a list this long is "most of the world", not a scope


def arc_location(countries: list[str]) -> str:
    codes = [s(c).upper() for c in countries if s(c)]
    if not codes:
        return "Remote (Worldwide)"
    if len(codes) >= ARC_MANY:
        return f"Remote (Worldwide, {len(codes)} countries)"
    return "Remote (" + ", ".join("India" if c == "IN" else c for c in codes) + ")"


def arc_job(job: dict, external: bool) -> dict[str, Any] | None:
    key, slug, title = s(job.get("randomKey")), s(job.get("urlString")), s(job.get("title"))
    countries = job.get("requiredCountries") or []
    if not key or not slug or not title or (countries and "IN" not in countries):
        return None
    company = job.get("company") or {}
    skills = ", ".join(s(c.get("name")) for c in job.get("categories") or [] if isinstance(c, dict) and s(c.get("name")))
    job_type = s(job.get("jobType"))
    lines = [f"Skills: {skills}" if skills else "", f"Job type: {job_type}" if job_type else "",
             "Listed on Arc.dev" + ("" if external else " (hired through Arc)")]
    levels = job.get("experienceLevels") or job.get("experienceLevel") or []
    item: dict[str, Any] = {
        "external_id": key, "company": s(company.get("name")) or "Arc.dev client", "title": title,
        "location": arc_location(countries), "remote": True,
        "url": f"https://arc.dev/remote-jobs/{'j' if external else 'details'}/{slug}-{key}",
        "description": "\n".join(x for x in lines if x),
        "posted_at": _epoch(job.get("postedAt")),
        "level": matching.level_from_words(levels) or None,
        "job_type": job_type or None,  # permanent | contract
    }
    if job.get("minAnnualSalary") or job.get("maxAnnualSalary"):
        item.update(salary_min=job.get("minAnnualSalary") or job.get("maxAnnualSalary"),
                    salary_max=job.get("maxAnnualSalary") or job.get("minAnnualSalary"),
                    salary_currency="USD", salary_period="year")
    elif job.get("minHourlyRate") or job.get("maxHourlyRate"):
        item.update(salary_min=job.get("minHourlyRate") or job.get("maxHourlyRate"),
                    salary_max=job.get("maxHourlyRate") or job.get("minHourlyRate"),
                    salary_currency="USD", salary_period="hour")
    return item


async def arcdev(ctx: Ctx, client: httpx.AsyncClient) -> None:
    seen: set[str] = set()
    for index, role in enumerate(ARC_ROLES):
        ctx.check()
        ctx.progress(index, len(ARC_ROLES))
        try:
            page = await get_text(client, f"https://arc.dev/remote-jobs/{role}", ctx, params={"countryCode": "IN"})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                continue
            raise
        data = _next_data(page)
        if data is None:
            raise SourceUnavailable("Arc.dev page had no job data (bot check?)")
        props = (data.get("props") or {}).get("pageProps") or {}
        raw = [(j, False) for j in props.get("arcJobs") or []] + [(j, True) for j in props.get("externalJobs") or []]
        ctx.saw(len(raw))
        for item, external in raw:
            job = arc_job(item, external)
            if not job or job["external_id"] in seen:
                continue
            seen.add(job["external_id"])
            if ctx.wants(job["title"], job["location"], True):
                ctx.add(job)
