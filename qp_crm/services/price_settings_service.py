"""Global price settings: stale-price marker.

A regular price becomes "stale" when its ``prices.date`` is older than the
configured number of days (default 180, range 1-999).  The setting is
global (stored in ``global_settings``), so the Product list, Sale pricelist,
Quick update, price history and the offer form all agree on the same rule.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from qp_crm.shared.db import get_db

STALE_ENABLED_KEY = "stale_price_enabled"
STALE_DAYS_KEY = "stale_price_days"
DEFAULT_STALE_DAYS = 180
MIN_STALE_DAYS = 1
MAX_STALE_DAYS = 999

LOCAL_TZ = ZoneInfo("Europe/Belgrade")


def business_today():
    return datetime.now(LOCAL_TZ).date()


def parse_days(value):
    """Return an integer in 1..999, or None when the value is invalid."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or not text.isdigit():
        return None
    days = int(text)
    if days < MIN_STALE_DAYS or days > MAX_STALE_DAYS:
        return None
    return days


def get_settings(conn=None):
    own_connection = conn is None
    if own_connection:
        conn = get_db()
    try:
        rows = conn.execute(
            "SELECT key, value FROM global_settings WHERE key IN (?, ?);",
            (STALE_ENABLED_KEY, STALE_DAYS_KEY),
        ).fetchall()
    finally:
        if own_connection:
            conn.close()
    stored = {row["key"]: row["value"] for row in rows}
    enabled = str(stored.get(STALE_ENABLED_KEY, "")).strip().lower() in {
        "1", "true", "on", "yes",
    }
    days = parse_days(stored.get(STALE_DAYS_KEY))
    if days is None:
        days = DEFAULT_STALE_DAYS
    return {"enabled": enabled, "days": days}


def save_settings(cur, enabled, days):
    days = parse_days(days)
    if days is None:
        raise ValueError("Days must be an integer between 1 and 999.")
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (STALE_ENABLED_KEY, "1" if enabled else "0"),
    )
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (STALE_DAYS_KEY, str(days)),
    )
    return {"enabled": bool(enabled), "days": days}


def cutoff_date(settings=None, today=None):
    settings = settings or get_settings()
    today = today or business_today()
    return (today - timedelta(days=settings["days"])).isoformat()


def is_stale_price(price_date, settings=None, today=None):
    if not price_date:
        return False
    settings = settings or get_settings()
    if not settings["enabled"]:
        return False
    try:
        price_day = date.fromisoformat(str(price_date)[:10])
    except ValueError:
        return False
    today = today or business_today()
    return price_day <= today - timedelta(days=settings["days"])


def sql_condition(settings=None, alias="pr", today=None):
    """SQL clause + params for a current-price row joined as ``alias``.

    Returns (None, []) when the setting is off.  The comparison is
    "date <= today - N days" (N or more days old), using the local business
    date.
    """
    settings = settings or get_settings()
    if not settings["enabled"]:
        return None, []
    return (
        f"{alias}.date IS NOT NULL AND date({alias}.date) <= ?",
        [cutoff_date(settings, today)],
    )
