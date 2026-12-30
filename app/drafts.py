"""Per-job help for applying: what to stress, a cover letter, answer and referral drafts.

No model needed: every draft is put together from facts already in the app (my resume, my
details, the job posting) and never adds a claim of its own. A line in [brackets] is for me to
fill in, and a cover letter that still has one is never sent by one-click apply. When a local
model is switched on (Ollama, Settings screen), a draft can be rewritten by it under the same rule.
"""
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import apply as apply_mod
from . import db, versions
from . import resume as resume_mod
from .skills import extract_skills, implied, mentions

router = APIRouter(prefix="/api")
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests swap in a fake Ollama

_BULLET = re.compile("[\u2022\u25cf\u25aa\u25e6\u2023\u2219\x7f\uf0b7\uf0a7\u27a2\u2713\u2714]")
_SECTION = re.compile(r"^(summary|profile|objective|(?:work |professional )?experience|employment|projects?|"
                      r"(?:technical )?skills|education|certifications?|achievements|awards|publications|"
                      r"languages|interests|hobbies)\b", re.I)
_SKIP_SECTIONS = ("skill", "education", "certification", "language", "interest", "hobb")
_DATES = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}\b"
                    r"|\b\d{4}\s*[-\u2013]\s*(?:\d{4}|present)\b|\s[-\u2013]\s*present\b", re.I)
_IRREGULAR = {"built", "led", "made", "wrote", "ran", "drove", "took", "set", "cut", "won", "grew", "began",
              "brought", "chose", "did", "kept", "found", "gave", "got", "held", "laid", "left", "lent", "lost",
              "meant", "met", "paid", "put", "read", "rode", "saw", "sent", "shot", "showed", "sold", "spent",
              "stood", "taught", "thought", "told", "understood", "shipped", "rebuilt", "overhauled"}
_STOP = {"and", "or", "the", "a", "an", "of", "for", "with", "to", "in", "on", "at", "senior", "junior", "sr", "jr",
         "i", "ii", "iii", "iv", "remote", "hybrid", "engineer", "developer", "india"}
LINKEDIN_NOTE_MAX = 300  # a LinkedIn connection note


# ---------- my resume, read once per draft ----------

def resume_text(choice: str = "") -> str:
    """Text of the chosen resume version, else of the main resume (read from its file if needed)."""
    version = versions.get(choice) if choice else None
    if version:
        return version.get("text") or ""
    data = db.kv_get("resume") or {}
    if data.get("text"):
        return data["text"]
    path = apply_mod.resume_path()
    if not path:
        return ""
    try:  # uploaded before the text was kept
        return resume_mod.extract_text(path.name, path.read_bytes())
    except Exception:
        return ""


def _clean_context(line: str) -> str:
    line = _DATES.sub(" ", line.split(" | ")[0])
    line = re.split(r"\s+-\s+\(", line)[0]
    return " ".join(line.split()).strip(" -\u2013\u2014,")


def bullets(text: str) -> list[dict[str, str]]:
    """Achievement lines of a resume, wrapped lines joined, each with the project it sits under.

    Handles both layouts pypdf produces: one bullet per line (glyph read as DEL or a private-use
    character) and many bullets on one line separated by the glyph.
    """
    text = _BULLET.sub("\n\u2022 ", text or "")
    out: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    context, stack, section = "", "", ""
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if line.startswith("\u2022"):
            body = line.lstrip("\u2022 ").strip()
            current = {"text": body, "context": context, "stack": stack, "section": section} if body else None
            if current:
                out.append(current)
            continue
        is_section = bool(_SECTION.match(line)) and len(line.split()) <= 4
        heading_like = is_section or " | " in line or line.isupper()
        ended = current is not None and current["text"].endswith((".", "!", "?"))
        if current and not heading_like and (not ended or line[:1].islower()):
            current["text"] += " " + line
            continue
        current = None
        if is_section:
            section, context, stack = line.lower(), "", ""
        else:
            context, stack = _clean_context(line) or context, line
    keep = []
    for b in out:
        words = b["text"].split()
        if len(words) < 6 or any(s in b["section"] for s in _SKIP_SECTIONS):
            continue
        keep.append({"text": b["text"].rstrip(" ."), "context": b["context"], "stack": b["stack"]})
    return keep


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9+#.]*", text.lower()) if w not in _STOP and len(w) > 2}


