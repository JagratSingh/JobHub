"""RSS and Atom job feeds through one reader, plus the python.org jobs feed.

Parsed with the standard library's ElementTree, which does not fetch external DTDs or expand
external entities. A few feeds carry bare '&' or HTML entities such as '&nbsp;': those are
escaped first so one bad character does not lose the feed.
"""
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import httpx

from .. import matching
from ..sync import Ctx, get_text
from ..text import html_to_text, s

ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
DC_CREATOR = "{http://purl.org/dc/elements/1.1/}creator"
JOBSPRESSO = "{https://jobspresso.co}"
_BARE_AMP = re.compile(rb"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")
_DOCTYPE = re.compile(rb"<!DOCTYPE[^\[>]*(?:\[.*?\])?\s*>", re.I | re.S)  # internal subset included


def parse_feed(raw: bytes) -> list[dict[str, str]]:
    """Every <item> or Atom <entry> as a flat dict of tag -> text (namespaces kept in the key)."""
    raw = _BARE_AMP.sub(b"&amp;", _DOCTYPE.sub(b"", raw))
    root = ET.fromstring(raw)
    nodes = root.findall(".//item") or root.findall(f".//{ATOM}entry")
    out = []
    for node in nodes:
        item: dict[str, str] = {}
        for child in node:
            tag = child.tag
            text = (child.text or "").strip()
            if tag == f"{ATOM}link" and child.get("href"):
                text = child.get("href", "")
            item.setdefault(tag, text)
        out.append(item)
    return out


def _date(item: dict[str, str]) -> str | None:
    value = item.get("pubDate") or item.get(f"{ATOM}published") or item.get(f"{ATOM}updated")
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return value[:20] if re.match(r"\d{4}-\d{2}-\d{2}", value) else None


def _desc(item: dict[str, str]) -> str:
    return html_to_text(item.get(CONTENT) or item.get("description") or item.get(f"{ATOM}content")
                        or item.get(f"{ATOM}summary") or "")


def _split_at(title: str, sep: str) -> tuple[str, str]:
    """('Company', 'Role') from 'Company: Role' or ('Role', 'Company') style titles."""
    left, _, right = title.partition(sep)
    return left.strip(), right.strip()


# Each mapper returns the job fields, or None to skip the item.
Mapper = Callable[[dict[str, str]], dict[str, Any] | None]


def _wwr(item: dict[str, str]) -> dict[str, Any] | None:
    company, role = _split_at(item.get("title", ""), ": ")
    if not role:
        company, role = "", company
    region = s(item.get("region")) or "Anywhere in the World"
    country = s(item.get("country"))
    scope = region if not country or region.lower().startswith("anywhere") else f"{region}; {country}"
    return {"company": company, "title": role, "location": f"Remote ({scope})", "remote": True,
            "job_type": s(item.get("type")) or None}  # <type>Full-Time</type> or Contract


def _jobspresso(item: dict[str, str]) -> dict[str, Any] | None:
    place = s(item.get(f"{JOBSPRESSO}location")) or "Anywhere"
    company = s(item.get(f"{JOBSPRESSO}company")) or html_to_text(item.get(DC_CREATOR, "")).split("⚲")[0].strip()
    return {"company": company, "title": item.get("title", ""), "location": f"Remote ({place})",
            "remote": True, "salary": s(item.get(f"{JOBSPRESSO}salary")) or None}


def _at_company(item: dict[str, str]) -> dict[str, Any] | None:
    """NoDesk and Real Work From Anywhere: 'Role at Company'."""
    title = item.get("title", "")
    role, _, company = title.rpartition(" at ")
    if not role:
        role, company = title, ""
    company = s(item.get("author")) or company
    role = re.sub(r"\s*\((?:remote|fully remote|100% remote)\)\s*", " ", role, flags=re.I).strip()
    return {"company": company.strip(), "title": role, "location": "Remote (Anywhere)", "remote": True}


def _hasjob(item: dict[str, str]) -> dict[str, Any] | None:
    content = item.get(f"{ATOM}content") or ""
    m = re.search(r"<strong>\s*(?:<a[^>]*>)?([^<]+)", content)
    place = s(item.get(f"{ATOM}location"))
    remote = matching.looks_remote(place) or "remote" in item.get(f"{ATOM}title", "").lower()
    if place and not matching._INDIA.search(place) and not remote:
        place = f"{place}, India"  # an India-focused board: bare city names are Indian cities
    return {"company": html_to_text(m.group(1)) if m else "", "title": item.get(f"{ATOM}title", ""),
            "location": place or "India", "remote": remote}


def _pythonorg(item: dict[str, str]) -> dict[str, Any] | None:
    """python.org: title 'Role, Company'; the first line of the description is the location."""
    role, _, company = item.get("title", "").rpartition(", ")
    if not role:
        role, company = item.get("title", ""), ""
    place = html_to_text(item.get("description", "").strip().split("\n", 1)[0])[:200]
    remote = matching.looks_remote(place) or "remote" in role.lower()
    if remote and not matching.looks_remote(place):
        place = f"Remote ({place})" if place else "Remote"
    return {"company": company.strip(), "title": role.strip(), "location": place, "remote": remote}


FEEDS: dict[str, tuple[list[str], Mapper]] = {
    "weworkremotely": ([
        "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
    ], _wwr),
    "jobspresso": (["https://jobspresso.co/?feed=job_feed"], _jobspresso),
    "nodesk": (["https://nodesk.co/remote-jobs/index.xml"], _at_company),
    "rwfa": (["https://www.realworkfromanywhere.com/rss.xml"], _at_company),
    "hasjob": (["https://hasjob.co/feed"], _hasjob),
    "pythonorg": (["https://www.python.org/jobs/feed/rss/"], _pythonorg),
}


def runner(name: str):
    urls, mapper = FEEDS[name]

    async def run(ctx: Ctx, client: httpx.AsyncClient) -> None:
        errors = []
        for index, url in enumerate(urls):
            ctx.check()
            ctx.progress(index, len(urls))
            try:
                text = await get_text(client, url, ctx, headers={"Accept": "application/rss+xml, application/atom+xml, application/xml, */*"})
                items = parse_feed(text.encode("utf-8"))
            except (httpx.HTTPError, ET.ParseError) as exc:
                errors.append(f"{url.rsplit('/', 1)[-1] or url}: {type(exc).__name__}")
                continue
            ctx.saw(len(items))
            for item in items:
                link = item.get("link") or item.get(f"{ATOM}link") or item.get("guid") or item.get(f"{ATOM}id")
                job = mapper(item)
                if not job or not link or not job.get("title"):
                    continue
                if not ctx.wants(job["title"], job["location"], job.get("remote", False)):
                    continue
                ctx.add({"external_id": link, "url": link, "description": _desc(item),
                         "posted_at": _date(item), **job})
        if errors and len(errors) == len(urls):
            raise RuntimeError("; ".join(errors))

    return run
