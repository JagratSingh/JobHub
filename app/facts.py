"""My details as I typed them, read once and turned into what each form asks for.

"60 days" fills a "Notice period (in days)" box with 60 and an "in months" box with 2. The same
goes for pay: "6,43,210" is written as 6.43 where a form wants LPA. When the stored text does
not say enough ("2": days or months?), nothing is filled and the form asks me. No guessing.
"""
import re
from typing import Any

from . import money

URL_FIELDS = ("linkedin", "github", "portfolio")
_BARE = re.compile(r"\d+(?:\.\d+)?")
_NOTICE = re.compile(r"(\d+(?:\.\d+)?)\s*[- ]?\s*(day|week|month)s?\b", re.I)
_NO_NOTICE = re.compile(r"\b(?:immediate(?:ly)?|no notice|none|available now)\b", re.I)
_PER = {"day": 1, "week": 7, "month": 30}
_FOREIGN_MONEY = re.compile(r"\b(?:usd|eur|gbp|aud|cad|sgd|aed|dollars?|euros?|pounds?)\b")
_LAKHS = re.compile(r"\b(?:lpa|lakhs?|lacs?|l p a)\b")


# ---------- reading ----------

def notice_days(text: str | None) -> int | None:
    """'60 days' -> 60, '2 months' -> 60, 'Immediate joiner' -> 0. None when it does not say."""
    text = (text or "").strip()
    m = _NOTICE.search(text)
    if m:
        return round(float(m.group(1)) * _PER[m.group(2).lower()])
    return 0 if _NO_NOTICE.search(text) else None


def annual_pay(text: str | None) -> float | None:
    """Rupees a year from '8.5 LPA', '6,43,210.00' or '50000 per month'. None when it is unclear."""
    parsed = money.parse_salary((text or "").strip(), "INR")
    if not parsed or parsed["period"] == "once":
        return None
    got = money.inr_range(parsed, money.current_rates())
    return got[1] if got else None


def my_pay() -> float | None:
    """What I earn now, to compare a posting's stated pay with."""
    from . import db
    return annual_pay((db.kv_get("profile") or {}).get("current_ctc"))


def lakhs(rupees: float) -> str:
    return f"{rupees / 1e5:.2f}".rstrip("0").rstrip(".")


def clean_url(value: str) -> str:
    """'linkedin.com/in/me' -> 'https://linkedin.com/in/me'. Anything that is not an address is kept."""
    value = (value or "").strip()
    if value and "://" not in value and re.fullmatch(r"(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?", value, re.I):
        return "https://" + value
    return value


def clean(profile: dict[str, str]) -> dict[str, str]:
    return {k: clean_url(v) if k in URL_FIELDS else " ".join(str(v).split()) for k, v in profile.items()}


# ---------- writing ----------

def _option_with_days(days: int, options: list[str]) -> str | None:
    """'31-60 days' for 60. Only when exactly one option covers it."""
    hits = []
    for option in options:
        text = option.lower()
        m = re.search(r"(\d+)\s*(?:-|–|to)\s*(\d+)\s*(day|week|month)", text)
        if m:
            per = _PER[m.group(3)]
            if int(m.group(1)) * per <= days <= int(m.group(2)) * per:
                hits.append(option)
        elif re.search(r"more than|less than|up ?to|over|under|above|below|\+", text):
            continue  # its edge is unclear: leave it to me
        elif notice_days(text) == days:
            hits.append(option)
    return hits[0] if len(hits) == 1 else None


def notice_for(text: str, key: str, kind: str, options: list[str]) -> str | None:
    """The notice period in the unit this field asks for, or None to ask me."""
    days = notice_days(text)
    if options:
        return text if text in options else (_option_with_days(days, options) if days is not None else text)
    if days is None:
        return None if _BARE.fullmatch(text.strip()) else text  # "2": days or months?
    if re.search(r"(?<!\d )\bdays$|\bin days\b|how many days|number of days", key):
        return str(days)
    if re.search(r"(?<!\d )\bmonths$|\bin months\b|how many months|number of months", key):
        return f"{days / 30:g}" if days % 15 == 0 else None
    if re.search(r"(?<!\d )\bweeks$|\bin weeks\b|how many weeks|number of weeks", key):
        return f"{days // 7}" if days % 7 == 0 else None
    return None if kind == "number" else text  # a number box with no unit would be a guess


def pay_for(text: str, key: str, kind: str, options: list[str]) -> str | None:
    """A salary in the unit this field asks for, or None to ask me."""
    if _FOREIGN_MONEY.search(key):
        return None  # my figures are in rupees
    if options:
        return text
    rupees = annual_pay(text)
    if rupees is None:
        return None if _BARE.fullmatch(text.strip()) else text
    if _LAKHS.search(key):
        return lakhs(rupees)
    if re.search(r"\bmonthly\b|per month", key):
        return str(round(rupees / 12))
    return str(round(rupees)) if kind == "number" else text


def degree_for(text: str, options: list[str]) -> str:
    """'B.Tech, Computer Science' picks "Bachelor's Degree" when that is the only bachelor option."""
    if not options or text in options:
        return text
    low = text.lower()
    family = ("bachelor" if re.match(r"b\.? ?(?:tech|e\b|sc|c\.?a|com|a\b|s\b)|bachelor", low) else
              "master" if re.match(r"m\.? ?(?:tech|e\b|sc|c\.?a|com|a\b|s\b|b\.?a)|master", low) else "")
    hits = [o for o in options if family and family in o.lower()]
    return hits[0] if len(hits) == 1 else text


