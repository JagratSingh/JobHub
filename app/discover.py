"""Recognise career-site URLs and grow the company list from stored job links."""
import csv
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db

SEED_CSV = Path(__file__).parent / "seed" / "workday_seed.csv"
COMPANIES_CSV = Path(__file__).parent / "seed" / "companies_seed.csv"  # ats,slug,name
_LOCALE = re.compile(r"^[a-z]{2}(?:-[A-Za-z]{2,4})?$")
_WORKDAY = re.compile(r"^([a-z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com$", re.I)
_SKIP_SLUGS = {"embed", "jobs", "job", "search", "careers", "api", "v1", "postings", "u", "login", ""}


def parse_company_url(url: str) -> tuple[str, str, str] | None:
    """(ats, slug, display name) for a careers or job URL on a supported ATS, else None."""
    url = (url or "").strip()
    if not url:
        return None
    if "//" not in url:
        url = "https://" + url
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]

    wd = _WORKDAY.match(host)
    if wd:
        site = next((p for p in parts if not _LOCALE.match(p)), None)
        if not site or site.lower() in {"job", "jobs", "wday", "login"}:
            if len(parts) >= 4 and parts[0] == "wday" and parts[1] == "cxs":
                site = parts[3]
            else:
                return None
        return "workday", f"{host}/{site}", wd.group(1)

    def first() -> str | None:
        slug = parts[0] if parts else ""
        return slug if slug.lower() not in _SKIP_SLUGS else None

    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        slug = first()
        return ("smartrecruiters", slug, slug) if slug else None
    if host == "api.smartrecruiters.com" and len(parts) >= 3 and parts[1] == "companies":
        return "smartrecruiters", parts[2], parts[2]
    if host.endswith("greenhouse.io") and host.split(".")[0] in ("boards", "job-boards", "boards-api"):
        if parts[:1] == ["embed"]:
            slug = (parse_qs(parsed.query).get("for") or [None])[0]
        elif parts[:2] == ["v1", "boards"] and len(parts) >= 3:
            slug = parts[2]
        else:
            slug = first()
        return ("greenhouse", slug.lower(), slug) if slug else None
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        slug = first()
        return ("lever", slug.lower(), slug) if slug else None
    if host == "api.lever.co" and len(parts) >= 3 and parts[1] == "postings":
        return "lever", parts[2].lower(), parts[2]
    if host == "jobs.ashbyhq.com":
        slug = first()
        return ("ashby", slug, slug) if slug else None
    return None


def add_company(ats: str, slug: str, name: str, origin: str) -> tuple[int, bool]:
    """Insert if new. Returns (id, created). A user-added company is re-enabled."""
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM companies WHERE ats = ? AND slug = ?", (ats, slug)).fetchone()
        if row:
            if origin == "user":
                conn.execute("UPDATE companies SET enabled = 1, fails = 0 WHERE id = ?", (row["id"],))
            return row["id"], False
        cur = conn.execute(
            "INSERT INTO companies(ats, slug, name, origin) VALUES (?, ?, ?, ?)",
            (ats, slug, name or slug, origin))
        return cur.lastrowid, True


def load_seed() -> int:
    """Load the verified starter lists shipped with the app (Workday sites, extra boards)."""
    added = 0
    if COMPANIES_CSV.is_file():
        with COMPANIES_CSV.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("ats") and row.get("slug"):
                    added += add_company(row["ats"].strip(), row["slug"].strip(),
                                         (row.get("name") or row["slug"]).strip(), "seed")[1]
    if not SEED_CSV.is_file():
        return added
    # Verified live 2026-11-11: 599 India postings on the public SmartRecruiters API.
    added += int(add_company("smartrecruiters", "BoschGroup", "Bosch Group", "seed")[1])
    with SEED_CSV.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            slug = f"{row['host'].strip()}/{row['site'].strip()}"
            added += add_company("workday", slug, row["name"].strip(), "seed")[1]
    return added


def harvest() -> int:
    """Scan every stored job link for known career-site patterns. Returns new companies."""
    with db.connect() as conn:
        rows = conn.execute("SELECT company, url, url_direct FROM jobs").fetchall()
        known = {(r["ats"], r["slug"]) for r in conn.execute("SELECT ats, slug FROM companies")}
    added = 0
    for row in rows:
        for url in (row["url"], row["url_direct"]):
            hit = parse_company_url(url)
            if not hit or (hit[0], hit[1]) in known:
                continue
            known.add((hit[0], hit[1]))
            added += add_company(hit[0], hit[1], row["company"] or hit[2], "discovered")[1]
    return added