def job_skills(job: dict[str, Any]) -> list[str]:
    """The job's skills, most-mentioned first (the posting's own emphasis)."""
    names = list(dict.fromkeys([*json.loads(job.get("matched") or "[]"), *json.loads(job.get("missing") or "[]")]))
    counts = mentions(f"{job.get('title', '')} {job.get('description', '')}", names)
    return sorted(names, key=lambda n: (-counts.get(n, 0), names.index(n)))


def ranked_bullets(job: dict[str, Any], text: str, limit: int = 4) -> list[dict[str, Any]]:
    """My resume lines that speak most to this job: its skills (weighted by mentions), then its title."""
    asks = job_skills(job)
    weight = {s: 1 + 0.5 * min(c, 4) for s, c in
              mentions(f"{job.get('title', '')} {job.get('description', '')}", asks).items()}
    title_words = _words(job.get("title", ""))
    scored = []
    for i, b in enumerate(bullets(text)):
        found = {s.lower() for s in extract_skills(f"{b['text']} {b['stack']}")}
        hits = [s for s in asks if s.lower() in found]
        score = sum(weight.get(s, 1) for s in hits) + 0.3 * len(title_words & _words(b["text"]))
        scored.append((score, i, {**b, "skills": hits}))
    picked = [b for score, _, b in sorted(scored, key=lambda x: (-x[0], x[1])) if score > 0][:limit]
    if not picked:  # nothing overlaps: the first lines are usually the latest work
        picked = [b for _, _, b in scored[:limit]]
    return [{k: b[k] for k in ("text", "context", "skills")} for b in picked]


def first_person(line: str) -> str:
    """'Built a ticket desk' -> 'built a ticket desk', to follow 'I'. Other lines are kept as written."""
    line = line.strip().rstrip(".")
    first = line.split(" ", 1)[0]
    if first.lower().endswith("ed") or first.lower() in _IRREGULAR:
        return first.lower() + line[len(first):]
    return line[:1].lower() + line[1:] if line[:1].isupper() and not line[1:2].isupper() else line


_AN_ACRONYM = set("AEFHILMNORSX")  # letters whose names start with a vowel sound: an SDE, an ML engineer


def _a(phrase: str) -> str:
    """'Associate engineer' -> 'an Associate engineer'; 'QA engineer' -> 'a QA engineer'."""
    word = phrase.split(" ", 1)[0] if phrase else ""
    if not word:
        return phrase
    if len(word) > 1 and word.isupper():
        an = word[0] in _AN_ACRONYM
    else:
        low = word.lower()
        an = (low[0] in "aeiou" and not low.startswith(("uni", "use", "usu", "eu", "one"))) \
            or low.startswith(("hour", "honest", "heir"))
    return ("an " if an else "a ") + phrase


def _the_role(job: dict[str, Any]) -> str:
    """'Software Engineer' -> 'Software Engineer role', without doubling 'role'."""
    title = (job.get("title") or "").strip()
    if not title:
        return "role"
    return title if title.lower().endswith("role") else f"{title} role"


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _years(value: Any) -> str:
    try:
        years = float(value)
    except (TypeError, ValueError):
        return ""
    if years <= 0:
        return ""
    whole = int(years)
    return f"{whole}+ years" if years - whole >= 0.25 else f"{whole} year{'s' if whole != 1 else ''}"


def me() -> dict[str, str]:
    """What the drafts say about me: my details first, then the resume."""
    profile = apply_mod.get_profile()
    resume = db.kv_get("resume") or {}
    full = profile.get("full_name") or resume.get("name") or ""
    return {
        "name": full, "first": full.split(" ")[0] if full else "",
        "title": profile.get("current_title") or "software engineer",
        "company": profile.get("current_company") or "",
        "years": _years(profile.get("years_experience") or resume.get("years")),
        "college": profile.get("college") or "",
        "linkedin": profile.get("linkedin") or "",
        "email": profile.get("email") or resume.get("email") or "",
        "notice": profile.get("notice_period") or "",
        "expected": profile.get("expected_ctc") or "",
        "current_ctc": profile.get("current_ctc") or "",
    }


def _mine(job: dict[str, Any]) -> list[str]:
    """The job's skills that I have, most-mentioned first."""
    matched = {s.lower() for s in json.loads(job.get("matched") or "[]")}
    return [s for s in job_skills(job) if s.lower() in matched]


# ---------- what to stress ----------

