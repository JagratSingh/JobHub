"""Request every row of the seed CSVs once and print name, total jobs and India jobs.

    python scripts/verify_seed.py            (or: docker exec jobhub python scripts/verify_seed.py)

Exits non-zero when a row answers 404/410, so a dead slug is noticed before it ships.
Requests go through the same per-host rate limiter as a sync.
"""
import asyncio
import csv
import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import discover, matching  # noqa: E402
from app.sync import UA, get_json  # noqa: E402

_INDIA = matching._INDIA


def _india(text: str) -> bool:
    return bool(_INDIA.search(text or ""))


async def count(client: httpx.AsyncClient, ats: str, slug: str) -> tuple[int, int]:
    if ats == "greenhouse":
        jobs = (await get_json(client, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")).get("jobs") or []
        return len(jobs), sum(_india((j.get("location") or {}).get("name", "")) for j in jobs)
    if ats == "lever":
        jobs = await get_json(client, f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
        return len(jobs), sum(_india((j.get("categories") or {}).get("location", "")) for j in jobs)
    if ats == "ashby":
        jobs = (await get_json(client, f"https://api.ashbyhq.com/posting-api/job-board/{slug}")).get("jobs") or []
        return len(jobs), sum(_india(j.get("location", "")) for j in jobs)
    if ats == "smartrecruiters":
        api = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
        total = (await get_json(client, api, params={"limit": 1})).get("totalFound") or 0
        india = (await get_json(client, api, params={"limit": 1, "country": "in"})).get("totalFound") or 0
        return int(total), int(india)
    if ats == "workday":
        host, _, site = slug.partition("/")
        data = await get_json(client, f"https://{host}/wday/cxs/{host.split('.')[0]}/{site}/jobs", method="POST",
                              json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": "India"})
        return int(data.get("total") or 0), -1
    raise ValueError(f"unknown ats {ats}")


def rows() -> list[tuple[str, str, str]]:
    out = []
    with discover.COMPANIES_CSV.open(newline="", encoding="utf-8") as fh:
        out += [(r["ats"], r["slug"], r["name"]) for r in csv.DictReader(fh)]
    with discover.SEED_CSV.open(newline="", encoding="utf-8") as fh:
        out += [("workday", f"{r['host'].strip()}/{r['site'].strip()}", r["name"]) for r in csv.DictReader(fh)]
    return out


async def main() -> int:
    dead = 0
    async with httpx.AsyncClient(headers={"User-Agent": UA, "Accept": "application/json"}, timeout=30,
                                 follow_redirects=True) as client:
        for ats, slug, name in rows():
            try:
                total, india = await count(client, ats, slug)
                print(f"{name:32} {ats:15} {total:6} jobs  {'?' if india < 0 else india:>5} India")
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                dead += code in (404, 410, 422)
                print(f"{name:32} {ats:15} HTTP {code}{'  <- remove this row' if code in (404, 410, 422) else ''}")
            except Exception as exc:  # network trouble: report, do not fail the row
                print(f"{name:32} {ats:15} {type(exc).__name__}: {str(exc)[:60]}")
    print(f"\n{dead} dead row(s)")
    return 1 if dead else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
