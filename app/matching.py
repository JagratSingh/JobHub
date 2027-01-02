"""Title and location filters, de-duplication key, experience, region and the 0-100 match score."""
import csv
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from . import db, facts, money
from .skills import extract_skills, implied

# ---------- titles ----------

_TITLE_FIXES = [
    (r"\bfront[\s-]?end\b", "frontend"),
    (r"\bback[\s-]?end\b", "backend"),
    (r"\bfull[\s-]?stack\b", "fullstack"),
    (r"\breact\.?js\b", "react"),
    (r"\bnode\.?\s?js\b", "node"),
    (r"\bnest\.?js\b", "nestjs"),
    (r"\bvue\.?js\b", "vue"),
    (r"\bnext\.?js\b", "next"),
    (r"\bgen[\s-]?ai\b", "generative ai"),
    (r"\ba\.i\.", "ai"),
    (r"\bsde[\s-]*(?:\d|i{1,3})\b", "sde"),
    (r"\bsoftware development engineer\b", "sde software engineer"),
    (r"\bsoftware development (?:and|&) engineering\b", "sde software engineer"),  # Charles Schwab
]
GENERIC = {
    "developer", "engineer", "senior", "junior", "lead", "software", "programmer",
    "associate", "staff", "principal", "intern", "sr", "jr", "dev", "engineering",
}
_TOKEN = re.compile(r"[a-z0-9+#]+")


def normalize_title(title: str) -> str:
    out = (title or "").lower()
    for pattern, repl in _TITLE_FIXES:
        out = re.sub(pattern, repl, out)
    return out


def tokens(title: str) -> list[str]:
    return _TOKEN.findall(normalize_title(title))


def derive_keywords(roles: Iterable[str]) -> list[str]:
    """Drop generic words from each role. A role made only of generic words stays whole."""
    out: list[str] = []
    for role in roles:
        toks = tokens(role)
        kept = [t for t in toks if t not in GENERIC] or toks
        keyword = " ".join(kept)
        if keyword and keyword not in out:
            out.append(keyword)
    return out


def title_matches(title: str, keywords: Iterable[str]) -> bool:
    have = set(tokens(title))
    return any((kt := tokens(k)) and all(t in have for t in kt) for k in keywords)


# ---------- level from the title ----------

LEVEL_YEARS = {"intern": 0.0, "junior": 0.0, "mid": 2.0, "senior": 5.0, "lead": 8.0}
_L_INTERN = re.compile(r"\b(intern|internship|interns|trainee|apprentice)\b", re.I)
_L_LEAD = re.compile(r"\b(staff|principal|lead|manager|director|architect|head of|vp|vice president|"
                     r"distinguished|fellow|chief|cto)\b", re.I)
_L_SENIOR = re.compile(r"\b(senior|sr|smts|lmts|sse|l[5-7])\b", re.I)
_L_MID = re.compile(r"\b(l4)\b", re.I)
_L_JUNIOR = re.compile(r"\b(junior|jr|associate|graduate|fresher|entry[\s-]level|new[\s-]grad|l3)\b", re.I)
_ROLE_NUM = re.compile(
    r"\b(?:sde|swe|sse|engineer|developer|programmer|mts|member of technical staff|analyst|consultant)"
    r"\s*[-–]?\s*(iv|iii|ii|i|[1-4])\b", re.I)
_ROMAN = re.compile(r"\b(iv|iii|ii)\b", re.I)  # a standalone I is never a level
_NUM_LEVEL = {"1": "junior", "i": "junior", "2": "mid", "ii": "mid",
              "3": "senior", "iii": "senior", "4": "senior", "iv": "senior"}


def title_level(title: str) -> str:
    """intern | lead | senior | mid | junior | '' from the raw (not normalised) title."""
    title = title or ""
    if _L_INTERN.search(title):
        return "intern"
    if _L_LEAD.search(title):
        return "lead"
    nums = [_NUM_LEVEL[m.group(1).lower()] for m in _ROLE_NUM.finditer(title)]
    nums += [_NUM_LEVEL[m.group(1).lower()] for m in _ROMAN.finditer(title)]
    if _L_SENIOR.search(title) or "senior" in nums:
        return "senior"
    if _L_MID.search(title) or "mid" in nums:
        return "mid"
    if _L_JUNIOR.search(title) or "junior" in nums:
        return "junior"
    return ""


def is_senior(title: str) -> bool:
    return title_level(title) in ("senior", "lead")


def is_intern(title: str) -> bool:
    return title_level(title) == "intern"


# The posting *is* an internship ("This internship is...", "6-month paid internship",
# "internship duration", "stipend of"). Not: "internships count as experience",
# "1+ years of non-internship experience", "mentor interns".
_INTERNSHIP_TEXT = re.compile(
    r"\b(?:this|the|our|an?|your)\s+(?:\d+[- ]months?\s+)?(?:paid\s+|unpaid\s+|remote\s+|summer\s+|winter\s+)?"
    r"internship\s+(?:is|will|offers|runs|lasts|position|role|opportunity|program(?:me)?|starts|duration)\b"
    r"|\b\d+[- ]?(?:months?|weeks?)[- ](?:paid\s+|unpaid\s+|full[- ]time\s+)?internship\b"
    r"|\binternship\s+(?:duration|period|tenure|stipend)\b"
    r"|\b(?:duration|period|length)\s+of\s+(?:the\s+)?internship\b"
    r"|\binternships?\s+(?:is|are)\s+(?:paid|unpaid)\b"
    r"|\b(?:monthly\s+)?stipend\s+(?:of|:)\s*(?:rs\.?|inr|₹)?\s*\d"
    r"|\b(?:pre[- ]placement offer|ppo)\s+(?:after|on|based)\b"
    r"|\b(?:is|are|we're)\s+(?:hiring|seeking|looking for)\b[^.\n]{0,80}\binterns\b|\bstipend\s*:\s*based\b"
    r"|\bemployment\s+type\s*:?\s*internship\b|\bjob\s+type\s*:?\s*internship\b",
    re.I)


def is_internship_text(text: str) -> bool:
    return bool(_INTERNSHIP_TEXT.search(text or ""))


_LEVEL_WORDS = (("intern", "intern"), ("director", "lead"), ("executive", "lead"), ("manager", "lead"),
                ("lead", "lead"), ("principal", "lead"), ("staff", "lead"),
                # LinkedIn labels most experienced hires "Mid-Senior level", 2-year roles included
                ("mid-senior", "mid"),
                ("senior", "senior"), ("mid", "mid"), ("entry", "junior"), ("junior", "junior"),
                ("associate", "junior"), ("graduate", "junior"))