def tailor(job: dict[str, Any], text: str) -> dict[str, Any]:
    asks = job_skills(job)
    mine = _mine(job)
    missing = [s for s in asks if s not in mine]
    who = me()
    lead = mine[:3]
    summary = ""
    if lead:
        years = f" with {who['years']}" if who["years"] else ""
        summary = f"{_role(job)}{years} building {_join(lead)} systems in production."
    return {
        "lead_with": mine, "add_if_true": missing, "covers": len(mine), "of": len(asks),
        "stories": ranked_bullets(job, text), "summary": summary,
    }


def _role(job: dict[str, Any]) -> str:
    """'Backend Developer (Python)' -> 'Backend developer'. Drops levels and brackets."""
    title = re.sub(r"\(.*?\)|\[.*?\]", " ", job.get("title") or "")
    title = re.split(r"\s[-\u2013\u2014|,/]\s|\s@\s", title)[0]
    words = [w for w in title.split() if w.lower().strip(".") not in
             {"senior", "sr", "junior", "jr", "lead", "staff", "principal", "i", "ii", "iii", "iv", "remote"}]
    role = " ".join(words).strip() or "Software engineer"
    return role[:1].upper() + role[1:].lower() if not any(c.isupper() for c in role[1:3]) else role


# ---------- cover letter and answers ----------

def cover_letter(job: dict[str, Any], text: str) -> str:
    who = me()
    company = company_name(job) or "your team"
    mine = _mine(job)
    stories = ranked_bullets(job, text, 2)
    at = f" at {who['company']}" if who["company"] else ""
    years = f" with {who['years']} of experience" if who["years"] else ""
    building = f", working with {_join(mine[:3])}" if mine else ""
    parts = [f"Dear {company} hiring team,",
             f"I'm applying for the {_the_role(job)}. I'm {_a(who['title'])}{at}{years}{building}."]
    if stories:
        lines = [f"Recently I {first_person(stories[0]['text'])}."]
        if len(stories) > 1:
            lines.append(f"I also {first_person(stories[1]['text'])}.")
        parts.append(" ".join(lines))
    focus = mine[:2]  # only skills I have: "the work I want to keep doing"
    if focus:
        parts.append(f"This role's focus on {_join(focus)} is the work I want to keep doing, "
                     f"and I'd be glad to bring it to {company}.")
    parts.append(f"[One line on why {company} in particular: a product you use, a recent launch, "
                 f"or something from their engineering blog.]")
    parts.append("Thank you for your time. I'd welcome the chance to talk.")
    parts.append(f"Best regards,\n{who['name']}" if who["name"] else "Best regards,")
    return "\n\n".join(parts)


def answers(job: dict[str, Any], text: str) -> list[dict[str, str]]:
    """Drafts for the free-text questions most forms ask. Copy, then make them mine."""
    who = me()
    company = company_name(job) or "the company"
    mine = _mine(job)
    stories = ranked_bullets(job, text, 3)
    at = f" at {who['company']}" if who["company"] else ""
    years = f" with {who['years']} of experience" if who["years"] else ""
    out = []
    focus = _join(mine[:2]) or "this kind of work"
    out.append({"key": "why_company", "question": f"Why do you want to work at {company}?",
                "answer": f"The {_the_role(job)} lines up with the work I enjoy most, especially {focus}. "
                          f"[Add one specific reason for {company}: their product, users, a recent launch or "
                          f"their engineering culture.] I want a team where I can own features end to end, "
                          f"and this role looks like that."})
    if mine or stories:
        fit = [f"I'm {_a(who['title'])}{at}{years}" + (f", working day to day with {_join(mine[:4])}." if mine else ".")]
        if stories:
            fit.append(f"For example, I {first_person(stories[0]['text'])}.")
        if len(stories) > 1:
            fit.append(f"I also {first_person(stories[1]['text'])}.")
        out.append({"key": "fit", "question": "Why are you a good fit for this role?", "answer": " ".join(fit)})
    about = [f"I'm {_a(who['title'])}{at}{years}."]
    if stories:
        about.append(f"Most recently I {first_person(stories[0]['text'])}.")
    about.append(f"I'm looking for a {_role(job).lower()} role where I can keep building"
                 + (f" with {_join(mine[:2])}." if mine else " reliable products."))
    out.append({"key": "about", "question": "Tell us about yourself.", "answer": " ".join(about)})
    if stories:
        top = stories[0]
        where = f"On {top['context']}, I" if top["context"] else "I"
        extra = [s for s in bullets(text) if s["context"] == top["context"] and s["text"] != top["text"]][:1]
        story = f"{where} {first_person(top['text'])}."
        if extra:
            story += f" I also {first_person(extra[0]['text'])}."
        story += " [Add the result: what changed for users or the team, with a number if you have one.]"
        out.append({"key": "project", "question": "Describe a project you're proud of.", "answer": story})
    facts = [f"Notice period: {who['notice']}" if who["notice"] else "",
             f"Current CTC: {who['current_ctc']}" if who["current_ctc"] else "",
             f"Expected CTC: {who['expected']}" if who["expected"] else ""]
    if any(facts):
        out.append({"key": "facts", "question": "Notice period and pay (from My details)",
                    "answer": "\n".join(f for f in facts if f)})
    return out


