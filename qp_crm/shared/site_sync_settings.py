"""Runtime Website Sync settings (Admin -> Website Sync).

The values in qp_crm.shared.config (environment / deployment defaults) are
only the FALLBACKS. An admin can override them on Admin -> Website Sync or
through PUT /api/v1/sync/settings; overrides live in global_settings and
apply to the next sync request without a restart. All sync code reads the
effective values through get_site_sync_settings() so the admin form, the
API/MCP and the sync worker share one validator and cannot drift apart.
"""

import base64
import hashlib
import json
import os
from datetime import date, datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken

from .config import (
    SITE_BASE_URL,
    SITE_MAX_DESC_LEN,
    SITE_PER_PAGE,
    SITE_RETRIES,
    SITE_TIMEOUT,
)
from .db import get_db


# public (form / API) name -> global_settings key
SITE_SYNC_SETTING_KEYS = {
    "base_url": "site_sync_base_url",
    "per_page": "site_sync_per_page",
    "timeout": "site_sync_timeout",
    "retries": "site_sync_retries",
    "max_desc_len": "site_sync_max_desc_len",
}

SITE_SYNC_DEFAULTS = {
    "base_url": SITE_BASE_URL,
    "per_page": SITE_PER_PAGE,
    "timeout": SITE_TIMEOUT,
    "retries": SITE_RETRIES,
    "max_desc_len": SITE_MAX_DESC_LEN,
}

# WooCommerce REST credentials are NOT part of SITE_SYNC_SETTING_KEYS: the
# general "reset to defaults" must not wipe them, and the public settings
# response must never expose the secret. They can still be changed through
# Admin -> Website Sync and PUT /api/v1/sync/settings.
WOO_CREDENTIAL_SETTING_KEYS = {
    "woo_consumer_key": "site_sync_woo_consumer_key",
    "woo_consumer_secret": "site_sync_woo_consumer_secret",
}

# WordPress Application Password credentials. They are used for the WP REST
# media upload (creating/updating products uses the WooCommerce key above).
# Kept separate from SITE_SYNC_SETTING_KEYS so the settings reset never wipes
# them, and the secret is write-only.
WP_CREDENTIAL_SETTING_KEYS = {
    "wp_username": "site_sync_wp_username",
    "wp_app_password": "site_sync_wp_app_password",
}

# Automatic price push schedule (user decision 2026-12-15): Off, or On with a
# daily / every-other-day / weekly recurrence and one or two times of day.
# The schedule is stored as one JSON object in global_settings.
PUSH_SCHEDULE_KEY = "site_sync_push_schedule"
PUSH_FREQUENCIES = ("daily", "every_other_day", "weekly")
WEEKDAY_CHOICES = (
    (0, "Monday"), (1, "Tuesday"), (2, "Wednesday"), (3, "Thursday"),
    (4, "Friday"), (5, "Saturday"), (6, "Sunday"),
)
_LOCAL_TZ = ZoneInfo("Europe/Belgrade")

# Sanity bounds for the numeric knobs. per_page is capped at 100 because that
# is WordPress REST's maximum (the server silently clamps larger values).
_INT_LIMITS = {
    "per_page": (1, 100),
    "timeout": (1, 120),
    "retries": (0, 10),
    "max_desc_len": (100, 10000),
}


def site_api_base(base_url):
    """WordPress REST API root derived from the configured site base URL."""
    return (base_url or "").rstrip("/") + "/wp-json/wp/v2"


def _normalize_base_url(raw):
    """Return the normalized site base URL, or None when it is not valid."""
    text = str(raw).strip()
    if not text or any(ch.isspace() for ch in text):
        return None
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.query or parsed.fragment:
        return None
    return text.rstrip("/")


def normalize_site_sync_value(name, raw):
    """Validate/normalize one setting.

    Returns (value, error). An empty string/None means "reset to the default"
    and is handled by validate_site_sync_updates(), not here.
    """
    if name == "base_url":
        value = _normalize_base_url(raw)
        if value is None:
            return None, (
                "Base URL must be a valid http:// or https:// address "
                "(no query string or fragment)."
            )
        return value, None

    if name not in _INT_LIMITS:
        return None, f"Unknown Website Sync setting '{name}'."
    if isinstance(raw, bool):
        return None, f"{name} must be a whole number."
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None, f"{name} must be a whole number."
    low, high = _INT_LIMITS[name]
    if value < low or value > high:
        return None, f"{name} must be between {low} and {high}."
    return value, None


