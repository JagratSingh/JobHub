"""Job boards and feeds against trimmed real responses saved in tests/fixtures/.

Each fixture was captured from the live endpoint on 2026-11-11 and cut down to a few items.
The Instahyre job page is the exception: the live page now sits behind a bot check, so the
fixture rebuilds the markup seen before that (meta description plus JSON-LD JobPosting).
"""
import asyncio
import json
import sqlite3
import time
from pathlib import Path

import httpx
import pytest

FIX = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def still_open(name: str) -> dict:
    """Himalayas gives each job a closing date. The captured ones have passed, so they move past today."""
    data = json.loads(fixture(name))
    for job in data["jobs"]:
        if job.get("expiryDate"):
            job["expiryDate"] = time.time() + 30 * 86400
    return data


def next_page(name: str) -> str:
    return f'<html><script id="__NEXT_DATA__" type="application/json">{fixture(name)}</script></html>'


INSTAHYRE_LIST = {"meta": {"next": None}, "objects": [{
    "id": 4242, "title": "SDE 3", "locations": "Bangalore", "keywords": ["Angular", "Django", "Python", "SQL"],
    "public_url": "https://www.instahyre.com/job-4242-sde-3-at-reliance-jio-bangalore/",
    "employer": {"company_name": "Reliance Jio", "instahyre_note": "Telecom."}}, {
    "id": 4343, "title": "Python Developer", "locations": "Pune", "keywords": ["Python"],
    "public_url": "https://www.instahyre.com/job-4343-python-developer-at-acme-pune/",
    "employer": {"company_name": "Acme"}}]}
INSTAHYRE_PAGE = """<html><head>
<meta name="description" content="Reliance Jio is looking for a SDE 3 in Bangalore with 8-12 years of experience in Angular, Django, Python">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting","title":"SDE 3",
"description":"<p>Build backend services. 5+ years of experience required.</p>","datePosted":"2026-11-02",
"hiringOrganization":{"@type":"Organization","name":"Reliance Jio"},
"jobLocation":{"@type":"Place","address":{"addressLocality":"Bangalore","addressCountry":"IN"}}}</script>
</head><body></body></html>"""


SEEN: list[httpx.URL] = []  # every URL the mock answered, for the paging and pass checks


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    SEEN.append(request.url)
    if host == "jobs.workable.com":
        if "pageToken" in request.url.params:
            return httpx.Response(200, json={"jobs": [], "nextPageToken": None})
        name = "workable_india.json" if request.url.params.get("location") == "India" else "workable.json"
        return httpx.Response(200, text=fixture(name), headers={"content-type": "application/json"})
    if host == "arc.dev":
        return httpx.Response(200, text=next_page("arcdev_next.json"))
    if host == "www.python.org":
        return httpx.Response(200, text=fixture("pythonorg.xml"))
    if host == "gladiator.hirist.tech":
        return httpx.Response(200, text=fixture("hirist.json"), headers={"content-type": "application/json"})
    if host == "himalayas.app":
        name = "himalayas_contract.json" if request.url.params.get("employment_type") == "Contractor" else "himalayas.json"
        return httpx.Response(200, json=still_open(name))
    if host == "www.workingnomads.com":
        return httpx.Response(200, text=fixture("workingnomads.json"), headers={"content-type": "application/json"})
    if host == "www.amazon.jobs":
        return httpx.Response(200, text=fixture("amazon.json"), headers={"content-type": "application/json"})
    if host == "www.improving.com":
        return httpx.Response(200, text=fixture("improving.json"), headers={"content-type": "application/json"})
    if host == "freehire.me":
        return httpx.Response(200, text=fixture("freehire.json"), headers={"content-type": "application/json"})
    if host == "wellfound.com":
        return httpx.Response(200, text=next_page("wellfound_next.json"))
    if host == "www.remoterocketship.com":
        if "/worldwide/" in path:
            return httpx.Response(200, text=next_page("rocketship_worldwide_next.json"))
        return httpx.Response(200, text=next_page("rocketship_next.json"))
    if host == "japan-dev.com":
        return httpx.Response(200, text=fixture("japandev.html") if "page" not in request.url.params else "<html></html>")
    if host == "weworkremotely.com":
        return httpx.Response(200, text=fixture("wwr.xml"))
    if host == "jobspresso.co":
        return httpx.Response(200, text=fixture("jobspresso.xml"))
    if host == "nodesk.co":
        return httpx.Response(200, text=fixture("nodesk.xml"))
    if host == "www.realworkfromanywhere.com":
        return httpx.Response(200, text=fixture("rwfa.xml"))
    if host == "hasjob.co":
        return httpx.Response(200, text=fixture("hasjob.xml"))
    if host == "www.instahyre.com":
        if path.startswith("/api/"):
            return httpx.Response(200, json=INSTAHYRE_LIST)
        if "4343" in path:
            return httpx.Response(403, text="Just a moment...")  # the bot check: enrichment fails
        return httpx.Response(200, text=INSTAHYRE_PAGE)
    return httpx.Response(404, json={})


