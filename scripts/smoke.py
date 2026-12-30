"""Hit each real source once and print counts. Run when a source seems broken.

    docker compose run --rm jobhub python scripts/smoke.py            # every enabled source
    docker compose run --rm jobhub python scripts/smoke.py mercor lever

Uses a throwaway database, so nothing in ./data is touched. Company-page sources are limited to
a handful of boards. Adzuna is skipped unless named (its free allowance is 25 calls in total).
Optional sources that are off by default (Landing.jobs, HN Who is hiring) run when named.
The freshness guard is bypassed (force), so each source is called once even if synced recently.
"""
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, discover, sync  # noqa: E402

SAMPLE = [("greenhouse", "stripe", "Stripe"), ("greenhouse", "postman", "Postman"),
          ("lever", "spotify", "Spotify"), ("lever", "cred", "CRED"),
          ("ashby", "mercor", "Mercor"), ("ashby", "notion", "Notion"),
          ("workday", "3m.wd1.myworkdayjobs.com/Search", "3M"),
          ("workday", "allstate.wd5.myworkdayjobs.com/allstate_careers", "Allstate"),
          ("workday", "pwc.wd3.myworkdayjobs.com/Global_Experienced_Careers", "PwC"),
          ("smartrecruiters", "BoschGroup", "Bosch Group")]


async def main(only: list[str]) -> int:
    db.DATA_DIR = Path(tempfile.mkdtemp(prefix="jobhub-smoke-"))
    db.DB_DIR = None  # never the live database
    discover.SEED_CSV = db.DATA_DIR / "none.csv"
    discover.COMPANIES_CSV = db.DATA_DIR / "none.csv"
    db.init()
    with db.connect() as conn:  # a placeholder row stops the 10,000-company directory download
        conn.execute("INSERT INTO companies(ats, slug, name, origin, enabled) VALUES ('x','x','x','directory',0)")
    for ats, slug, name in SAMPLE:
        discover.add_company(ats, slug, name, "user")
    settings = db.get_settings()
    settings["sources"]["adzuna"] = "adzuna" in only
    for optional in ("landingjobs", "hnhiring"):
        settings["sources"][optional] = optional in only or settings["sources"][optional]
    settings["jobspy"]["results_wanted"] = 10
    settings["roles"] = settings["roles"][:2] if not only else settings["roles"][:3]
    db.kv_set("settings", settings)
    state = await sync.run_sync(only or None, force=True)
    print(f"\n{'source':16} {'fetched':>8} {'kept':>6} {'new':>5}  error")
    bad = 0
    for r in state["results"]:
        bad += bool(r["error"])
        print(f"{r['source']:16} {r['fetched']:8} {r['kept']:6} {r['new']:5}  {r['error'] or ''}")
    print(f"\ndiscovered companies: {state['discovered']}")
    with db.connect() as conn:
        print("\nexperience per source (structured / from text / from title / unknown):")
        for row in conn.execute(
                "SELECT source, sum(exp_source='source'), sum(exp_source='text'), sum(exp_source='title'), "
                "sum(exp_source='') FROM jobs GROUP BY source ORDER BY source"):
            print(f"  {row[0]:16} {row[1]:5} {row[2]:5} {row[3]:5} {row[4]:5}")
        print("\nregion per source (india / remote_open / remote_restricted / abroad / other):")
        for row in conn.execute(
                "SELECT source, sum(region='india'), sum(region='remote_open'), sum(region='remote_restricted'), "
                "sum(region='abroad'), sum(region NOT IN ('india','remote_open','remote_restricted','abroad')) "
                "FROM jobs GROUP BY source ORDER BY source"):
            print(f"  {row[0]:16} {row[1]:5} {row[2]:5} {row[3]:5} {row[4]:5} {row[5]:5}")
    with db.connect() as conn:
        for row in conn.execute("SELECT name, job_count, fails FROM companies WHERE origin = 'user'"):
            print(f"  {row['name']:14} jobs on board: {row['job_count']:5}  fails: {row['fails']}")
    return bad


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(main(sys.argv[1:])) else 0)