def validate_site_sync_updates(data):
    """Validate a form/JSON mapping.

    Only supplied keys are considered (partial update). A supplied key whose
    value is None or a blank string removes the override so the config/env
    default applies again. Unknown keys are rejected so a typo never
    silently does nothing.

    Returns (updates, errors): updates maps public names to normalized values
    (or None for "use default"); errors maps the offending key to a message.
    """
    if not isinstance(data, dict):
        return {}, {"_": "Expected an object of Website Sync settings."}

    errors = {}
    for name in data:
        if name not in SITE_SYNC_SETTING_KEYS:
            errors[name] = f"Unknown Website Sync setting '{name}'."

    updates = {}
    for name in SITE_SYNC_SETTING_KEYS:
        if name not in data:
            continue
        raw = data[name]
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            updates[name] = None
            continue
        value, error = normalize_site_sync_value(name, raw)
        if error:
            errors[name] = error
        else:
            updates[name] = value
    return updates, errors


def save_site_sync_settings(cur, updates):
    """Persist normalized updates; None values delete the override."""
    for name, value in updates.items():
        key = SITE_SYNC_SETTING_KEYS[name]
        if value is None:
            cur.execute("DELETE FROM global_settings WHERE key = ?;", (key,))
        else:
            cur.execute(
                "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
                (key, str(value)),
            )


def reset_site_sync_settings(cur):
    """Remove every Website Sync override (back to config/env defaults)."""
    placeholders = ", ".join("?" for _ in SITE_SYNC_SETTING_KEYS)
    cur.execute(
        f"DELETE FROM global_settings WHERE key IN ({placeholders});",
        tuple(SITE_SYNC_SETTING_KEYS.values()),
    )


def get_site_sync_settings(conn=None):
    """Return the effective settings with the API base included.

    DB overrides win; missing or invalid rows fall back to the config/env
    default (a corrupted row can never make sync crash). A caller that
    already holds a connection may pass it to avoid opening another one.
    """
    own_connection = conn is None
    if own_connection:
        conn = get_db()
    try:
        placeholders = ", ".join("?" for _ in SITE_SYNC_SETTING_KEYS)
        rows = conn.execute(
            f"SELECT key, value FROM global_settings WHERE key IN ({placeholders});",
            tuple(SITE_SYNC_SETTING_KEYS.values()),
        ).fetchall()
        stored = {row[0]: row[1] for row in rows}
    finally:
        if own_connection:
            conn.close()

    settings = {}
    for name, default in SITE_SYNC_DEFAULTS.items():
        raw = stored.get(SITE_SYNC_SETTING_KEYS[name])
        if raw is None:
            settings[name] = default
            continue
        value, error = normalize_site_sync_value(name, raw)
        settings[name] = default if error else value
    settings["api_base"] = site_api_base(settings["base_url"])
    return settings


# ---------------------------------------------------------------------------
# WooCommerce REST credentials (outbound price push)
# ---------------------------------------------------------------------------

_SECRET_PREFIX = "enc:v1:"


def _credential_fernet():
    """Fernet key derived from the app secret (never stored in the DB).

    QP_CRED_KEY can be set explicitly for a dedicated credential key.
    Otherwise the already-deployed QP_SECRET_KEY is the root, falling back
    to the existing ADMIN_SECRET_KEY so a normal six-key install needs no
    extra secret. Changing the root makes previously stored secrets
    undecryptable, which surfaces as "re-enter the credentials" instead of
    silently sending garbage.
    """
    root = (
        os.environ.get("QP_CRED_KEY")
        or os.environ.get("QP_SECRET_KEY")
        or os.environ.get("ADMIN_SECRET_KEY")
        or "qp_crm_unified_secret_key_change_me"
    )
    key = base64.urlsafe_b64encode(
        hashlib.sha256(root.encode("utf-8")).digest())
    return Fernet(key)


def _encrypt_credential(value):
    token = _credential_fernet().encrypt(str(value).encode("utf-8")).decode("ascii")
    return _SECRET_PREFIX + token


def _decrypt_credential(value):
    if not value:
        return None
    if not str(value).startswith(_SECRET_PREFIX):
        # A plaintext row would mean manual DB editing; do not silently send
        # it as a credential.
        return None
    try:
        token = str(value)[len(_SECRET_PREFIX):]
        return _credential_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError):
        return None


def encrypt_woocommerce_secret(value):
    """Encrypt a WooCommerce consumer secret for storage."""
    return _encrypt_credential(value)


def decrypt_woocommerce_secret(value):
    """Decrypt a stored secret; return None when it cannot be decrypted."""
    return _decrypt_credential(value)


def encrypt_wordpress_app_password(value):
    """Encrypt a WordPress Application Password for storage."""
    return _encrypt_credential(value)


def decrypt_wordpress_app_password(value):
    """Decrypt a stored WordPress Application Password."""
    return _decrypt_credential(value)