def sync(only, h=handler, **kw):
    from app import sync as s
    return asyncio.run(s.run_sync(only, transport=httpx.MockTransport(h), force=True, **kw))


@pytest.fixture()
def open_filters(env):
    """Keep every title (exclusions still apply), India and remote locations, 2 years of experience."""
    from app import db
    db.save_settings({"title_filter": False})
    db.kv_set("resume", {"skills": ["Python", "Django", "Angular", "Node.js"], "years": 2.0})
    return env


def rows(source: str) -> list[sqlite3.Row]:
    from app import db
    with db.connect() as conn:
        return conn.execute("SELECT * FROM jobs WHERE source = ? ORDER BY id", (source,)).fetchall()


def result(state, name):
    return next(r for r in state["results"] if r["source"] == name)


def test_hirist_structured_experience_and_salary(open_filters):
    state = sync(["hirist"])
    assert result(state, "hirist")["error"] is None
    got = rows("hirist")
    data = json.loads(fixture("hirist.json"))["data"]
    assert len(got) == len(data)
    first = got[0]
    assert first["title"] == data[0]["jobdesignation"] and first["company"] == data[0]["companyData"]["companyName"]
    assert (first["exp_min"], first["exp_max"], first["exp_source"]) == (3, 5, "source")
    assert first["fit"] == "stretch" and first["region"] == "india" and first["location"].endswith("India")


def test_himalayas_level_and_remote_scope(open_filters):
    sync(["himalayas"])
    got = {r["title"]: r for r in rows("himalayas")}
    egypt = next(r for t, r in got.items() if "Node.js" in t)
    assert egypt["location"] == "Remote (Egypt, India, Pakistan)" and egypt["region"] == "india"
    assert egypt["level"] == "senior" and egypt["senior"] == 1
    assert egypt["exp_min"] == 4 and egypt["exp_source"] == "text"  # "(4+ years)" in the text wins over the title
    world = next(r for t, r in got.items() if "Rust" in t)
    assert world["location"] == "Remote (Worldwide)" and world["region"] == "remote_open"


def test_working_nomads_keeps_development_only(open_filters):
    sync(["workingnomads"])
    titles = [r["title"] for r in rows("workingnomads")]
    assert titles and not any("Designer" in t for t in titles)


def test_amazon_reads_qualifications(open_filters):
    sync(["amazon"])
    got = rows("amazon")
    assert len(got) == 2  # the fixture lists one posting twice: stored once
    assert all(r["company"] == "Amazon" and r["location"].endswith("India") for r in got)
    assert all("Basic qualifications" in r["description"] for r in got)
    assert all(r["exp_source"] == "text" for r in got)  # "3+ years ..." lives in the qualifications
    assert got[0]["url"].startswith("https://www.amazon.jobs/en/jobs/")


