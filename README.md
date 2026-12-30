# 🎯 JobHub

A self-hosted job search assistant for software developers in India and in remote roles.

It collects openings from about 30 job sites and over 9,000 company career pages, scores each one
against your resume, picks the ten best for the day, helps you apply, and keeps track of what happens
next. It runs on your own computer, needs no account and no paid API, and never sends an application
or a message without your click.

**Python · FastAPI · SQLite · Angular 22 · Docker**

![The Today screen: interviews, follow-ups, best matches and the weekly goal](docs/screenshots/today.png)

<sub>Every person, company and job in these pictures is invented.</sub>

[What it does](#what-it-does) · [Screenshots](#screenshots) · [Quick start](#quick-start) ·
[Guide](#guide) · [Privacy](#privacy) · [Use it responsibly](#use-it-responsibly) ·
[Limits](#limits) · [Development](#development) · [Credits](#credits) · [License](#license) ·
[Full reference](docs/reference.md)

## What it does

**Find the right jobs**

- **One list from many places.** Greenhouse, Lever, Ashby and SmartRecruiters career pages, LinkedIn,
  Indeed, Naukri, Instahyre, Hirist, Wellfound, Himalayas, We Work Remotely, Remotive and more
  ([all sources](docs/reference.md#sources)). A job found on several sites is kept once, with the link
  closest to the employer.
- **A match score you can check.** 0 to 100 from skills, title and years of experience, with "Why
  this score", the skills you have and the ones you lack. Plain rules, no AI model.
- **Answers to what postings leave vague.** Is a "remote" job open to India? Is it full-time or a
  contract? What is that pay in rupees?
- **Less noise.** Old, closed, duplicate and out-of-reach postings are hidden, and you can mute a
  company or a title for good.

**Apply with less typing**

- **A daily queue.** The ten best jobs of the day, one per company, in three steps: ask for a
  referral, write a cover letter if the form wants one, apply.
- **One-click apply** for Greenhouse, Lever and Ashby forms. It fills the form from your saved
  answers and shows you a picture of it. Dry run is on until you switch it off, and CAPTCHAs are
  never solved.
- **Drafts from your own resume.** A cover letter, answers to common questions, and which resume
  lines to lead with for this job. Anything it cannot know is left as a `[bracketed]` gap for you.
- **Several resume versions.** Each job shows which version names more of its skills.

**Follow through**

- **A tracker** from Saved to Offer with notes, dates, reminders and CSV export.
- **Referrals.** Who you asked, a message to copy, and a reminder to nudge.
- **Interviews.** Rounds, calendar files, thank-you notes, and a printable prep sheet with practice
  questions for the skills the job wants.
- **Reply stats.** Which sources, resume versions and timing really lead to interviews.

**And also**

- **Side income.** Contract and part-time work you can do from home, with pay as rupees a month, and
  a proposal draft for any posting you paste in.
- **Runs by itself if you want.** Automatic syncs, and strong new matches on Telegram.
- Light and dark theme, a phone layout, and keyboard shortcuts.

## Screenshots

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/screenshots/jobs.png" alt="Jobs screen with a list and one job open"><br><b>Jobs.</b> Search, filters, the score, and the skills you have or lack.</td>
    <td width="50%" valign="top"><img src="docs/screenshots/queue.png" alt="Apply queue with ten jobs and three steps"><br><b>Apply.</b> Ten jobs a day, in three steps each.</td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/screenshots/tailor.png" alt="Tailor this application, with skills to stress and a cover letter draft"><br><b>Tailor this application.</b> What to stress, and a cover letter built from your resume.</td>
    <td valign="top"><img src="docs/screenshots/proposal.png" alt="Freelance proposal draft"><br><b>Proposal draft</b> for contract work, with gaps for you to fill.</td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/screenshots/tracker.png" alt="Tracker board with reply statistics"><br><b>Tracker.</b> Reply stats on top, the board below.</td>
    <td valign="top"><img src="docs/screenshots/side.png" alt="Side income screen"><br><b>Side income.</b> Contract and part-time roles, with monthly pay in rupees.<br><br><img src="docs/screenshots/prep.png" alt="Interview prep sheet"><br><b>Prep sheet.</b> Read it the evening before an interview.</td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/screenshots/resume.png" alt="Resume screen with parsed skills and roles"><br><b>Resume.</b> The parser gives a start, you have the final say.</td>
    <td valign="top"><img src="docs/screenshots/details.png" alt="My details screen with common form answers"><br><b>My details.</b> Answer common form questions once.</td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/screenshots/sources.png" alt="Settings, Sources tab with a switch for each job site"><br><b>Sources.</b> A switch for every site.</td>
    <td valign="top"><img src="docs/screenshots/today-dark.png" alt="Today screen in the dark theme"><br><b>Dark theme.</b></td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/today-phone.png" width="260" alt="Today screen on a phone-sized window">
  &nbsp;&nbsp;
  <img src="docs/screenshots/jobs-phone.png" width="260" alt="Jobs screen on a phone-sized window, dark theme">
</p>

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows, macOS) or
Docker Engine with Compose (Linux).

```
git clone https://github.com/JagratSingh/JobHub.git
cd JobHub
docker compose up -d
```

Open <http://localhost:8000>. The first start builds the image, which takes a few minutes because it
includes a headless browser.

On Linux, run `mkdir data` before the first start. The app writes to that folder as user 1000, and
Docker would otherwise create it as root.

| Task | Command |
|---|---|
| Update | `git pull`, then `docker compose up -d --build` |
| Logs | `docker compose logs -f` |
| Stop | `docker compose down` (your data stays; adding `-v` would delete the database) |
| Run the tests | `docker compose run --rm jobhub pytest` |
| Check the live sources | `docker compose run --rm jobhub python scripts/smoke.py` |
| Back up | copy the `data` folder; it gets a copy of the database once a week ([details](docs/reference.md#your-data)) |

<details>
<summary><b>Run it without Docker</b></summary>

<br>

You need Python 3.11 or newer, and Node.js 22 (22.22.3 or newer) or 24 (24.15 or newer).

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium

cd frontend
npm ci
npx ng build --configuration production
cd ..

python -m app
```

On macOS and Linux the second line is `source .venv/bin/activate`. `playwright install chromium` is
only needed for one-click apply. `python -m app --port 8080 --no-browser` picks another port and
does not open a browser tab. The database is then `data/jobhub.db`.

</details>

Optional settings go in `.env` (copy `.env.example`). Git ignores `.env` and `data/`, so your keys and
your resume stay out of any commit.

## Guide

### Set it up once

1. **Resume.** Upload a PDF, Word or text file. Check the skills, target roles and years it found:
   every score depends on them.
2. **My details.** Fill in what application forms keep asking: notice period, pay, links, degree. The
   bar shows which of the 17 common questions still have no answer.
3. **Settings, Jobs I want.** Pick locations (India and Remote to begin with) and what to hide.
   Under **Sources**, switch off any site you do not want to use.
4. Press **Quick** for a first look: job boards plus a small set of companies, in minutes. **Sync**
   also checks the 9,000 career pages and takes about an hour. Jobs appear as they are found, and you
   can press **Stop** at any time.

### Every day

1. Open **Today**: interviews, follow-ups and people to nudge come first, each with a drafted message.
2. Open **Apply** and work down the list. For Greenhouse, Lever and Ashby jobs, "Fill the form" shows
   you the filled form. For the rest, apply on the employer's page and press "I applied".
3. When something moves, drag the card on the **Tracker**. Add an interview round to get a calendar
   file and a prep sheet.
4. After a few applications, look at **Replies** on top of the Tracker to see what works.

### Let it run by itself

- **Settings, Automation** can sync every few hours and do the long sync at night. It runs only while
  the app runs.
- Turn on **Telegram alerts** to get strong new matches on your phone ([how](docs/reference.md#alerts-on-telegram-optional)).
- One-click apply starts in **dry run**: it fills the form, attaches no file and stops before the submit
  button. When you trust it, switch dry run off under My details, One-click apply.

## Privacy

Your resume, details, notes and history stay on your computer, in the `data` folder and a local
database. There is no telemetry and no JobHub server. This is what does go out:

| What | Where | When |
|---|---|---|
| Search terms: your target roles and title keywords, places and, for a few sites, years of experience | the job sites you leave switched on | on a sync |
| One download of the public company directory | datahub.io | the first sync |
| A request for exchange rates | Exchange Rate API, or Frankfurter | at most every 12 hours |
| A request for two fonts | Google Fonts | when the page loads |
| Your resume and answers | the employer's application form | only when you run one-click apply (see below) |
| Title, company, place, pay, link and score of strong matches | Telegram | only if you switch alerts on |
| Your draft and resume text | the model address you set | only if you switch the local model on; by default that is your own computer |

**About dry run.** It types your answers into the employer's real page, but attaches no file and never
presses submit. Files stay out because many forms upload one the moment it is attached. The page can
still see what is typed into it, so try it on a job you would really apply to.

**No login.** Anyone who can open the app can read everything in it. It listens on `127.0.0.1` only,
which other machines cannot reach. Do not put it on the internet.

## Use it responsibly

- **Check each site's terms.** Many job sites restrict automated reading. Doing it to LinkedIn is
  against LinkedIn's terms of service, and the same applies in spirit to Indeed, Naukri and Google
  Jobs ([details](docs/reference.md#about-linkedin)). Every source has its own switch.
- **Keep it personal.** It is built for one person looking for a job, at low volume. Do not raise the
  request limits, resell the data or apply in bulk.
- **Read before you send.** What one-click apply submits is your application. Check the picture of the
  form first.
- JobHub is not affiliated with any site or company named here.

## Limits

- The skills list, title rules and salary rules are made for **software roles**, backend and full-stack
  most of all, and the sources lean towards **India and remote** work.
- Job sites change. A source can stop working any day; Settings, Sync history shows which one and why.
  As of December 2026, Workday sites, Remote Rocketship and Google Jobs return little or nothing.
- One-click apply knows three form systems. LinkedIn, Naukri and Indeed applications are never automated.
- It is one person's tool on one computer: no accounts, no sharing, no hosted version.

## Development

```mermaid
flowchart LR
  A[Job boards, feeds,<br>career pages] --> B[Rate limiter<br>per host]
  B --> C[Clean up and<br>merge duplicates]
  C --> D[Score against<br>your resume]
  D --> E[(SQLite)]
  E --> F[FastAPI]
  F --> G[Angular app]
```

```
app/            FastAPI backend: main.py (routes), sync.py (runs the sources), sources/ (one module
                per kind of source), matching.py (scores), apply.py (one-click apply), db.py (schema)
app/seed/       starter lists of career pages and well-paying companies
frontend/       Angular app, built into the image
tests/          pytest with captured sample answers, no live network
scripts/        smoke.py (live source check), verify_seed.py (seed boards), find_ats.py
                (which applicant system a careers page uses), screenshots.py
docs/           reference.md and the pictures for this file
data/           your data, never committed
```

**Work on it.** This starts the backend with auto-reload on port 8000 and the Angular dev server on
<http://localhost:4200>:

```
docker compose -f docker-compose.dev.yml up
```

It uses `data/jobhub.db`, not the database of the normal setup. Stop that one first, both use
port 8000.

**Tests.** More than 300, and none of them touches the network:

```
docker compose run --rm jobhub pytest      # backend
cd frontend
npx ng test --watch=false                  # frontend, after npm ci
```

**Screenshots of your own copy.** `docker exec jobhub python scripts/screenshots.py` saves every screen
in both themes to `data/screenshots`. They show your real data, so do not publish them.

How scoring, sources, rate limits, caching and backups work is in [docs/reference.md](docs/reference.md).

## Credits

- Company directory: **ATS Company Directory** by LastRound AI, licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  <https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/ats-directory>
- [python-jobspy](https://github.com/speedyapply/JobSpy) (MIT) for LinkedIn, Indeed, Naukri and Google Jobs.
- Rates by [Exchange Rate API](https://www.exchangerate-api.com); fallback rates from the ECB via
  [Frankfurter](https://frankfurter.dev).
- The freehire.me search parameters were found in
  [ai-job-search](https://github.com/ai-job-search-dev/ai-job-search)'s `freehire-search` skill.

## License

[MIT](LICENSE). The sample job postings in `tests/fixtures/` belong to the sites they came from and are
there for the tests only.
