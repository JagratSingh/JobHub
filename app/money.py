"""Salary text to numbers, and numbers to Indian rupees.

Rates by Exchange Rate API (https://www.exchangerate-api.com), with the ECB rates from
Frankfurter as a fallback and shipped constants as a last resort.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

# INR per one unit of each currency, 2026-11-11. Used only when both rate services fail.
FALLBACK_INR_PER = {"INR": 1.0, "USD": 93.96, "EUR": 105.09, "GBP": 125.68, "JPY": 0.593,
                    "SGD": 73.36, "AED": 25.58, "CAD": 66.32, "AUD": 64.63}
PROVIDERS = (
    ("Exchange Rate API", "https://open.er-api.com/v6/latest/INR"),
    ("Frankfurter (ECB)", "https://api.frankfurter.dev/v1/latest?base=INR"),
)
REFRESH_HOURS = 12

KNOWN_CODES = {
    "INR", "USD", "EUR", "GBP", "JPY", "SGD", "AED", "CAD", "AUD", "CHF", "PLN", "BRL", "HKD", "NZD",
    "SEK", "NOK", "DKK", "ZAR", "MXN", "CNY", "KRW", "ILS", "TRY", "PHP", "IDR", "MYR", "THB", "VND",
    "CZK", "HUF", "RON", "NGN", "KES", "EGP", "ARS", "COP", "CLP", "PKR", "BDT", "LKR", "SAR", "QAR",
    "TWD", "UAH", "PEN", "BGN", "ISK",
}
# Longest first: "US$" before "S$", "CA$" before "A$" and "$".
SYMBOLS = (("US$", "USD"), ("CA$", "CAD"), ("AU$", "AUD"), ("HK$", "HKD"), ("R$", "BRL"),
           ("C$", "CAD"), ("A$", "AUD"), ("S$", "SGD"), ("zł", "PLN"), ("₹", "INR"), ("€", "EUR"),
           ("£", "GBP"), ("¥", "JPY"), ("Rs.", "INR"), ("$", "USD"))
_CODE = re.compile(r"(?<![A-Za-z])([A-Z]{3})(?![A-Za-z])")
_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|m|lpa|lakhs?|lacs?|l|cr|crores?)?(?![a-z])", re.I)
_MULT = {"k": 1e3, "m": 1e6, "l": 1e5, "lpa": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
         "cr": 1e7, "crore": 1e7, "crores": 1e7}
_PERIODS = (
    ("once", re.compile(r"one[\s-]?time|per task|\bfixed\b", re.I)),
    ("hour", re.compile(r"\b(?:hour|hr|hourly)\b|/\s*h(?:ou)?r\b", re.I)),
    ("day", re.compile(r"\b(?:day|daily)\b|/\s*day", re.I)),
    ("week", re.compile(r"\b(?:week|weekly)\b|/\s*wk", re.I)),
    ("month", re.compile(r"\b(?:month|monthly|mo)\b|/\s*mo", re.I)),
    ("year", re.compile(r"\b(?:year|yearly|annual|annually|annum|yr|lpa)\b|p\.\s?a\.|/\s*yr", re.I)),
)
_FACTOR = {"year": 1.0, "month": 12.0, "week": 52.0, "day": 260.0, "hour": 2080.0}
MIN_INR, MAX_INR = 50_000, 50 * 10_000_000

# Strict patterns for a salary written inside a description (no salary field at all).
_DESC_RANGE = re.compile(
    r"(\d{1,3}(?:\.\d)?)\s*(?:-|–|to)\s*(\d{1,3}(?:\.\d)?)\s*"
    r"(?:LPA|lakhs?\s*(?:per annum|p\.?a\.?)|L\s*(?:per annum|p\.?a\.?))", re.I)
_DESC_SINGLE = re.compile(r"(?:CTC|salary|compensation)[^.\n]{0,40}?(\d{1,3}(?:\.\d)?)\s*LPA", re.I)


def _currency(text: str, hint: str | None, codes: set[str]) -> str | None:
    for m in _CODE.finditer(text):
        if m.group(1) in codes:
            return m.group(1)
    for symbol, code in SYMBOLS:
        if symbol in text:
            return code
    if hint:
        return hint.upper()
    if re.search(r"\d\s*(?:lpa|lakhs?|lacs?|crores?|cr)\b", text, re.I):
        return "INR"  # lakh and crore are Indian units
    return None


def annual_factor(period: str | None) -> float | None:
    return _FACTOR.get(period or "")


def parse_salary(text: str | None, currency_hint: str | None = None,
                 codes: set[str] | None = None) -> dict[str, Any] | None:
    """{'min', 'max', 'currency', 'period'} or None when the text is missing or ambiguous."""
    if not text or not isinstance(text, str):
        return None
    text = text.split("•")[0].strip()
    currency = _currency(text, currency_hint, codes or KNOWN_CODES)
    if not currency:
        return None
    found: list[tuple[float, str]] = []
    for m in _NUM.finditer(text):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        found.append((value, (m.group(2) or "").lower()))
        if len(found) == 2:
            break
    if not found:
        return None
    if len(found) == 2 and found[1][1] and not found[0][1] and found[0][0] < found[1][0] * 10:
        found[0] = (found[0][0], found[1][1])  # "12-18 LPA", "$100-150K": one unit for the range
    unit_year = any(u == "lpa" for _, u in found)
    numbers = [v * _MULT.get(u, 1.0) for v, u in found]
    low, high = (numbers[0], numbers[-1])
    if low > high:
        low, high = high, low
    period = "year" if unit_year else next((p for p, rx in _PERIODS if rx.search(text)), None)
    if not period:
        threshold = 100_000 if currency == "INR" else 10_000
        if high < threshold:
            return None  # "$140 - $245": per hour? per day? leave it
        period = "year"
    if low <= 0:
        low = high
    return {"min": low, "max": high, "currency": currency, "period": period}


def salary_from_description(text: str | None) -> dict[str, Any] | None:
    """Only explicit "12-18 LPA" style figures. A wrong salary is worse than none."""
    if not text:
        return None
    m = _DESC_RANGE.search(text)
    if m:
        low, high = float(m.group(1)) * 1e5, float(m.group(2)) * 1e5
        return {"min": min(low, high), "max": max(low, high), "currency": "INR", "period": "year"}
    m = _DESC_SINGLE.search(text)
    if m:
        value = float(m.group(1)) * 1e5
        return {"min": value, "max": value, "currency": "INR", "period": "year"}
    return None


def to_inr(amount: float | None, currency: str | None, rates: dict[str, float]) -> float | None:
    if amount is None or not currency:
        return None
    rate = 1.0 if currency == "INR" else rates.get(currency)
    return amount * rate if rate else None


def inr_range(salary: dict[str, Any], rates: dict[str, float]) -> tuple[float, float] | None:
    """Annualised INR (period 'once' is converted but not annualised). None if unknown or absurd."""
    low, high = to_inr(salary["min"], salary["currency"], rates), to_inr(salary["max"], salary["currency"], rates)
    if low is None or high is None:
        return None
    if salary["period"] == "once":
        return low, high
    factor = annual_factor(salary["period"])
    if not factor:
        return None
    low, high = low * factor, high * factor
    if high < MIN_INR or low > MAX_INR:
        return None
    return low, high


def _trim(value: float, places: int) -> str:
    return f"{value:.{places}f}".rstrip("0").rstrip(".")


def _indian_grouping(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def format_inr(amount: float) -> str:
    """1250000 -> '₹12.5 L', 12000000 -> '₹1.2 Cr', 85000 -> '₹85,000'."""
    if amount >= 1e7:
        return f"₹{_trim(amount / 1e7, 2)} Cr"
    if amount >= 1e5:
        return f"₹{_trim(amount / 1e5, 1)} L"
    return f"₹{_indian_grouping(round(amount))}"


def inr_label(row: Any) -> str | None:
    """'≈ ₹83.5 L – ₹1.25 Cr / yr' for a job row with salary_inr_min/max and salary_period."""
    try:
        low, high, period = row["salary_inr_min"], row["salary_inr_max"], row["salary_period"]
    except (KeyError, IndexError):
        return None
    if low is None or high is None:
        return None
    if period == "hour":
        low, high, suffix = low / 2080, high / 2080, " / hr"
    elif period == "once":
        suffix = " one-time"
    else:
        suffix = " / yr"
    text = format_inr(low) if round(low) == round(high) else f"{format_inr(low)} – {format_inr(high)}"
    return f"≈ {text}{suffix}"


# ---------- exchange rates ----------

def _parse_rates(data: dict) -> dict[str, float]:
    rates = data.get("rates") or {}
    out = {"INR": 1.0}
    for code, per_inr in rates.items():
        try:
            if float(per_inr) > 0:
                out[code.upper()] = 1.0 / float(per_inr)
        except (TypeError, ValueError):
            continue
    return out


async def fetch_rates(client: httpx.AsyncClient) -> tuple[str, dict[str, float]]:
    """(provider name, INR per unit). Tries each provider, then the shipped constants."""
    from .sync import get_json
    for name, url in PROVIDERS:
        try:
            data = await get_json(client, url, retries=1)
        except Exception:
            continue
        if data.get("result", "success") == "success":
            rates = _parse_rates(data)
            if len(rates) > 5 and "USD" in rates:
                return name, {**FALLBACK_INR_PER, **rates}
    return "Built-in rates (2026-11-11)", dict(FALLBACK_INR_PER)


def _fresh(fetched: str | None) -> bool:
    if not fetched:
        return False
    try:
        then = datetime.strptime(fetched, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return datetime.now(timezone.utc) - then < timedelta(hours=REFRESH_HOURS)


async def refresh_rates(client: httpx.AsyncClient, force: bool = False) -> bool:
    """Refresh kv['fx'] at most every 12 hours. Re-runs INR columns when rates changed."""
    from . import db
    current = db.kv_get("fx") or {}
    if not force and _fresh(current.get("fetched")) and current.get("source", "").startswith("Exchange"):
        return False
    source, rates = await fetch_rates(client)
    if current.get("inr_per") and source.startswith("Built-in") and not current["source"].startswith("Built-in"):
        return False  # keep yesterday's real rates rather than the shipped constants
    db.kv_set("fx", {"fetched": db.now(), "source": source, "inr_per": rates})
    if rates != current.get("inr_per"):
        reconvert(rates)
        return True
    return False


def reconvert(rates: dict[str, float]) -> int:
    """Recompute the INR columns for every job with a parsed salary. No re-scoring."""
    from . import db
    n = 0
    with db.connect() as conn:
        rows = conn.execute("SELECT id, salary_min, salary_max, salary_currency, salary_period FROM jobs "
                            "WHERE salary_currency IS NOT NULL").fetchall()
        for r in rows:
            got = inr_range({"min": r["salary_min"], "max": r["salary_max"],
                             "currency": r["salary_currency"], "period": r["salary_period"]}, rates)
            conn.execute("UPDATE jobs SET salary_inr_min = ?, salary_inr_max = ? WHERE id = ?",
                         (got[0] if got else None, got[1] if got else None, r["id"]))
            n += 1
    return n


def current_rates() -> dict[str, float]:
    from . import db
    return (db.kv_get("fx") or {}).get("inr_per") or dict(FALLBACK_INR_PER)