def test_improving_india_roles_named_infracloud(open_filters):
    sync(["improving"])
    got = {r["title"]: r for r in rows("improving")}
    assert set(got) == {"Cloud Engineer", "Golang Developer"}  # the Houston role is outside India
    cloud, golang = got["Cloud Engineer"], got["Golang Developer"]
    assert cloud["company"] == golang["company"] == "InfraCloud (Improving)"
    assert cloud["location"] == "Remote (India)" and cloud["remote"]
    assert golang["location"] == "Bengaluru, India" and not golang["remote"]
    assert golang["url"].startswith("https://portal.dynamicsats.com/JobListing/Details/")
    assert "<" not in cloud["description"] and cloud["posted_at"].startswith("2026-11-11")


def test_freehire_structured_years(open_filters):
    sync(["freehire"])
    got = {r["title"]: r for r in rows("freehire")}
    junior = got["Software Engineer I - Backend"]
    assert (junior["exp_min"], junior["exp_source"], junior["fit"], junior["level"]) == (1, "source", "good", "junior")
    assert "utm_source" not in junior["url"]
    assert got["Senior Backend Engineer - Python/Node.js"]["fit"] == "over"


def test_wellfound_reads_apollo_state(open_filters):
    sync(["wellfound"])
    got = rows("wellfound")
    assert got and all(r["company"] for r in got)
    two = [r for r in got if r["exp_min"] == 2]
    assert two and two[0]["exp_source"] == "source" and two[0]["fit"] == "good"


def test_wellfound_bot_check_is_a_readable_error(open_filters):
    state = sync(["wellfound"], lambda r: httpx.Response(403, text="challenge"))
    assert "bot check" in result(state, "wellfound")["error"]


def test_rocketship_level_flags(open_filters):
    sync(["rocketship"])
    got = rows("rocketship")
    india = [r for r in got if r["region"] == "india"]
    assert india and all(r["remote"] == 1 for r in got)
    assert all(r["level"] == "senior" for r in india)  # isSenior in the board data


def test_rocketship_worldwide_pages(open_filters):
    SEEN.clear()
    sync(["rocketship"])
    assert any("/country/worldwide/jobs/" in str(u) for u in SEEN)
    world = [r for r in rows("rocketship") if r["location"] == "Remote (Worldwide)"]
    assert len(world) == 2 and all(r["region"] == "remote_open" for r in world)


def test_himalayas_worldwide_pass(open_filters):
    SEEN.clear()
    sync(["himalayas"])
    params = [u.params for u in SEEN if u.host == "himalayas.app"]
    assert any(p.get("worldwide") == "true" and "country" not in p for p in params)
    assert all(p.get("country") == "IN" or p.get("worldwide") == "true" for p in params)


def test_workable_locations_and_restrictions(open_filters):
    SEEN.clear()
    state = sync(["workable"])
    assert result(state, "workable")["error"] is None
    got = {r["external_id"] if "external_id" in r.keys() else r["uid"].split(":", 1)[1]: r for r in rows("workable")}
    by_title = {(r["title"], r["company"]): r for r in got.values()}
    greek = by_title[("Backend Developer - External Consultant (B2B)", "AI2CYBER")]
    assert greek["location"] == "Remote (Greece)" and greek["region"] == "remote_restricted"
    assert "Greek residents" in greek["description"]  # requirementsSection kept for the classifier
    india = by_title[("Backend Engineer - Java (6-month contract)", "Proximity Works")]
    assert india["location"] == "Remote (India)" and india["region"] == "india" and india["remote"] == 1
    assert india["url"].startswith("https://jobs.workable.com/view/")
    hybrid = by_title[("VN3076 - Full Stack Developer", "Smartstream Limited")]
    assert hybrid["location"] == "Mumbai, Maharashtra, India (Hybrid)" and hybrid["remote"] == 0
    assert by_title[("Full Stack Developer", "VSI Infotech LLP")]["location"] == "Surat, Gujarat, India"
    # the same India job from the remote and India passes is stored once
    assert sum(1 for r in got.values() if r["company"] == "Proximity Works") == 1
    # page 2 is asked for with pageToken, the parameter the API honours
    assert any("pageToken" in u.params for u in SEEN if u.host == "jobs.workable.com")
    assert any(u.params.get("location") == "India" for u in SEEN if u.host == "jobs.workable.com")


