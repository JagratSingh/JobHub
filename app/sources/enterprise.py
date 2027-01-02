"""Workday and SmartRecruiters career sites."""
import asyncio
from typing import Any

import httpx

from .. import db
from ..sync import Ctx, RateLimited, SourcePaused, company_scope, get_json
from ..text import html_to_text, s
from .ats import record

WORKDAY_PAGE = 20
WORKDAY_PAGES_PER_SEARCH = 2
WORKDAY_DETAILS_PER_SITE = 30
SR_DETAILS_PER_COMPANY = 40


def _find_facet(facets: list[dict], wanted: str) -> tuple[str, str] | None:
    """Find (facetParameter, id) of a facet value such as the country 'India', at any depth."""
    for facet in facets or []:
        param = facet.get("facetParameter")
        for value in facet.get("values") or []:
            if value.get("values"):
                hit = _find_facet([value], wanted)
                if hit:
                    return hit
            elif s(value.get("descriptor")).lower() == wanted and value.get("id") and param:
                return param, value["id"]
    return None


def _india_facets(facets: list[dict]) -> dict[str, list[str]]:
    """Facet filter for India: the country facet if there is one, else every Indian city/site listed.

    Roche lists "India" as one place next to Hyderabad and Chennai, so the Indian places that share
    a facet with "India" are always added. Values of one facet are OR-ed.
    """
    exact = _find_facet(facets, "india")
    from ..matching import _INDIA
    found: dict[str, list[str]] = {}

    def walk(items: list[dict]) -> None:
        for facet in items or []:
            param = facet.get("facetParameter")
            for value in facet.get("values") or []:
                if value.get("values"):
                    walk([value])
                elif param and value.get("id") and _INDIA.search(s(value.get("descriptor"))):
                    found.setdefault(param, []).append(value["id"])

    walk(facets)
    if exact:
        param, country = exact
        return {param: list(dict.fromkeys([country, *found.get(param, [])]))[:40]}
    if not found:
        return {}
    param = max(found, key=lambda p: len(found[p]))  # one facet only: several would be AND-ed
    return {param: found[param][:40]}


def _vague(locations_text: str) -> bool:
    """'2 Locations' tells us nothing; the real places are only in the detail call."""
    text = locations_text.strip().lower()
    return not text or text.endswith("locations") or text.endswith("location")


async def workday_site(ctx: Ctx, client: httpx.AsyncClient, company: dict) -> int:
    host, _, site = company["slug"].partition("/")
    tenant = host.split(".")[0]
    api = f"https://{host}/wday/cxs/{tenant}/{site}"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}

    async def search(text: str, offset: int, facets: dict) -> dict:
        body = {"appliedFacets": facets, "limit": WORKDAY_PAGE, "offset": offset, "searchText": text}
        return await get_json(client, f"{api}/jobs", ctx, method="POST", json=body, headers=headers)

    wanted = [w.lower() for w in ctx.settings["locations"]]
    first = await search("", 0, {})
    total_on_site = int(first.get("total") or 0)
    facet_sets: list[dict] = []
    if "india" in wanted and "anywhere" not in wanted:
        india = _india_facets(first.get("facets") or [])
        if india:
            facet_sets.append(india)
    if not facet_sets:  # no India filter on this site: search everything, then filter by location
        facet_sets.append({})

    candidates: dict[str, dict] = {}
    for facets in facet_sets:
        for role in ctx.settings["roles"]:
            for page in range(WORKDAY_PAGES_PER_SEARCH if facets else 1):
                ctx.check()
                data = await search(role, page * WORKDAY_PAGE, facets)
                postings = data.get("jobPostings") or []
                ctx.saw(len(postings))
                for p in postings:
                    path = s(p.get("externalPath"))
                    if path and ctx.wants_title(s(p.get("title"))):
                        p["_india"] = bool(facets)
                        candidates.setdefault(path, p)
                if len(postings) < WORKDAY_PAGE:
                    break

    details = 0
    for path, p in candidates.items():
        ext = f"{company['slug']}:{path.rsplit('/', 1)[-1]}"
        if ctx.known(ext):
            ctx.touch(ext)
            continue
        listed = s(p.get("locationsText"))
        remote_hint = "remote" in s(p.get("remoteType")).lower()
        if not p["_india"] and not _vague(listed) and not ctx.wants_location(listed, remote_hint):
            continue
        if details >= WORKDAY_DETAILS_PER_SITE:
            break
        details += 1
        ctx.check()
        try:
            info = (await get_json(client, f"{api}{path}", ctx, headers=headers)).get("jobPostingInfo") or {}
        except httpx.HTTPError:
            continue
        places = [s(info.get("location"))] + [s(x) for x in info.get("additionalLocations") or []]
        country = s((info.get("country") or {}).get("descriptor"))
        location = "; ".join(dict.fromkeys(x for x in places if x))
        if country and country.lower() not in location.lower():
            location = f"{location}, {country}" if location else country
        remote = "remote" in s(info.get("remoteType")).lower()
        if not ctx.wants_location(location, remote):
            continue
        ctx.add({
            "external_id": ext, "company": company["name"], "title": s(info.get("title") or p.get("title")),
            "location": location, "remote": remote,
            "url": s(info.get("externalUrl")) or f"https://{host}/{site}{path}",
            "description": html_to_text(info.get("jobDescription")),
            "posted_at": s(info.get("startDate")) or None,
            "job_type": s(info.get("timeType")) or None,  # Full time | Part time
        })
    return total_on_site