def level_from_words(value: Any) -> str:
    """Map a board's own level words ('Mid-level', ['Senior'], 'mid-senior level') to our levels."""
    items = value if isinstance(value, (list, tuple)) else [value]
    found = []
    for item in items:
        text = str(item or "").lower()
        for word, level in _LEVEL_WORDS:
            if word in text:
                found.append(level)
                break
    order = ["intern", "junior", "mid", "senior", "lead"]
    return min(found, key=order.index) if found else ""  # most junior of the levels listed


LEVEL_ORDER = ["", "intern", "junior", "mid", "senior", "lead"]


def senior_most(*levels: str) -> str:
    """A board's own level can raise what the title says, never lower it."""
    return max(levels, key=lambda lv: LEVEL_ORDER.index(lv) if lv in LEVEL_ORDER else 0)


# ---------- employment type: full_time | contract | part_time | '' ----------

JOB_TYPES = ("full_time", "contract", "part_time")
# A board's own field: "Full-Time", "CONTRACTOR", "fulltime, contract", "PartTime", ["Permanent"].
_JT_WORD_CONTRACT = re.compile(r"\b(?:contract|contractor|contracts|freelance|freelancer|freelancing|temporary|"
                               r"temp|fixed term|c2c|corp to corp|1099)\b")
_JT_WORD_PART = re.compile(r"\bpart\s*time\b")
_JT_WORD_FULL = re.compile(r"\b(?:full\s*time|permanent|regular|fte)\b")
# Phrases where "contract" is not about the job: blockchain work, legal contract tooling.
_JT_NOT = re.compile(r"\bsmart[- ]contracts?\b|\bcontracts?[- ](?:management|lifecycle|lawyer|law|analytics)\b", re.I)
_JT_TITLE_CONTRACT = re.compile(r"\b(?:contract|contractor|freelance|freelancer|freelancing|c2c|corp[- ]to[- ]corp|"
                                r"1099|fixed[- ]term|temporary)\b", re.I)
_JT_TITLE_PART = re.compile(r"\bpart[- ]?time\b", re.I)
_JT_TITLE_FULL = re.compile(r"\bfull[- ]?time\b|\bpermanent\b", re.I)
_JT_TYPE_LINE = r"\b(?:employment|job|position|engagement|work|role|contract)[ -]?type\s*[:\-–]?\s*"
_JT_KINDS = r"(?:contract|contractor|freelance|temporary|fixed[- ]term)"
# Strong phrases only: "full-time employees and contractors" or "2 years as a freelancer" must not count.
_JT_TEXT_CONTRACT = re.compile(
    _JT_TYPE_LINE + _JT_KINDS + r"\b"
    r"|\bemployment\s*:\s*" + _JT_KINDS + r"\b"  # the line the Workable source appends
    r"|\bthis (?:is|will be) an? (?:(?:\d+[- ]?(?:months?|weeks?)|long[- ]term|short[- ]term|paid|remote|"
    r"full[- ]time|part[- ]time|independent|hourly)[- ])*" + _JT_KINDS + r"\b"
    r"|\b(?:on|as) an? (?:\w+ )?(?:contract|contractor|freelance|consulting|contractual) basis\b"
    r"|\bcontract[- ]to[- ](?:hire|perm\w*)\b"
    r"|\b\d{1,2}(?:\s*(?:-|to)\s*\d{1,2})?[- ]?(?:months?|weeks?)[- ](?:long |initial |remote |freelance )?contract\b"
    r"|\bcontract (?:duration|length|period)\b|\b(?:duration|length) of (?:the )?contract\b"
    r"|\b(?:c2c|corp[- ]to[- ]corp|1099 contract\w*|w2 contract\w*)\b"
    r"|\blooking for an? (?:\w+ ){0,2}(?:freelance|freelancer|contract|contractor) (?:developer|engineer|programmer)s?\b",
    re.I)
_JT_TEXT_PART = re.compile(
    _JT_TYPE_LINE + r"part[- ]?time\b|\bemployment\s*:\s*part[- ]?time\b"
    r"|\bthis (?:is|will be) an? (?:\w+ ){0,2}part[- ]?time\b"
    r"|\bpart[- ]?time (?:role|position|job|opportunity|engagement|basis)\b", re.I)
_JT_TEXT_FULL = re.compile(
    _JT_TYPE_LINE + r"(?:full[- ]?time|permanent)\b|\bemployment\s*:\s*(?:full[- ]?time|permanent)\b"
    r"|\bthis (?:is|will be) an? (?:\w+ ){0,2}(?:full[- ]?time|permanent)\b"
    r"|\bfull[- ]?time,? permanent\b|\bpermanent,? full[- ]?time\b"
    r"|\bpermanent (?:role|position|job|employment)\b", re.I)


def job_type_from_words(value: Any) -> str:
    """Map a board's employment type field to ours. Contract wins over part-time over full-time,
    so a role offered as 'Full-time, Contract' shows up when looking for contract work."""
    items = value if isinstance(value, (list, tuple, set)) else [value]
    found: set[str] = set()
    for item in items:
        text = re.sub(r"[-_/,]+", " ", str(item or "").lower())
        if _JT_WORD_CONTRACT.search(text):
            found.add("contract")
        if _JT_WORD_PART.search(text):
            found.add("part_time")
        if _JT_WORD_FULL.search(text):
            found.add("full_time")
    return next((t for t in ("contract", "part_time", "full_time") if t in found), "")


def job_type(title: str, description: str = "", hint: Any = None) -> str:
    """full_time | contract | part_time | ''.

    The title and the board's own field are read together, contract over part-time over
    full-time: "Java Engineer (6-month contract)" on a board that says Full-time is contract
    work. Only when neither says anything do strong phrases in the text decide.
    """
    title = _JT_NOT.sub(" ", title or "")
    found = {job_type_from_words(hint)} if hint else set()
    if _JT_TITLE_CONTRACT.search(title):
        found.add("contract")
    if _JT_TITLE_PART.search(title):
        found.add("part_time")
    if _JT_TITLE_FULL.search(title):
        found.add("full_time")
    for kind in ("contract", "part_time", "full_time"):
        if kind in found:
            return kind
    text = _JT_NOT.sub(" ", description or "")
    if _JT_TEXT_CONTRACT.search(text):
        return "contract"
    if _JT_TEXT_PART.search(text):
        return "part_time"
    if _JT_TEXT_FULL.search(text):
        return "full_time"
    return ""


