"""LinkedIn, Indeed, Naukri and Google Jobs through python-jobspy (public, logged-out pages)."""
import asyncio
import random
import re
import time
from typing import Any, Callable

import httpx

from .. import db, matching, ratelimit
from ..sync import BLOCKED_MESSAGE, PAUSED_MESSAGE, Ctx, SourceBlocked, SourcePaused, SourceUnavailable, Stopped
from ..text import html_to_text, s

GOOGLE_EMPTY_TO_STOP = 2  # Google sends apps a page without its jobs; no need to ask for every role
LINKEDIN_MAX_RESULTS = 100  # every LinkedIn result is an extra detail request
_EXP = re.compile(r"(\d{1,2})\s*(?:-|to)\s*(\d{1,2})|(\d{1,2})\s*\+?", re.I)


def experience_hint(text: str) -> tuple[float, float | None] | None:
    """'2-5 Yrs' -> (2, 5), '3+ Yrs' -> (3, None). JobSpy's Naukri experience_range column."""
    m = _EXP.search(text or "")
    if not m:
        return None
    if m.group(1):
        return float(m.group(1)), float(m.group(2))
    return float(m.group(3)), None


def naukri_experience(years: float | None) -> bool:
    """Ask Naukri only for jobs whose range includes my years. True when the filter is in place.

    JobSpy has no argument for it, so its search parameters get one more. Naukri's own site uses the
    same "experience" parameter. Without it 127 of 183 results were too senior; with it all 20 of 20
    accepted 2 years (2026-12-23). If JobSpy changes shape, the search simply runs unfiltered.
    """
    try:
        from jobspy.naukri import Naukri
        original = getattr(Naukri._search_params, "jobhub_original", Naukri._search_params)
    except Exception:
        return False
    if years is None or years < 0:
        Naukri._search_params = original
        return False

    def with_experience(self):
        return {**original(self), "experience": int(years)}

    with_experience.jobhub_original = original
    Naukri._search_params = with_experience
    return True


def naukri_text() -> bool:
    """Keep the short description Naukri sends with each search result. True when in place.

    JobSpy drops it and opens every job's own page instead, one request each with no pause between
    them. Naukri refuses those pages (406, 2026-12-23), so JobHub does not ask for them.
    """
    try:
        from jobspy.naukri import Naukri
        original = getattr(Naukri._process_job, "jobhub_original", Naukri._process_job)
    except Exception:
        return False

    def with_text(self, raw):
        post = original(self, raw)
        text = raw.get("jobDescription")
        return post.model_copy(update={"description": text}) if post is not None and text and not post.description else post

    with_text.jobhub_original = original
    Naukri._process_job = with_text
    return True


LINKEDIN_PAGE_WAIT = (1.0, 2.5)  # seconds before each job page
LINKEDIN_REFUSALS_TO_STOP = 3


def linkedin_pages(known: set[str], check: Callable[[], None],
                   wanted: Callable[[str], bool] = lambda title: True) -> bool:
    """Open LinkedIn job pages gently. True when in place.

    JobSpy opens one page per result with no pause. Here each page waits its turn, a job whose text
    is already stored or whose title JobHub drops anyway is not opened, and three refusals in a row
    end it for this sync.
    """
    try:
        from jobspy.linkedin import LinkedIn
        original = getattr(LinkedIn._fetch_details, "jobhub_original", LinkedIn._fetch_details)
    except Exception:
        return False
    refused = 0

    def gently(self, job_id):
        nonlocal refused
        try:
            check()
        except (Stopped, SourcePaused):
            # JobSpy swallows errors here and would go on searching. Wanting no more results ends its loop.
            self.scraper_input.results_wanted = 0
            return {}
        title = getattr(self, "jobhub_title", "")
        if job_id in known or refused >= LINKEDIN_REFUSALS_TO_STOP or (title and not wanted(title)):
            return {}
        time.sleep(random.uniform(*LINKEDIN_PAGE_WAIT))  # JobSpy runs in its own thread
        page = original(self, job_id)
        refused = 0 if page else refused + 1
        if page:
            known.add(job_id)
        return page

    gently.jobhub_original = original
    LinkedIn._fetch_details = gently

    process = getattr(LinkedIn, "_process_job", None)
    process = getattr(process, "jobhub_original", process)
    if process is None:
        return True  # JobSpy changed shape: every page is still paced, only the title check is lost

    def with_title(self, job_card, job_id):
        tag = job_card.find("h3", class_="base-search-card__title")
        self.jobhub_title = tag.get_text(strip=True) if tag else ""
        return process(self, job_card, job_id)

    with_title.jobhub_original = process
    LinkedIn._process_job = with_title
    return True


