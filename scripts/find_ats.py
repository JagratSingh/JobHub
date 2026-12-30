"""Find which applicant system a careers page uses.

    python scripts/find_ats.py https://www.example.com/careers [more urls ...]

Fetches the page (following redirects), then searches the final URL and the HTML for known
applicant-system hosts and prints the first hit with its slug. Lines it prints can be pasted
into app/seed/companies_seed.csv (supported systems) or app/seed/README.md (the rest).
"""
import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import discover  # noqa: E402
from app.sync import UA  # noqa: E402

# (system, pattern with one slug group). Order: most specific first.
PATTERNS = [
    ("greenhouse", r"boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)"),
    ("greenhouse", r"greenhouse\.io/embed/job_board(?:/js)?\?for=([A-Za-z0-9_-]+)"),
    ("greenhouse", r"(?:boards|job-boards)\.greenhouse\.io/(?!embed|v1)([A-Za-z0-9_-]+)"),
    ("greenhouse", r"greenhouse\.io/embed/job_app\?for=([A-Za-z0-9_-]+)"),
    ("lever", r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)"),
    ("workday", r"([a-z0-9-]+\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?[A-Za-z0-9_-]+)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)"),
    ("workable", r"apply\.workable\.com/([A-Za-z0-9_-]+)"),
    ("bamboohr", r"([a-z0-9-]+)\.bamboohr\.com"),
    ("breezy", r"([a-z0-9-]+)\.breezy\.hr"),
    ("recruitee", r"([a-z0-9-]+)\.recruitee\.com"),
    ("teamtailor", r"([a-z0-9-]+)\.teamtailor\.com"),
    ("personio", r"([a-z0-9-]+)\.jobs\.personio\.(?:de|com)"),
    ("eightfold", r"([a-z0-9.-]+)/careers\?.*eightfold|([a-z0-9-]+)\.eightfold\.ai"),
    ("oracle", r"([a-z0-9-]+\.fa\.[a-z0-9]+\.oraclecloud\.com)"),
    ("icims", r"([a-z0-9-]+)\.icims\.com"),
    ("successfactors", r"(career\d*\.successfactors\.(?:com|eu)[^\"'\s]*company=[A-Za-z0-9_]+)"),
    ("darwinbox", r"([a-z0-9-]+)\.darwinbox\.in"),
    ("keka", r"([a-z0-9-]+)\.keka\.com"),
    ("zohorecruit", r"([a-z0-9-]+)\.zohorecruit\.(?:com|in)"),
    ("freshteam", r"([a-z0-9-]+)\.freshteam\.com"),
]
SUPPORTED = {"greenhouse", "lever", "ashby", "workday", "smartrecruiters"}


def detect(url: str, html: str) -> tuple[str, str] | None:
    hit = discover.parse_company_url(url)
    if hit:
        return hit[0], hit[1]
    for text in (url, html):
        for system, pattern in PATTERNS:
            m = re.search(pattern, text, re.I)
            if m:
                return system, next(g for g in m.groups() if g)
    return None


def main(urls: list[str]) -> int:
    if not urls:
        print(__doc__)
        return 2
    with httpx.Client(headers={"User-Agent": UA, "Accept": "text/html,*/*"}, timeout=25,
                      follow_redirects=True) as client:
        for url in urls:
            if "//" not in url:
                url = "https://" + url
            try:
                response = client.get(url)
                found = detect(str(response.url), response.text[:2_000_000])
                status = response.status_code
            except httpx.HTTPError as exc:
                print(f"{url}\t-\terror: {type(exc).__name__}")
                continue
            if not found:
                print(f"{url}\tHTTP {status}\tno known system (own portal? use 'Add job by link')")
            else:
                system, slug = found
                note = "supported: add to companies_seed.csv" if system in SUPPORTED else "not supported yet"
                print(f"{url}\t{system}\t{slug}\t{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