def get_woocommerce_credentials(conn=None):
    """Return the decrypted credentials plus a non-fatal error string.

    {"consumer_key": str|None, "consumer_secret": str|None, "error": str|None}
    """
    own_connection = conn is None
    if own_connection:
        conn = get_db()
    try:
        placeholders = ", ".join("?" for _ in WOO_CREDENTIAL_SETTING_KEYS)
        rows = conn.execute(
            f"SELECT key, value FROM global_settings WHERE key IN ({placeholders});",
            tuple(WOO_CREDENTIAL_SETTING_KEYS.values()),
        ).fetchall()
        stored = {row[0]: row[1] for row in rows}
    finally:
        if own_connection:
            conn.close()

    key_name, secret_name = WOO_CREDENTIAL_SETTING_KEYS.values()
    consumer_key = stored.get(key_name) or None
    encrypted_secret = stored.get(secret_name) or None
    error = None
    consumer_secret = None
    if encrypted_secret:
        consumer_secret = decrypt_woocommerce_secret(encrypted_secret)
        if consumer_secret is None:
            error = (
                "The stored WooCommerce consumer secret cannot be decrypted "
                "(the app credential-encryption key changed?). Enter the "
                "credentials again."
            )
    return {
        "consumer_key": consumer_key,
        "consumer_secret": consumer_secret,
        "error": error,
    }


def get_woocommerce_public_info(conn=None):
    """Credential metadata safe to show in the UI / API (never the secret)."""
    creds = get_woocommerce_credentials(conn)
    return {
        "woo_consumer_key": creds["consumer_key"] or "",
        "woo_consumer_secret_set": bool(creds["consumer_secret"]),
    }


def save_woocommerce_credentials(cur, consumer_key, consumer_secret):
    """Persist a key/secret pair (secret encrypted at rest)."""
    key_name, secret_name = WOO_CREDENTIAL_SETTING_KEYS.values()
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (key_name, str(consumer_key).strip()),
    )
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (secret_name, encrypt_woocommerce_secret(str(consumer_secret).strip())),
    )


def clear_woocommerce_credentials(cur):
    """Remove the stored WooCommerce key/secret pair."""
    placeholders = ", ".join("?" for _ in WOO_CREDENTIAL_SETTING_KEYS)
    cur.execute(
        f"DELETE FROM global_settings WHERE key IN ({placeholders});",
        tuple(WOO_CREDENTIAL_SETTING_KEYS.values()),
    )


def get_wordpress_credentials(conn=None):
    """Return the decrypted WordPress Application Password credentials.

    {"username": str|None, "app_password": str|None, "error": str|None}
    """
    own_connection = conn is None
    if own_connection:
        conn = get_db()
    try:
        placeholders = ", ".join("?" for _ in WP_CREDENTIAL_SETTING_KEYS)
        rows = conn.execute(
            f"SELECT key, value FROM global_settings WHERE key IN ({placeholders});",
            tuple(WP_CREDENTIAL_SETTING_KEYS.values()),
        ).fetchall()
        stored = {row[0]: row[1] for row in rows}
    finally:
        if own_connection:
            conn.close()

    username_name, password_name = WP_CREDENTIAL_SETTING_KEYS.values()
    username = stored.get(username_name) or None
    encrypted_password = stored.get(password_name) or None
    error = None
    app_password = None
    if encrypted_password:
        app_password = decrypt_wordpress_app_password(encrypted_password)
        if app_password is None:
            error = (
                "The stored WordPress Application Password cannot be decrypted "
                "(the app credential-encryption key changed?). Enter it again."
            )
    return {
        "username": username,
        "app_password": app_password,
        "error": error,
    }


def get_wordpress_public_info(conn=None):
    """Credential metadata safe to show in the UI / API (never the secret)."""
    creds = get_wordpress_credentials(conn)
    return {
        "wp_username": creds["username"] or "",
        "wp_app_password_set": bool(creds["app_password"]),
    }


def save_wordpress_credentials(cur, username, app_password):
    """Persist the WordPress username and encrypted Application Password."""
    username_name, password_name = WP_CREDENTIAL_SETTING_KEYS.values()
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (username_name, str(username).strip()),
    )
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (password_name, encrypt_wordpress_app_password(str(app_password).strip())),
    )


def clear_wordpress_credentials(cur):
    """Remove the stored WordPress credentials."""
    placeholders = ", ".join("?" for _ in WP_CREDENTIAL_SETTING_KEYS)
    cur.execute(
        f"DELETE FROM global_settings WHERE key IN ({placeholders});",
        tuple(WP_CREDENTIAL_SETTING_KEYS.values()),
    )


# ---------------------------------------------------------------------------
# Automatic price push schedule
# ---------------------------------------------------------------------------

def _default_push_schedule():
    return {
        "enabled": False,
        "frequency": "daily",
        "weekday": 0,
        "anchor_date": datetime.now(_LOCAL_TZ).date().isoformat(),
        "times": ["12:00"],
        "effective_from": None,
    }


