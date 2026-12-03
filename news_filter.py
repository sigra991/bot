"""Cached USD High-Impact economic calendar guard (Forex Factory / Fair Economy)."""

from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
from typing import Optional

import requests

CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE_TTL_HOURS = 6
logger = logging.getLogger("gold-signal-bot")


def load_or_refresh_calendar(
    cache_path: Path,
    now_utc: Optional[datetime] = None,
    timeout: int = 10,
) -> list[dict]:
    """Return cached weekly calendar events, refreshing at most once per 6 hours."""
    now = now_utc or datetime.now(timezone.utc)
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            fetched_at = datetime.fromisoformat(payload["fetched_at"])
            if now - fetched_at < timedelta(hours=CACHE_TTL_HOURS):
                return payload.get("events", [])
        except (ValueError, KeyError, OSError):
            pass

    try:
        resp = requests.get(CALENDAR_URL, timeout=timeout)
        resp.raise_for_status()
        events = resp.json()
        if not isinstance(events, list):
            raise ValueError("Format kalender bukan list JSON.")
        cache_path.write_text(
            json.dumps({"fetched_at": now.isoformat(), "events": events}),
            encoding="utf-8",
        )
        return events
    except Exception as exc:
        logger.warning("Gagal mengambil kalender news USD (fail-open): %s", exc)
        if cache_path.exists():
            try:
                return json.loads(cache_path.read_text(encoding="utf-8")).get("events", [])
            except (ValueError, OSError):
                pass
        return []


def check_high_impact_usd_news(
    events: list[dict],
    now_utc: datetime,
    pause_minutes: int = 45,
) -> tuple[bool, Optional[str]]:
    """Return (True, event_title) if now_utc is within +/- pause_minutes of a USD High event."""
    if pause_minutes <= 0:
        return False, None

    window = timedelta(minutes=pause_minutes)
    for event in events:
        if event.get("country") != "USD" or event.get("impact") != "High":
            continue
        raw_date = event.get("date")
        if not raw_date:
            continue
        try:
            event_dt = datetime.fromisoformat(raw_date).astimezone(timezone.utc)
        except ValueError:
            continue
        if abs(now_utc - event_dt) <= window:
            title = str(event.get("title") or "USD High-Impact News")
            return True, title
    return False, None
