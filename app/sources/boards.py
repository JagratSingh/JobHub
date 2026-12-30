"""Job-board APIs: Remotive, RemoteOK, Arbeitnow, Jobicy, Adzuna, Mercor, Instahyre, Hirist,
Himalayas, Working Nomads, Amazon, Improving, Landing.jobs, Wellfound, Remote Rocketship, HN Who is hiring.

Every response shape here was checked against the live endpoint on 2026-11-11. Pacing comes
from the per-host limiter in app/ratelimit.py, so there are no hand-written sleeps here.
"""
import json
import math
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .. import db, matching
from ..sync import Ctx, SourceUnavailable, get_json, get_text
from ..text import html_to_text, s


def _epoch(value: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return None


def _mojibake(text: str) -> str:
    """RemoteOK serves UTF-8 that was decoded as Latin-1 once too often."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


async def remotive(ctx: Ctx, client: httpx.AsyncClient) -> None:
    # One call per sync (and at most every 6 hours, see sync.MIN_HOURS): Remotive asks for
    # about four calls a day. The category cuts the noise.
    data = await get_json(client, "https://remotive.com/api/remote-jobs", ctx,
                          params={"category": "software-dev"})
    jobs = data.get("jobs") or []
    ctx.saw(len(jobs))
    for job in jobs:
        title = s(job.get("title"))
        location = s(job.get("candidate_required_location")) or "Remote"
        if not ctx.wants(title, location, True):
            continue
        ctx.add({
            "external_id": job["id"], "company": s(job.get("company_name")), "title": title,
            "location": f"Remote ({location})" if "remote" not in location.lower() else location,
            "remote": True, "url": s(job.get("url")),
            "description": html_to_text(job.get("description")),
            "salary": s(job.get("salary")) or None, "posted_at": s(job.get("publication_date")) or None,
            "job_type": s(job.get("job_type")) or None,  # full_time | contract | freelance | part_time
        })


async def remoteok(ctx: Ctx, client: httpx.AsyncClient) -> None:
    data = await get_json(client, "https://remoteok.com/api", ctx)
    jobs = [j for j in data if isinstance(j, dict) and j.get("id")]  # first element is a legal notice
    ctx.saw(len(jobs))
    for job in jobs:
        title = _mojibake(s(job.get("position")))
        place = s(job.get("location"))
        if not ctx.wants(title, place or "Remote", True):
            continue
        low, high = job.get("salary_min") or 0, job.get("salary_max") or 0
        ctx.add({
            "external_id": job["id"], "company": _mojibake(s(job.get("company"))), "title": title,
            "location": f"Remote ({place})" if place else "Remote", "remote": True,
            "url": s(job.get("url")), "description": _mojibake(html_to_text(job.get("description"))),
            "salary": f"${low:,} - ${high:,}" if low and high else None,
            "posted_at": s(job.get("date")) or _epoch(job.get("epoch")),
        })


async def arbeitnow(ctx: Ctx, client: httpx.AsyncClient) -> None:
    for page in (1, 2, 3):
        ctx.check()
        ctx.progress(page - 1, 3)
        data = await get_json(client, "https://www.arbeitnow.com/api/job-board-api", ctx,
                              params={"page": page})
        jobs = data.get("data") or []
        ctx.saw(len(jobs))
        for job in jobs:
            title, location, remote = s(job.get("title")), s(job.get("location")), bool(job.get("remote"))
            if not ctx.wants(title, location, remote):
                continue
            ctx.add({
                "external_id": job["slug"], "company": s(job.get("company_name")), "title": title,
                "location": location, "remote": remote, "url": s(job.get("url")),
                "description": html_to_text(job.get("description")),
                "posted_at": _epoch(job.get("created_at")),
            })
        if not (data.get("links") or {}).get("next"):
            break


async def jobicy(ctx: Ctx, client: httpx.AsyncClient) -> None:
    # geo slugs from ?get=locations (there is no "india"; APAC is the closest)
    calls = [("", ""), ("", "apac")] + [(k, "") for k in ctx.settings["title_keywords"] if " " not in k][:4]
    for index, (tag, geo) in enumerate(calls):
        ctx.check()
        ctx.progress(index, len(calls))
        params: dict[str, Any] = {"count": 100}
        if tag:
            params["tag"] = tag
        if geo:
            params["geo"] = geo
        try:
            data = await get_json(client, "https://jobicy.com/api/v2/remote-jobs", ctx, params=params)
        except httpx.HTTPStatusError:
            if not tag and not geo:
                raise
            continue
        jobs = data.get("jobs") or []
        ctx.saw(len(jobs))
        for job in jobs:
            title, geo = s(job.get("jobTitle")), s(job.get("jobGeo"))
            if not ctx.wants(title, geo or "Remote", True):
                continue
            ctx.add({
                "external_id": job["id"], "company": s(job.get("companyName")), "title": title,
                "location": f"Remote ({geo})" if geo else "Remote", "remote": True,
                "url": s(job.get("url")), "description": html_to_text(job.get("jobDescription")),
                "posted_at": s(job.get("pubDate")) or None,
                "job_type": job.get("jobType") or None,  # ["Full-Time"], ["Contract"]
            })


ADZUNA_CALLS_PER_SYNC = 3


async def adzuna(ctx: Ctx, client: httpx.AsyncClient) -> None:
    app_id, app_key = db.adzuna_keys(ctx.settings)
    if not app_id or not app_key:
        raise SourceUnavailable("Add your Adzuna app ID and key under Settings, Sources")
    roles = ctx.settings["roles"][:ADZUNA_CALLS_PER_SYNC]  # the call budget is small, spend it carefully
    for index, role in enumerate(roles):
        ctx.check()
        ctx.progress(index, len(roles))
        data = await get_json(
            client, "https://api.adzuna.com/v1/api/jobs/in/search/1", ctx, retries=0,
            params={"app_id": app_id, "app_key": app_key, "what": role, "results_per_page": 50,
                    "max_days_old": 30, "content-type": "application/json"})
        jobs = data.get("results") or []
        ctx.saw(len(jobs))
        for job in jobs:
            title = html_to_text(job.get("title"))
            location = s((job.get("location") or {}).get("display_name"))
            if location and "india" not in location.lower():
                location += ", India"
            if not ctx.wants(title, location):
                continue
            low, high = job.get("salary_min"), job.get("salary_max")
            ctx.add({
                "external_id": job["id"], "company": s((job.get("company") or {}).get("display_name")),
                "title": title, "location": location, "url": s(job.get("redirect_url")),
                "description": html_to_text(job.get("description")),
                "salary": f"₹{int(low):,} - ₹{int(high):,}" if low and high else None,
                "posted_at": s(job.get("created")) or None,
            })


async def mercor(ctx: Ctx, client: httpx.AsyncClient) -> None:
    data = await get_json(client, "https://aws.api.mercor.com/work/listings-explore-page", ctx)
    jobs = [j for j in (data.get("listings") or []) if s(j.get("status")) == "active" and not j.get("deletedAt")]
    ctx.saw(len(jobs))
    for job in jobs:
        title = s(job.get("title"))
        remote = s(job.get("workArrangement")).lower() == "remote"
        place = s(job.get("location"))
        eligible = ", ".join(s(x) for x in job.get("eligibleLocation") or [])
        location = place or eligible
        if remote:
            location = f"Remote ({location})" if location else "Remote"
        if not ctx.wants(title, location, remote):
            continue
        low, high, freq = job.get("rateMin"), job.get("rateMax"), s(job.get("payRateFrequency")) or "hourly"
        ctx.add({
            "external_id": job["listingId"], "company": s(job.get("companyName")) or "Mercor",
            "title": title, "location": location, "remote": remote,
            "url": f"https://work.mercor.com/jobs/{job['listingId']}",
            "description": s(job.get("description")).replace("**", ""),
            "salary": f"${low:g} - ${high:g} {freq}" if low and high else None,
            "posted_at": s(job.get("postedAt") or job.get("createdAt")) or None,
            "job_type": "contract",  # Mercor work is paid hourly as a contractor
        })


INSTAHYRE_DETAILS_PER_SYNC = 400  # one page a second: about 7 minutes at most
DETAIL_FAILS_TO_STOP = 5  # the job page sits behind a bot check at times; stop trying then
_IH_RANGE = re.compile(r"with\s+(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s+years? of experience", re.I)
_IH_MIN = re.compile(r"with\s+(\d{1,2})\+?\s+years? of experience", re.I)
_META_DESC = re.compile(r"<meta[^>]+name=[\"']description[\"'][^>]+content=[\"']([^\"']*)[\"']", re.I)


def instahyre_detail(page: str, url: str) -> dict[str, Any]:
    """Experience, full description, date and salary from an Instahyre job page."""
    from .capture import parse_page
    out: dict[str, Any] = {}
    meta = _META_DESC.search(page)
    text = html_to_text(meta.group(1)) if meta else ""
    m = _IH_RANGE.search(text)
    if m:
        out["exp_min"], out["exp_max"] = float(m.group(1)), float(m.group(2))
    elif (m := _IH_MIN.search(text)):
        out["exp_min"] = float(m.group(1))
    parsed = parse_page(url, page)
    if parsed.get("found"):
        out["description"] = parsed.get("description") or ""
        out["posted_at"] = parsed.get("posted_at")
        if parsed.get("salary"):
            out["salary"] = parsed["salary"]
    return out


async def instahyre(ctx: Ctx, client: httpx.AsyncClient) -> None:
    # Public search endpoint the site itself calls; works logged out. India-only board.
    # The list has no experience and no description, so new jobs (and stored ones still
    # missing the board's own experience figure) get their public page read, within a budget.
    skills = [k for k in ctx.settings["title_keywords"] if k not in ("sde", "software engineer")][:6]
    skills = skills or ["software engineer"]
    candidates: dict[Any, dict[str, Any]] = {}
    for index, skill in enumerate(skills):
        ctx.progress(index, len(skills))
        for offset in (0, 35):
            ctx.check()
            data = await get_json(client, "https://www.instahyre.com/api/v1/candidate_opportunities/job_search", ctx,
                                  params={"skills": skill, "offset": offset})
            jobs = data.get("objects") or []
            ctx.saw(len(jobs))
            for job in jobs:
                title = s(job.get("title"))
                location = s(job.get("locations"))
                india = f"{location}, India" if location and "india" not in location.lower() else location
                if job.get("id") in candidates or not ctx.wants(title, india, "remote" in location.lower()):
                    continue
                employer = job.get("employer") or {}
                keywords = ", ".join(s(k) for k in job.get("keywords") or [])
                about = s(employer.get("instahyre_note")) or s(employer.get("company_tagline"))
                candidates[job["id"]] = {
                    "external_id": job["id"], "company": s(employer.get("company_name")), "title": title,
                    "location": india, "url": s(job.get("public_url")),
                    "description": f"Skills: {keywords}\n\n{about}".strip(), "_skills": f"Skills: {keywords}",
                }
            if not (data.get("meta") or {}).get("next"):
                break
    # Read pages where it matters most: jobs not stored yet, then stored ones still missing
    # their years, best score first (an unread page is what lets a "5+ years" job rank high).
    stored = {r["uid"]: r["score"] for r in ctx.conn.execute(
        "SELECT uid, score FROM jobs WHERE source = 'instahyre' AND exp_source != 'source'")}
    order = sorted(candidates.values(), key=lambda j: (ctx.uid(j["external_id"]) in stored,
                                                       -stored.get(ctx.uid(j["external_id"]), 0)))
    budget, fails = INSTAHYRE_DETAILS_PER_SYNC, 0
    for index, job in enumerate(order):
        ctx.check()
        ctx.progress(index, len(candidates), "Reading Instahyre job pages")
        skills_line = job.pop("_skills")
        if budget > 0 and fails < DETAIL_FAILS_TO_STOP and job["url"] and ctx.needs_detail(job["external_id"]):
            budget -= 1
            try:
                extra = instahyre_detail(await get_text(client, job["url"], ctx, retries=1), job["url"])
                fails = 0
            except httpx.HTTPError:
                extra, fails = {}, fails + 1  # never lose a job because enrichment failed
            if extra.get("description"):
                extra["description"] = f"{skills_line}\n\n{extra['description']}"
            job.update({k: v for k, v in extra.items() if v})
        ctx.add(job)


# ---------- Hirist (India tech board, server-side experience filter) ----------

HIRIST_LIST_CALLS = 18


async def hirist(ctx: Ctx, client: httpx.AsyncClient) -> None:
    years = float(ctx.profile.get("years") or 2)
    over = float(ctx.profile.get("max_over", 1.0))
    lo, hi = max(0, math.floor(years) - 1), math.ceil(years + over)
    queries = [k for k in ctx.settings["title_keywords"]][:6] or ["software engineer"]
    calls = 0
    for index, query in enumerate(queries):
        ctx.progress(index, len(queries))
        for page in range(3):
            if calls >= HIRIST_LIST_CALLS:
                return
            ctx.check()
            calls += 1
            data = await get_json(client, "https://gladiator.hirist.tech/job/search", ctx, params={
                "pageNo": page, "query": query, "loc": "", "minexp": lo, "maxexp": hi, "range": 0,
                "boost": 0, "searchType": 1})
            jobs = data.get("data") or []
            ctx.saw(len(jobs))
            for job in jobs:
                full = s(job.get("title"))
                parts = [p.strip() for p in full.split(" - ")]
                title = s(job.get("jobdesignation")) or (parts[1] if len(parts) > 1 else full)
                company = s((job.get("companyData") or {}).get("companyName")) or parts[0]
                places = [s(x.get("name")) for x in job.get("locations") or [] if s(x.get("name"))]
                location = ", ".join(places)
                location = f"{location}, India" if location else "India"
                remote = bool(job.get("workFromHome"))
                if not ctx.wants(title, location, remote):
                    continue
                tags = ", ".join(s(t.get("name")) for t in job.get("tags") or [] if s(t.get("name")))
                item: dict[str, Any] = {
                    "external_id": job["id"], "company": company, "title": title, "location": location,
                    "remote": remote, "url": s(job.get("jobDetailUrl")),
                    "description": f"{full}\n\nSkills: {tags}",
                    "posted_at": _epoch(int(job["createdTimeMs"]) // 1000) if job.get("createdTimeMs") else None,
                }
                if job.get("min") is not None:
                    item["exp_min"] = float(job["min"])
                    item["exp_max"] = float(job["max"]) if job.get("max") is not None else None
                low, high = job.get("minSal") or 0, job.get("maxSal") or 0
                if not job.get("hideSal") and low and high:  # lakh per annum, e.g. 10 - 24
                    item.update(salary_min=float(low) * 1e5, salary_max=float(high) * 1e5,
                                salary_currency="INR", salary_period="year",
                                salary=f"₹{low} - {high} LPA")
                ctx.add(item)
            if not data.get("hasMore"):
                break


# ---------- Himalayas (global remote, country filter, structured salary and level) ----------

_HIMALAYAS_PERIOD = {"annual": "year", "yearly": "year", "monthly": "month", "weekly": "week",
                     "daily": "day", "hourly": "hour"}


HIMALAYAS_PAGES, HIMALAYAS_DEEP_PAGES = 3, 9
# Part-time roles are few (11 to 13 per search on 2026-12-23), so two broad words find them all.
HIMALAYAS_PART_TIME = ("developer", "engineer")


async def himalayas(ctx: Ctx, client: httpx.AsyncClient) -> None:
    roles = ctx.settings["roles"][:6] or ["software engineer"]
    remote = any(l.lower() == "remote" for l in ctx.settings["locations"])
    # Good ones sit deep: on 2026-12-23 pages 4 to 9 held 24 good matches for three roles, against
    # 17 on pages 1 to 3. The full sync reads them, a quick one does not.
    deep = HIMALAYAS_PAGES if ctx.quick else HIMALAYAS_DEEP_PAGES
    searches = [(r, "IN", deep, "") for r in roles]
    if remote:
        # worldwide=true returns only jobs with no location restriction (verified 2026-11-12).
        searches += [(r, "worldwide", 3, "") for r in roles]
    if ctx.settings.get("contract_search", True):
        # Contract and freelance roles sit deep in the mixed results: search them on their own.
        # q + employment_type=Contractor + country=IN returned 55 contractor jobs for
        # "backend developer" (verified 2026-12-22).
        searches += [(r, "IN", 2, "Contractor") for r in roles]
        if remote:
            searches += [(r, "worldwide", 2, "Contractor") for r in roles]
        searches += [(w, "IN", 2, "Part Time") for w in HIMALAYAS_PART_TIME]
        if remote:
            searches += [(w, "worldwide", 2, "Part Time") for w in HIMALAYAS_PART_TIME]
    now = datetime.now(timezone.utc).timestamp()
    seen: set[str] = set()
    for index, (role, country, pages, employment) in enumerate(searches):
        ctx.progress(index, len(searches))
        for page in range(1, pages + 1):
            ctx.check()
            params: dict[str, Any] = {"q": role, "page": page}
            if country == "worldwide":
                params["worldwide"] = "true"
            elif country:
                params["country"] = country
            if employment:
                params["employment_type"] = employment
            data = await get_json(client, "https://himalayas.app/jobs/api/search", ctx, params=params)
            jobs = data.get("jobs") or []
            ctx.saw(len(jobs))
            for job in jobs:
                guid = s(job.get("guid"))
                if not guid or guid in seen:
                    continue
                seen.add(guid)
                if job.get("expiryDate") and float(job["expiryDate"]) < now:
                    continue
                places = [s(x) for x in job.get("locationRestrictions") or [] if s(x)]
                location = f"Remote ({', '.join(places)})" if places else "Remote (Worldwide)"
                title = s(job.get("title"))
                if not ctx.wants(title, location, True):
                    continue
                item: dict[str, Any] = {
                    "external_id": guid, "company": s(job.get("companyName")), "title": title,
                    "location": location, "remote": True, "url": s(job.get("applicationLink")) or guid,
                    "description": html_to_text(job.get("description")) or s(job.get("excerpt")),
                    "posted_at": _epoch(job.get("pubDate")),
                    "level": ("intern" if "intern" in s(job.get("employmentType")).lower()
                              else matching.level_from_words(job.get("seniority") or []) or None),
                    "job_type": s(job.get("employmentType")) or None,  # Full Time | Contractor | Part Time
                }
                if job.get("currency") and (job.get("minSalary") or job.get("maxSalary")):
                    item.update(salary_min=job.get("minSalary") or job.get("maxSalary"),
                                salary_max=job.get("maxSalary") or job.get("minSalary"),
                                salary_currency=s(job["currency"]).upper(),
                                salary_period=_HIMALAYAS_PERIOD.get(s(job.get("salaryPeriod")).lower(), "year"))
                ctx.add(item)
            if len(jobs) < 20:
                break


# ---------- Working Nomads ----------

WORKING_NOMADS_CATEGORIES = {"Development", "DevOps & Sysadmin", "Engineering", "Software Development"}


async def workingnomads(ctx: Ctx, client: httpx.AsyncClient) -> None:
    jobs = await get_json(client, "https://www.workingnomads.com/api/exposed_jobs/", ctx)
    jobs = jobs if isinstance(jobs, list) else []
    ctx.saw(len(jobs))
    for job in jobs:
        if s(job.get("category_name")) not in WORKING_NOMADS_CATEGORIES:
            continue
        place = s(job.get("location"))
        location = f"Remote ({place})" if place else "Remote"
        title = s(job.get("title"))
        if not ctx.wants(title, location, True):
            continue
        ctx.add({
            "external_id": s(job.get("url")), "company": s(job.get("company_name")), "title": title,
            "location": location, "remote": True, "url": s(job.get("url")),
            "description": html_to_text(job.get("description")) + (f"\n\nTags: {s(job.get('tags'))}" if job.get("tags") else ""),
            "posted_at": s(job.get("pub_date")) or None,
        })


# ---------- Amazon (own portal, stable JSON) ----------

AMAZON_QUERIES = ("software development engineer", "full stack", "backend")
AMAZON_PAGES = 3


def _amazon_date(value: str) -> str | None:
    try:
        return datetime.strptime(" ".join(value.split()), "%B %d, %Y").strftime("%Y-%m-%dT00:00:00Z")
    except (ValueError, AttributeError):
        return None


async def amazon(ctx: Ctx, client: httpx.AsyncClient) -> None:
    seen: set[str] = set()
    for index, query in enumerate(AMAZON_QUERIES):
        ctx.progress(index, len(AMAZON_QUERIES))
        for page in range(AMAZON_PAGES):
            ctx.check()
            data = await get_json(client, "https://www.amazon.jobs/en/search.json", ctx, params={
                "base_query": query, "loc_query": "India", "country": "IND", "result_limit": 100,
                "offset": page * 100, "sort": "recent"})
            jobs = data.get("jobs") or []
            ctx.saw(len(jobs))
            for job in jobs:
                ext = s(job.get("id_icims")) or s(job.get("id"))
                if not ext or ext in seen:
                    continue
                seen.add(ext)
                title = s(job.get("title"))
                location = re.sub(r"\bIND$", "India", s(job.get("normalized_location")) or s(job.get("location")))
                if not ctx.wants(title, location):
                    continue
                description = "\n\n".join(p for p in (
                    html_to_text(job.get("description")),
                    "Basic qualifications\n" + html_to_text(job.get("basic_qualifications")),
                    "Preferred qualifications\n" + html_to_text(job.get("preferred_qualifications")),
                ) if p.strip())
                ctx.add({
                    "external_id": ext, "company": "Amazon", "title": title, "location": location,
                    "url": "https://www.amazon.jobs" + s(job.get("job_path")), "description": description,
                    "posted_at": _amazon_date(s(job.get("posted_date"))),
                })
            if len(jobs) < 100:
                break


# ---------- Improving (owns InfraCloud; own site feed backed by Dynamics ATS) ----------

IMPROVING_FEED = "https://www.improving.com/api/jobs"  # one JSON list, every region (2026-11-15)


def improving_job(job: dict) -> dict[str, Any] | None:
    ext, title = s(job.get("id")) or s(job.get("guid")), s(job.get("title"))
    if not ext or not title:
        return None
    place, country = s(job.get("location")), s(job.get("country"))
    remote = "remote" in place.lower()
    if remote:
        location = f"Remote ({country})" if country else "Remote"
    elif place and country and country.lower() not in place.lower():
        location = f"{place}, {country}"
    else:
        location = place or country
    try:
        posted = parsedate_to_datetime(s(job.get("pubDate"))).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        posted = None
    # InfraCloud joined Improving and became its India region, so India roles carry that name.
    company = "InfraCloud (Improving)" if country.lower() == "india" else "Improving"
    return {
        "external_id": ext, "company": company, "title": title, "location": location, "remote": remote,
        "url": s(job.get("link")) or s(job.get("applicationUrl")) or "https://www.improving.com/careers/open-positions/",
        "url_direct": s(job.get("applicationUrl")) or None,
        "description": html_to_text(job.get("description")), "posted_at": posted,
    }


async def improving(ctx: Ctx, client: httpx.AsyncClient) -> None:
    data = await get_json(client, IMPROVING_FEED, ctx)
    jobs = data if isinstance(data, list) else []
    ctx.saw(len(jobs))
    for raw in jobs:
        job = improving_job(raw)
        if job and ctx.wants(job["title"], job["location"], job["remote"]):
            ctx.add(job)


# ---------- Landing.jobs (Europe; remote or relocation paid only) ----------

async def landingjobs(ctx: Ctx, client: httpx.AsyncClient) -> None:
    for page in range(4):
        ctx.check()
        ctx.progress(page, 4)
        jobs = await get_json(client, "https://landing.jobs/api/v1/jobs", ctx,
                              params={"limit": 50, "offset": page * 50})
        jobs = jobs if isinstance(jobs, list) else []
        ctx.saw(len(jobs))
        for job in jobs:
            remote, relocation = bool(job.get("remote")), bool(job.get("relocation_paid"))
            if not remote and not (relocation and ctx.relocation):
                continue
            places = [", ".join(x for x in (s(l.get("city")), s(l.get("country_code"))) if x)
                      for l in job.get("locations") or []]
            location = "; ".join(p for p in places if p)
            if remote:
                location = f"Remote ({location})" if location else "Remote"
            title = s(job.get("title"))
            if not ctx.wants_title(title) or (remote and not relocation and not ctx.wants_location(location, True)):
                continue
            item: dict[str, Any] = {
                "external_id": job["id"], "company": s((job.get("company") or {}).get("name")) if isinstance(job.get("company"), dict) else "",
                "title": title, "location": location, "remote": remote, "url": s(job.get("url")),
                "description": "\n\n".join(html_to_text(job.get(k)) for k in ("role_description", "main_requirements", "nice_to_have") if job.get(k)),
                "posted_at": s(job.get("published_at")) or None,
            }
            if not item["company"]:
                m = re.search(r"/at/([^/]+)/", item["url"])
                item["company"] = m.group(1).replace("-", " ").title() if m else ""
            if job.get("currency_code") and job.get("gross_salary_high"):
                item.update(salary_min=job.get("gross_salary_low") or job["gross_salary_high"],
                            salary_max=job["gross_salary_high"], salary_currency=s(job["currency_code"]).upper(),
                            salary_period="year")
            ctx.add(item, relocation=relocation and not remote)
        if len(jobs) < 50:
            break


# ---------- Wellfound (India startups; structured years) ----------

WELLFOUND_ROLES = ("software-engineer", "backend-engineer", "full-stack-engineer")
_NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _next_data(page: str) -> dict | None:
    m = _NEXT.search(page)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def wellfound_jobs(data: dict) -> list[dict[str, Any]]:
    """Job dicts from a Wellfound role page's Apollo cache: each startup links its listings."""
    state = (((data.get("props") or {}).get("pageProps") or {}).get("apolloState") or {}).get("data") or {}
    out = []
    for key, startup in state.items():
        if not key.startswith("StartupResult"):
            continue
        for ref in startup.get("highlightedJobListings") or []:
            job = state.get((ref or {}).get("__ref", ""))
            if not job:
                continue
            places = [s(x) for x in job.get("locationNames") or [] if s(x)]
            accepted = [s(x) for x in job.get("acceptedRemoteLocationNames") or [] if s(x)]
            remote = bool(job.get("remote"))
            location = ", ".join(places)
            if remote:
                location = f"Remote ({', '.join(accepted)})" if accepted else (location and f"{location}, Remote") or "Remote"
            item: dict[str, Any] = {
                "external_id": s(job.get("id")), "company": s(startup.get("name")), "title": s(job.get("title")),
                "location": location, "remote": remote,
                "url": f"https://wellfound.com/jobs/{s(job.get('id'))}-{s(job.get('slug'))}",
                "description": s(job.get("description")).replace("**", ""),
                "posted_at": _epoch(job.get("liveStartAt")),
                "salary": s(job.get("compensation")) or None,
                "job_type": s(job.get("jobType")) or None,  # full-time | contract | internship
            }
            if job.get("yearsExperienceMin") is not None:
                item["exp_min"] = float(job["yearsExperienceMin"])
                if job.get("yearsExperienceMax") is not None:
                    item["exp_max"] = float(job["yearsExperienceMax"])
            out.append(item)
    return out


async def wellfound(ctx: Ctx, client: httpx.AsyncClient) -> None:
    pages = [f"https://wellfound.com/role/l/{r}/india" for r in WELLFOUND_ROLES]
    pages += [f"https://wellfound.com/role/r/{r}" for r in WELLFOUND_ROLES[:2]]
    for index, url in enumerate(pages):
        ctx.check()
        ctx.progress(index, len(pages))
        try:
            data = _next_data(await get_text(client, url, ctx, retries=1))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (403, 429):
                raise SourceUnavailable("Wellfound showed a bot check; skipped this sync") from None
            raise
        if data is None:
            raise SourceUnavailable("Wellfound showed a bot check; skipped this sync")
        jobs = wellfound_jobs(data)
        ctx.saw(len(jobs))
        for job in jobs:
            if job["external_id"] and ctx.wants(job["title"], job["location"], job["remote"]):
                ctx.add(job)


# ---------- Remote Rocketship (remote jobs open to India; links straight to the employer) ----------

ROCKETSHIP_ROLES = ("software-engineer", "backend-engineer", "backend-developer", "python-developer")  # verified slugs


def rocketship_job(job: dict) -> dict[str, Any] | None:
    company = job.get("company") or {}
    title = s(job.get("roleTitle"))
    if not title or job.get("dateDeleted"):
        return None
    remote = s(job.get("locationType")).lower() == "remote"
    place = s(job.get("location"))
    level = next((lvl for flag, lvl in (("isLead", "lead"), ("isSenior", "senior"), ("isMidLevel", "mid"),
                                        ("isJunior", "junior"), ("isEntryLevel", "junior")) if job.get(flag)), "")
    stack = ", ".join(s(x) for x in job.get("techStack") or [])
    salary = job.get("salaryRange")
    item: dict[str, Any] = {
        "external_id": s(job.get("id")), "company": s(company.get("name")), "title": title,
        "location": f"Remote ({place})" if remote and place else (place or ("Remote" if remote else "")),
        "remote": remote, "url": s(job.get("url")),
        "description": "\n\n".join(x for x in (s(job.get("jobDescriptionSummary")),
                                               s(job.get("twoLineJobDescriptionSummary")),
                                               f"Tech stack: {stack}" if stack else "") if x),
        "posted_at": s(job.get("created_at")) or None, "level": level or None,
    }
    if isinstance(salary, dict) and (salary.get("max") or salary.get("min")) and salary.get("currencyCode"):
        item.update(salary_min=salary.get("min") or salary.get("max"), salary_max=salary.get("max") or salary.get("min"),
                    salary_currency=s(salary["currencyCode"]).upper(), salary_period="year")
    return item


async def rocketship(ctx: Ctx, client: httpx.AsyncClient) -> None:
    # India pages, then the worldwide ones (20 a page, no paging: ?page=2 returns the same jobs).
    pages = [("india", r) for r in ROCKETSHIP_ROLES]
    if any(l.lower() == "remote" for l in ctx.settings["locations"]):
        pages += [("worldwide", r) for r in ROCKETSHIP_ROLES]
    seen: set[str] = set()
    for index, (country, role) in enumerate(pages):
        ctx.check()
        ctx.progress(index, len(pages))
        try:
            data = _next_data(await get_text(client, f"https://www.remoterocketship.com/country/{country}/jobs/{role}/", ctx))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                continue  # the site has no page for this role
            raise
        if data is None:
            raise SourceUnavailable("Remote Rocketship page had no job data")
        jobs = ((data.get("props") or {}).get("pageProps") or {}).get("initialJobOpenings") or []
        ctx.saw(len(jobs))
        for raw in jobs:
            job = rocketship_job(raw)
            if not job or not job["external_id"] or job["external_id"] in seen:
                continue
            seen.add(job["external_id"])
            if ctx.wants(job["title"], job["location"], job["remote"]):
                ctx.add(job)


# ---------- Hacker News "Who is hiring" (optional) ----------

async def hnhiring(ctx: Ctx, client: httpx.AsyncClient) -> None:
    stories = await get_json(client, "https://hn.algolia.com/api/v1/search_by_date", ctx,
                             params={"tags": "story,author_whoishiring", "hitsPerPage": 5})
    story = next((h for h in stories.get("hits") or [] if "who is hiring" in s(h.get("title")).lower()), None)
    if not story:
        raise SourceUnavailable("No current Who is hiring thread found")
    seen: set[str] = set()
    for query in ("remote", "india"):
        ctx.check()
        data = await get_json(client, "https://hn.algolia.com/api/v1/search", ctx, params={
            "tags": f"comment,story_{story['objectID']}", "query": query, "hitsPerPage": 100})
        hits = data.get("hits") or []
        ctx.saw(len(hits))
        for hit in hits:
            if hit["objectID"] in seen or hit.get("parent_id") != int(story["objectID"]):
                continue  # top-level comments only: replies are not postings
            seen.add(hit["objectID"])
            text = html_to_text(hit.get("comment_text"))
            first = text.split("\n", 1)[0]
            parts = [p.strip() for p in first.split("|") if p.strip()]
            if len(parts) < 2:
                continue
            title = next((p for p in parts[1:] if ctx.wants_title(p)), "")
            if not title:
                continue
            place = next((p for p in parts[1:] if p is not title and (matching.looks_remote(p) or matching._INDIA.search(p) or "," in p)), "")
            remote = "remote" in first.lower()
            if not ctx.wants_location(place, remote):
                continue
            ctx.add({
                "external_id": hit["objectID"], "company": parts[0][:120], "title": title[:200],
                "location": place or ("Remote" if remote else ""), "remote": remote,
                "url": f"https://news.ycombinator.com/item?id={hit['objectID']}", "description": text,
                "posted_at": s(hit.get("created_at")) or None,
            })


# ---------- freehire.me (open aggregator of ATS boards; structured experience and salary) ----------
# Agent search verified live 2026-11-11 (see github.com/ai-job-search-dev/ai-job-search,
# .agents/skills/freehire-search/url-reference.md): facets ORed within, ANDed across;
# offset + limit <= 10000; full description in the requested format.

FREEHIRE_SEARCH = "https://freehire.me/api/v1/agent/jobs/search"
FREEHIRE_PAGE = 50
FREEHIRE_CATEGORIES = ("backend", "fullstack")
FREEHIRE_MAX_PAGES = 40  # 2,000 jobs. India alone had 1,412 in seven days on 2026-12-23
FREEHIRE_QUICK_DAYS = 3  # quick syncs run every few hours: the nightly full one covers the rest
_FREEHIRE_LEVEL = {"intern": "intern", "junior": "junior", "middle": "mid", "mid": "mid", "senior": "senior",
                   "staff": "lead", "lead": "lead", "principal": "lead", "director": "lead", "executive": "lead"}


def freehire_job(job: dict) -> dict[str, Any]:
    enr = job.get("enrichment") or {}
    # Since December 2026 "url" is empty and "apply_url" is freehire's own link to the employer's
    # page. It is for people to click: robots.txt asks programs not to follow it, so nothing here does.
    url = s(job.get("url")).replace("?utm_source=freehire.me", "").replace("&utm_source=freehire.me", "") or s(job.get("apply_url"))
    countries = [s(c).lower() for c in job.get("countries") or []]
    remote = s(job.get("work_mode")) == "remote"
    location = s(job.get("location"))
    if "in" in countries and not matching._INDIA.search(location):
        location = f"{location}, India" if location else "India"
    if remote and not matching.looks_remote(location):
        scope = ", ".join(s(r) for r in job.get("regions") or []) or ", ".join(c.upper() for c in countries)
        location = f"Remote ({scope or location or 'Worldwide'})"
    item: dict[str, Any] = {
        "external_id": s(job.get("public_slug")), "company": s(job.get("company")), "title": s(job.get("title")),
        "location": location, "remote": remote, "url": url,
        "description": s(job.get("description")),
        "posted_at": s(job.get("posted_at")) or s(job.get("created_at")) or None,
        "level": ("intern" if "intern" in s(enr.get("employment_type")).lower()
                  else _FREEHIRE_LEVEL.get(s(enr.get("seniority")).lower()) or None),
        "job_type": s(enr.get("employment_type")) or None,
    }
    if enr.get("experience_years_min") is not None:
        item["exp_min"] = float(enr["experience_years_min"])
        if enr.get("experience_years_max") is not None:
            item["exp_max"] = float(enr["experience_years_max"])
    if enr.get("salary_currency") and (enr.get("salary_max") or enr.get("salary_min")):
        item.update(salary_min=enr.get("salary_min") or enr["salary_max"], salary_max=enr.get("salary_max") or enr["salary_min"],
                    salary_currency=s(enr["salary_currency"]).upper(),
                    salary_period={"hourly": "hour", "monthly": "month", "daily": "day", "weekly": "week"}.get(
                        s(enr.get("salary_period")).lower(), "year"))
    return item


async def freehire(ctx: Ctx, client: httpx.AsyncClient) -> None:
    days = max(1, int(ctx.settings["jobspy"].get("hours_old", 168)) // 24)
    if ctx.quick:
        days = min(days, FREEHIRE_QUICK_DAYS)
    common = [("posted_within_days", str(days)), ("description_format", "text"), ("limit", str(FREEHIRE_PAGE))]
    common += [("category", c) for c in FREEHIRE_CATEGORIES]
    searches = [[("countries", "in")]]
    if any(l.lower() == "remote" for l in ctx.settings["locations"]):
        searches.append([("work_mode", "remote"), ("regions", "global"), ("regions", "apac")])
    seen: set[str] = set()
    for facets in searches:
        for page in range(FREEHIRE_MAX_PAGES):
            ctx.check()
            data = await get_json(client, FREEHIRE_SEARCH, ctx,
                                  params=[*common, *facets, ("offset", str(page * FREEHIRE_PAGE))])
            jobs = data.get("data") or []
            total = int((data.get("meta") or {}).get("total") or 0)
            ctx.progress(min(total, (page + 1) * FREEHIRE_PAGE), total)
            ctx.saw(len(jobs))
            for raw in jobs:
                job = freehire_job(raw)
                if not job["external_id"] or job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                if ctx.wants(job["title"], job["location"], job["remote"]):
                    ctx.add(job)
            if not jobs or (page + 1) * FREEHIRE_PAGE >= total:
                break
