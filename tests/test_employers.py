"""Employers read through their own sitemap. Page markup as seen on 2027-01-02, texts shortened."""
import asyncio

import httpx
import pytest


def sitemap(*urls: str) -> str:
    return "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"


SCHWAB = "https://www.schwabjobs.com/job"
OCTAVE = "https://careers.octave.com/job"
ANAPTYSS = "https://www.anaptyss.com/job-post"
SITEMAPS = {
    "www.schwabjobs.com": sitemap(
        "https://www.schwabjobs.com/location/hyderabad-telangana-india-jobs/27326/1269750/4",
        f"{SCHWAB}/hyderabad/specialist-software-engineer-java/33995/101",
        f"{SCHWAB}/hyderabad/branch-accountant/33995/102",
        f"{SCHWAB}/westlake/senior-software-engineer/33995/103"),
    "careers.octave.com": sitemap(
        f"{OCTAVE}/Hyderabad-Software-Engineer-%28Python&amp;Angular%29-TG-500081/201/",
        f"{OCTAVE}/Madison-Software-Engineer-AL-35758/202/"),
    "www.anaptyss.com": sitemap(
        "https://www.anaptyss.com/careers/openings",
        f"{ANAPTYSS}/senior-frontend-developer-angular-aws", f"{ANAPTYSS}/supervisor-fraud-ops"),
}
SCHWAB_PAGE = """<script type="application/ld+json">{"@context":"http://schema.org","@type":"JobPosting",
"datePosted":"2026-12-17","title":"\u200bSpecialist, Software Engineer &amp; Java","employmentType":"Regular",
"description":"<p style='font-family: &quot;Arial&quot;'>Build services in Java.</p>",
"qualifications":"<ul><li>3+ years of experience with Java</li></ul>",
"hiringOrganization":{"@type":"Organization","name":"Charles Schwab"},
"jobLocation":[{"@type":"Place","address":{"addressLocality":"Hyderabad","addressRegion":"Telangana","addressCountry":"India"}}]}</script>"""
OCTAVE_PAGE = """<body><h1><span lang="en-US" itemprop="title" class="x">Software Engineer (Python &amp; Angular)   </span></h1>
<span class="joblayouttoken-label" role="heading">Job Location (Short):   </span>   <span class="x">Hyderabad, India   </span>
<span class="joblayouttoken-label" role="heading">Workplace Type:   </span>   <span class="x">Hybrid  </span>
<span itemprop="description" class="x"><div><h2>Responsibilities</h2><span>Own</span> the <b>Django</b> services.
<ul><li>2+ years of experience</li></ul></div></span>
<div class="applylink unify-button-container"><a>Apply now</a></div><footer>All rights reserved</footer></body>"""
ANAPTYSS_PAGE = """<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"JobPosting",
"title":"Senior Frontend Developer (Angular & AWS)","description":"<p>Angular and AWS.</p>","datePosted":"2026-12-29",
"hiringOrganization":{"name":"Anaptyss"},
"jobLocation":{"address":{"addressLocality":"Remote","addressRegion":"Remote","addressCountry":"India"}}}]}</script>"""
PAGES = {"www.schwabjobs.com": SCHWAB_PAGE, "careers.octave.com": OCTAVE_PAGE, "www.anaptyss.com": ANAPTYSS_PAGE}


class Site:
    def __init__(self):
        self.sitemaps, self.pages, self.opened = dict(SITEMAPS), dict(PAGES), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host not in self.sitemaps:  # exchange rates
            return httpx.Response(503)
        if "sitemap" in request.url.path:
            return httpx.Response(200, text=self.sitemaps[host])
        self.opened.append(request.url.path)
        return httpx.Response(200, text=self.pages[host])


@pytest.fixture()
def site(client):
    client.put("/api/settings", json={"title_keywords": ["software engineer", "angular"], "locations": ["India", "Remote"]})
    return Site()


def sync(only, site):
    from app import sync as s
    state = asyncio.run(s.run_sync(only, transport=httpx.MockTransport(site), force=True))
    return {r["source"]: r for r in state["results"]}


def rows(source):
    from app import db
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM jobs WHERE source = ? ORDER BY id", (source,))]


def test_schwab_opens_only_wanted_pages_and_reads_qualifications(site):
    assert sync(["schwab"], site)["schwab"]["error"] is None
    assert len(site.opened) == 1 and "/hyderabad/specialist-software-engineer-java/" in site.opened[0]
    (job,) = rows("schwab")
    assert (job["uid"], job["company"], job["title"]) == ("schwab:101", "Charles Schwab", "Specialist, Software Engineer & Java")
    assert job["location"] == "Hyderabad, Telangana, India" and job["posted_at"] == "2026-12-17"
    assert "Build services in Java." in job["description"] and job["exp_min"] == 3


def test_octave_reads_marks_and_labels(site):
    assert sync(["octave"], site)["octave"]["error"] is None
    assert len(site.opened) == 1
    (job,) = rows("octave")
    assert (job["company"], job["title"]) == ("Octave Intelligence", "Software Engineer (Python & Angular)")
    assert job["location"] == "Hyderabad, India" and not job["remote"] and job["exp_min"] == 2
    assert "Own the Django services." in job["description"]
    assert "Apply now" not in job["description"] and "rights reserved" not in job["description"]


def test_anaptyss_remote_job(site):
    assert sync(["anaptyss"], site)["anaptyss"]["error"] is None
    (job,) = rows("anaptyss")
    assert job["location"] == "Remote, India" and job["remote"]


def test_second_sync_opens_nothing_and_closes_what_left_the_sitemap(site):
    sync(["schwab", "octave"], site)
    site.opened.clear()
    site.sitemaps["www.schwabjobs.com"] = sitemap(f"{SCHWAB}/hyderabad/branch-accountant/33995/102")
    sync(["schwab", "octave"], site)
    assert site.opened == []
    assert rows("schwab")[0]["closed_reason"] == "removed"
    assert rows("octave")[0]["closed_at"] is None


def test_changed_layout_is_reported_and_closes_nothing(site):
    sync(["schwab"], site)
    site.sitemaps["www.schwabjobs.com"] = "<html>new site</html>"
    site.pages["careers.octave.com"] = "<html>new site</html>"
    results = sync(["schwab", "octave"], site)
    assert "layout changed" in results["schwab"]["error"] and "layout changed" in results["octave"]["error"]
    assert rows("schwab")[0]["closed_at"] is None
