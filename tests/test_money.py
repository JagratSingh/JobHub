"""Salary parsing and INR conversion."""
import asyncio

import httpx
import pytest

from app import money

R = money.FALLBACK_INR_PER  # USD 93.96, EUR 105.09, ...

TABLE = [
    ("INR 1500000 - 2000000 yearly", (1_500_000, 2_000_000, "INR", "year")),
    ("INR 180000 - 230000 monthly", (180_000, 230_000, "INR", "month")),
    ("₹1,000,000 - ₹1,200,000", (1_000_000, 1_200_000, "INR", "year")),
    ("$100K – $150K • Offers Equity", (100_000, 150_000, "USD", "year")),
    ("$104,148 – $177,600", (104_148, 177_600, "USD", "year")),
    ("$1.7K – $2.2K per month", (1_700, 2_200, "USD", "month")),
    ("$10K per month", (10_000, 10_000, "USD", "month")),
    ("€200 – €250 per hour", (200, 250, "EUR", "hour")),
    ("$90 - $140 hourly", (90, 140, "USD", "hour")),
    ("$100 - $120 one-time", (100, 120, "USD", "once")),
    ("$80,000 - $90,000", (80_000, 90_000, "USD", "year")),
    ("$3.5k–$5k/month", (3_500, 5_000, "USD", "month")),
    ("$170k - $200k", (170_000, 200_000, "USD", "year")),
    ("$1000 per task", (1_000, 1_000, "USD", "once")),
    ("12-18 LPA", (1_200_000, 1_800_000, "INR", "year")),
    ("₹15 Lakhs", (1_500_000, 1_500_000, "INR", "year")),
    ("₹1.2 Cr", (12_000_000, 12_000_000, "INR", "year")),
    ("US$54k - US$90k", (54_000, 90_000, "USD", "year")),
    ("CA$120,000", (120_000, 120_000, "CAD", "year")),
]


@pytest.mark.parametrize("text,want", TABLE)
def test_parse_table(text, want):
    got = money.parse_salary(text)
    assert got is not None, text
    assert (got["min"], got["max"], got["currency"], got["period"]) == want


@pytest.mark.parametrize("text", ["70K-80K", "$140 – $245 • Offers Equity", "", None, "Competitive", "DOE"])
def test_ambiguous_is_none(text):
    assert money.parse_salary(text) is None


def test_currency_hint():
    assert money.parse_salary("70K-80K", "EUR")["currency"] == "EUR"


def test_format_inr():
    assert money.format_inr(1_250_000) == "₹12.5 L"
    assert money.format_inr(12_000_000) == "₹1.2 Cr"
    assert money.format_inr(85_000) == "₹85,000"
    assert money.format_inr(12_500_000) == "₹1.25 Cr"


def test_acceptance_labels():
    usd = money.parse_salary("$120K – $200K")
    low, high = money.inr_range(usd, R)
    assert money.inr_label({"salary_inr_min": low, "salary_inr_max": high, "salary_period": "year"}) == \
        "≈ ₹1.13 Cr – ₹1.88 Cr / yr"
    hourly = money.parse_salary("$90 - $140 hourly")
    low, high = money.inr_range(hourly, R)
    assert low == pytest.approx(90 * 93.96 * 2080)  # annualised for sorting and the LPA filter
    assert money.inr_label({"salary_inr_min": low, "salary_inr_max": high, "salary_period": "hour"}) == \
        "≈ ₹8,456 – ₹13,154 / hr"


def test_once_is_not_annualised():
    task = money.parse_salary("$1000 per task")
    assert money.inr_range(task, R) == (93_960, 93_960)


def test_absurd_values_dropped():
    assert money.inr_range({"min": 1, "max": 2, "currency": "USD", "period": "month"}, R) is None


def test_description_only_strict_patterns():
    assert money.salary_from_description("CTC: 12-18 LPA for the right person")["max"] == 1_800_000
    assert money.salary_from_description("Salary up to 25 LPA")["min"] == 2_500_000
    assert money.salary_from_description("We raised $25M and have 300 employees") is None


def test_derive_shows_inr_once_for_inr_salaries():
    from app import matching
    d = matching.derive({"title": "Backend Engineer", "salary": "INR 1500000 - 2000000 yearly"},
                        {"skills": [], "keywords": [], "years": 2, "fx": R})
    assert d["salary_currency"] == "INR" and d["salary_inr_max"] == 2_000_000


def _rates(handler):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await money.fetch_rates(client)
    return asyncio.run(go())


def test_rates_primary():
    name, rates = _rates(lambda r: httpx.Response(200, json={
        "result": "success", "rates": {"INR": 1, "USD": 0.0105, "EUR": 0.0095, "GBP": 0.008, "JPY": 1.7, "AED": 0.039}}))
    assert name == "Exchange Rate API" and rates["USD"] == pytest.approx(1 / 0.0105)


def test_rates_fallback_order():
    def handler(request):
        if request.url.host == "open.er-api.com":
            return httpx.Response(500)
        return httpx.Response(200, json={"base": "INR", "rates": {"USD": 0.0106, "EUR": 0.0095, "GBP": 0.008,
                                                                  "JPY": 1.7, "SGD": 0.0137}})
    name, rates = _rates(handler)
    assert name.startswith("Frankfurter") and rates["USD"] == pytest.approx(1 / 0.0106)
    assert rates["AED"] == R["AED"]  # ECB has no AED: the shipped constant fills it

    name, rates = _rates(lambda r: httpx.Response(503))
    assert name.startswith("Built-in") and rates == R