# ---------- referral messages ----------

RELATIONS = ("friend", "colleague", "alumni", "recruiter", "cold")


def company_name(job: dict[str, Any]) -> str:
    """The name people use. 'Berry | MedVirtual | AI' is Berry; a career page's 'orioninnovation' is
    spelled the way its own text spells it."""
    name = re.split(r"\s+[|\u2022]\s+", (job.get("company") or "").strip())[0].strip()
    if not re.fullmatch(r"[a-z0-9]+", name):
        return name
    for m in re.finditer(r"[A-Z][\w&.-]*(?:[ ][A-Z][\w&.-]*){0,4}", job.get("description") or ""):
        words = m.group(0).split()
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                if re.sub(r"[\W_]", "", "".join(words[i:j])).lower() == name:
                    return " ".join(words[i:j]).rstrip(".-&")
    return name[:1].upper() + name[1:]


def referral_message(job: dict[str, Any], name: str = "", relation: str = "cold") -> dict[str, str]:
    """A connection note (fits LinkedIn's 300 characters) and a longer message, for one person."""
    who = me()
    relation = relation if relation in RELATIONS else "cold"
    first = (name or "").split(" ")[0] or "there"
    company = company_name(job) or "your company"
    title = job.get("title") or "open role"
    mine = _mine(job)[:2]
    stack = f", {'/'.join(mine)}" if mine else ""
    years = who["years"]
    alum = f"fellow {who['college']} alum" if who["college"] else "fellow alum"
    applied = job.get("status") in ("applied", "interview", "offer")
    pitch = f" ({years}{stack})" if years else (f" ({'/'.join(mine)})" if mine else "")

    if relation == "friend":
        notes = [f"Hi {first}! I'm applying for the {title} role at {company}. Would you be open to referring me? "
                 f"I can send my resume and a short blurb. Thanks!"]
        opening = "Hope you're doing well!"
    elif relation == "colleague":
        notes = [f"Hi {first}, hope all is well at {company}! I'm applying for the {title} role there{pitch}. "
                 f"Would you be open to referring me? Happy to send my resume. Thanks!"]
        opening = f"Hope things are going well at {company}!"
    elif relation == "alumni":
        notes = [f"Hi {first}, {alum} here. I'm applying for {title} at {company}{pitch}. "
                 f"Would you be open to a referral? Happy to share my resume. Thank you!"]
        opening = f"I'm a {alum} and saw you're at {company}."
    elif relation == "recruiter":
        notes = [f"Hi {first}, {'I applied' if applied else 'I am applying'} for the {title} role at {company}{pitch}. "
                 f"Could you take a look at my profile? Thank you!"]
        opening = "I hope your week is going well."
    else:
        notes = [f"Hi {first}, I'm {_a(who['title'])}{pitch} applying for {title} at {company}. "
                 f"Would you be open to referring me, or pointing me to the right person? Thank you!"]
        opening = f"I came across your profile while looking into {company}'s team."
    # Shorter fallbacks when names and titles are long.
    notes.append(f"Hi {first}, I'm applying for {title} at {company}. Would you be open to referring me? Thank you!")
    notes.append(f"Hi {first}, would you be open to referring me for a role at {company}? Thank you!")
    note = next((n for n in notes if len(n) <= LINKEDIN_NOTE_MAX), notes[-1][:LINKEDIN_NOTE_MAX])

    link = job.get("url_direct") or job.get("url") or ""
    stories = ranked_bullets(job, resume_text(), 1)
    about = f"A bit about me: I'm {_a(who['title'])}" + (f" at {who['company']}" if who["company"] else "")
    about += f" with {years} of experience" if years else ""
    about += f", working with {_join(_mine(job)[:3])}." if _mine(job) else "."
    if stories:
        about += f" Recently I {first_person(stories[0]['text'])}."
    ask = ("Would you be comfortable referring me? I can send my resume and a short note you can forward, "
           "whichever is easiest. If you'd rather not, no problem at all, and thanks for reading.")
    if relation == "recruiter":
        ask = (f"Could you {'take a look at my application' if applied else 'tell me if my background fits'}, "
               "or tell me who the right person is? Thank you for your time.")
    sign = f"Thanks,\n{who['first']}" if who["first"] else "Thanks"
    doing = "I applied" if applied else "I'm applying"
    body = [f"Hi {first},", opening + f" {doing} for the {title} role at {company}" + (f" ({link})." if link else "."),
            about, ask, sign]
    return {"note": note, "message": "\n\n".join(body)}


