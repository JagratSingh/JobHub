"""One-click apply for Greenhouse, Lever and Ashby forms.

Rules this module never breaks:
- one application per call, started by me clicking a button;
- a required question with no saved answer stops the run and asks me;
- no guessing, no invented facts, no CAPTCHA solving;
- anything unexpected leaves the job status untouched and hands the page back to me;
- dry-run (on by default) types the answers but attaches no file and never presses submit.
"""
import asyncio
import difflib
import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import db, facts

router = APIRouter(prefix="/api")
_lock = asyncio.Lock()

PROFILE_DEFAULTS: dict[str, Any] = {
    "full_name": "", "email": "", "phone": "", "city": "", "linkedin": "", "github": "", "portfolio": "",
    "current_company": "", "current_title": "", "years_experience": "", "notice_period": "",
    "current_ctc": "", "expected_ctc": "", "willing_to_relocate": "", "work_authorization_india": "",
    "need_sponsorship_india": "", "college": "", "degree": "", "grad_year": "",
    "hybrid_ok": "", "shift_ok": "", "heard_from": "",
    "gender": "", "disability": "", "veteran": "",  # blank = "prefer not to say"
}

# ---------- which jobs can be automated ----------

_GH = re.compile(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([^/?#]+)/jobs/(\d+)", re.I)
_LEVER = re.compile(r"jobs\.(?:eu\.)?lever\.co/([^/?#]+)/([0-9a-f-]{36})", re.I)
_ASHBY = re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f-]{36})", re.I)


def form_url(ats: str, slug: str, job_id: str) -> str:
    if ats == "greenhouse":
        return f"https://job-boards.greenhouse.io/embed/job_app?for={slug}&token={job_id}"
    if ats == "lever":
        return f"https://jobs.lever.co/{slug}/{job_id}/apply"
    return f"https://jobs.ashbyhq.com/{slug}/{job_id}/application"


def supported(job: dict[str, Any]) -> tuple[str, str] | None:
    """(ats, application form URL) when this job can be applied to automatically."""
    uid = job.get("uid") or ""
    source = job.get("source")
    if source in ("greenhouse", "lever", "ashby") and uid.count(":") >= 2:
        _, slug, job_id = uid.split(":", 2)
        return source, form_url(source, slug, job_id)
    for url in (job.get("url_direct") or "", job.get("url") or ""):
        for ats, pattern in (("greenhouse", _GH), ("lever", _LEVER), ("ashby", _ASHBY)):
            m = pattern.search(url)
            if m:
                return ats, form_url(ats, m.group(1), m.group(2))
    return None


# ---------- my details and the question bank ----------

def get_profile() -> dict[str, Any]:
    stored = db.kv_get("profile") or {}
    profile = {**PROFILE_DEFAULTS, **{k: v for k, v in stored.items() if k in PROFILE_DEFAULTS}}
    resume = db.kv_get("resume") or {}
    for key, fallback in (("full_name", "name"), ("email", "email"), ("phone", "phone")):
        profile[key] = profile[key] or resume.get(fallback, "")
    if not profile["years_experience"] and resume.get("years") is not None:
        profile["years_experience"] = f"{resume['years']:g}"
    return facts.clean(profile)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())).strip()


def bank_lookup(label: str, bank: list[dict[str, str]]) -> str | None:
    key = norm(label)
    if not key:
        return None
    best, best_ratio = None, 0.0
    for entry in bank:
        q = norm(entry.get("q", ""))
        if q == key:
            return entry.get("a", "")
        ratio = difflib.SequenceMatcher(None, q, key).ratio()
        if ratio > best_ratio:
            best, best_ratio = entry.get("a", ""), ratio
    return best if best_ratio >= 0.9 else None


def bank_save(answers: dict[str, str]) -> None:
    bank = db.kv_get("question_bank") or []
    index = {norm(e["q"]): e for e in bank}
    for question, answer in answers.items():
        if not norm(question) or answer is None or not str(answer).strip():
            continue
        entry = index.get(norm(question))
        if entry:
            entry["a"] = str(answer).strip()
        else:
            entry = {"q": question.strip(), "a": str(answer).strip()}
            bank.append(entry)
            index[norm(question)] = entry
    db.kv_set("question_bank", bank)


# ---------- mapping a form field to an answer ----------