async def smartrecruiters_company(ctx: Ctx, client: httpx.AsyncClient, company: dict) -> int:
    cid = company["slug"]
    api = f"https://api.smartrecruiters.com/v1/companies/{cid}/postings"
    wanted = [w.lower() for w in ctx.settings["locations"]]
    queries: list[dict[str, Any]] = []
    if "india" in wanted and "anywhere" not in wanted:
        queries.append({"country": "in"})
    if not queries or "remote" in wanted or "anywhere" in wanted:
        queries.append({})
    seen: dict[str, dict] = {}
    total = 0
    for query in queries:
        for offset in range(0, 400, 100):
            ctx.check()
            data = await get_json(client, api, ctx, params={"limit": 100, "offset": offset, **query})
            content = data.get("content") or []
            total = max(total, int(data.get("totalFound") or 0))
            ctx.saw(len(content))
            for p in content:
                seen.setdefault(s(p.get("id")), p)
            if len(content) < 100:
                break
    details = 0
    for pid, p in seen.items():
        loc = p.get("location") or {}
        location = s(loc.get("fullLocation")) or ", ".join(
            x for x in (s(loc.get("city")), s(loc.get("country")).upper()) if x)
        if s(loc.get("country")).lower() == "in" and "india" not in location.lower():
            location += ", India"
        remote = bool(loc.get("remote"))
        title = s(p.get("name"))
        if not ctx.wants(title, location, remote):
            continue
        ext = f"{cid}:{pid}"
        if ctx.known(ext):
            ctx.touch(ext)
            continue
        if details >= SR_DETAILS_PER_COMPANY:
            break
        details += 1
        try:
            detail = await get_json(client, f"{api}/{pid}", ctx)
        except httpx.HTTPError:
            detail = {}
        sections = (detail.get("jobAd") or {}).get("sections") or {}
        parts = []
        for key in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"):
            block = sections.get(key) or {}
            if block.get("text"):
                parts.append(f"{s(block.get('title'))}\n{html_to_text(block['text'])}")
        employment = p.get("typeOfEmployment")
        ctx.add({
            "external_id": ext, "company": company["name"] or s((p.get("company") or {}).get("name")),
            "title": title, "location": location, "remote": remote,
            "url": s(detail.get("postingUrl")) or f"https://jobs.smartrecruiters.com/{cid}/{pid}",
            "description": "\n\n".join(parts), "posted_at": s(p.get("releasedDate")) or None,
            "job_type": s(employment.get("label")) or None if isinstance(employment, dict) else None,
        })
    return total


async def _run(ctx: Ctx, client: httpx.AsyncClient, ats: str, fetch, noun: str) -> None:
    scope, args = company_scope(ctx)
    with db.connect() as conn:
        companies = [dict(r) for r in conn.execute(
            f"SELECT id, slug, name, origin FROM companies WHERE ats = ? AND enabled = 1{scope}",
            (ats, *args))]
    total, done = len(companies), 0
    gate = asyncio.Semaphore(6)

    async def one(company: dict) -> None:
        nonlocal done
        async with gate:
            if ctx.stopped:
                return
            try:
                count = await fetch(ctx, client, company)
                record(company["id"], True, count)
            except SourcePaused:
                raise
            except RateLimited:
                record(company["id"], False)  # throttled: not a strike
            except httpx.HTTPStatusError as exc:
                record(company["id"], False, dead=exc.response.status_code in (404, 410, 422))
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                record(company["id"], False)
            done += 1
            ctx.progress(done, total, f"Checking {noun} career sites")

    ctx.progress(0, total, f"Checking {noun} career sites")
    await asyncio.gather(*(one(c) for c in companies))
    ctx.check()


async def workday(ctx: Ctx, client: httpx.AsyncClient) -> None:
    await _run(ctx, client, "workday", workday_site, "Workday")


async def smartrecruiters(ctx: Ctx, client: httpx.AsyncClient) -> None:
    await _run(ctx, client, "smartrecruiters", smartrecruiters_company, "SmartRecruiters")