# ---------- after applying: a nudge, a thank-you ----------

def _nice_date(stamp: str | None) -> str:
    """'2026-12-05T...' -> '5 December'. '' when there is no date."""
    try:
        d = datetime.strptime((stamp or "")[:10], "%Y-%m-%d")
    except ValueError:
        return ""
    return f"{d.day} {d.strftime('%B')}"


def _first_name(who: str) -> str:
    """'Priya Nair, Engineering Manager' -> 'Priya'. 'HR team' and the like stay 'there'."""
    word = re.split(r"[\s,(/]", (who or "").strip())[0]
    return word if re.fullmatch(r"[A-Z][a-z]{1,20}", word) and word.lower() not in _NOT_NAMES else "there"


_NOT_NAMES = {"hr", "the", "hiring", "engineering", "team", "recruiter", "manager", "panel", "someone", "tech",
              "technical", "founder", "lead"}


def follow_up_message(job: dict[str, Any], name: str = "") -> dict[str, str]:
    """A short, polite nudge a week or more after applying."""
    who = me()
    company, role = company_name(job) or "your company", _the_role(job)
    first, on = _first_name(name), _nice_date(job.get("applied_at"))
    applied = f"I applied for the {role} at {company}" + (f" on {on}" if on else "")
    mine = _mine(job)[:3]
    fit = ""
    if mine:
        years = f"{who['years']} of " if who["years"] else ""
        fit = f" My {years}experience with {_join(mine)} lines up well with what you're looking for."
    note = f"Hi {first}, {applied} and wanted to check if there's any update. I'm still very interested. Thank you!"
    if len(note) > LINKEDIN_NOTE_MAX:
        note = f"Hi {first}, I applied for a role at {company} and wanted to check if there's any update. Thank you!"
    body = [f"Hi {first},",
            f"{applied} and wanted to check whether there's an update. I'm still very interested.{fit}",
            "If it helps, I'm happy to share more detail on my work or find a time to talk.",
            f"Thank you,\n{who['name']}" if who["name"] else "Thank you"]
    return {"subject": f"Following up: {job.get('title') or 'my application'}", "note": note[:LINKEDIN_NOTE_MAX],
            "message": "\n\n".join(body)}


def thank_you_message(job: dict[str, Any], round_: dict[str, Any] | None = None) -> dict[str, str]:
    """For the same day as an interview. The one line that makes it personal is mine to write."""
    who, r = me(), round_ or {}
    company, role = company_name(job) or "your company", _the_role(job)
    first = _first_name(r.get("with_whom") or "")
    at, day = r.get("at") or "", datetime.now().strftime("%Y-%m-%d")
    when = " today" if at[:10] == day else f" on {_nice_date(at)}" if _nice_date(at) else ""
    mine = _mine(job)[:2]
    keen = f"Our conversation made me even keener on the {role}" + (f", especially the work with {_join(mine)}." if mine else ".")
    note = f"Hi {first}, thank you for your time{when}. I enjoyed our conversation and I'm keen on the role at {company}."
    body = [f"Hi {first},", f"Thank you for your time{when}. {keen}",
            "[One thing you discussed: a problem they described and how you'd approach it, or an answer you want to improve.]",
            "Please tell me if anything else would help. I look forward to hearing about next steps.",
            f"Best regards,\n{who['name']}" if who["name"] else "Best regards"]
    return {"subject": f"Thank you: {job.get('title') or 'our conversation'}", "note": note[:LINKEDIN_NOTE_MAX],
            "message": "\n\n".join(body)}


