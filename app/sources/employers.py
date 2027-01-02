"""Employers with their own career site, read through the sitemap they publish for crawlers.

Checked 2027-01-02. The sitemap lists every open job, so only pages whose address already looks
right (title and, where the address has it, the city) are opened, and each page only once.

Charles Schwab: robots.txt closes the search pages (/search-jobs); the sitemap and the job pages are open.
Octave (the software company spun off from Hexagon): the pages have no JSON-LD and no posting date.
Anaptyss: the sitemap and the openings page list the same jobs.
"""
import html
import re
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import unquote

import httpx

from ..sync import Ctx, SourceUnavailable, get_text
from ..text import html_to_text, s
from .capture import parse_page

DETAILS_PER_SYNC = 40
_LOC = re.compile(r"<loc>\s*(.*?)\s*</loc>", re.S)


def _words(slug: str) -> str:
    return re.sub(r"[-_\s]+", " ", unquote(slug)).strip()


def octave_page(url: str, page: str) -> dict[str, Any]:
    """Job fields from an Octave page (SAP SuccessFactors: itemprop marks and labelled lines)."""
    def after(mark: str, end: str) -> str:
        m = re.search(rf'{mark}[^>]*>(.*?){end}', page, re.S)
        return html_to_text(m.group(1)) if m else ""

    def labelled(label: str) -> str:
        return after(rf'{label}:\s*</span>\s*<span', "</span>")

    title = after('itemprop="title"', "</span>")
    description = after('itemprop="description"', r'(?:<div[^>]+class="applylink|</body>)')
    workplace = labelled("Workplace Type")
    return {"title": title, "company": "", "location": labelled(r"Job Location \(Short\)"),
            "remote": workplace.lower() == "remote", "description": description, "posted_at": None,
            "found": bool(title and description)}


@dataclass(frozen=True)
class Employer:
    company: str
    sitemap: str
    link: re.Pattern  # groups: id, title and, when the address has it, place
    parse: Callable[[str, str], dict[str, Any]] = parse_page


EMPLOYERS = {
    "schwab": Employer(
        "Charles Schwab", "https://www.schwabjobs.com/sitemap-jobs.xml",
        re.compile(r"^https://www\.schwabjobs\.com/job/(?P<place>[^/]+)/(?P<title>[^/]+)/\d+/(?P<id>\d+)/?$")),
    # Not plain "Octave": a mental health company of that name is in the Greenhouse directory.
    "octave": Employer(
        "Octave Intelligence", "https://careers.octave.com/sitemap.xml",
        re.compile(r"^https://careers\.octave\.com/job/(?P<title>[^/]+)/(?P<id>\d+)/?$"), octave_page),
    "anaptyss": Employer(
        "Anaptyss", "https://www.anaptyss.com/sitemap.xml",
        re.compile(r"^https://www\.anaptyss\.com/job-post/(?P<title>(?P<id>[^/]+))/?$")),
}


def listed(employer: Employer, sitemap: str) -> dict[str, tuple[str, str, str]]:
    """id -> (url, title words, place words) of every job in the sitemap.

    Octave puts the city in front of the title, so its title words also serve as the place.
    """
    out = {}
    for loc in _LOC.findall(sitemap):
        url = html.unescape(loc)
        m = employer.link.match(url)
        if m:
            parts = m.groupdict()
            title = _words(parts["title"])
            place = _words(parts["place"]) if "place" in parts else title if employer.parse is octave_page else ""
            out[parts["id"]] = (url, title, place)
    return out


def runner(name: str):
    employer = EMPLOYERS[name]

    async def run(ctx: Ctx, client: httpx.AsyncClient) -> None:
        jobs = listed(employer, await get_text(client, employer.sitemap, ctx))
        if not jobs:
            raise SourceUnavailable(f"The {employer.company} sitemap lists no jobs (layout changed?)")
        ctx.saw(len(jobs))
        ctx.board_seen("", list(jobs))
        wanted = []
        for ext, (url, title, place) in jobs.items():
            if ctx.known(ext):
                ctx.touch(ext)
            elif ctx.wants(title, place):
                wanted.append((ext, url))
        wanted = wanted[:DETAILS_PER_SYNC]
        unread = 0
        for done, (ext, url) in enumerate(wanted):
            ctx.check()
            ctx.progress(done, len(wanted))
            try:
                job = employer.parse(url, await get_text(client, url, ctx))
            except httpx.HTTPError:  # one page gone or slow: the next sync tries it again
                continue
            if not job["found"]:
                unread += 1
                continue
            if ctx.wants(job["title"], job["location"], job["remote"]):
                ctx.add({
                    "external_id": ext, "company": employer.company, "title": job["title"],
                    "location": job["location"], "remote": job["remote"], "url": url,
                    "description": job["description"], "posted_at": s(job["posted_at"]) or None,
                })
        if wanted and unread == len(wanted):
            raise SourceUnavailable(f"The {employer.company} job pages could not be read (layout changed?)")
    return run