def test_arcdev_keeps_jobs_open_to_india(open_filters):
    SEEN.clear()
    state = sync(["arcdev"])
    assert result(state, "arcdev")["error"] is None
    assert all(u.params.get("countryCode") == "IN" for u in SEEN if u.host == "arc.dev")
    got = {r["title"]: r for r in rows("arcdev")}
    assert not [t for t in got if "Confidential Computing" in t]  # US only: dropped
    lead = next(r for t, r in got.items() if t.startswith("Technical Lead, Scientific"))
    assert lead["location"] == "Remote (Worldwide)" and lead["region"] == "remote_open"
    assert lead["company"] == "Arc.dev client" and lead["level"] == "lead"  # the title outranks "senior"
    assert lead["url"].startswith("https://arc.dev/remote-jobs/details/") and lead["url"].endswith("-pxevyg3nlk")
    assert lead["salary_currency"] == "USD" and lead["salary_period"] == "hour"
    many = got["Engineering Manager"]
    assert many["location"].startswith("Remote (Worldwide, ") and many["region"] == "remote_open"
    india = got["Senior Backend Engineer - India (Golang + Distributed Systems)"]
    assert india["location"] == "Remote (India)" and india["region"] == "india"
    assert india["company"] == "Weave" and "/remote-jobs/j/" in india["url"] and india["level"] == "senior"


def test_pythonorg_feed(open_filters):
    state = sync(["pythonorg"])
    assert result(state, "pythonorg")["error"] is None
    got = {r["title"]: r for r in rows("pythonorg")}
    assert "Senior Python Developer" not in got  # Denver, on site
    unicef = got["Backend Software Engineering"]
    assert unicef["company"] == "UNICEF" and unicef["region"] == "remote_unclear"  # "Remote, Remote", no word on who
    assert "Junior Machine Learning Engineer" not in got  # never-show title words still apply
    assert got["Agentic Python Engineer"]["region"] == "remote_open"
    assert got["Senior Staff Engineer - Origination & New Products"]["region"] == "remote_restricted"


def test_japan_dev_only_overseas_friendly_roles(open_filters):
    sync(["japandev"])
    got = rows("japandev")
    assert len(got) == 1  # the japan-only role in the fixture is skipped
    job = got[0]
    assert job["region"] == "abroad" and job["location"].endswith("Japan")
    assert job["salary_currency"] == "JPY" and job["salary_inr_max"] > 0
    from app import matching
    assert matching.recompute_all() >= 1  # re-deriving keeps the relocation region
    assert rows("japandev")[0]["region"] == "abroad"


def test_relocation_off_skips_japan(open_filters):
    from app import db
    db.save_settings({"relocation": False})
    state = sync(["japandev"])
    assert not [r for r in state["results"] if r["source"] == "japandev"]


@pytest.mark.parametrize("name", ["weworkremotely", "jobspresso", "nodesk", "rwfa", "hasjob", "pythonorg"])
def test_feeds_parse(open_filters, name):
    state = sync([name])
    assert result(state, name)["error"] is None
    assert result(state, name)["fetched"] >= 1


def test_wwr_title_split_and_region(open_filters):
    sync(["weworkremotely"])
    got = rows("weworkremotely")
    assert got
    assert all(":" not in r["title"] for r in got) and all(r["company"] for r in got)
    bulgaria = [r for r in got if "Bulgaria" in r["title"]]
    assert not bulgaria or bulgaria[0]["region"] in ("remote_open", "remote_restricted")


