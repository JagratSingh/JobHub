"""Resume text extraction and parsing into skills, target roles and years."""
import io
import re
from datetime import date
from typing import Any

from .matching import derive_keywords
from .skills import extract_skills


class ResumeError(ValueError):
    """Shown to the user as-is."""


def _reflow(text: str) -> str:
    """Some PDFs come out one word per line with ' ' lines between. Rebuild real lines."""
    lines = text.split("\n")
    if len(lines) < 40 or sum(1 for ln in lines if ln.strip() == "") / len(lines) < 0.3:
        return text
    out: list[str] = []
    blanks = 0
    for ln in lines:
        if ln.strip() == "":
            blanks += 1
            continue
        if out and blanks >= 2:
            out.append("\n")
        elif out and blanks == 1:
            out.append(" ")
        out.append(ln.strip())
        blanks = 0
    return "".join(out)


def extract_text(filename: str, data: bytes) -> str:
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    try:
        if ext == "pdf":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
            text = _reflow(text)
            if len(text.strip()) < 80:
                raise ResumeError(
                    "No text found in this PDF. It looks scanned. Export it from your editor as a "
                    "text PDF, or upload a DOCX or TXT.")
        elif ext == "docx":
            from docx import Document
            doc = Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
            text = "\n".join(parts)
        elif ext in ("txt", "md"):
            text = data.decode("utf-8", errors="replace")
        else:
            raise ResumeError("Unsupported file type. Upload a PDF, DOCX or TXT.")
    except ResumeError:
        raise
    except Exception as exc:
        raise ResumeError(f"Could not read this file: {exc}") from exc
    text = re.sub(r"[ \t]+", " ", text.replace("\r", "")).strip()
    if len(text) < 80:
        raise ResumeError("This file has almost no text in it.")
    return text


# ---------- roles ----------

_ROLE_PHRASES = {
    "full stack developer": r"full[\s-]?stack\s+developer",
    "full stack engineer": r"full[\s-]?stack\s+engineer",
    "backend developer": r"back[\s-]?end\s+developer",
    "backend engineer": r"back[\s-]?end\s+engineer",
    "frontend developer": r"front[\s-]?end\s+developer",
    "frontend engineer": r"front[\s-]?end\s+engineer",
    "software engineer": r"software\s+(?:development\s+)?engineer|\bsde\b",
    "software developer": r"software\s+developer",
    "data engineer": r"data\s+engineer",
    "data analyst": r"data\s+analyst",
    "data scientist": r"data\s+scientist",
    "machine learning engineer": r"machine\s+learning\s+engineer|\bml\s+engineer",
    "AI engineer": r"\bai\s+engineer",
    "devops engineer": r"devops\s+engineer",
    "cloud engineer": r"cloud\s+engineer",
    "mobile developer": r"mobile\s+(?:app\s+)?developer",
    "QA engineer": r"\bqa\s+engineer|test\s+engineer|\bsdet\b",
    "product manager": r"product\s+manager",
    "blockchain developer": r"blockchain\s+developer",
}
_BACKEND = {"Django", "Flask", "FastAPI", "NestJS", "Node.js", "Spring Boot", "Express", "Ruby on Rails",
            "Laravel", ".NET", "Go"}
_FRONTEND = {"Angular", "React", "Vue", "Next.js", "Svelte"}


def guess_roles(text: str, skills: list[str]) -> list[str]:
    counts = {role: len(re.findall(rf"(?:{pat})s?\b", text, re.I)) for role, pat in _ROLE_PHRASES.items()}
    roles = [r for r, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n]
    have = set(skills)

    def add(*names: str) -> None:
        for name in names:
            if name.lower() not in {r.lower() for r in roles}:
                roles.append(name)

    back, front = have & _BACKEND, have & _FRONTEND
    if back and front:
        add("full stack developer", "full stack engineer")
    if back:
        add("backend developer", "backend engineer")
    elif front:
        add("frontend developer", "frontend engineer")
    add("software engineer")
    if have & {"Node.js", "NestJS"}:
        add("Node.js developer")
    for skill, role in (("Python", "Python developer"), ("Angular", "Angular developer"),
                        ("React", "React developer"), ("Java", "Java developer")):
        if skill in have:
            add(role)
    # LLM skills stay as skills: integrating an LLM API is backend work, not an AI/ML role.
    return roles[:12]


