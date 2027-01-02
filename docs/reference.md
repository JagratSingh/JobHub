# JobHub reference

How each part works, in detail. For what JobHub is and how to start it, see the [README](../README.md).

- [Screens](#screens)
- [Sources](#sources): every site, how it is read, and [what is left out](#not-automated-checked-2026-11-11)
- [How matching works](#how-matching-works)
- [Salaries in INR](#salaries-in-inr)
- [Rate limits](#rate-limits)
- [Caching](#caching)
- [The apply queue](#the-apply-queue)
- [One-click apply](#one-click-apply)
- [Reply stats](#reply-stats)
- [Drafts, referrals and interviews](#drafts-referrals-and-interviews), with the [optional local model](#local-ai-model-optional)
- [Alerts on Telegram](#alerts-on-telegram-optional)
- [Your data](#your-data): where it is, and how to back it up

## Screens

- **Today** (the start page): what needs you now. Interviews coming up, rounds that need a thank-you
  note or an outcome, follow-ups and referral nudges due (each with a drafted message), the six
  best fresh matches, saved jobs still waiting, this week against your own goal, and what is left
  to set up. "Not for me" and deleted answers can be undone.
- **Apply** (the queue): the day's ten best jobs, one per company, in three steps: ask for a
  referral, cover letter if the form wants one, apply. See [The apply queue](#the-apply-queue).
- **Jobs**: search, place (India, remote, remote open to India, remote with eligibility not stated,
  abroad), job type (full-time, contract or freelance, part-time) and sort up front; source, salary
  in LPA, top payers, freshness and the rest under **Filters**, where each active one shows as a chip
  you can remove. A job shows its match score with "Why this score", matched and missing skills, the
  years it asks for, salary in INR, Apply, Save, Mark applied, Hide, a follow-up date, "Never show
  this company" and its history (every status change, with the resume sent). Filters can be saved as
  presets. Under each job: **Tailor this application** (what to stress, a summary line, your best
  resume lines for it, which resume version to send, a cover letter and answer drafts), **Referrals**
  (who you asked, the message, when to nudge) and **Interviews** (rounds, notes, a calendar file, the
  prep sheet). Keyboard: `j`/`k`, `s`, `a`, `h`, `o`, `/`, `?`.
- **Side income**: contract and part-time work you can do from home, with pay as rupees a month at
  the hours you can give (25 a week unless you change it). Roles asking for 35 hours or more, or
  for a full-time contract, are marked and come last. AI-training gigs and talent pools sit in their
  own closed section without a monthly figure, because nobody promises the hours; a gig several
  referrers repost is listed once. Internships are left out, and so are client postings older than
  30 days. Paste a posting from Upwork or anywhere else to see how many of its skills you have, what
  it pays, and a proposal draft built from your resume. Nothing is sent.
- **Tracker**: Saved, Applied, Interview, Offer, Rejected. Drag cards between columns. Notes,
  applied and follow-up dates, "Follow up?" after a quiet week, CSV export, add a job from any site.
  On top: **Replies** (how many applications heard back or reached an interview, the typical wait,
  and the interview rate by source, resume sent, match score, how fresh the posting was and whether a
  referral helped). A card opens the same Tailor, Referrals and Interviews sections as the Jobs screen.
- **Prep sheet** (from a job's Interviews): the next round with a tip, the skills they want that
  you have and the ones to brush up, your best stories for the job, practice questions for its
  skills, common questions about you, questions to ask them, your notice period and pay, rounds so
  far, people you asked and research links. Print it or keep it open on a call.
- **Resume**: upload, then edit skills, target roles, title keywords, years, how far above your
  years to look, and titles to never show. A "Skills worth adding" report. Saving re-scores every
  job. Optional other versions of your resume (up to 8, for example a backend-focused one): each
  job shows which version names more of its skills.
- **Settings**, in five tabs. *Jobs I want*: locations, the default hides, top-payer and muted
  companies. *Sources*: switches, with a note beside any that failed or refuses apps. *Automation*:
  auto-sync (quick by day, full at night), Telegram alerts, the optional local AI model.
  *Companies*: the company list. *Sync history*: the last sync per source and the 10 before it.
- **My details**: what one-click apply and the drafts fill in. It shows how many of the 17 common
  form questions are answered and which ones would stop a form, checks each box as you type ("2"
  is not a notice period; `6,43,210` is shown as the 6.43 a form in lakhs gets) and offers degree
  and year from your resume. Other tabs: saved answers, with questions forms ask often, and
  one-click apply with its log. Resume, My details and Settings ask before you leave with unsaved
  changes; `Ctrl+S` saves the last two.

## Sources

| Source | How | Notes |
|---|---|---|
| Greenhouse, Lever, Ashby | Official public job-board APIs | Over 9,000 companies from the [directory](../README.md#credits), plus `app/seed/companies_seed.csv`. A posting gone from the board is marked "Posting removed" at once |
| Workday | The JSON endpoint each career site calls | 54 sites (`app/seed/workday_seed.csv`). In December 2026 they answered with a "prove you are human" page; on 2027-01-02 they answered again, but many soon asked to slow down; see [Rate limits](#rate-limits) |
| SmartRecruiters | Public postings API | Bosch, ServiceNow, Freshworks, LinkedIn, Wise and others |
| Amazon | amazon.jobs search JSON | India software roles, with the qualifications text |
| Improving | The site's own jobs feed | One list for every region; includes InfraCloud, its India arm |
| Charles Schwab, Octave, Anaptyss | The sitemap each career site publishes, then the page of each job whose title fits | At most 40 pages per sync; a job already stored is not opened again. Octave is the software company spun off from Hexagon; its pages give no posting date |
| LinkedIn, Indeed, Naukri, Google Jobs | [python-jobspy](https://github.com/speedyapply/JobSpy), public logged-out pages | See [About LinkedIn](#about-linkedin). Naukri is asked only for jobs that accept your years (JobSpy has no option for it, so one search parameter is added; if JobSpy changes, the search runs without it). Naukri's experience range and LinkedIn's level are used. Google Jobs sends apps a page without jobs (none received so far, checked December 2026) |
| Instahyre | The site's public search endpoint, plus each job page | India only. The job page gives the experience range; it sits behind a bot check at times, then the job is stored from the list |
| Hirist | The site's search endpoint | India tech. Filtered by experience on Hirist's side; years and salary are structured |
| freehire.me | Public agent search API | Aggregator of many ATS boards. Every India and open-remote backend and full-stack role of the last 7 days (3 in a quick sync), 50 per request, with structured years, level and salary. Links go through freehire.me's own redirect: its free API no longer gives the original link |
| Wellfound | Data embedded in the role pages | India startups, structured years. Skipped for the sync if a bot check appears |
| Hasjob | Atom feed | India |
| Himalayas | Public search API | Remote: one pass filtered to India (9 pages per role in a full sync, 3 in a quick one), one with `worldwide=true` (jobs with no location restriction); level, salary and employment type are structured. With "Contract and freelance work" on (the default), two more passes per role ask for `employment_type=Contractor` (India, worldwide), and four searches ask for `Part Time` |
| Remote Rocketship | Data embedded in the India and worldwide pages | Remote roles open to India or worldwide, links straight to the employer. Refused apps (HTTP 403) when last checked, December 2026 |
| Workable | The public job search at jobs.workable.com | Remote roles per target role (3 pages each, paged with `pageToken`) plus an India pass. Nearly every remote job is tied to one country, so most land as "Remote, other countries"; text like "available only for Greek residents" is read |
| Arc.dev | Data embedded in the role pages | Remote; `countryCode=IN` keeps only jobs open to India. Level and USD salary or hourly rate are structured. The list has no description, only skills |
| python.org Jobs | RSS | Python roles; on-site ones outside India are dropped |
| Working Nomads, We Work Remotely, Jobspresso, NoDesk, Real Work From Anywhere | Public API or RSS | Remote |
| Remotive, RemoteOK, Arbeitnow, Jobicy, Mercor | Free public APIs | Remote. Remotive at most every 6 hours |
| Japan Dev | Data embedded in the listing page | On-site in Japan; only roles open to applicants abroad that need no Japanese. Under "Abroad with relocation" |
| Landing.jobs | Public API | **Off by default.** Europe; only remote or relocation-paid roles |
| HN Who is hiring | Algolia HN API | **Off by default.** The monthly thread; free text, best effort |
| Adzuna | API key | **Off by default.** No longer free: 25 test calls, then paid. At most 3 calls per sync when on |
| Any other site | **Add job** on the Tracker, by link | Reads the page's schema.org `JobPosting` data |

### Not automated (checked 2026-11-11)

| Site | Reason |
|---|---|
| TokyoDev | HTTP 403 bot check on the listing |
| GaijinPot | HTTP 403 (Akamai) |
| Daijob | Most roles need business Japanese and the listing has no language flag; every detail page would have to be read |
| Crypto Jobs List | Cloudflare challenge on the feed |
| Virtual Vocations | HTTP 403 bot wall, and full listings need a paid membership |
| T-Mobile (India) | Its own Workday site lists no jobs in India. Those are on Talent500, where the pages are built in the browser and the data comes back empty without the site's own key (2027-01-02). Some reach JobHub through freehire.me as "TMUS Global Solutions" |
| Cutshort | Its terms forbid scraping, with account suspension as the penalty (read 2026-12-23). Browse it yourself and use "Add job by link" |
| EU Remote Jobs | Feed and REST API answer 401; the listing endpoint works but its roles are EU-only, so it was left out |
| 4 Day Week | The API ignores its filters (35,000 unfiltered jobs) |
| Work at a Startup (YC) | Most of its companies are already covered through Ashby and Greenhouse |
| The Muse, remote.co, jobdataapi.com, web3.career | 404, connection reset, key needed for paging, token needed |
| SimplyHired | Bot protection, no public endpoint |
| Glassdoor | Supported by JobSpy but often broken, off by default |
| Torre | Search API answers 400 "Invalid request" (checked 2026-11-12) |
| Jobgether, Remote.com, JustRemote, DynamiteJobs, RemoteLeaf | Rendered in the browser; the page holds no job data (2026-11-12) |
| startup.jobs, remotefirstjobs.com, remotejobs.io | Cloudflare challenge (2026-11-12) |
| golang.cafe | HTTP 429 on the first request (2026-11-12) |
| europeremotely | HTTP 439 (2026-11-12) |
| wfh.io, remoteindia.co | Connection failed (2026-11-12) |

Employers on their own portals (Google, Microsoft, Flipkart and others) are reachable through
LinkedIn, Naukri and freehire.me, or one at a time with "Add job by link". `app/seed/README.md`
lists which applicant system 51 well-paying companies use and what was added.

### The company list

The list grows by itself. After each sync the app scans every stored job link. When a job on a board
points to an employer's own Workday, SmartRecruiters, Greenhouse, Lever or Ashby site, that employer
is added and checked directly from the next sync on. A board that answers "not found" three syncs in a
row is switched off; throttling and timeouts never count. You can also paste a careers link under
Settings, Companies.

### About LinkedIn

Reading LinkedIn's public pages with a script is against LinkedIn's terms of service. This tool does
it at low volume, for personal use, with no login and no account, so there is no account to ban, but
LinkedIn may rate-limit your IP for a while. The same applies in spirit to Indeed, Naukri and Google
Jobs. You can switch each of them off under Settings, Sources.

JobHub waits 1 to 2.5 seconds before each LinkedIn job page, never opens one it has stored or whose
title it would drop, and stops after three refusals. For Naukri it reads the short text in the search
results and opens no job pages. LinkedIn and Naukri often stop a sync after a search or two, so each
run starts with the next of your roles. A site that asks for a CAPTCHA (Naukri does) is left alone
for a day. A site that asks twice to slow down is left alone for at least 4 hours, and the history
says so ("Try again" on one source overrides that).

## How matching works

No model and no paid API: a dictionary of about 260 skills with aliases, matched on word
boundaries, plus rules.

**Implied skills.** Some skills imply others: NestJS, Express, Prisma, TypeORM and MikroORM imply
Node.js (NestJS, TypeORM and MikroORM also TypeScript), Next.js implies React and JavaScript,
Angular implies TypeScript, Django REST Framework implies Django, Python and REST APIs, Django,
Flask, FastAPI, Celery, SQLAlchemy and Pydantic imply Python, Spring Boot implies Spring and Java.
A job asking for an implied skill counts it as one you have; the Resume screen lists them under
"Also counted".

**Years asked for.** From the board when it gives them (Hirist, Naukri, freehire, Wellfound,
Instahyre's job page), else from the description ("3-5 years of experience"; the largest stated
minimum wins, numbers without an experience context are ignored), else estimated from the title
level (SDE 2 = 2, SDE 3 / Senior / Engineer III = 5, Staff / Lead / Manager = 8). The chip on the
job says which.

**Fit.** With 2 years and "also show up to 1 more year" (Resume screen):

| Job asks for | Fit | Default list |
|---|---|---|
| up to 2 years, including "2+" and "2-5" | good | shown |
| 3 years | stretch | shown, amber mark |
| 4 or more | over | hidden ("Show roles above my experience" brings them back) |

```
coverage  = skills in the job that you have / max(skills in the job, 5)
title_fit = 1.0 if the title matches one of your keywords, else partial overlap * 0.6
exp_fit   = good 1.0, unknown 0.6, stretch 0.5, over 0
score     = 55*coverage + 30*title_fit + 15*exp_fit
            x 0.85 for a stretch; over: x 0.4 and at most 35
            x 0.7 for a model-building role (2+ of PyTorch, TensorFlow, scikit-learn, ... and none on your resume)
            x 0.7 when the title names only another stack ("Java Full Stack Developer"), 0.85 next to one of
              yours ("Java + Angular"); React, Next.js or Vue alone 0.85, next to one of yours 0.95
            x 0.8 for a test or support role
            x 0.9 when you have under a third of the skills it lists
```

A job whose site gave no description is not scored as if it had nothing in common with you: its skills
part is set a little under what similar jobs reach, and it carries a "Not read yet" chip.

**Titles.** A job is stored only if its title matches a keyword and does not contain any of the
"Never show" words (machine learning, ml, data scientist, ai trainer, annotator and others; whole
words, editable). LLM skills stay skills: a backend job that calls an LLM API is a good match; AI
and ML *roles* are not searched for. Senior, staff and lead titles (including SDE 3, SDE III,
Engineer IV) and internships are hidden by default.

**Where.** Each job is India, remote open to India, remote with eligibility not stated, remote
limited to other countries ("Remote (US only)", "Remote - CA", "must be based in the United
States"), abroad with relocation, or other. Remote jobs limited to other countries are hidden by
default. A bare "Remote" job whose title or text names a restriction ("must be based in the US",
"available only for Greek residents") is limited. It counts as open to India only when something
says so: India or APAC in the title, "open to candidates in India", "India-based", or a clear
hire-anywhere phrase ("work from anywhere in the world", "we hire globally", "via Deel"), which
outweighs a loose "US-based clients" mention but never a named country in the location. A bare
"Remote" with no word on who can apply is "eligibility not stated": shown, with a grey chip, so
check it before you spend time on it.

**Job type.** Full-time, contract or freelance, or part-time. From the board's own field where it
has one (Himalayas, Remotive, Jobicy, We Work Remotely, Workable, Arc.dev, Lever, Ashby, Workday,
SmartRecruiters, freehire.me, Wellfound, JobSpy; Mercor is all contract), together with the title,
contract first; else a clear line in the description ("Employment type: Contract", "6-month
contract", "contract-to-hire", "C2C", "1099", "looking for a freelance developer"). "Smart
contracts" and contract-management roles do not count. A job that says nothing stays unlabelled
and shows under "Any job type".

The same job found on several sites is kept once, with the link closest to the employer. So is one advert
under two company names ("BD" and "Becton Dickinson", an employer and its recruiter): same title, same
place and at least 90% of the same words.

**Pay.** With your current pay in My details, a job whose stated range tops out below it is scored
x0.6 and marked "Below your pay". Jobs that state no pay are not touched.

**Order.** "Best to apply to" (the default) is the score minus one point for every two days after a
posting's first three, 30 at most, because early applicants get the replies. Jobs you already
applied to come after the open ones.

**Too old.** Postings older than 30 days are left out everywhere: the Jobs list and its counts, Today, the
Apply list, alerts and client work on Side income. Change the number or switch it off under Settings, or
tick "Include postings older than 30 days" under Filters for one look. Jobs you saved stay, with a warning.

**Closed jobs.** Decided at the end of each sync, only from what that sync really checked:

- Greenhouse, Lever and Ashby list a company's whole board, so a posting that leaves it is marked
  "Posting removed" at once.
- Any other job is marked "Probably closed" when its source finished the sync without error and has
  not listed the job for 10 days. Career-page sources (Workday, SmartRecruiters and the three above)
  count per company: only companies read successfully in that sync.
- A full sync also closes a job no source has shown for 21 days, so the jobs of a site that is switched off
  or refuses apps do not stay "open" for ever.
- Otherwise a quick sync, a failed source and a skipped one close nothing. A closed job found again reopens.
- Closed jobs are hidden ("Show probably closed" brings them back). Untracked ones (new or hidden)
  are deleted 60 days after closing; saved and applied jobs are never deleted.
- "Still open?" on a job checks the posting on demand before you apply.

## Salaries in INR

Salary text is parsed into amount, currency and period ("$100K – $150K", "€200 – €250 per hour",
"12-18 LPA", "₹1.2 Cr"). Anything ambiguous ("$140 – $245" with no period, "70K" with no currency)
is left unconverted: a wrong salary is worse than none. Foreign salaries get a second chip in INR
(`≈ ₹94 L – ₹1.41 Cr / yr`, hourly rates per hour), INR salaries show once. The salary filter and
sort use the annual INR value. Rates refresh at most every 12 hours from Exchange Rate API, then
the ECB rates from Frankfurter, then built-in rates.

## Rate limits

Every request in a sync goes through a per-host limiter: a cap on requests in flight and a minimum
spacing between them (Lever 3 at a time, 0.35 s apart; Greenhouse 8, 0.1 s; Instahyre one per
second; table in `app/ratelimit.py`). A 429 or 503 pauses every request to that host for its
`Retry-After` (15 s if none, at most 2 minutes) and doubles the spacing; it relaxes again after 20
clean answers. Server errors and timeouts are retried with back-off; a 404 is not. Five
rate-limited requests in a row stop that source for this sync ("Paused: the site asked us to slow
down") and the next source runs. Slow-moving sources are skipped when they were checked recently
(Remotive 6 hours, most boards 1 hour); Settings, Sync history shows these as "Skipped" in grey.
A site that answers with a "prove you are human" page, or refuses with a 403, is left alone: no
retries, no way around it, one look a day ("blocks apps" beside its switch in Settings).
JobSpy makes its own requests, so it waits 4-8 s between searches and backs off on a 429.

**Quick and full sync.** A full sync checks over 9,000 career pages and takes about an hour.
Quick sync (button next to Sync) runs the boards, feeds and JobSpy, plus career pages of seed,
own and top-payer companies only. Auto-sync can run quick syncs by day and one full sync at night;
if the computer sleeps through three nights, the next sync due is a full one. It runs only while
the app does.

## Caching

Everything is cached until the data changes. The server keeps the last answers in memory under a
data version that every sync, edit and settings change bumps; the browser revalidates with an ETag
and gets an empty 304 while nothing changed. The Jobs screen keeps its list, counts and dropdowns
in memory across screens and in `localStorage` across refreshes (first page only), so a refresh
shows the list at once and makes no list or count request until the data version changes. While a
sync runs, new jobs appear by themselves.

## The apply queue

The **Apply** screen picks ten jobs a day and keeps the list still, so it can be finished. Saved
jobs come first, then the best matches of the last 30 days from a score of 50. Your list of well-paying
companies and forms JobHub can really send (dry run off) add a few points, and so do remote work and
your own city unless My details says you would relocate; jobs for freshers and pay stated below what
you ask for take some off. The score itself does not change. A job no sync has confirmed for a day is
checked when you open it: if its posting is gone, the next best job takes its place. The queue leaves
out part-time roles (they are on Side income), pay below yours, and companies you applied to in the
last 90 days. "Not today" and "Not for me" bring in the next best job; "Add 5 more" makes the list
longer.

- **Ask first.** The referral step has LinkedIn searches for people you know at the company, people
  from your current employer, your college, the team and recruiters, and a note to copy. "I asked
  them" holds the job for two days, then it comes back at the top of the list. You can still apply
  at once.
- **Apply.** Greenhouse, Lever and Ashby forms are filled for you to check. With "Skip the review step" on and
  dry run off the button reads "Fill and send", because that is what it does. Other jobs open on the
  employer's page, and one tap records that you applied.
- Nothing is ever sent without your click, to an employer or to a person.

## One-click apply

Works on Greenhouse, Lever and Ashby forms only. Everything else opens the employer's page.

- **Dry run is on by default**: the form is filled and photographed, never submitted. No file is attached
  either, because many forms upload one the moment it is added, so the file box in the picture is empty.
  Switch dry run off under My details when you trust it.
- One application per click. No bulk applying.
- A required question with no saved answer stops the run and asks you. The answer is saved and reused.
- Work authorisation and sponsorship are answered automatically only when the form asks about India.
- Optional diversity questions get "decline to answer" unless you set a value.
- CAPTCHAs are never solved. Any failure leaves the job's status unchanged, says why, and gives
  you the employer page.
- LinkedIn, Naukri and Indeed applications are never automated.
- The resume version chosen for the job is the one uploaded (the main resume otherwise).
- A cover letter saved on the job (Tailor this application) fills a cover letter box or is
  uploaded as a text file. A letter that still has a `[bracketed]` line to fill in is never sent:
  the run asks for the letter instead. A letter typed into that question is saved on that job
  only, never reused for another company.
- Someone you marked "Referred me" on the job fills "Referred by" and picks "Employee referral"
  under "How did you hear about us?". A referrer's name typed into a form stays with that job.

## Reply stats

The Replies card on the Tracker counts a job as an application once it has an applied date and is
Applied, Interview, Offer or Rejected. It *heard back* when it reached Interview, Offer or
Rejected, and *reached an interview* at Interview or Offer. The typical wait is the median number
of days from applying to the first reply. Each status change is logged with the time, and an
application also records the resume file and a short hash of it, so a new resume version gets its
own row. Once a referral (status "Referred") has led to an application, a "By referral" row
compares applications with and without one. Rates show from 3 applications; below that the card
shows a dash.

## Drafts, referrals and interviews

**Drafts.** Built from your resume, My details and the posting, with no model: no facts are
invented. *Tailor this application* ranks the job's skills by how often the posting mentions them,
splits them into ones your resume names (lead with these) and ones it does not (add only if true),
and picks your resume lines that cover the most of them. The cover letter and the answers to "Why
this company?", "Why are you a good fit?", "Tell us about yourself" and "Describe a project" use
those lines. Lines in `[brackets]` are for you to fill in: a company-specific reason, a result
with a number. Save the letter on the job to use it for one-click apply.

**After applying.** "Follow up" (on Today, and on a job you applied to) drafts a short nudge; saying it is
sent moves the reminder a week on. After an interview round, "Thank-you note" drafts one with a
line to fill in about what you discussed. Copy it, open it in your mail app, or take the short
version for LinkedIn. JobHub never sends messages itself.

**Referrals.** Add a person to a job (friend, colleague, alumni, recruiter or cold) and JobHub
drafts a LinkedIn connection note (300 characters at most) and a longer message with the job link.
Marking an ask as *Asked* sets a nudge date 4 days out; Today lists the ones to nudge. Adding a
referral to a new job saves it. "Ask for a referral" opens the same LinkedIn people searches as the
apply queue. JobHub never messages anyone: LinkedIn does not allow apps to.

**Interviews.** Add rounds with a date, time and mode; the first round moves the job to Interview.
Each round has notes, an outcome, a tip for its kind (HR screen, coding test, technical, system design,
managerial, assignment) and an "Add to calendar" file (`.ics`, with a reminder an hour before) for Google
Calendar, Outlook or Apple Calendar. Times are local.

**Resume versions.** Keep up to 8 other versions on the Resume screen. Each job shows how many of
its skills every version names and marks the best; the version you pick is uploaded by one-click
apply and recorded when you mark the job applied, so the reply stats compare versions. Your main
resume still drives every match score. Files are kept in `data/resumes/`.

### Local AI model (optional)

Drafts work without it. With [Ollama](https://ollama.com) on this computer, "Rewrite with local
model" smooths a cover letter or an answer. The model is told to keep only the facts given, keep
`[bracketed]` lines and stay short. Its answer is then checked against your draft and resume, and
numbers, skills or names that appear in neither are listed as a warning. Read it before you send it.

1. Install Ollama, then run `ollama pull llama3.2:3b` (about 2 GB; when both were tried,
   `gemma3:4b` invented projects and this one did not). The first rewrite after a start is slow.
2. Settings, Automation, "Local AI model": switch it on and save. Leave the address empty for this computer
   (from Docker that is `http://host.docker.internal:11434`).

Nothing leaves your machine unless you point the address at another computer.

## Alerts on Telegram (optional)

Off until you switch it on (Settings, Automation). After each sync, one message lists the
best new jobs: score at least 75 by default, at most 10 a message, each job sent once, and only
jobs found after alerts were switched on. What the Jobs list hides by your settings (by default
senior roles, internships, roles over your years, remote jobs for other countries, closed
postings) is never sent, and muted companies never are.

1. In Telegram, open `@BotFather`, send `/newbot` and answer its two questions.
2. Paste the token it gives you into "Bot token".
3. Send your new bot any message, then press **Find my chat**.
4. **Send test message**, then **Save settings**.

The token is stored in the database and never shown again by the app (the box says "Saved");
`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` work too. A message holds each job's title,
company, place, pay, type, link and match score; nothing from your resume, notes or tracker is
sent. Alerts go out after a sync, so set auto-sync for them to arrive by themselves. A failed send
is shown on the card and tried again after the next sync.

## Your data

In Docker the SQLite database sits in the named volume `jobhub-db` (mounted at `/dbdata`), not in
`./data`, because SQLite on a Windows bind mount fails under load ("disk I/O error"). Docker puts the
folder name in front, so for a folder called `JobHub` the volume is `jobhub_jobhub-db`; if you rename
the folder, Docker starts with a new, empty one. `./data` keeps the resume, other resume versions
(`data/resumes/`), cover letters for one-click apply (`data/applications/`), screenshots and
`data/backups/`. Without Docker the database is `data/jobhub.db`.

### Backups

A copy of the database is written to `data/backups` once a week after a sync, and before every change to
the database schema. To take one by hand:

```
docker compose stop
docker compose run --rm --no-deps jobhub python -c "import sqlite3; s=sqlite3.connect('/dbdata/jobhub.db'); d=sqlite3.connect('/app/data/backups/manual.db'); s.backup(d)"
docker compose start
```

Do not open the database from a second process while the app runs (`docker exec … python`, a
SQLite browser): use the API, or stop the app first.