def _parse_schedule_bool(raw):
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("1", "true", "on", "yes"):
        return True
    if text in ("0", "false", "off", "no", ""):
        return False
    return None


def _normalize_schedule_time(raw):
    text = str(raw).strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    if len(parts) == 3:
        # Browsers may submit HH:MM:SS for <input type="time">; seconds are
        # ignored because the schedule resolution is one minute.
        try:
            second = int(parts[2])
        except ValueError:
            return None
        if not (0 <= second <= 59):
            return None
    return f"{hour:02d}:{minute:02d}"


def normalize_push_schedule(raw, base=None):
    """Validate a schedule mapping; missing keys come from `base`.

    Returns (schedule, errors). Times are stored sorted HH:MM strings; at
    most two different times per day are allowed. effective_from is kept
    from the base and is set by save_push_schedule(), not by the caller.
    """
    base = base or _default_push_schedule()
    schedule = {
        "enabled": bool(base.get("enabled", False)),
        "frequency": base.get("frequency", "daily"),
        "weekday": base.get("weekday", 0),
        "anchor_date": base.get("anchor_date") or _default_push_schedule()["anchor_date"],
        "times": list(base.get("times") or ["12:00"]),
        "effective_from": base.get("effective_from"),
    }
    if not isinstance(raw, dict):
        return schedule, {"_": "Expected a push_schedule object."}

    errors = {}
    # effective_from is server-owned: API/admin saves overwrite it with now
    # via save_push_schedule(). Preserve a stored value when reading.
    if "effective_from" in raw:
        schedule["effective_from"] = raw.get("effective_from")
    if "enabled" in raw:
        parsed = _parse_schedule_bool(raw["enabled"])
        if parsed is None:
            errors["enabled"] = "enabled must be true or false."
        else:
            schedule["enabled"] = parsed

    if "frequency" in raw:
        frequency = str(raw["frequency"] or "").strip().lower()
        if frequency not in PUSH_FREQUENCIES:
            errors["frequency"] = (
                "frequency must be one of: " + ", ".join(PUSH_FREQUENCIES) + "."
            )
        else:
            schedule["frequency"] = frequency

    if "weekday" in raw:
        try:
            weekday = int(str(raw["weekday"]).strip())
        except (TypeError, ValueError):
            weekday = None
        if weekday is None or not (0 <= weekday <= 6):
            errors["weekday"] = "weekday must be an integer 0 (Monday) to 6 (Sunday)."
        else:
            schedule["weekday"] = weekday

    if "anchor_date" in raw:
        anchor_raw = str(raw["anchor_date"] or "").strip()
        if not anchor_raw:
            errors["anchor_date"] = "anchor_date must be YYYY-MM-DD."
        else:
            try:
                schedule["anchor_date"] = date.fromisoformat(anchor_raw).isoformat()
            except ValueError:
                errors["anchor_date"] = "anchor_date must be YYYY-MM-DD."

    if "times" in raw:
        raw_times = raw["times"]
        if isinstance(raw_times, str):
            raw_times = raw_times.split(",")
        if not isinstance(raw_times, (list, tuple)):
            errors["times"] = "times must be a list of one or two HH:MM values."
        else:
            normalized = []
            for value in raw_times:
                if value is None or str(value).strip() == "":
                    continue
                parsed = _normalize_schedule_time(value)
                if parsed is None:
                    errors["times"] = "times must use HH:MM (24-hour) values."
                    break
                normalized.append(parsed)
            else:
                if not 1 <= len(normalized) <= 2:
                    errors["times"] = (
                        "Enter one or two times of day (HH:MM)."
                    )
                elif len(set(normalized)) != len(normalized):
                    errors["times"] = "The two times of day must be different."
                else:
                    schedule["times"] = sorted(normalized)

    return schedule, errors


def get_push_schedule(conn=None):
    """Return the stored schedule, falling back to Off/daily 12:00."""
    own_connection = conn is None
    if own_connection:
        conn = get_db()
    try:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = ?;",
            (PUSH_SCHEDULE_KEY,),
        ).fetchone()
    finally:
        if own_connection:
            conn.close()
    if row is None or not row[0]:
        return _default_push_schedule()
    try:
        raw = json.loads(row[0])
    except (TypeError, ValueError):
        return _default_push_schedule()
    schedule, errors = normalize_push_schedule(raw, _default_push_schedule())
    if errors:
        return _default_push_schedule()
    return schedule


def save_push_schedule(cur, schedule, effective_from=None):
    """Persist a normalized schedule; effective_from is server-owned."""
    stored = dict(schedule)
    if effective_from is not None:
        stored["effective_from"] = effective_from
    cur.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (PUSH_SCHEDULE_KEY, json.dumps(stored, ensure_ascii=False)),
    )