_RULES: list[tuple[str, str]] = [
    (r"^(legal )?first name|^given name", "first_name"),
    (r"^(legal )?last name|^surname|^family name", "last_name"),
    (r"^(full |legal |your )?name$|^full (legal )?name", "full_name"),
    (r"e ?mail", "email"),
    (r"phone|mobile|contact number", "phone"),
    (r"linkedin", "linkedin"),
    (r"github", "github"),
    (r"portfolio|personal (web)?site|^website|other website", "portfolio"),
    (r"current (company|employer|organi[sz]ation)|^company$|^current or most recent (company|employer)", "current_company"),
    (r"current (job )?(title|role|designation)|^title$", "current_title"),
    (r"notice period", "notice_period"),
    (r"(current|present) (annual )?(ctc|salary|compensation)", "current_ctc"),
    (r"(expected|desired) (annual )?(ctc|salary|compensation)|(salary|compensation) expectation", "expected_ctc"),
    (r"years of (relevant |total |professional |work |overall )?experience|total (work )?experience", "years_experience"),
    (r"relocat", "willing_to_relocate"),
    (r"^(college|university|school|institution)( name)?$|name of (your )?(college|university|institution)|"
     r"^(college|university|school) attended", "college"),
    (r"highest (level of )?(education|qualification|degree)|(highest|level of) education|^degree$|education level",
     "degree"),
    (r"graduation year|year of (graduation|passing)|passing year|passout year", "grad_year"),
    (r"how did you (hear|find|learn)|where did you (hear|find|learn)", "heard_from"),
    (r"(comfortable|willing|able|open|okay|ok) .*(hybrid|on ?site|on site|in office|from (the |our )?office|in person)",
     "hybrid_ok"),
    (r"(comfortable|willing|able|open|okay|ok) .*(\bshifts?\b|us hours|uk hours|us time|uk time|night)", "shift_ok"),
    (r"when can you (start|join)|(earliest|available) (possible )?(start|joining)|how soon can you (start|join)",
     "start"),
    (r"^(current )?(city|location)( city)?$|where are you (currently )?(based|located)|city of residence|current location", "city"),
]
_DIVERSITY = re.compile(r"gender|race|ethnic|veteran|disabilit|hispanic|latino|sexual orientation|pronoun|transgender")
_DECLINE = re.compile(r"decline|prefer not|do not wish|don t wish|not wish to|choose not|rather not|not to (say|answer|disclose|identify)")
_ABROAD = re.compile(r"\b(usa?|united states|san francisco|new york|seattle|austin|boston|uk|united kingdom|london|"
                     r"dublin|berlin|munich|amsterdam|paris|europe|singapore|dubai|tokyo|toronto|canada|sydney|"
                     r"australia)\b")
_FILE_RESUME = re.compile(r"resume|\bcv\b|curriculum")


def pick_option(value: str, options: list[str]) -> str | None:
    """The option that clearly means `value`, or None. Never the 'closest guess'."""
    want = norm(value)
    if not want or not options:
        return None
    normed = [(o, norm(o)) for o in options]
    for option, n in normed:
        if n == want:
            return option
    if want in ("yes", "no"):
        hits = [o for o, n in normed if n == want or n.startswith(want + " ")]
        return hits[0] if len(hits) == 1 else None
    hits = [o for o, n in normed if n.startswith(want) or want.startswith(n)]
    if len(hits) == 1:
        return hits[0]
    close = difflib.get_close_matches(want, [n for _, n in normed], n=1, cutoff=0.85)
    return next((o for o, n in normed if close and n == close[0]), None)


def resume_path() -> Path | None:
    return next(iter(sorted(db.DATA_DIR.glob("resume.*"))), None)


_COVER = re.compile(r"\bcover\s*letter\b|\bcover\b")


# "Referred by", "Who referred you?", "Employee referral name". Not "preferred" or "references".
_REFERRER = re.compile(r"\breferr(ed|er|al)\b")
_ABOUT_REFERRER = re.compile(r"company|e ?mail|phone|linkedin|\bid\b|relationship|how do you know|when")
_NOBODY = re.compile(r"^(n ?a|none|nil|nobody|no ?one|(no|not)( .*)?|i (was not|wasn ?t|am not|do not|don ?t|have no).*)$")
# Words no person's name has. An answer with one of them is a sentence or a website, not somebody.
_NOT_A_NAME = set("yes no not i a an the my by of from through via at was is employee colleague friend referral referred "
                  "linkedin indeed naukri glassdoor google website site online job board search company career careers "
                  "page other".split())