def keywords_for(roles: list[str], skills: list[str]) -> list[str]:
    keywords = derive_keywords(roles)
    extras = []
    if "NestJS" in skills:
        extras.append("nestjs")
    if any(r.lower() == "software engineer" for r in roles):
        extras.append("sde")
    return keywords + [e for e in extras if e not in keywords]


# ---------- years ----------

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_RANGE = re.compile(
    rf"(?:{_MON}\s*,?\s*)?((?:19|20)\d\d)\s*(?:-|–|—|to|till|until)\s*"
    rf"(?:(present|current|now|today|ongoing)|(?:{_MON}\s*,?\s*)?((?:19|20)\d\d))", re.I)
_STATED = re.compile(r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years|yrs)\b[^.\n]{0,40}?(?:experience|exp\b)", re.I)
_SECTION = re.compile(
    r"^\s*(education|academics?|academic background|qualifications?|work experience|experience|"
    r"professional experience|employment|projects?|skills|technical skills|summary|certifications?|"
    r"achievements?)\s*:?\s*$", re.I | re.M)


def _without_education(text: str) -> str:
    """Cut the education block so college years are not counted as work."""
    heads = list(_SECTION.finditer(text))
    out, pos = [], 0
    for i, head in enumerate(heads):
        if head.group(1).lower().startswith(("education", "academic", "qualification")):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            out.append(text[pos:head.start()])
            pos = end
    out.append(text[pos:])
    return "".join(out)


def guess_years(text: str, today: date | None = None) -> float | None:
    stated = _STATED.search(text)
    if stated:
        return float(stated.group(1))
    today = today or date.today()
    now_idx = today.year * 12 + today.month
    spans: list[tuple[int, int]] = []
    for m in _RANGE.finditer(_without_education(text)):
        m1, y1, present, m2, y2 = m.groups()
        start = int(y1) * 12 + _MONTHS.get((m1 or "jan")[:3].lower(), 1)
        if present:
            end = now_idx
        else:
            end = int(y2) * 12 + _MONTHS.get((m2 or "dec")[:3].lower(), 12)
        end = min(end, now_idx)
        if start <= end and end - start <= 50 * 12:
            spans.append((start, end))
    if not spans:
        return None
    spans.sort()
    months, (cur_s, cur_e) = 0, spans[0]
    for s, e in spans[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            months += cur_e - cur_s
            cur_s, cur_e = s, e
    months += cur_e - cur_s
    return round(months / 12, 1)


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?:\+\d{1,3}[\s-]?)?\d[\d\s-]{8,13}\d")


def guess_contact(text: str) -> dict[str, str]:
    head = text[:400]
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    name = re.split(r"\s+(?:P:|\||Phone|Email|\+?\d)", first_line)[0].strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,48}", name):
        name = ""
    email = _EMAIL.search(head)
    phone = _PHONE.search(head)
    return {
        "name": name.title() if name.isupper() else name,
        "email": email.group(0) if email else "",
        "phone": re.sub(r"\s+", " ", phone.group(0)).strip() if phone else "",
    }


def parse(filename: str, data: bytes) -> dict[str, Any]:
    text = extract_text(filename, data)
    skills = extract_skills(text)
    roles = guess_roles(text, skills)
    return {
        "filename": filename,
        "text": text,
        "skills": skills,
        "roles": roles,
        "title_keywords": keywords_for(roles, skills),
        "years": guess_years(text),
        **guess_contact(text),
    }