# ---------- optional local model ----------

def llm_settings() -> dict[str, Any]:
    llm = db.get_settings().get("llm") or {}
    url = (llm.get("url") or "").strip().rstrip("/")
    if not url:  # Ollama on this computer; inside Docker the host is host.docker.internal
        url = "http://host.docker.internal:11434" if Path("/.dockerenv").exists() else "http://localhost:11434"
    return {"enabled": bool(llm.get("enabled")), "url": url, "model": (llm.get("model") or "llama3.2:3b").strip()}


_KINDS = {"cover_letter": ("cover letter", 260), "answer": ("answer to an application question", 150),
          "referral": ("message asking for a referral", 140)}
_BRACKET = re.compile(r"\[[^\]\n]{3,}\]")
_GREETING = re.compile(r"(?:dear|hi|hello)\b.{0,80},$", re.I)
_SIGN_OFF = re.compile(r"(?:best|kind|warm)? ?(?:regards|thanks|thank you|sincerely)\b[,!]?(?:\n.*)?$", re.I)


def _split(text: str) -> tuple[str, str, str, list[str]]:
    """(greeting, body, sign-off, [bracketed] lines). Only the body goes to the model."""
    parts = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    head = parts.pop(0) if len(parts) > 1 and _GREETING.fullmatch(parts[0]) else ""
    tail = parts.pop() if len(parts) > 1 and _SIGN_OFF.fullmatch(parts[-1]) else ""
    body = "\n\n".join(parts)
    brackets = _BRACKET.findall(body)
    body = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]{2,}", " ", _BRACKET.sub("", body))).strip()
    return head, body, tail, brackets


def _tidy(out: str) -> str:
    """Drop what small models wrap around an answer: a lead-in line, quotes, a second greeting."""
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
    out = re.sub(r"^(?:sure|certainly|of course|okay|here(?:'s| is| are))[^\n]*:\s*\n+", "", out, flags=re.I)
    out = re.sub(r"^```\w*\n|\n```$", "", out).strip()
    if len(out) > 2 and out[0] in "\"\u201c" and out[-1] in "\"\u201d":
        out = out[1:-1].strip()
    parts = [p.strip() for p in re.split(r"\n\s*\n", out) if p.strip()]
    if len(parts) > 1 and _GREETING.fullmatch(parts[0]):
        parts.pop(0)
    if len(parts) > 1 and _SIGN_OFF.fullmatch(parts[-1]):
        parts.pop()
    return "\n\n".join(parts).replace("**", "")


def check_rewrite(out: str, draft: str, resume: str, job: dict[str, Any]) -> list[str]:
    """Claims the rewrite makes that neither my draft nor my resume backs. A small model does invent."""
    warnings = []
    known = f"{draft}\n{resume}\n{job.get('title', '')}\n{job.get('company', '')}"
    numbers = lambda s: set(re.findall(r"\d+(?:[.,]\d+)*", s))  # noqa: E731
    new_numbers = sorted(numbers(out) - numbers(known))
    if new_numbers:
        warnings.append(f"Numbers that are not in your draft or resume: {', '.join(new_numbers)}")
    # A capitalised word inside a sentence is a name: a project or employer I never mentioned.
    seen = {w.lower() for w in re.findall(r"[A-Za-z]+", known)}
    names = [w for w in dict.fromkeys(re.findall(r"(?<=[a-z,;] )[A-Z][a-z]{2,}\b", out)) if w.lower() not in seen]
    mine = {s.lower() for s in (db.kv_get("resume") or {}).get("skills") or []}
    backed = {s.lower() for s in extract_skills(known)} | mine | {s.lower() for s in implied(list(mine))}
    new_skills = [s for s in extract_skills(out) if s.lower() not in backed]
    if new_skills:
        warnings.append(f"Skills your resume does not name: {', '.join(new_skills)}")
    names = [n for n in names if not any(n in s for s in new_skills)]
    if names:
        warnings.append(f"Names that are not in your draft or resume: {', '.join(names)}")
    return warnings


