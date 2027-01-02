"""Add any job by URL: read the schema.org JobPosting JSON-LD block most job pages carry."""
import html
import json
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from ..sync import UA
from ..text import html_to_text, s

_LD = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_META = re.compile(r"<meta[^>]+(?:property|name)=[\"']og:(title|site_name|description)[\"'][^>]+content=[\"'](.*?)[\"']", re.S | re.I)


def _postings(node: Any):
    if isinstance(node, list):
        for item in node:
            yield from _postings(item)
    elif isinstance(node, dict):
        kind = node.get("@type")
        if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
            yield node
        yield from _postings(node.get("@graph"))


def _location(posting: dict) -> str:
    places = posting.get("jobLocation") or []
    places = places if isinstance(places, list) else [places]
    out = []
    for place in places:
        address = (place or {}).get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            bits = [s(address.get("addressLocality")), s(address.get("addressRegion")), s(country)]
            out.append(", ".join(dict.fromkeys(b for b in bits if b)))
        elif isinstance(address, str):
            out.append(address)
    return "; ".join(dict.fromkeys(x for x in out if x))


def _salary(posting: dict) -> str | None:
    base = posting.get("baseSalary")
    if not isinstance(base, dict):
        return None
    value = base.get("value")
    if isinstance(value, dict):
        low, high = value.get("minValue"), value.get("maxValue") or value.get("value")
        amount = " - ".join(str(x) for x in (low, high) if x)
        return f"{s(base.get('currency'))} {amount} {s(value.get('unitText')).lower()}".strip() or None
    return f"{s(base.get('currency'))} {value}".strip() if value else None


def parse_page(url: str, page: str) -> dict[str, Any]:
    """Best-effort job fields from a page. Always returns a dict the user can edit."""
    host = (urlparse(url).hostname or "").removeprefix("www.")
    job: dict[str, Any] = {"url": url, "title": "", "company": "", "location": "", "remote": False,
                           "description": "", "salary": None, "posted_at": None, "found": False}
    for block in _LD.findall(page):
        try:
            data = json.loads(block.strip())
        except ValueError:
            try:  # the whole block is entity-escaped
                data = json.loads(html.unescape(block.strip()))
            except ValueError:
                continue
        posting = next(_postings(data), None)
        if not posting:
            continue
        org = posting.get("hiringOrganization")
        description = html_to_text(s(posting.get("description")))
        extra = posting.get("qualifications")  # some sites keep the years of experience only here
        extra = html_to_text(extra) if isinstance(extra, str) else ""
        if extra and extra not in description:
            description = f"{description}\n\n{extra}".strip()
        job.update(
            title=html_to_text(s(posting.get("title"))),
            company=s(org.get("name")) if isinstance(org, dict) else s(org),
            location=_location(posting),
            remote=s(posting.get("jobLocationType")).upper() == "TELECOMMUTE",
            description=description,
            salary=_salary(posting), posted_at=s(posting.get("datePosted")) or None, found=True)
        return job
    meta = {k.lower(): html.unescape(v).strip() for k, v in _META.findall(page)}
    title = _TITLE.search(page)
    job["title"] = meta.get("title") or (html_to_text(title.group(1)) if title else "")
    job["company"] = meta.get("site_name") or host.split(".")[0].capitalize()
    job["description"] = meta.get("description", "")
    return job


async def fetch(url: str, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Paste a full link starting with http:// or https://")
    async with httpx.AsyncClient(headers={"User-Agent": UA, "Accept": "text/html,*/*"}, timeout=20,
                                 follow_redirects=True, transport=transport) as client:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            raise ValueError(f"Could not open that page ({type(exc).__name__})") from exc
    if response.status_code >= 400:
        job = parse_page(url, "")
        job["warning"] = f"The site answered HTTP {response.status_code}. Fill in the details by hand."
        return job
    return parse_page(str(response.url), response.text[:3_000_000])
