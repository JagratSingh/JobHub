"""Japan boards for on-site roles that accept overseas applicants.

Japan Dev: the listing page carries its Algolia results in __NUXT_DATA__ (verified 2026-11-11):
a flat JSON array in which objects hold indexes into the same array. Only jobs open to
candidates anywhere and needing no or little Japanese are kept, stored with region 'abroad'.

TokyoDev (HTTP 403 bot check), Daijob (most roles need business Japanese, no language flag in
the listing) and GaijinPot (HTTP 403) are not automated; see README.
"""
import json
import re
from typing import Any

import httpx

from .. import matching
from ..sync import Ctx, SourceUnavailable, get_text
from ..text import s

_NUXT = re.compile(r'<script[^>]+id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
_WRAPPERS = {"Reactive", "ShallowReactive", "Ref", "ShallowRef", "EmptyRef", "EmptyShallowRef", "Set"}
JAPANESE_OK = {"japanese_level_not_required", "japanese_level_basic", "japanese_level_none"}
JAPAN_DEV_PAGES = 3


def nuxt_jobs(page: str) -> list[dict[str, Any]]:
    """Resolve the job objects in a Japan Dev listing page's __NUXT_DATA__."""
    m = _NUXT.search(page)
    if not m:
        return []
    arr = json.loads(m.group(1))

    def resolve(value: Any, depth: int = 0) -> Any:
        if depth > 12:
            return None
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(arr):
            return expand(arr[value], depth + 1)
        return value

    def expand(node: Any, depth: int) -> Any:
        if isinstance(node, dict):
            return {k: resolve(v, depth) for k, v in node.items()}
        if isinstance(node, list):
            if len(node) == 2 and node[0] in _WRAPPERS:
                return resolve(node[1], depth)
            return [resolve(v, depth) for v in node]
        return node

    out = []
    for node in arr:
        if isinstance(node, dict) and "sponsors_visas" in node and "_highlightResult" in node:
            out.append({k: resolve(v) for k, v in node.items() if not k.startswith("_")})
    return out


def japandev_job(job: dict[str, Any]) -> dict[str, Any] | None:
    """Our job dict, or None when the role is not open to overseas applicants."""
    if s(job.get("candidate_location")) != "candidate_location_anywhere":
        return None
    if s(job.get("japanese_level_enum")) not in JAPANESE_OK:
        return None
    company = job.get("company") or {}
    slug, cslug = s(job.get("slug")), s(company.get("slug"))
    skills = ", ".join(s(x) for x in job.get("skill_names") or [])
    perks = ", ".join(s(x) for x in job.get("company_tag_names") or [])
    visa = {"sponsors_visas_yes": "Sponsors visas.", "sponsors_visas_no": "Does not sponsor visas."}.get(
        s(job.get("sponsors_visas")), "")
    item: dict[str, Any] = {
        "external_id": s(job.get("id")) or slug, "company": s(job.get("company_name")) or s(company.get("name")),
        "title": s(job.get("title")), "location": f"{s(job.get('location')) or 'Japan'}, Japan",
        "remote": s(job.get("remote_level")).startswith("remote_level_full"),
        "url": f"https://japan-dev.com/jobs/{cslug}/{slug}" if cslug and slug else "https://japan-dev.com/jobs",
        "url_direct": s(job.get("application_url")),
        "description": "\n\n".join(x for x in (
            f"Skills: {skills}" if skills else "", f"Japanese: {s(job.get('japanese_level'))}. {visa}",
            f"Company: {perks}" if perks else "") if x),
        "posted_at": s(job.get("published_at")) or None,
        "level": matching.level_from_words(s(job.get("seniority_level")).replace("seniority_level_", "").replace("_", "-")) or None,
    }
    if job.get("salary_max"):
        item.update(salary_min=job.get("salary_min") or job["salary_max"], salary_max=job["salary_max"],
                    salary_currency="JPY", salary_period="year")
    return item


async def japandev(ctx: Ctx, client: httpx.AsyncClient) -> None:
    seen: set[str] = set()
    for page in range(1, JAPAN_DEV_PAGES + 1):
        ctx.check()
        ctx.progress(page - 1, JAPAN_DEV_PAGES)
        url = "https://japan-dev.com/jobs" + (f"?page={page}" if page > 1 else "")
        jobs = nuxt_jobs(await get_text(client, url, ctx))
        if not jobs and page == 1:
            raise SourceUnavailable("Japan Dev page had no job data (layout changed?)")
        fresh = [j for j in jobs if s(j.get("id")) not in seen]
        if not fresh:
            break  # the page parameter is ignored once past the end
        ctx.saw(len(fresh))
        for raw in fresh:
            seen.add(s(raw.get("id")))
            job = japandev_job(raw)
            if job and ctx.wants_title(job["title"]):
                ctx.add(job, relocation=True)


RUNNERS = {"japandev": japandev}