def test_feed_parser_survives_bare_ampersands():
    from app.sources.feeds import parse_feed
    items = parse_feed(b"<rss><channel><item><title>A &amp; B &nbsp; C</title>"
                       b"<enclosure url='x?a=1&b=2'/><link>https://x/1?a=1&b=2</link></item></channel></rss>")
    assert items[0]["title"].startswith("A & B") and items[0]["link"] == "https://x/1?a=1&b=2"


def test_feed_parser_refuses_entity_expansion():
    """No DTDs: an entity bomb is cut out before parsing, never expanded."""
    from app.sources.feeds import parse_feed
    bomb = (b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;">]>'
            b"<rss><channel><item><title>&lol2;</title></item></channel></rss>")
    items = parse_feed(bomb)
    assert "lollol" not in items[0].get("title", "")


def test_instahyre_reads_job_page(open_filters):
    state = sync(["instahyre"])
    assert result(state, "instahyre")["error"] is None
    got = {r["title"]: r for r in rows("instahyre")}
    jio = got["SDE 3"]
    assert (jio["level"], jio["senior"], jio["exp_min"], jio["exp_max"], jio["exp_source"]) == ("senior", 1, 8, 12, "source")
    assert jio["fit"] == "over" and jio["score"] <= 35
    assert jio["description"].startswith("Skills: Angular, Django, Python, SQL") and "Build backend services" in jio["description"]
    # the bot check on the second page loses nothing: stored from the list as before
    plain = got["Python Developer"]
    assert plain["description"].startswith("Skills: Python") and plain["exp_source"] != "source"


def test_instahyre_hidden_by_default(open_filters, client):
    sync(["instahyre"])
    titles = [j["title"] for j in client.get("/api/jobs").json()["items"]]
    assert "SDE 3" not in titles and "Python Developer" in titles
    assert "SDE 3" in [j["title"] for j in client.get("/api/jobs?senior=true&over=true").json()["items"]]


def test_region_filter_remote_open(open_filters, client):
    sync(["arcdev"])
    items = client.get("/api/jobs?region=remote_open&senior=true&over=true").json()["items"]
    assert items and all(j["region"] == "remote_open" for j in items)
    every = client.get("/api/jobs?region=remote&senior=true&over=true").json()["items"]
    assert len(every) >= len(items)


def test_stats_region_counts_include_restricted(open_filters, client):
    """The Where dropdown needs the restricted count even while those jobs are hidden."""
    sync(["workable"])
    regions = {r["region"]: r["count"] for r in client.get("/api/stats").json()["by_region"]}
    assert regions.get("remote_restricted", 0) >= 1
    listed = client.get("/api/jobs?region=remote&senior=true&over=true").json()["items"]
    assert all(j["region"] in ("remote_open", "remote_unclear") for j in listed)  # the list still hides them


def test_himalayas_contract_pass(open_filters):
    SEEN.clear()
    sync(["himalayas"])
    params = [u.params for u in SEEN if u.host == "himalayas.app"]
    assert any(p.get("employment_type") == "Contractor" and p.get("country") == "IN" for p in params)
    assert any(p.get("employment_type") == "Contractor" and p.get("worldwide") == "true" for p in params)
    got = {r["title"]: r for r in rows("himalayas")}
    django = got["Software Engineer Backend(Django)"]
    assert (django["job_type"], django["job_type_hint"], django["region"]) == ("contract", "contract", "india")
    # the board's field on the ordinary searches too
    assert got["Rust Architect / Backend Developer"]["job_type"] == "contract"
    assert next(r for t, r in got.items() if "Node.js" in t)["job_type"] == "full_time"