def _linkedin_known() -> set[str]:
    with db.connect() as conn:
        rows = conn.execute("SELECT url FROM jobs WHERE url LIKE 'https://www.linkedin.com/jobs/view/%' "
                            "AND length(description) >= 40").fetchall()
    return {r["url"].rstrip("/").rsplit("/", 1)[-1].split("?")[0] for r in rows}


_SLOW_DOWN = re.compile(r"\b(?:429|406)\b|too many requests|rate limited", re.I)


_CAPTCHA = re.compile(r"captcha", re.I)  # Naukri's 406 says "recaptcha required": it wants a person, so once a day is enough


def trouble(frame: Any, site: str) -> tuple[str, bool]:
    """(what went wrong, were we asked to slow down). JobSpy 1.5 returns what it got and notes problems on the side."""
    attrs = getattr(frame, "attrs", None) or {}
    error = s((attrs.get("errors") or {}).get(site))
    refused = [w for w in (attrs.get("warnings") or {}).get(site) or [] if _SLOW_DOWN.search(str(w))]
    if not error and refused and len(refused) >= min(LINKEDIN_REFUSALS_TO_STOP, len(frame)):
        error = str(refused[0])  # job pages were refused: the same message, said more quietly
    return error, bool(_SLOW_DOWN.search(error))


def _where(settings: dict) -> str:
    for place in settings["locations"]:
        if place.lower() not in ("remote", "anywhere"):
            return place
    return ""


def _salary(row: dict) -> str | None:
    low, high = s(row.get("min_amount")), s(row.get("max_amount"))
    if not low and not high:
        return None
    amount = " - ".join(x.split(".")[0] for x in (low, high) if x)
    return f"{s(row.get('currency'))} {amount} {s(row.get('interval'))}".strip()


def to_job(row: dict[str, Any], site: str) -> dict[str, Any] | None:
    """One JobSpy row (NaN already possible in any field) to our job dict."""
    title, url = s(row.get("title")), s(row.get("job_url"))
    if not title or not url:
        return None
    description = s(row.get("description"))
    description = html_to_text(description) if "<" in description else description.replace("\\-", "-").replace("**", "")
    skills = row.get("skills")
    skills = ", ".join(str(k).strip() for k in skills) if isinstance(skills, (list, tuple)) else s(skills)
    if site == "naukri" and skills:
        description = f"{description}\n\nKey skills: {skills}".strip()
    hints: dict[str, Any] = {}
    exp = experience_hint(s(row.get("experience_range")))
    if exp:
        hints["exp_min"], hints["exp_max"] = exp
    level = matching.level_from_words(s(row.get("job_level")))
    if s(row.get("job_type")).lower().replace(" ", "") == "internship":
        level = "intern"  # internship is the only job type listed
    if level:
        hints["level"] = level
    if s(row.get("job_type")):
        hints["job_type"] = s(row.get("job_type"))  # "fulltime", "contract", "fulltime, parttime"
    return {**hints,
        "external_id": s(row.get("id")) or url, "company": s(row.get("company")), "title": title,
        "location": s(row.get("location")), "remote": s(row.get("is_remote")).lower() == "true",
        "url": url, "url_direct": s(row.get("job_url_direct")),
        "description": description,
        "salary": _salary(row), "posted_at": s(row.get("date_posted")) or None,
    }


CUT_SHORT = ("linkedin", "naukri")  # these often stop us after a search or two