# ---------- years from the description ----------

_N = r"(\d{1,2}(?:\.\d)?)"
_YR = r"(?:years?|yrs?)\b"
_RANGE = re.compile(rf"{_N}\s*(?:\+|plus)?\s*(?:-|–|—|to)\s*{_N}\s*\+?\s*{_YR}", re.I)
_SINGLE = re.compile(rf"{_N}\s*(?:\+|plus)?\s*{_YR}", re.I)
_CTX = re.compile(r"experience|\bexp\b|hands[- ]on|professional|industry|relevant|background|"
                  r"track record|working (?:as|with|in)|software development|in a similar role"
                  # "3-5 years of backend development", not a company's "10 years of engineering excellence"
                  r"|\byears?\s+of\s+(?:[\w.+#/&,()-]+\s+){0,5}(?:development|engineering|programming|coding)\b"
                  r"(?!\s+(?:excellence|innovation|leadership|expertise))"
                  r"|(?:\+|\d\s*(?:-|–|to)\s*\d+)\s*(?:years?|yrs?)\s+(?:building|developing|writing|shipping|designing)\b", re.I)
_NOT = re.compile(r"founded|anniversary|in business|years? old|year-old|of age|vesting|warranty|"
                  r"for (?:over|more than) \d+ years,? we|our \d+ years", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n")


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence around a match, capped at 60 characters before and 90 after."""
    before = text[max(0, start - 60):start]
    after = text[end:end + 90]
    cut = [m.end() for m in _SENTENCE.finditer(before)]
    if cut:
        before = before[cut[-1]:]
    stop = _SENTENCE.search(after)
    if stop:
        after = after[:stop.start()]
    return before + text[start:end] + after


def experience_range(text: str) -> tuple[float, float | None] | None:
    """(low, high) years the posting asks for, or None. The largest stated minimum wins."""
    if not text:
        return None
    found: list[tuple[int, int, float, float | None]] = []
    work = list(text)
    for m in _RANGE.finditer(text):
        found.append((m.start(), m.end(), float(m.group(1)), float(m.group(2))))
        work[m.start():m.end()] = " " * (m.end() - m.start())
    for m in _SINGLE.finditer("".join(work)):
        found.append((m.start(), m.end(), float(m.group(1)), None))
    kept = []
    for start, end, low, high in found:
        if low > 15:
            continue
        if _NOT.search(_sentence(text, start, end)):
            continue
        if not _CTX.search(text[max(0, start - 60):end + 90]):
            continue
        kept.append((low, high))
    if not kept:
        return None
    low, high = max(kept, key=lambda k: k[0])
    return low, (high if high is not None and high >= low else None)


def required_years(text: str) -> float | None:
    got = experience_range(text)
    return got[0] if got else None


# ---------- locations and region ----------

INDIA_CITIES = [
    "bengaluru", "bangalore", "hyderabad", "secunderabad", "pune", "mumbai", "navi mumbai", "thane",
    "delhi", "new delhi", "ncr", "gurugram", "gurgaon", "noida", "greater noida", "faridabad",
    "ghaziabad", "chennai", "kolkata", "ahmedabad", "gandhinagar", "jaipur", "chandigarh", "mohali",
    "kochi", "cochin", "thiruvananthapuram", "trivandrum", "coimbatore", "indore", "bhopal",
    "nagpur", "lucknow", "kanpur", "surat", "vadodara", "visakhapatnam", "vizag", "bhubaneswar",
    "mysuru", "mysore", "mangaluru", "mangalore", "nashik", "patna", "goa", "panaji", "dehradun",
    "karnataka", "maharashtra", "telangana", "tamil nadu", "haryana", "uttar pradesh", "kerala",
    "gujarat", "west bengal", "rajasthan", "andhra pradesh",
]
_INDIA = re.compile(r"\b(india|" + "|".join(re.escape(c) for c in INDIA_CITIES) + r")\b", re.I)
_REMOTE = re.compile(r"\b(remote|work from home|wfh|work-from-home|anywhere|distributed)\b", re.I)

_ELIGIBLE = re.compile(r"\b(india|apac|asia|asia[\s-]pacific|south asia|worldwide|world wide|anywhere|"
                       r"global|globally|international|any location|work from anywhere)\b", re.I)
US_STATES = [
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware",
    "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky",
    "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
    "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico",
    "new york", "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania",
    "rhode island", "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont",
    "virginia", "washington", "west virginia", "wisconsin", "wyoming",
]
RESTRICTED_PLACES = [
    "united states", "usa", "canada", "united kingdom", "uk", "europe", "european union", "eu", "emea",
    "latam", "latin america", "americas", "north america", "south america", "australia",
    "new zealand", "germany", "france", "spain", "portugal", "netherlands", "poland", "ireland",
    "brazil", "mexico", "argentina", "colombia", "philippines", "japan", "singapore", "israel",
    "turkey", "nigeria", "kenya", "south africa", "egypt", "ukraine", "romania", "italy", "sweden",
    "switzerland", "austria", "belgium", "denmark", "norway", "finland", "czech republic", "greece",
    "chile", "peru", "costa rica", "uruguay", "pakistan", "vietnam", "indonesia", "malaysia",
    "thailand", "china", "south korea", "korea", "taiwan", "hong kong", "uae", "dubai", "saudi arabia",
    "london", "berlin", "paris", "amsterdam", "toronto", "vancouver", "san francisco", "new york city",
    "seattle", "austin", "boston", "chicago", "tokyo", "sydney", "melbourne", "est", "pst", "cet",
] + US_STATES
_RESTRICTED = re.compile(r"\b(" + "|".join(re.escape(p) for p in RESTRICTED_PLACES) + r")\b", re.I)
_US = re.compile(r"(?<![A-Za-z])(US|U\.S\.A?\.?|USA)(?![A-Za-z])")  # upper case only: never the pronoun
_STATE_CODE = re.compile(r"\bRemote\s*[-–,:(]\s*(?!IN\b)[A-Z]{2}\b(?!\w)")
_RESTRICT_TEXT = re.compile(
    r"(?i:must|need to|required to|should) (?i:be )?(?i:based|located|reside|residing|live|living) "
    r"(?i:in) (?:the )?(?!India)[A-Z]"
    r"|(?i:authori[sz]ed to work in (?:the )?(?:united states|u\.?s\.?a?|uk|united kingdom|eu|canada|australia))"
    r"|\b(?:US|U\.S\.|USA|UK|EU|Canada|Canadian)[- ](?i:based|only|residents?|citizens?)\b"
    r"|(?i:remote (?:within|in|across) (?:the )?(?:united states|u\.?s\.?a?|uk|europe|eu|canada|emea|latam|americas))"
    # "This position is available only for Greek residents" (Workable; "in available" typo seen live)
    r"|(?i:(?:available|open) only (?:for|to)|only (?:available|open) (?:for|to)) (?:the )?(?!Indian?\b)"
    r"[A-Z][\w.-]*(?: [A-Z][\w.-]*)? (?i:residents?|citizens?|nationals?)\b")
_ONLY_FROM = re.compile(r"\b100% remote (?:from|within|in) (?:the )?(?!India\b|Asia\b|APAC\b|any)[A-Z][a-z]+")
# Positive eligibility: the employer says it hires outside any one country. Strong phrases only:
# "reach millions of users worldwide" or "anywhere in the United States" must not count.
_ANY_PLACE = (r"(?:anywhere|worldwide|globally|internationally|any country|all countries)"
              r"(?!\s+(?:in|within|across)\s+(?:the\s+)?(?!world\b)[A-Za-z])")
_OPEN_TEXT = re.compile(
    r"\b(?:work|working|live|living|based)\s+(?:remotely\s+)?(?:from\s+)?anywhere(?!\s+(?:in|within|across)\s+(?:the\s+)?(?!world\b)[A-Za-z])"
    r"|\banywhere in the world\b"
    r"|\b(?:we\s+)?(?:hire|hires|hiring|recruit|recruits|recruiting)\s+(?:talent\s+|people\s+|engineers\s+|developers\s+)?(?:from\s+)?" + _ANY_PLACE +
    r"|\bopen to (?:candidates|applicants|talent|people|engineers|developers|residents)\s+(?:from|in|of|based)?\s*" + _ANY_PLACE +
    r"|\bcandidates (?:from|in) any (?:country|location)\b"
    r"|\bregardless of (?:your )?(?:location|country)\b"
    r"|\b(?:via|through|using|with) (?:Deel|Oyster|Remote\.com)\b", re.I)


_WEAK_RESTRICT = re.compile(r"(?:US|U\.S\.|USA|UK|EU|Canada|Canadian)[- ](?i:based)")
# India named where hiring is meant: "candidates in India", "India-based", "Indian residents",
# "remote across APAC". Not proof, but enough to call a bare "Remote" open to me.
_INDIA_OK = re.compile(
    r"\b(?:in|from|across|within|to)\s+(?:the\s+)?(?:India|APAC|Asia[- ]Pacific)\b"
    r"|\bIndia[- ](?:based|remote)\b"
    r"|\bIndian (?:residents?|citizens?|nationals?|candidates?|applicants?|talent|engineers?|developers?)\b", re.I)
# ... unless a negation sits right before it: "except India", "we cannot hire in India".
_INDIA_NO = re.compile(r"\b(?:except|excluding|exclude[sd]?|not|outside(?: of)?|other than|cannot|can't|"
                       r"can not|unable to|don't|do not)\b[^.\n]{0,40}\bIndia\b", re.I)


def open_signal(text: str) -> bool:
    """The description says the employer hires globally ("work from anywhere", "via Deel")."""
    return bool(_OPEN_TEXT.search(text or ""))


def looks_remote(text: str) -> bool:
    return bool(_REMOTE.search(text or ""))


def location_matches(location: str, remote: bool, wanted: Iterable[str]) -> bool:
    wanted = [w.strip().lower() for w in wanted if w and w.strip()]
    if not wanted or "anywhere" in wanted:
        return True
    location = location or ""
    if not location.strip() and not remote:
        return True  # unknown location is kept
    for want in wanted:
        if want == "india":
            if _INDIA.search(location):
                return True
        elif want == "remote":
            if remote or _REMOTE.search(location):
                return True
        elif re.search(rf"\b{re.escape(want)}\b", location, re.I):
            return True
    return False


def classify_region(location: str, remote: bool, description: str = "", relocation: bool = False,
                    title: str = "") -> str:
    """india | abroad | remote_open | remote_unclear | remote_restricted | unknown.

    A bare "Remote" is open to India only when something says so (the title, or the text:
    "we hire globally", "candidates in India"). With nothing either way it is remote_unclear.
    """
    location = location or ""
    if _INDIA.search(location):
        return "india"
    if relocation:
        return "abroad"
    if remote or _REMOTE.search(location):
        if _ELIGIBLE.search(_ANYWHERE_IN.sub(" ", location)):
            # "Remote (APAC)" on the board, "100% remote from Indonesia" in the text
            only = _ONLY_FROM.search(description or "")
            return "remote_restricted" if only and not _INDIA_OK.search(description) else "remote_open"
        scope = _FILLER.sub(" ", _REMOTE.sub(" ", location))
        if _RESTRICTED.search(scope) or _US.search(scope) or _STATE_CODE.search(location):
            return "remote_restricted"
        if re.search(r"[^\W\d_]{2,}", scope):
            return "remote_restricted"  # any other named place: "Barcelona", "Remote - Tel Aviv"
        # Bare "Remote". The title may name the place: "Software Engineer - Canada".
        title = title or ""
        if _INDIA.search(title):
            return "india"
        if _RESTRICTED.search(title) or _US.search(title) or _STATE_CODE.search(title):
            return "remote_restricted"
        # A clear "we hire globally" beats a stray "US-based clients" match, but never
        # "must be located in Canada" or "US residents only".
        description = description or ""
        hits = [m.group(0) for m in _RESTRICT_TEXT.finditer(description)]
        if hits and not (open_signal(description) and all(_WEAK_RESTRICT.fullmatch(h) for h in hits)):
            return "remote_restricted"
        if open_signal(description) or (_INDIA_OK.search(description) and not _INDIA_NO.search(description)):
            return "remote_open"
        return "remote_unclear"
    return "unknown"


# "Anywhere in France, Belgium, Spain" names a scope; "anywhere" alone does not.
_ANYWHERE_IN = re.compile(r"\banywhere\s+in\b(?!\s+the\s+world)", re.I)
# Words around a location that are not places.
_FILLER = re.compile(r"\b(?:remotely|fully|full[\s-]?time|part[\s-]?time|only|hybrid|flexible|first|friendly|"
                     r"based|or|and|in|the|from|home|office|onsite|on[\s-]?site|location|locations|multiple|"
                     r"various|worker|work|position|job|team|any|n/?a|tbd|other)\b|\d+%?", re.I)


# ---------- de-duplication ----------

_SUFFIX = re.compile(
    r"\b(inc|incorporated|ltd|limited|llc|llp|pvt|private|technologies|technology|corp|corporation|"
    r"co|company|gmbh|plc|india|group|solutions|labs)\b")
CITY_ALIASES = {
    "bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "new delhi": "delhi",
    "cochin": "kochi", "trivandrum": "thiruvananthapuram", "vizag": "visakhapatnam",
    "mysore": "mysuru", "mangalore": "mangaluru", "madras": "chennai", "calcutta": "kolkata",
}
# Lower rank = closer to the employer.
_RANK = {"greenhouse": 0, "lever": 0, "ashby": 0, "workday": 0, "smartrecruiters": 0, "manual": 0,
         "amazon": 0, "improving": 0, "workable": 0, "schwab": 0, "octave": 0, "anaptyss": 0,
         "linkedin": 1, "indeed": 1, "naukri": 1, "google": 1, "glassdoor": 1, "instahyre": 1,
         "hirist": 1, "hasjob": 1}


def source_rank(source: str) -> int:
    return _RANK.get(source, 2)


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+# ]", " ", (value or "").lower())).strip()


def norm_company(name: str) -> str:
    """Lower-case, punctuation stripped, legal suffixes removed (the company part of dedup_key)."""
    comp = _norm(name)
    return re.sub(r"\s+", " ", _SUFFIX.sub(" ", comp)).strip() or comp


_POOR_NAME = re.compile(r"^(?:careers?|jobs)\.|\.(?:com|net|org|in)\b|/|^\d{3,}\s|\b(?:vacancies|careers|jobs|companies)\b|"
                        r"^product and technology$", re.I)


def poor_name(name: str) -> bool:
    """A site address, an account name or a heading instead of a company: 'careers.convatec.com', 'spgi', 'Our vacancies'."""
    return name == name.lower() or bool(_POOR_NAME.search(name))


def first_city(location: str, remote: bool = False) -> str:
    if remote:  # a remote role listed once per city is still one job
        return "remote"
    part = re.split(r"[,;/|(\n]| - ", location or "")[0]
    city = _norm(part)
    if not city or _REMOTE.search(city):
        return "remote" if (remote or city) else ""
    return CITY_ALIASES.get(city, city)


def dedup_key(company: str, title: str, location: str, remote: bool = False) -> str:
    return f"{norm_company(company)}|{' '.join(tokens(title))}|{first_city(location, remote)}"


def dedup_prefix(company: str, title: str) -> str:
    """The company|title part of dedup_key, for finding the same job written with another place."""
    return f"{norm_company(company)}|{' '.join(tokens(title))}|"


# Indian states by the two-letter code Indeed uses ("KA, India"), with their cities from INDIA_CITIES.
INDIA_STATES = {
    "KA": ("karnataka", {"bengaluru", "mysuru", "mangaluru"}),
    "MH": ("maharashtra", {"mumbai", "navi mumbai", "thane", "pune", "nagpur", "nashik"}),
    "TS": ("telangana", {"hyderabad", "secunderabad"}),
    "TG": ("telangana", {"hyderabad", "secunderabad"}),
    "TN": ("tamil nadu", {"chennai", "coimbatore"}),
    "DL": ("delhi", {"delhi", "ncr"}),
    "HR": ("haryana", {"gurugram", "faridabad"}),
    "UP": ("uttar pradesh", {"noida", "greater noida", "ghaziabad", "lucknow", "kanpur"}),
    "WB": ("west bengal", {"kolkata"}),
    "GJ": ("gujarat", {"ahmedabad", "gandhinagar", "surat", "vadodara"}),
    "KL": ("kerala", {"kochi", "thiruvananthapuram"}),
    "RJ": ("rajasthan", {"jaipur"}),
    "MP": ("madhya pradesh", {"indore", "bhopal"}),
    "AP": ("andhra pradesh", {"visakhapatnam"}),
    "OR": ("odisha", {"bhubaneswar"}),
    "OD": ("odisha", {"bhubaneswar"}),
    "CH": ("chandigarh", {"chandigarh"}),
    "PB": ("punjab", {"mohali"}),
    "GA": ("goa", {"goa", "panaji"}),
    "UK": ("uttarakhand", {"dehradun"}),
    "UL": ("uttarakhand", {"dehradun"}),
    "BR": ("bihar", {"patna"}),
}
_CITY_STATES: dict[str, set[str]] = {}
for _code, (_name, _cities) in INDIA_STATES.items():
    for _city in _cities:
        _CITY_STATES.setdefault(_city, set()).add(_code)
_STATE_NAMES: dict[str, set[str]] = {}
for _code, (_name, _cities) in INDIA_STATES.items():
    _STATE_NAMES.setdefault(_name, set()).add(_code)
_STATE_CODE_LOC = re.compile(r"^\s*([A-Z]{2})\s*,\s*India\b")
_PLACE_WORDS = re.compile(r"\b(?:remote|hybrid|onsite|on[\s-]?site|wfh|work from home|anywhere|india|in)\b|[^\w]+", re.I)


def place(location: str, remote: bool = False) -> tuple[str, Any]:
    """Where a posting is, coarse enough to tell 'the same job written differently' apart.

    ('city', 'bengaluru'), ('state', {'KA'}) for "KA, India" or "Karnataka",
    ('india', '') for "India" / "Remote (India)", ('any', '') for bare "Remote" or nothing,
    ('other', first_city) for anything else (a city abroad).
    """
    loc = location or ""
    found = [CITY_ALIASES.get(m.lower(), m.lower()) for m in _INDIA.findall(loc)]
    for name in found:
        if name in _CITY_STATES:
            return "city", name
    for name in found:
        if name in _STATE_NAMES:
            return "state", _STATE_NAMES[name]
    code = _STATE_CODE_LOC.match(loc)
    if code and code.group(1) in INDIA_STATES:
        return "state", {c for c, (n, _) in INDIA_STATES.items() if n == INDIA_STATES[code.group(1)][0]}
    if found:  # "india" alone, or a city not mapped to a state
        city = next((n for n in found if n != "india"), "")
        return ("city", city) if city else ("india", "")
    if not _PLACE_WORDS.sub("", loc):
        return "any", ""
    return "other", first_city(loc)  # the city even when flagged remote: Ashby's remote "Tokyo, Japan"


def same_place(a: tuple[str, Any], b: tuple[str, Any]) -> bool:
    """Could two places be one posting? A vague place matches a specific one, two cities must agree."""
    if a[0] == "any" or b[0] == "any":
        return True
    if a[0] == "other" or b[0] == "other":
        return a == b
    if a[0] == "india" or b[0] == "india":
        return True
    if a[0] == "city" and b[0] == "city":
        return a[1] == b[1]
    if a[0] == "state" and b[0] == "state":
        return bool(a[1] & b[1])
    city, states = (a[1], b[1]) if a[0] == "city" else (b[1], a[1])
    return bool(_CITY_STATES.get(city, set()) & states)


# ---------- score ----------

MODEL_BUILDING = {"PyTorch", "TensorFlow", "Keras", "scikit-learn", "Machine Learning", "Deep Learning",
                  "Computer Vision", "NLP", "MLOps", "Hugging Face"}
EXP_FIT = {"good": 1.0, "unknown": 0.6, "stretch": 0.5, "over": 0.0}


def _title_fit(title: str, keywords: list[str]) -> float:
    if title_matches(title, keywords):
        return 1.0
    have = set(tokens(title))
    overlap = max((len(have & set(kt)) / len(kt) for k in keywords if (kt := tokens(k))), default=0)
    return overlap * 0.6


def _fit(exp_min: float | None, years: float | None, max_over: float) -> str:
    if years is None or exp_min is None:
        return "unknown"
    if exp_min <= years:  # "2+ years" with 2 years is a full fit
        return "good"
    if exp_min <= years + max_over:
        return "stretch"
    return "over"


LOW_PAY = 0.6  # a perfect skills match at half my salary is not a good job for me
THIN_POSTING = 400  # characters: a skills list and a line about the company, no real description


NO_TEXT = 40  # characters: the source gave no description (Naukri refused the page, for one)
# What to assume about the skills of a job without a text: a little under the middle of the jobs
# that have one (0.5 when the title names a skill of mine, 0.4 when it names none, 2026-12-23).
UNREAD_NAMED, UNREAD = 0.4, 0.25
FEW_SKILLS = 1 / 3  # matching less of what a posting lists than this is not a good match

# Titles that say the job is another stack. A frontend cousin of Angular is half a step away.
_OTHER_STACK = {"Java", "Spring", "Spring Boot", "PHP", "Laravel", "Symfony", "WordPress", "Magento", "Shopify", "Ruby",
                "Ruby on Rails", ".NET", "C#", "Go", "Rust", "Kotlin", "Swift", "Scala", "Haskell", "Elixir", "Perl",
                "Salesforce", "SAP", "ServiceNow", "Android", "iOS", "Flutter", "Dart", "React Native",
                "Objective-C", "MATLAB", "Unity"}
_NEAR_STACK = {"React", "Next.js", "Vue", "Nuxt", "Svelte"}
_OTHER_ROLE = re.compile(r"\bin test\b|\bsdet\b|\btest(?:ing)? engineer|\btester\b|\bqa\b|\bquality (?:assurance|engineer)|"
                         r"\b(?:technical|application|production|customer) support\b|\bsupport engineer", re.I)


def title_factor(title: str, mine: set[str]) -> tuple[float, str]:
    """(what the title takes off the score, why): 'Java Full Stack Developer' is not my job,
    'Java + Angular Developer' is half of it."""
    named = extract_skills(title)
    lacks = [x for x in named if x.lower() not in mine]
    has = len(lacks) < len(named)
    other, near = [x for x in lacks if x in _OTHER_STACK], [x for x in lacks if x in _NEAR_STACK]
    factor, why = 1.0, ""
    if other:
        factor, why = (0.85 if has else 0.7), f"title asks for {', '.join(other[:2])}"
    elif near:
        factor, why = (0.95 if has else 0.85), f"title asks for {', '.join(near[:2])}"
    if _OTHER_ROLE.search(title):
        factor, why = factor * 0.8, f"{why}, test or support role" if why else "test or support role"
    return round(factor, 2), why


def score_parts(job_skills: list[str], mine: set[str], title_fit: float, fit: str,
                model_building: bool, thin: bool = False, low_pay: bool = False, unread: bool = False,
                stack: tuple[float, str] = (1.0, "")) -> dict[str, Any]:
    """The score and how it was built (shown as "Why this score")."""
    matched = [x for x in job_skills if x.lower() in mine]
    coverage = len(matched) / max(len(job_skills), 5)
    if unread:  # nothing to read is not the same as nothing in common
        coverage = max(coverage, (UNREAD_NAMED if matched else UNREAD) * title_fit)
    parts = {"skills": round(55 * coverage, 1), "title": round(30 * title_fit, 1),
             "experience": round(15 * EXP_FIT[fit], 1)}
    score = sum(parts.values())
    applied = []
    if fit == "stretch":
        score *= 0.85
        applied.append("stretch x0.85")
    if fit == "over":
        score = min(score * 0.4, 35)
        applied.append("above your experience x0.4, max 35")
    if model_building:
        score *= 0.7
        applied.append("model-building role x0.7")
    if thin and fit == "unknown":
        # A short listing (an unread Instahyre entry) hides what it asks for: do not let a
        # skills list alone put it at the top. Reading the page later lifts this.
        score *= 0.8
        applied.append("short posting, years not stated x0.8")
    if not unread and len(job_skills) >= 4 and len(matched) < FEW_SKILLS * len(job_skills):
        score *= 0.9
        applied.append("you have under a third of its skills x0.9")
    if stack[0] < 1:
        score *= stack[0]
        applied.append(f"{stack[1]} x{stack[0]}")
    if unread:
        applied.append("no description to read, usual skills match assumed")
    if low_pay:
        score *= LOW_PAY
        applied.append(f"pays less than you earn now x{LOW_PAY}")
    return {"score": round(min(score, 100), 1), "parts": parts, "multipliers": applied,
            "matched": matched, "skills_found": len(job_skills)}


def score_job(title: str, description: str, my_skills: Iterable[str], keywords: Iterable[str],
              my_years: float | None, max_over: float = 1.0) -> dict[str, Any]:
    """Score one posting on its own (kept for callers and tests). derive() is the full version."""
    d = derive({"title": title, "description": description},
               {"skills": list(my_skills), "keywords": list(keywords), "years": my_years,
                "max_over": max_over})
    return {"score": d["score"], "matched": d["matched"], "missing": d["missing"], "fit": d["fit"]}


# ---------- profile ----------

TOP_PAYERS_CSV = Path(__file__).parent / "seed" / "top_payers.csv"


def top_payer_seed() -> list[tuple[str, list[str]]]:
    """(name, aliases) rows from app/seed/top_payers.csv."""
    if not TOP_PAYERS_CSV.is_file():
        return []
    with TOP_PAYERS_CSV.open(newline="", encoding="utf-8") as fh:
        return [(r["name"].strip(), [a.strip() for a in (r.get("aliases") or "").split("|") if a.strip()])
                for r in csv.DictReader(fh) if (r.get("name") or "").strip()]


def top_payer_names(names: Iterable[str]) -> set[str]:
    """Normalised names plus the CSV aliases of any listed name."""
    aliases = {norm_company(n): al for n, al in top_payer_seed()}
    out: set[str] = set()
    for name in names:
        key = norm_company(name)
        if key:
            out.add(key)
            out.update(norm_company(a) for a in aliases.get(key, []))
    return out


def profile() -> dict[str, Any]:
    """Everything derive() needs, read once."""
    settings = db.get_settings()
    resume = db.kv_get("resume") or {}
    skills = list(resume.get("skills", []))
    return {
        "skills": skills + implied(skills),  # NestJS on the resume covers a job asking for Node.js
        "years": resume.get("years"),
        "keywords": settings["title_keywords"],
        "exclude": settings.get("exclude_title_keywords", []),
        "max_over": float((settings.get("experience") or {}).get("max_over", 1.0)),
        "fx": money.current_rates(),
        "top_payers": top_payer_names(settings.get("top_payers", [])),
        "pay": facts.my_pay(),
    }


def below_pay(job: dict[str, Any], pay: float | None) -> bool:
    """The posting states its pay and even the top of the range is under what I earn now."""
    top = job.get("salary_inr_max")
    return bool(pay and top is not None and top < pay and job.get("salary_period") != "once"
                and job.get("job_type") != "part_time")


# Best match first, but a posting loses a point every two days after its first three (30 at most):
# early applicants get the replies, and a three-month-old listing is rarely still being filled.
BEST_FIRST_SQL = ("COALESCE(jobs.score - min(30, max(0, (julianday(date('now')) - julianday(substr("
                  "COALESCE(jobs.posted_at, jobs.first_seen), 1, 10)) - 3) * 0.5)), jobs.score - 30)")


def oldest_shown(settings: dict) -> str:
    """The first posting date still worth applying to ('' without a limit)."""
    days = int(settings.get("max_age_days") or 0)
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d") if days > 0 else ""


# ---------- one posting under two names ----------

SAME_TEXT = 0.7  # share of words two descriptions have in common


def text_words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", (text or "").lower()))


def text_overlap(one: set[str], two: set[str]) -> float:
    """Share of words two descriptions have in common, 0 to 1. Short texts say nothing: 0."""
    return len(one & two) / len(one | two) if min(len(one), len(two)) >= 20 else 0.0


def excluded(title: str, exclude: Iterable[str]) -> bool:
    """True when every token of some exclude entry is in the title ('HTML Developer' is not 'ml')."""
    return title_matches(title, [e for e in exclude if e and e.strip()])


# ---------- derive: every computed column in one place ----------

# Order matches the UPDATE/INSERT statements built from it.
DERIVED_COLUMNS = (
    "score", "matched", "missing", "senior", "intern", "level", "exp_min", "exp_max", "exp_source",
    "fit", "region", "salary_min", "salary_max", "salary_currency", "salary_period",
    "salary_inr_min", "salary_inr_max", "top_payer", "job_type",
)
_JSON_COLUMNS = {"matched", "missing"}
_SALARY_HINTS = ("salary_min", "salary_max", "salary_currency", "salary_period")


def _salary(job: dict[str, Any], fx: dict[str, float]) -> dict[str, Any]:
    empty = {k: None for k in (*_SALARY_HINTS, "salary_inr_min", "salary_inr_max")}
    parsed = None
    if job.get("salary_currency") and job.get("salary_max") is not None:
        low = job.get("salary_min") if job.get("salary_min") is not None else job["salary_max"]
        parsed = {"min": float(low), "max": float(job["salary_max"]),
                  "currency": str(job["salary_currency"]).upper(), "period": job.get("salary_period") or "year"}
    elif (job.get("salary") or "").strip():
        parsed = money.parse_salary(job["salary"], job.get("salary_currency"), set(fx) | money.KNOWN_CODES)
    else:
        parsed = money.salary_from_description(job.get("description"))
    if not parsed:
        return empty
    if parsed["min"] > parsed["max"]:
        parsed["min"], parsed["max"] = parsed["max"], parsed["min"]
    inr = money.inr_range(parsed, fx)
    if inr is None and parsed["currency"] in fx:
        return empty  # converts to something absurd: drop it rather than show a wrong figure
    return {"salary_min": parsed["min"], "salary_max": parsed["max"], "salary_currency": parsed["currency"],
            "salary_period": parsed["period"], "salary_inr_min": inr[0] if inr else None,
            "salary_inr_max": inr[1] if inr else None}


def derive(job: dict[str, Any], profile: dict[str, Any], breakdown: bool = False) -> dict[str, Any]:
    """Every computed column for one job. Pure: no database, no network.

    Reads title, description, location, remote, company, salary, plus optional
    structured hints from the source: exp_min, exp_max, level, salary_min,
    salary_max, salary_currency, salary_period, relocation, job_type.
    """
    title = job.get("title") or ""
    description = job.get("description") or ""

    from_title = title_level(title)
    if from_title == "intern" or job.get("level") == "intern" or is_internship_text(description):
        level = "intern"  # the title, the board's job type, or the text says internship
    else:
        level = senior_most(job.get("level") or "", from_title)
    if job.get("exp_min") is not None:
        exp_min, exp_max, exp_source = float(job["exp_min"]), job.get("exp_max"), "source"
        exp_max = float(exp_max) if exp_max is not None else None
    elif (got := experience_range(description)) is not None:
        (exp_min, exp_max), exp_source = got, "text"
    elif level in LEVEL_YEARS:
        exp_min, exp_max, exp_source = LEVEL_YEARS[level], None, "title"
    else:
        exp_min, exp_max, exp_source = None, None, ""
    fit = _fit(exp_min, profile.get("years"), float(profile.get("max_over", 1.0)))

    mine = {x.lower() for x in profile.get("skills") or []}
    job_skills = extract_skills(f"{title}\n{description}")
    model_building = (len(MODEL_BUILDING & set(job_skills)) >= 2
                      and not MODEL_BUILDING & {x for x in profile.get("skills") or []})
    salary = _salary(job, profile.get("fx") or money.FALLBACK_INR_PER)
    kind = job_type(title, description, job.get("job_type"))
    parts = score_parts(job_skills, mine, _title_fit(title, list(profile.get("keywords") or [])),
                        fit, model_building, thin=len(description) < THIN_POSTING,
                        unread=len(description.strip()) < NO_TEXT, stack=title_factor(title, mine),
                        low_pay=below_pay({**salary, "job_type": kind}, profile.get("pay")))

    company = norm_company(job.get("company") or "")
    out = {
        "score": parts["score"], "matched": parts["matched"],
        "missing": [x for x in job_skills if x.lower() not in mine],
        "senior": int(level in ("senior", "lead")), "intern": int(level == "intern"), "level": level,
        "exp_min": exp_min, "exp_max": exp_max, "exp_source": exp_source, "fit": fit,
        "region": classify_region(job.get("location") or "", bool(job.get("remote")), description,
                                  bool(job.get("relocation")), title),
        **salary,
        "top_payer": int(bool(company) and company in (profile.get("top_payers") or ())),
        "job_type": kind,
    }
    if breakdown:
        out["breakdown"] = {**{k: parts[k] for k in ("parts", "multipliers", "skills_found")},
                            "matched": len(parts["matched"]), "fit": fit, "exp_source": exp_source,
                            "model_building": model_building}
    return out


def derived_values(d: dict[str, Any]) -> tuple:
    """derive() output as a tuple in DERIVED_COLUMNS order, JSON-encoding the lists."""
    return tuple(json.dumps(d[c]) if c in _JSON_COLUMNS else d[c] for c in DERIVED_COLUMNS)


DERIVED_SET = ", ".join(f"{c} = ?" for c in DERIVED_COLUMNS)


def stored_hints(row: Any) -> dict[str, Any]:
    """Structured values a source gave earlier, so re-deriving a stored row does not lose them.

    A level that differs from what the title implies came from the source; region 'abroad'
    only comes from a relocation board; job_type_hint is the board's own employment type.
    """
    keys = row.keys()
    hints: dict[str, Any] = {}
    if "job_type_hint" in keys and row["job_type_hint"]:
        hints["job_type"] = row["job_type_hint"]
    if "exp_source" in keys and row["exp_source"] == "source":
        hints.update(exp_min=row["exp_min"], exp_max=row["exp_max"])
    if "level" in keys and row["level"] and row["level"] != title_level(row["title"]):
        hints["level"] = row["level"]
    if "region" in keys and row["region"] == "abroad":
        hints["relocation"] = True
    if "salary_currency" in keys and row["salary_currency"] and not (row["salary"] or "").strip():
        hints.update({k: row[k] for k in _SALARY_HINTS})
    return hints


_ROW_INPUTS = ("id, title, description, location, remote, company, salary, exp_min, exp_max, "
               "exp_source, level, region, salary_min, salary_max, salary_currency, salary_period, job_type_hint")
RECOMPUTE_BATCH = 500


def row_job(row: Any) -> dict[str, Any]:
    """A stored row back as derive() input, structured hints included."""
    job = {k: row[k] for k in ("title", "description", "location", "remote", "company", "salary")}
    return {**job, **stored_hints(row)}


def recompute_all() -> int:
    """Re-derive every stored job. Called when the resume, roles, keywords or schema change.

    Works in batches of RECOMPUTE_BATCH rows, committing each, so the app stays usable.
    """
    p = profile()
    done, last_id = 0, 0
    while True:
        with db.connect() as conn:
            rows = conn.execute(f"SELECT {_ROW_INPUTS} FROM jobs WHERE id > ? ORDER BY id LIMIT ?",
                                (last_id, RECOMPUTE_BATCH)).fetchall()
            for row in rows:
                d = derive(row_job(row), p)
                conn.execute(f"UPDATE jobs SET {DERIVED_SET} WHERE id = ?",
                             (*derived_values(d), row["id"]))
        if not rows:
            return done
        done += len(rows)
        last_id = rows[-1]["id"]


rescore_all = recompute_all  # old name, kept for existing callers and tests


def breakdown(row: Any) -> dict[str, Any]:
    """Why a stored job has its score, for the detail pane."""
    return derive(row_job(row), profile(), breakdown=True)["breakdown"]


# ---------- what the list shows by default ----------

def visibility(settings: dict, *, senior: bool | None = None, intern: bool | None = None,
               over: bool | None = None, restricted: bool | None = None,
               closed: bool | None = None, old: bool | None = None) -> tuple[list[str], list[Any]]:
    """The default hides (senior, intern, above my experience, remote for other countries, closed,
    posted too long ago). Jobs I saved or applied to are never too old.

    One definition, used by the list, the stats tiles, the source/region dropdown counts and
    the alerts, so the numbers always agree with what the list shows.
    """
    where: list[str] = []
    args: list[Any] = []
    if not (settings["show_senior"] if senior is None else senior):
        where.append("senior = 0")
    if not (settings["show_intern"] if intern is None else intern):
        where.append("intern = 0")
    if not (settings["experience"]["show_over"] if over is None else over):
        where.append("fit != 'over'")
    if not (settings.get("show_restricted_remote") if restricted is None else restricted):
        where.append("region != 'remote_restricted'")
    hide_closed = settings["hide_closed"] if closed is None else not closed
    if hide_closed:
        where.append("closed_at IS NULL")
    since = "" if old else oldest_shown(settings)
    if since:
        where.append("(status != 'new' OR substr(COALESCE(posted_at, first_seen), 1, 10) >= ?)")
        args.append(since)
    return where, args
