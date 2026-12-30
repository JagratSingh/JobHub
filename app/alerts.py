"""Telegram alerts: one message at the end of a sync when strong new matches arrived. Off by default.

Setup (shown under Settings, Automation): create a bot with @BotFather, paste its token, send the
bot any message, then "Find my chat" reads that message to learn the chat id.

What leaves the machine: the title, company, place, pay and link of each matching job, sent to
Telegram's Bot API. The token never goes into an error message or the database's kv log.
"""
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from . import db, matching, money

API = "https://api.telegram.org"
LOOKBACK_HOURS = 48     # never alert about jobs first seen longer ago than this
MAX_TEXT = 3900         # Telegram allows 4096 characters
TOKEN_RE = re.compile(r"\d{5,}:[\w-]{20,}")
CHAT_RE = re.compile(r"-?\d{1,20}|@\w{4,64}")
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests swap in a mock
TYPE_LABELS = {"contract": "Contract", "part_time": "Part-time"}


class AlertError(Exception):
    """Telegram refused or could not be reached. The text is safe to show (no token in it)."""


def credentials(settings: dict | None = None) -> tuple[str, str]:
    """(token, chat id) from Settings, falling back to TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID."""
    a = (settings or db.get_settings()).get("alerts") or {}
    token = (a.get("telegram_token") or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    chat = str(a.get("telegram_chat_id") or os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    return token, chat


async def _call(token: str, method: str, transport: httpx.AsyncBaseTransport | None = None,
                **payload: Any) -> dict[str, Any]:
    if not TOKEN_RE.fullmatch(token or ""):
        raise AlertError("That does not look like a bot token (it should be like 123456789:AA...).")
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport or TRANSPORT,
                                     headers={"User-Agent": "JobHub"}) as client:
            response = await client.post(f"{API}/bot{token}/{method}", json=payload)
    except httpx.HTTPError as exc:  # str(exc) can carry the URL, and the URL carries the token
        raise AlertError(f"Could not reach Telegram ({type(exc).__name__})") from None
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict) or not data.get("ok"):
        reason = data.get("description") if isinstance(data, dict) else None
        raise AlertError(str(reason or f"HTTP {response.status_code}").replace(token, "<token>")[:200])
    return data


async def send(token: str, chat: str, text: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
    if not CHAT_RE.fullmatch(chat or ""):
        raise AlertError("Set the chat id first (Find my chat).")
    await _call(token, "sendMessage", transport, chat_id=chat, text=text[:4096],
                disable_web_page_preview=True)


async def find_chats(token: str, transport: httpx.AsyncBaseTransport | None = None) -> list[dict[str, str]]:
    """Chats that wrote to the bot recently (newest last). Empty until someone sends it a message."""
    data = await _call(token, "getUpdates", transport)
    chats: dict[str, dict[str, str]] = {}
    for update in data.get("result") or []:
        if not isinstance(update, dict):
            continue
        message = update.get("message") or update.get("edited_message") or update.get("channel_post") or {}
        chat = message.get("chat") if isinstance(message, dict) else None
        if not isinstance(chat, dict) or chat.get("id") is None:
            continue
        name = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
        key = str(chat["id"])
        chats.pop(key, None)
        chats[key] = {"id": key, "name": name or chat.get("username") or "", "type": str(chat.get("type") or "")}
    return list(chats.values())[-5:]


def _since(alerts: dict) -> str:
    floor = (datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return max(floor, alerts.get("enabled_at") or "")


def pick(settings: dict) -> tuple[list[dict[str, Any]], list[int]]:
    """(the jobs to name, every matching id): new, shown by default, strong, not alerted yet."""
    a = settings.get("alerts") or {}
    hide, args = matching.visibility(settings)
    where = " AND ".join(["status = 'new'", "alerted_at IS NULL", "first_seen >= ?", "score >= ?", *hide])
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, company, location, url, url_direct, score, salary_inr_min, salary_inr_max, "
            f"salary_currency, salary_period, job_type FROM jobs WHERE {where} ORDER BY score DESC, id",
            (_since(a), float(a.get("min_score", 75)), *args)).fetchall()
    limit = max(1, int(a.get("max_per_sync") or 10))
    return [dict(r) for r in rows[:limit]], [r["id"] for r in rows]


def message(jobs: list[dict[str, Any]], total: int) -> str:
    lines = [f"JobHub: {total} strong new match{'es' if total != 1 else ''}", ""]
    for job in jobs:
        pay = money.inr_label(job)
        if pay and job.get("salary_currency") == "INR":
            pay = pay.removeprefix("≈ ")
        where = " · ".join(x for x in (job["company"], job["location"][:60], pay or "",
                                         TYPE_LABELS.get(job.get("job_type") or "", "")) if x)
        block = [f"{round(job['score'])} · {job['title'][:120]}", where, job.get("url_direct") or job["url"], ""]
        if len("\n".join(lines + block)) > MAX_TEXT:
            break
        lines += block
    shown = (len(lines) - 2) // 4
    if total > shown:
        lines.append(f"…and {total - shown} more in JobHub.")
    return "\n".join(lines).strip()


async def after_sync(transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any] | None:
    """Called by run_sync once the sync is stored. Records the outcome in kv 'last_alert'."""
    settings = db.get_settings()
    a = settings.get("alerts") or {}
    if not a.get("enabled"):
        return None
    token, chat = credentials(settings)
    if not token or not chat:
        out = {"at": db.now(), "sent": 0, "error": "Alerts are on but the bot token or chat id is missing."}
        db.kv_set("last_alert", out)
        return out
    jobs, ids = pick(settings)
    if not ids:
        return None
    try:
        await send(token, chat, message(jobs, len(ids)), transport)
    except AlertError as exc:
        out = {"at": db.now(), "sent": 0, "error": str(exc)}
        db.kv_set("last_alert", out)
        return out
    with db.connect() as conn:  # every match counts as told: the message says how many more there are
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            conn.execute(f"UPDATE jobs SET alerted_at = ? WHERE id IN ({','.join('?' * len(chunk))})",
                         (db.now(), *chunk))
    out = {"at": db.now(), "sent": len(ids), "error": None}
    db.kv_set("last_alert", out)
    return out