def turn(conn: Any, site: str, roles: list[str]) -> list[str]:
    """The roles, starting one further at each run, so a site that stops us early is not always asked for the first."""
    if site not in CUT_SHORT or not roles:
        return roles
    runs = conn.execute("SELECT count(*) FROM sync_runs WHERE source = ?", (site,)).fetchone()[0]
    first = runs % len(roles)
    return roles[first:] + roles[:first]


def runner(site: str):
    async def run(ctx: Ctx, client: httpx.AsyncClient) -> None:
        try:
            from jobspy import scrape_jobs
        except Exception:
            raise SourceUnavailable("python-jobspy is not installed") from None
        conf, where = ctx.settings["jobspy"], _where(ctx.settings)
        roles = turn(ctx.conn, site, ctx.settings["roles"])
        errors: list[str] = []
        limited = 0
        failed = 0  # searches that ended with a problem
        if site == "naukri":
            naukri_experience(ctx.profile.get("years"))
            naukri_text()
        if site == "linkedin":
            linkedin_pages(_linkedin_known(), ctx.check, ctx.wants_title)
        for index, role in enumerate(roles):
            ctx.check()
            ctx.progress(index, len(roles))
            wanted = int(conf["results_wanted"])
            if site == "linkedin":
                wanted = min(wanted, LINKEDIN_MAX_RESULTS)
            kwargs: dict[str, Any] = dict(
                site_name=[site], search_term=role, location=where or None,
                results_wanted=wanted, hours_old=int(conf["hours_old"]),
                country_indeed=where if where else "India", fetch_description=site == "linkedin",
                verbose=0)
            if site == "google":
                days = max(1, int(conf["hours_old"]) // 24)
                since = "since yesterday" if days <= 1 else "since last week" if days <= 7 else "since last month"
                kwargs["google_search_term"] = f"{role} jobs in {where or 'India'} {since}"
            try:
                frame = await asyncio.to_thread(scrape_jobs, **kwargs)  # blocking library
            except Exception as exc:
                text = f"{type(exc).__name__}: {exc}"
                errors.append(text[:160])
                failed += 1
                if _CAPTCHA.search(text):
                    raise SourceBlocked(BLOCKED_MESSAGE) from None
                if _SLOW_DOWN.search(text):
                    limited += 1
                    if limited >= 2:
                        raise SourcePaused(PAUSED_MESSAGE) from None  # asked twice: leave it for this sync
                    await ratelimit.pause(60, ctx.check)  # JobSpy's requests bypass our limiter
                    continue
                if len(errors) >= 3 and ctx.fetched == 0:
                    break  # the site is blocking us; stop hammering it
                await ratelimit.pause(5, ctx.check)
                continue
            problem, slow_down = trouble(frame, site)
            rows = frame.to_dict("records") if frame is not None and len(frame) else []
            ctx.saw(len(rows))
            if site == "google" and ctx.fetched == 0 and index + 1 >= GOOGLE_EMPTY_TO_STOP:
                raise SourceBlocked(BLOCKED_MESSAGE)
            for row in rows:
                job = to_job(row, site)
                if job and ctx.wants(job["title"], job["location"], job["remote"]):
                    ctx.add(job)
            if problem:
                errors.append(problem[:160])
                failed += 1
                if _CAPTCHA.search(problem):
                    raise SourceBlocked(BLOCKED_MESSAGE)
                if slow_down:
                    limited += 1
                    if limited >= 2:
                        raise SourcePaused(PAUSED_MESSAGE)
                    await ratelimit.pause(60, ctx.check)
                    continue
                if len(errors) >= 3 and ctx.fetched == 0:
                    break
            await ratelimit.pause(random.uniform(4, 8), ctx.check)  # stay polite, keep the IP unblocked
        ctx.progress(len(roles), len(roles))
        if ctx.fetched == 0:
            raise SourceUnavailable(errors[0] if errors else "No results returned (the site may be blocking requests)")
        if failed:  # said out loud, and jobs this run did not see are not taken for closed
            raise SourceUnavailable(f"{failed} of {len(roles)} searches failed. Jobs from the others were added.")
    return run