def referrer_name(answer: str) -> str:
    """'Yes, Asha Rao' -> 'Asha Rao'. '' unless the answer is a name: it ends up on an application."""
    name = re.sub(r"^\s*yes\b[\s,:.-]*", "", answer or "", flags=re.I).strip()
    words = name.split()
    plain = 1 <= len(words) <= 4 and all(re.fullmatch(r"[^\W\d_][^\W\d_.'\u2019-]*\.?(?:[.'\u2019-][^\W\d_]+)*", w) for w in words)
    return name if plain and not {w.lower().strip(".") for w in words} & _NOT_A_NAME else ""


def answer(field: dict[str, Any], profile: dict[str, Any], bank: list[dict[str, str]],
           extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide what goes in one field. status: ok | ask | skip.

    extra holds this job's own pieces: the cover letter I saved for it (as text and as a file),
    the resume version I picked for it, and who referred me (someone I marked "Referred me").
    """
    extra = extra or {}
    label, kind = field.get("label", ""), field.get("type", "text")
    options = field.get("options") or []
    key = norm(label)
    out = {**field, "value": "", "source": "", "status": "skip"}

    def done(value: str, source: str) -> dict[str, Any]:
        if options and kind != "combobox":
            chosen = pick_option(value, options)
            if chosen is None:
                return ask()
            value = chosen
        elif options:
            value = pick_option(value, options) or value
        out.update(value=value, source=source, status="ok")
        return out

    def ask() -> dict[str, Any]:
        out["status"] = "ask" if field.get("required") else "skip"
        return out

    if kind == "file":
        path = extra.get("resume_path") or resume_path()
        if "cover" in key and extra.get("cover_path"):
            out.update(value=str(extra["cover_path"]), source="cover letter", status="ok")
            return out
        if _FILE_RESUME.search(key) or (field.get("required") and "cover" not in key):
            if path:
                out.update(value=str(path), source="resume", status="ok")
                return out
            return ask()
        return out  # other uploads, and cover letters I did not write for this job, stay empty

    # 0. The cover letter I saved for this job (never one from another job in the bank).
    if kind == "textarea" and _COVER.search(key):
        if extra.get("cover_letter"):
            return done(extra["cover_letter"], "cover letter")
        return ask()

    saved = bank_lookup(label, bank)

    # 0b. Who referred me belongs to this job: a name from another application must never appear here.
    person = extra.get("referred_by") or ""
    if person and re.search(r"how did you (hear|find|learn)|where did you (hear|find|learn)", key):
        if not options:
            return done(f"Referred by {person}", "referral")
        hits = [o for o in options if _REFERRER.search(norm(o))]
        if len(hits) == 1:
            return done(hits[0], "referral")
    if _REFERRER.search(key):
        own = (extra.get("own") or {}).get(key)
        if own:
            return done(own, "bank")
        if person and not _ABOUT_REFERRER.search(key):
            return done("Yes" if options else person, "referral")
        if saved and (options or _NOBODY.search(norm(saved))):
            return done(saved, "bank")
        return ask()

    # 1. Something I answered before always wins.
    if saved:
        return done(saved, "bank")

    # 2. Diversity questions default to "prefer not to say" unless I set a value.
    if _DIVERSITY.search(key):
        mine = next((profile[k] for k in ("gender", "disability", "veteran") if k[:6] in key and profile.get(k)), "")
        if mine:
            return done(mine, "profile")
        decline = next((o for o in options if _DECLINE.search(norm(o))), None)
        if decline:
            out.update(value=decline, source="default", status="ok")
            return out
        return ask()

    # 3. Work authorisation and sponsorship: my answers are about India only.
    if re.search(r"sponsor|authori[sz]|legally (able|allowed|permitted)|right to work|eligible to work|work permit|visa", key):
        if "india" in key:
            which = "need_sponsorship_india" if re.search(r"sponsor|visa", key) else "work_authorization_india"
            if profile.get(which):
                return done(profile[which], "profile")
        return ask()

    # 4. Plain facts from my details.
    if kind != "textarea":
        for pattern, name in _RULES:
            if not re.search(pattern, key):
                continue
            full = profile.get("full_name", "").strip()
            if name == "first_name":
                value = full.split(" ")[0] if full else ""
            elif name == "last_name":
                value = " ".join(full.split(" ")[1:]) if full else ""
            else:
                value = in_form_words(name, profile, key, kind, options)
            if value:
                return done(value, "profile")
            break

    # 5. Unknown. Free-text questions are always mine to write.
    return ask()


def in_form_words(name: str, profile: dict[str, Any], key: str, kind: str, options: list[str]) -> str:
    """One of my details in the shape this field wants ("60" for days, "6.43" for LPA). '' = ask me."""
    value = str(profile.get(name) or "")
    if name == "start":
        return facts.start_for(profile, kind) or ""
    if not value:
        return ""
    if name == "notice_period":
        return facts.notice_for(value, key, kind, options) or ""
    if name in ("current_ctc", "expected_ctc"):
        return facts.pay_for(value, key, kind, options) or ""
    if name == "degree":
        return facts.degree_for(value, options)
    if name == "hybrid_ok" and _ABROAD.search(key):
        return ""  # my answer is about offices in India
    return value


def plan_form(fields: list[dict[str, Any]], extra: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    profile, bank = get_profile(), db.kv_get("question_bank") or []
    return [answer(f, profile, bank, extra) for f in fields]


def job_extra(job: dict[str, Any]) -> dict[str, Any]:
    """This job's cover letter (only a finished one, no [bracket] left) and chosen resume file."""
    from . import drafts, versions
    extra: dict[str, Any] = {}
    letter = (job.get("cover_letter") or "").strip()
    if letter and not drafts.has_placeholder(letter):
        folder = db.DATA_DIR / "applications"
        folder.mkdir(parents=True, exist_ok=True)
        cover = folder / f"cover-letter-{job['id']}.txt"
        cover.write_text(letter + "\n", encoding="utf-8")
        extra.update(cover_letter=letter, cover_path=cover)
    chosen = versions.path(job.get("resume_choice") or "")
    if chosen:
        extra["resume_path"] = chosen
    with db.connect() as conn:
        row = conn.execute("SELECT name FROM referrals WHERE job_id = ? AND status = 'referred' AND name != '' "
                           "ORDER BY updated_at DESC, id DESC LIMIT 1", (job["id"],)).fetchone()
    if row:
        extra["referred_by"] = row["name"]
    own = (db.kv_get(OWN_KEY) or {}).get(str(job["id"]))
    if own:
        extra["own"] = own
    return extra


OWN_KEY, OWN_JOBS = "job_answers", 200


def keep_referrer(job: dict[str, Any], answers: dict[str, str]) -> set[str]:
    """Answers about who referred me stay with this job: in the bank they would follow me to other
    companies. "None" and the like are true everywhere, so those go to the bank. Returns the kept ones."""
    from . import referrals
    mine = {q: a.strip() for q, a in answers.items() if _REFERRER.search(norm(q)) and (a or "").strip()
            and not _NOBODY.search(norm(a))}
    if not mine:
        return set()
    own = db.kv_get(OWN_KEY) or {}
    here = {**own.pop(str(job["id"]), {}), **{norm(q): a for q, a in mine.items()}}
    own[str(job["id"])] = here  # newest last: the oldest jobs drop out first
    db.kv_set(OWN_KEY, dict(list(own.items())[-OWN_JOBS:]))
    name = next((n for q, a in mine.items() if not _ABOUT_REFERRER.search(norm(q)) and (n := referrer_name(a))), "")
    if name:
        with db.connect() as conn:
            known = conn.execute("SELECT 1 FROM referrals WHERE job_id = ? AND lower(name) = lower(?)",
                                 (job["id"], name)).fetchone()
        if not known:
            referrals.add_referral(referrals.ReferralBody(job_id=job["id"], name=name[:120], relation="colleague",
                                                          status="referred"))
    return set(mine)


# ---------- the browser ----------

READ_FIELDS_JS = r"""
() => {
  const vis = el => { const r = el.getBoundingClientRect(); const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none'; };
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const lab = el => el && text(el) ? { t: text(el), req: /required/i.test(String(el.className)) || !!el.querySelector('[class*="required" i], abbr[title*="required" i]') } : null;
  const labelFor = el => {
    if (el.id) { const l = lab(document.querySelector('label[for="' + CSS.escape(el.id) + '"]')); if (l) return l; }
    const ids = el.getAttribute('aria-labelledby');
    if (ids) { const t = ids.split(/\s+/).map(id => text(document.getElementById(id))).filter(Boolean).join(' '); if (t) return { t, req: false }; }
    const aria = el.getAttribute('aria-label'); if (aria && aria.trim()) return { t: aria.trim(), req: false };
    return lab(el.closest('label'));
  };
  const isOptionLabel = c => {
    if (c.tagName !== 'LABEL') return false;
    const target = c.htmlFor && document.getElementById(c.htmlFor);
    if (target && /^(radio|checkbox)$/.test(target.type)) return true;
    return !!c.querySelector('input[type=radio], input[type=checkbox]');
  };
  const groupLabel = el => {
    let node = el.parentElement;
    for (let d = 0; node && d < 8 && node.tagName !== 'FORM'; d++, node = node.parentElement) {
      for (const cand of node.querySelectorAll(':scope > legend, :scope > label, :scope > .application-label, :scope > div > label, :scope > [class*="label" i], :scope > [class*="question" i]')) {
        if (cand.contains(el) || isOptionLabel(cand) || !text(cand)) continue;
        return lab(cand);
      }
    }
    return null;
  };
  const out = [], groups = {}; let n = 0;
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.getAttribute('type') || (el.tagName === 'INPUT' ? 'text' : el.tagName)).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type) || el.disabled) continue;
    const choice = type === 'radio' || type === 'checkbox';
    if (type !== 'file' && !choice && !vis(el)) continue;
    if (type !== 'file' && el.closest('[aria-hidden="true"]')) continue;
    if (el.closest('[class*="yesno" i]')) continue;  // Ashby yes/no buttons, handled below
    if (choice) {
      const gl = groupLabel(el), own = labelFor(el);
      const key = type + ':' + ((gl && gl.t) || el.name || 'solo' + n);
      let g = groups[key];
      if (!g) { const l = gl || own || { t: '', req: false };
        g = groups[key] = { i: n++, label: l.t, type, required: l.req, options: [] }; out.push(g); }
      el.setAttribute('data-jh', g.i + ':' + g.options.length);
      g.options.push(own ? own.t : el.value);
      if (el.required || el.getAttribute('aria-required') === 'true') g.required = true;
      continue;
    }
    const combo = el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete');
    let l = (type === 'file' ? groupLabel(el) || labelFor(el) : labelFor(el) || groupLabel(el)) || { t: el.placeholder || el.name || '', req: false };
    if (type === 'file' && (!l.t || /^(attach|upload|choose|browse|select)\b/i.test(l.t))) l = { t: ((el.id || el.name || '') + ' ' + l.t).replace(/[_-]+/g, ' ').trim(), req: l.req };
    const kind = combo ? 'combobox' : el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea' : type;
    const f = { i: n++, label: l.t, type: kind, options: [],
      required: l.req || el.required || el.getAttribute('aria-required') === 'true' };
    if (el.tagName === 'SELECT') f.options = [...el.options].map(o => o.text.trim()).filter(t => t && !/^(select|choose|please|--)/i.test(t));
    el.setAttribute('data-jh', String(f.i));
    out.push(f);
  }
  for (const box of document.querySelectorAll('[class*="yesno" i]')) {
    const buttons = [...box.querySelectorAll('button')];
    if (buttons.length < 2) continue;
    const l = groupLabel(box) || { t: '', req: false };
    const f = { i: n++, label: l.t, type: 'buttons', required: l.req, options: buttons.map(text) };
    buttons.forEach((b, j) => b.setAttribute('data-jh', f.i + ':' + j));
    out.push(f);
  }
  for (const f of out) {
    if (/[*✱]|\(required\)/i.test(f.label)) f.required = true;
    f.label = f.label.replace(/\s*[*✱]+\s*/g, ' ').replace(/\(required\)/ig, '').replace(/\s+/g, ' ').trim();
  }
  return out;
}
"""

_CONFIRMED = re.compile(
    r"thank(s| you) for (applying|your application|your interest)|application (has been|was|is) "
    r"(received|submitted|sent)|we(’|'| ha)ve received your application|successfully (submitted|applied)|"
    r"application submitted", re.I)
_CAPTCHA = "iframe[src*='hcaptcha'], iframe[title*='challenge' i], iframe[src*='recaptcha/api2/bframe'], iframe[src*='turnstile']"


class ApplyFailed(Exception):
    """Carries a reason that is safe to show to me."""


async def _options(page, box):
    """The option list that belongs to this dropdown only (not one left open elsewhere)."""
    listbox = await box.get_attribute("aria-controls") or await box.get_attribute("aria-owns")
    if listbox:
        return page.locator(f'[id="{listbox}"] [role=option]')
    return page.locator("[role=option]")


async def read_fields(page) -> list[dict[str, Any]]:
    fields = await page.evaluate(READ_FIELDS_JS)
    for field in fields:
        if field["type"] != "combobox" or field["options"]:
            continue
        box = page.locator(f'[data-jh="{field["i"]}"]')
        try:  # open the dropdown once to learn its options
            await box.click(timeout=2000)
            await page.wait_for_timeout(300)
            texts = await (await _options(page, box)).all_inner_texts()
            field["options"] = [t.strip() for t in texts if t.strip()][:80]
            await box.press("Escape")
            await page.wait_for_timeout(100)
        except Exception:
            pass
    return [f for f in fields if f["label"]]


async def fill(page, field: dict[str, Any]) -> None:
    kind, value, i = field["type"], field["value"], field["i"]
    box = page.locator(f'[data-jh="{i}"]')
    if kind == "file":
        await box.set_input_files(value)
    elif kind == "select":
        await box.select_option(label=value)
    elif kind in ("radio", "checkbox", "buttons"):
        options = field.get("options") or []
        if kind == "checkbox" and len(options) == 1 and norm(value) in ("yes", "true", norm(options[0])):
            index = 0
        elif kind == "checkbox" and len(options) == 1:
            return  # "No" on a single consent box means leave it unticked
        else:
            index = options.index(value)
        target = page.locator(f'[data-jh="{i}:{index}"]')
        if kind == "buttons":
            await target.click()
        else:
            await target.check(force=True)
    elif kind == "combobox":
        await box.click()
        await box.fill(value)
        await page.wait_for_timeout(900)
        choices = await _options(page, box)
        option = choices.filter(has_text=value).first
        if not await option.count():  # never take "the first one" as a guess
            raise ApplyFailed(f"No matching choice for “{field['label']}”")
        await option.click()
    else:
        await box.fill(value)


def to_fill(plan: list[dict[str, Any]], submit: bool) -> list[dict[str, Any]]:
    """The fields that go into the form now.

    Many forms upload a file the moment it is attached, long before anyone presses submit. So a
    file is attached only when the application is really being sent.
    """
    return [f for f in plan if f["status"] == "ok" and (submit or f["type"] != "file")]


async def drive(url: str, decide, submit: bool, shot: Path) -> dict[str, Any]:
    """Open the form, read it, let `decide(fields)` map answers, fill, and optionally submit."""
    try:
        from playwright.async_api import TimeoutError as PwTimeout, async_playwright
    except ImportError as exc:
        raise ApplyFailed("The browser automation package (Playwright) is not installed in this build") from exc
    shot.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.launch(headless=True)
        except Exception as exc:
            raise ApplyFailed("Could not start the headless browser") from exc
        try:
            page = await browser.new_page(viewport={"width": 1100, "height": 1400})
            try:
                response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except PwTimeout as exc:
                raise ApplyFailed("The application page took too long to load") from exc
            if response and response.status >= 400:
                raise ApplyFailed(f"The application page answered HTTP {response.status} (the job may be closed)")
            try:
                await page.wait_for_selector("input[type=file], input[type=email], input[name=email]",
                                             state="attached", timeout=15000)
            except PwTimeout:
                await page.screenshot(path=str(shot), full_page=True)
                raise ApplyFailed("No application form found on the page") from None
            await page.wait_for_timeout(800)
            fields = await read_fields(page)
            if not any(f["type"] == "file" or "mail" in f["label"].lower() for f in fields):
                await page.screenshot(path=str(shot), full_page=True)
                raise ApplyFailed("The page did not look like an application form")
            plan = decide(fields)
            result: dict[str, Any] = {"fields": plan, "submitted": False, "filled": False}
            if plan is None or any(f["status"] == "ask" for f in plan):
                return result
            if not submit and not shot.name.endswith("-dryrun.png"):
                return result  # review step: nothing typed yet
            for field in to_fill(plan, submit):
                try:
                    await fill(page, field)
                except ApplyFailed:
                    raise
                except Exception as exc:
                    await page.screenshot(path=str(shot), full_page=True)
                    raise ApplyFailed(f"Could not fill “{field['label']}”") from exc
            await page.wait_for_timeout(500)
            result["filled"] = True
            if not submit:
                await page.screenshot(path=str(shot), full_page=True)
                return result
            button = page.get_by_role("button", name=re.compile(r"submit", re.I)).last
            if not await button.count():
                button = page.locator("[type=submit]").last
            if not await button.count():
                await page.screenshot(path=str(shot), full_page=True)
                raise ApplyFailed("Could not find the submit button")
            await button.click()
            for _ in range(40):  # up to 20 seconds for a confirmation
                await page.wait_for_timeout(500)
                body = await page.locator("body").inner_text()
                if _CONFIRMED.search(body) or re.search(r"confirmation|thanks|thank-you", page.url, re.I):
                    result["submitted"] = True
                    break
                if await page.locator(_CAPTCHA).first.is_visible():
                    await page.screenshot(path=str(shot), full_page=True)
                    raise ApplyFailed("The site showed a CAPTCHA, which is yours to solve")
            await page.screenshot(path=str(shot), full_page=True)
            if not result["submitted"]:
                raise ApplyFailed("No confirmation appeared after pressing submit. Check the employer page "
                                  "before assuming anything was sent")
            return result
        finally:
            await browser.close()


# ---------- API ----------

class ApplyRequest(BaseModel):
    answers: dict[str, str] = {}
    confirm: bool = False


def _public(plan: list[dict[str, Any]] | None, dry_run: bool = False) -> list[dict[str, Any]]:
    """The plan as shown to me and logged. In a dry run a file is "held": known, but not attached."""
    out = []
    for f in plan or []:
        value = Path(f["value"]).name if f["type"] == "file" and f["value"] else f["value"]
        label = f["label"] or "Attachment"
        if f["type"] == "file":
            label = "Resume/CV" if _FILE_RESUME.search(norm(label)) else "Cover letter" if "cover" in norm(label) else label
        out.append({"label": label, "type": f["type"], "required": bool(f["required"]),
                    "options": f.get("options") or [], "value": value, "source": f["source"],
                    "status": "held" if dry_run and f["type"] == "file" and f["status"] == "ok" else f["status"]})
    return out


def _log(job_id: int, started: str, outcome: str, reason: str | None, fields: list, shot: Path | None) -> int:
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO applications(job_id, started, finished, outcome, reason, fields_json, screenshot) "
            "VALUES (?,?,?,?,?,?,?)",
            (job_id, started, db.now(), outcome, reason, json.dumps(fields),
             shot.name if shot and shot.is_file() else None))
        return cur.lastrowid