def start_for(profile: dict[str, Any], kind: str) -> str | None:
    """'When can you start?' follows from the notice period. A date box is left to me."""
    days = notice_days(profile.get("notice_period"))
    if days is None or kind not in ("text", "textarea"):
        return None
    return "Immediately" if days == 0 else f"{days} days after accepting an offer (my notice period)"


# ---------- checking ----------

# What an Indian application form asks for most, in the order the screen shows it.
ESSENTIALS = ("full_name", "email", "phone", "city", "linkedin", "current_company", "current_title",
              "years_experience", "notice_period", "current_ctc", "expected_ctc", "willing_to_relocate",
              "work_authorization_india", "need_sponsorship_india", "degree", "grad_year", "hybrid_ok")


def check(profile: dict[str, Any], resume_years: float | None = None) -> dict[str, Any]:
    """Problems worth fixing, what forms will see, and how much of the essentials is filled."""
    issues: list[dict[str, str]] = []
    preview: dict[str, str] = {}
    get = lambda name: str(profile.get(name) or "").strip()  # noqa: E731

    def issue(field: str, message: str, level: str = "fix") -> None:
        issues.append({"field": field, "level": level, "message": message})

    if get("email") and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}", get("email")):
        issue("email", "That does not look like an email address.")
    digits = re.sub(r"\D", "", get("phone"))
    if get("phone") and len(digits) < 10:
        issue("phone", "A phone number needs at least 10 digits.")
    elif get("phone") and len(digits) == 10 and not get("phone").startswith("+"):
        issue("phone", "Add +91 in front, so forms outside India accept it.", "tip")
    for name, site in (("linkedin", "linkedin.com/"), ("github", "github.com/")):
        if get(name) and site not in get(name).lower():
            issue(name, f"This should be your {site.rstrip('/')} address.")
    if get("portfolio") and "://" not in clean_url(get("portfolio")):
        issue("portfolio", "That does not look like a web address.")

    notice = get("notice_period")
    if notice:
        days = notice_days(notice)
        if days is not None:
            preview["notice_period"] = ("Forms see: can join immediately" if days == 0 else
                                        f"Forms see {days} days" + (f", or {days / 30:g} month{'s' if days != 30 else ''}"
                                                                    if days % 15 == 0 else ""))
        elif _BARE.fullmatch(notice):
            issue("notice_period", f"{notice} what? Write \"{notice} days\" or \"{notice} months\". "
                                   "Until then forms stop and ask you.")
    current, expected = annual_pay(get("current_ctc")), annual_pay(get("expected_ctc"))
    for name, value in (("current_ctc", current), ("expected_ctc", expected)):
        if value:
            preview[name] = f"{money.format_inr(value)} a year. Forms that ask in lakhs see {lakhs(value)}"
        elif get(name) and re.search(r"\d", get(name)):
            issue(name, "Add the unit, like \"8.5 LPA\" or \"8,50,000\".")
    if current and expected and expected < current:
        issue("expected_ctc", "This is less than you earn now.", "tip")
    years = get("years_experience")
    if years:
        try:
            typed = float(years.rstrip("+ ").split(" ")[0])
        except ValueError:
            issue("years_experience", "Write a number, like 2 or 2.5.")
        else:
            if resume_years is not None and abs(typed - float(resume_years)) >= 0.5:
                issue("years_experience", f"Your resume dates add up to {float(resume_years):g} years.", "tip")
    if get("grad_year") and not re.fullmatch(r"(?:19|20)\d\d", get("grad_year")):
        issue("grad_year", "Write the year, like 2024.")

    broken = {i["field"] for i in issues if i["level"] == "fix"}
    missing = [f for f in ESSENTIALS if not get(f) or f in broken]
    return {"issues": issues, "preview": preview, "missing": missing,
            "done": len(ESSENTIALS) - len(missing), "of": len(ESSENTIALS)}


_DEGREE = re.compile(r"\b(B\.? ?Tech|B\.? ?E|M\.? ?Tech|B\.? ?Sc|M\.? ?Sc|B\.? ?C\.? ?A|M\.? ?C\.? ?A|MBA|"
                     r"Bachelor(?:'s)?(?: of [A-Z][a-z]+)?|Master(?:'s)?(?: of [A-Z][a-z]+)?)\b\.?"
                     r"((?: in|,| -|:)? [A-Z][A-Za-z& ]{3,60})?")


def education_from(text: str) -> dict[str, str]:
    """Degree and graduation year as the resume states them, offered as a suggestion only."""
    m = re.search(r"^\s*education\b.*$", text or "", re.I | re.M)
    if not m:
        return {}
    lines = [" ".join(x.split()) for x in text[m.end():].splitlines() if x.strip()][:6]
    out: dict[str, str] = {}
    for line in lines:
        if "degree" not in out and (d := _DEGREE.search(line)):
            name = d.group(1) + (d.group(2) or "")
            out["degree"] = re.split(r"\s+(?:C?GPA|Percentage|Marks|Grade)\b", name)[0].strip(" ,-:")
        years = re.findall(r"\b(?:19|20)\d\d\b", line)
        if years and "grad_year" not in out:
            out["grad_year"] = max(years)
    return out