def test_himalayas_part_time_pass_and_depth(open_filters):
    SEEN.clear()
    sync(["himalayas"])
    params = [u.params for u in SEEN if u.host == "himalayas.app"]
    part = {(p["q"], p.get("country") or "worldwide") for p in params if p.get("employment_type") == "Part Time"}
    assert part == {(w, where) for w in ("developer", "engineer") for where in ("IN", "worldwide")}


def test_freehire_reads_every_page_and_a_quick_sync_only_new_days(open_filters):
    """The board says how many there are. A short page in the middle must not end the search."""
    import json
    one = json.loads(fixture("freehire.json"))["data"]
    asked = []

    def many(request):
        offset = int(request.url.params["offset"])
        asked.append((request.url.params.get("countries"), request.url.params["posted_within_days"], offset))
        size = {0: 50, 50: 49, 100: 20}.get(offset, 0)
        data = [{**one[0], "public_slug": f"{request.url.params.get('countries')}-{offset + i}", "title": f"Backend Engineer {offset + i}"}
                for i in range(size)]
        return httpx.Response(200, json={"data": data, "meta": {"total": 120, "limit": 50, "offset": offset}})
    state = sync(["freehire"], many)
    assert [a for a in asked if a[0] == "in"] == [("in", "7", 0), ("in", "7", 50), ("in", "7", 100)]
    assert result(state, "freehire")["fetched"] == 2 * 119
    asked.clear()
    sync(["freehire"], many, mode="quick")
    assert {a[1] for a in asked} == {"3"}


def test_himalayas_contract_pass_can_be_switched_off(open_filters):
    from app import db
    db.save_settings({"contract_search": False})
    SEEN.clear()
    sync(["himalayas"])
    assert not [u for u in SEEN if u.host == "himalayas.app" and "employment_type" in u.params]
    assert "Software Engineer Backend(Django)" not in {r["title"] for r in rows("himalayas")}


def test_board_job_types(open_filters):
    sync(["workable", "arcdev", "weworkremotely"])
    workable = {r["title"]: r["job_type"] for r in rows("workable")}
    assert workable["Backend Engineer - Java (6-month contract)"] == "contract"  # board says Full-time
    assert workable["Senior Backend Developer - Freelance"] == "contract"
    assert workable["Full Stack Developer"] == "full_time"
    arc = {r["title"]: r["job_type"] for r in rows("arcdev")}
    assert arc["Engineering Manager"] == "contract"
    assert arc["Senior Backend Engineer - India (Golang + Distributed Systems)"] == "full_time"  # "permanent"
    assert {r["job_type"] for r in rows("weworkremotely")} == {"full_time"}


def test_job_type_filter_and_counts(open_filters, client):
    sync(["workable"])
    contract = client.get("/api/jobs?job_type=contract&senior=true&over=true&restricted=true").json()["items"]
    assert contract and all(j["job_type"] == "contract" for j in contract)
    every = client.get("/api/jobs?senior=true&over=true&restricted=true").json()["total"]
    assert every > len(contract)
    assert client.get("/api/stats").json()["by_job_type"] == []  # every fixture job is hidden by default
    client.put("/api/settings", json={"show_senior": True, "show_restricted_remote": True,
                                      "experience": {"show_over": True}})
    counts = {r["job_type"]: r["count"] for r in client.get("/api/stats").json()["by_job_type"]}
    assert counts == {"contract": 3, "full_time": 3}


def test_india_listed_next_to_its_cities():
    from app.sources.enterprise import _india_facets
    places = [{"descriptor": d, "id": i} for d, i in (
        ("Basel", "b"), ("Hyderabad", "h"), ("India", "in"), ("Indianapolis", "us"), ("Chennai", "c"))]
    roche = [{"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locations", "values": places}]}]
    assert _india_facets(roche) == {"locations": ["in", "h", "c"]}
    country = {"facetParameter": "locationCountry", "values": [{"descriptor": "India", "id": "IN1"}]}
    assert _india_facets([country, *roche]) == {"locationCountry": ["IN1"]}