@router.post("/jobs/{job_id}/apply")
async def apply(job_id: int, body: ApplyRequest) -> dict[str, Any]:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "That job is no longer here.")
    job = dict(row)
    open_url = job["url_direct"] or job["url"]
    target = supported(job)
    if not target:
        return {"outcome": "unsupported", "open_url": open_url,
                "reason": "One-click apply only works on Greenhouse, Lever and Ashby forms."}
    if _lock.locked():
        raise HTTPException(409, "Another application is in progress. One at a time.")
    settings = db.get_settings()["apply"]
    dry_run = bool(settings["dry_run"])
    if body.answers:
        # A cover letter belongs to this job, not to the bank (it would follow me to other companies).
        letters = {q: a for q, a in body.answers.items() if _COVER.search(norm(q)) and (a or "").strip()}
        if letters:
            job["cover_letter"] = next(iter(letters.values())).strip()
            with db.connect() as conn:
                conn.execute("UPDATE jobs SET cover_letter = ? WHERE id = ?", (job["cover_letter"], job_id))
        named = keep_referrer(job, body.answers)
        bank_save({q: a for q, a in body.answers.items()
                   if q not in letters and q not in named and not _COVER.search(norm(q))})
    new_answers = bool(body.answers)
    go = body.confirm or (settings["skip_review"] and not new_answers)
    started = db.now()
    shot = db.DATA_DIR / "applications" / (f"{job_id}-dryrun.png" if dry_run or not go else f"{job_id}.png")
    if not go:
        shot = db.DATA_DIR / "applications" / f"{job_id}-review.png"
    plan: list[dict[str, Any]] | None = None
    extra = job_extra(job)

    def decide(fields):
        nonlocal plan
        plan = plan_form(fields, extra)
        return plan

    async with _lock:
        try:
            result = await drive(target[1], decide, submit=go and not dry_run, shot=shot)
        except ApplyFailed as exc:
            log_id = _log(job_id, started, "failed", str(exc), _public(plan, dry_run), shot)
            return {"outcome": "failed", "reason": str(exc), "open_url": open_url, "fields": _public(plan, dry_run),
                    "application_id": log_id, "screenshot": shot.is_file()}
        except Exception as exc:  # never leave me unsure: report, do not mark applied
            reason = f"Unexpected error ({type(exc).__name__})"
            log_id = _log(job_id, started, "failed", reason, _public(plan, dry_run), shot)
            return {"outcome": "failed", "reason": reason, "open_url": open_url, "fields": _public(plan, dry_run),
                    "application_id": log_id, "screenshot": shot.is_file()}

    fields = _public(result["fields"], dry_run)
    questions = [f for f in fields if f["status"] == "ask"]
    if questions:
        _log(job_id, started, "needs_answers", f"{len(questions)} required question(s) had no answer", fields, None)
        return {"outcome": "needs_answers", "questions": questions, "fields": fields, "ats": target[0]}
    if not go:
        return {"outcome": "review", "fields": fields, "dry_run": dry_run, "ats": target[0]}
    if dry_run:
        log_id = _log(job_id, started, "dry_run", "Dry run: form filled, no file attached, submit not pressed", fields, shot)
        return {"outcome": "dry_run", "fields": fields, "application_id": log_id, "screenshot": True,
                "open_url": open_url}
    log_id = _log(job_id, started, "submitted", None, fields, shot)
    from . import events
    resume = events.resume_version(job.get("resume_choice") or "")
    with db.connect() as conn:
        before = conn.execute("SELECT status, score FROM jobs WHERE id = ?", (job_id,)).fetchone()
        conn.execute(
            "UPDATE jobs SET status = 'applied', status_updated = ?, applied_at = COALESCE(applied_at, ?) "
            "WHERE id = ?", (db.now(), db.now(), job_id))
        if before:
            events.record(conn, job_id, before["status"], "applied", "auto-apply", resume, before["score"])
    return {"outcome": "submitted", "fields": fields, "application_id": log_id, "screenshot": True}