async def polish(job: dict[str, Any], kind: str, text: str) -> dict[str, Any]:
    """The draft's body rewritten by the local model. Greeting, sign-off and [brackets] never go
    near it: they are put back as they were, so a name or a line for me to fill in cannot get lost.
    My resume stays out of the prompt on purpose: small models pad the text with it and mix up which
    project used what. The draft already holds the facts that fit this job."""
    llm = llm_settings()
    label, words = _KINDS.get(kind, _KINDS["answer"])
    head, body, tail, brackets = _split(text)
    resume = resume_text(job.get("resume_choice") or "")
    if not body:
        raise HTTPException(422, "There is nothing to rewrite yet.")
    prompt = (
        f"Below is the body of a {label}, written by someone applying for {job.get('title') or 'a job'} at "
        f"{job.get('company') or 'a company'}. Edit it so it reads smoothly and sounds like a person. Rules:\n"
        f"- Keep every fact: employer, years, tools, projects, results. Keep which project used which tool.\n"
        f"- Add no new facts, numbers, tools, employers or achievements.\n"
        f"- Keep the first person and the order of the paragraphs. Short, plain sentences.\n"
        f"- No cliches, no flattery, no exclamation marks.\n"
        f"- At most {words} words. No greeting and no sign-off.\n"
        f"Reply with the edited body only.\n\nTHE BODY:\n{body}")
    try:
        async with httpx.AsyncClient(transport=TRANSPORT, timeout=180) as client:
            r = await client.post(f"{llm['url']}/api/generate", json={
                "model": llm["model"], "prompt": prompt, "stream": False,
                "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 700}})
            r.raise_for_status()
            out = _tidy(r.json().get("response") or "")
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"The local model answered {exc.response.status_code}. "
                                 f"Is the model '{llm['model']}' pulled?") from None
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Could not reach the local model at {llm['url']} ({type(exc).__name__}). "
                                 f"Is Ollama running?") from None
    if not out:
        raise HTTPException(502, "The local model sent back nothing.")
    # A letter keeps its open line as a paragraph before the closing one; an answer gets it at the end.
    parts = out.split("\n\n")
    if brackets and (head or tail) and len(parts) > 1:
        parts[-1:-1] = brackets
    elif brackets:
        parts[-1] += " " + " ".join(brackets)
    return {"text": "\n\n".join(p for p in (head, *parts, tail) if p),
            "warnings": check_rewrite(out, body, resume, job)}


# ---------- routes ----------

def _load_job(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "That job is no longer here.")
    return dict(row)


@router.get("/jobs/{job_id}/drafts")
def job_drafts(job_id: int) -> dict[str, Any]:
    job = _load_job(job_id)
    text = resume_text(job.get("resume_choice") or "")
    return {
        "tailor": tailor(job, text),
        "cover_letter": {"saved": job.get("cover_letter") or "", "draft": cover_letter(job, text)},
        "answers": answers(job, text),
        "resumes": versions.fit(job_skills(job)),
        "resume_choice": job.get("resume_choice") or "",
        "has_resume": bool(text),
        "llm": llm_settings()["enabled"],
    }


class PolishBody(BaseModel):
    job_id: int
    kind: str = Field("answer", max_length=20)
    text: str = Field(min_length=1, max_length=8000)


@router.post("/drafts/polish")
async def polish_draft(body: PolishBody) -> dict[str, Any]:
    if not llm_settings()["enabled"]:
        raise HTTPException(409, "Switch on the local model under Settings, Automation first.")
    job = _load_job(body.job_id)
    return await polish(job, body.kind, body.text)


@router.get("/jobs/{job_id}/message")
def after_applying(job_id: int, kind: str = "follow_up", round_id: int | None = None, name: str = "") -> dict[str, Any]:
    """A follow-up or thank-you draft for this job, ready to edit and copy."""
    job = _load_job(job_id)
    if kind == "thank_you":
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM interviews WHERE job_id = ? AND (? IS NULL OR id = ?) "
                               "ORDER BY at IS NULL, at DESC LIMIT 1", (job_id, round_id, round_id)).fetchone()
        got = thank_you_message(job, dict(row) if row else None)
    elif kind == "follow_up":
        got = follow_up_message(job, name)
    else:
        raise HTTPException(422, "Kind must be follow_up or thank_you.")
    return {**got, "kind": kind}


def has_placeholder(text: str) -> bool:
    """A [bracketed] line left to fill in: never send such a letter."""
    return bool(re.search(r"\[[^\]\n]{3,}\]", text or ""))


def implied_skills() -> list[str]:
    return implied((db.kv_get("resume") or {}).get("skills") or [])