@router.get("/applications")
def applications(limit: int = 50) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT a.*, j.title, j.company FROM applications a LEFT JOIN jobs j ON j.id = a.job_id "
            "ORDER BY a.id DESC LIMIT ?", (min(limit, 200),)).fetchall()
    return [{**dict(r), "fields": json.loads(r["fields_json"] or "[]"), "fields_json": None} for r in rows]


@router.get("/applications/{application_id}/screenshot")
def screenshot(application_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT screenshot FROM applications WHERE id = ?", (application_id,)).fetchone()
    if not row or not row["screenshot"]:
        raise HTTPException(404, "No screenshot for that application")
    path = db.DATA_DIR / "applications" / Path(row["screenshot"]).name
    if not path.is_file():
        raise HTTPException(404, "Screenshot file is missing")
    return FileResponse(path, media_type="image/png")


class ProfileBody(BaseModel):
    profile: dict[str, str]


@router.get("/profile")
def profile_get() -> dict[str, Any]:
    path = resume_path()
    profile, resume = get_profile(), db.kv_get("resume") or {}
    found = facts.education_from(resume.get("text") or "")
    return {"profile": profile, "resume_file": path.name if path else None,
            "question_bank": db.kv_get("question_bank") or [],
            "check": facts.check(profile, resume.get("years")),
            # read from my resume, offered as one click: never filled in by itself
            "suggestions": {k: v for k, v in found.items() if not profile.get(k)}}


@router.post("/profile/check")
def profile_check(body: ProfileBody) -> dict[str, Any]:
    """Hints while I type. Nothing is stored."""
    typed = facts.clean({k: str(v) for k, v in body.profile.items() if k in PROFILE_DEFAULTS})
    return facts.check({**PROFILE_DEFAULTS, **typed}, (db.kv_get("resume") or {}).get("years"))


@router.put("/profile")
def profile_put(body: ProfileBody) -> dict[str, Any]:
    stored = db.kv_get("profile") or {}
    pay_before = facts.my_pay()
    stored.update(facts.clean({k: str(v) for k, v in body.profile.items() if k in PROFILE_DEFAULTS}))
    db.kv_set("profile", stored)
    if facts.my_pay() != pay_before:  # the score compares a posting's pay with mine
        from . import matching
        matching.recompute_all()
    return profile_get()


class BankBody(BaseModel):
    question_bank: list[dict[str, str]]


@router.put("/question-bank")
def bank_put(body: BankBody) -> dict[str, Any]:
    clean = [{"q": e.get("q", "").strip(), "a": e.get("a", "").strip()}
             for e in body.question_bank if e.get("q", "").strip() and e.get("a", "").strip()]
    db.kv_set("question_bank", clean)
    return profile_get()
