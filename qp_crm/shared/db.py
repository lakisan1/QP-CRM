import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from flask import g, has_request_context

from .config import DATABASE


# Letters that NFD does NOT decompose into an ASCII base ("đ" is a single
# code point, not d + combining mark), so casefold+NFD alone would leave a
# Serbian/Croatian "đ" in the key and make "djakovo" miss "Đakovo".
# "đ" maps to TWO characters ("dj"), because that is how the letter is typed
# on a keyboard without it and how it appears in imported Excel/CSV data.
_TRANSLIT = str.maketrans({
    "đ": "dj", "ł": "l", "ø": "o", "æ": "ae", "œ": "oe", "ð": "d", "þ": "th",
})


def _sql_norm(value):
    """SQLite scalar 'norm()' — the fuzzy-search key (2026-09-24 user
    request): casefold + strip diacritics (ć->c, š->s) + punctuation
    dropped (@/+ kept for email/phone) + whitespace squeezed. Registered
    on EVERY connection in get_db(), so any query can write
    norm(column) LIKE ? and match 'Cacak' against 'Čačak', '064 123 456'
    against '064/123-456', 'Beograd...' against 'Beograd'.
    """
    if value is None:
        return ""
    s = " ".join(str(value).split()).casefold().translate(_TRANSLIT)
    s = "".join(c for c in unicodedata.normalize("NFD", s)
                if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^\w\s@+]", "", s)
    return " ".join(s.split())


def _audit_now_iso():
    """UTC ISO-8601 timestamp for audit rows. Matches auth._utcnow_iso but
    lives here so db.py does not import auth (auth imports db -> cycle)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local_today_iso():
    """Calendar date in the business timezone (Europe/Belgrade).

    SQLite's date('now','localtime') follows the host/container timezone;
    this keeps promotion windows, and their date comparisons in SQL, tied to
    the same local day the app displays.
    """
    return datetime.now(ZoneInfo("Europe/Belgrade")).date().isoformat()


def get_db():
    # Increase timeout to 20 seconds to prevent "database is locked" errors
    conn = sqlite3.connect(DATABASE, timeout=20.0)
    conn.row_factory = sqlite3.Row
    # Enforce foreign keys for data integrity
    conn.execute("PRAGMA foreign_keys = ON;")
    # Enable WAL mode for better concurrency (multiple readers + 1 writer)
    conn.execute("PRAGMA journal_mode = WAL;")
    # Set synchronous to NORMAL for better performance with WAL
    conn.execute("PRAGMA synchronous = NORMAL;")
    # Fuzzy-search helper usable in any SQL: norm(col) LIKE '%term%'
    conn.create_function("norm", 1, _sql_norm)
    # Audit context (P-6 User logs): expose the acting user to the AFTER-*
    # audit triggers via scalar functions. Values are captured at connection
    # open; get_db() opens a FRESH connection per call (no pooling), so a
    # value can never leak between requests. Outside a request context
    # (bootstrap, seeds, scripts) they return NULL/'system'.
    if has_request_context():
        user_id = g.get("audit_user_id")
        username = g.get("audit_username")
        source = g.get("audit_source", "web")
    else:
        user_id = None
        username = None
        source = "system"
    conn.create_function("audit_user_id", 0, lambda uid=user_id: uid)
    conn.create_function("audit_username", 0, lambda uname=username: uname)
    conn.create_function("audit_source", 0, lambda src=source: src)
    conn.create_function("audit_now", 0, _audit_now_iso)
    # Date helper for dated business objects (e.g. promotion windows).
    conn.create_function("local_today", 0, _local_today_iso)
    return conn


def wal_safe_snapshot(source_path, dest_path):
    """Copy a SQLite database through sqlite3's backup API.

    Copying only the main database file while WAL mode is active can miss
    transactions that still live in ``<db>-wal``. The backup API serializes
    a consistent snapshot, including committed WAL frames.
    """
    src = sqlite3.connect(source_path)
    dst = sqlite3.connect(dest_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def validate_sqlite_database(path, required_table=None):
    """Return (ok, message) for an uploaded/backup SQLite file."""
    conn = None
    try:
        conn = sqlite3.connect(path)
        result = conn.execute("PRAGMA integrity_check;").fetchone()
        if result is None or str(result[0]).lower() != "ok":
            return False, "SQLite integrity_check failed."
        if required_table:
            found = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?;",
                (required_table,),
            ).fetchone()
            if found is None:
                return False, f"Required table '{required_table}' is missing."
        return True, None
    except sqlite3.Error as exc:
        return False, f"Not a readable SQLite database: {exc}"
    finally:
        if conn is not None:
            conn.close()


def restore_sqlite_database(source_path, target_path):
    """Replace *target_path*'s contents with *source_path* via the backup API.

    Used for live restores so existing WAL/SHM sidecars are never bypassed
    by a raw file overwrite.
    """
    src = sqlite3.connect(source_path)
    dst = sqlite3.connect(target_path)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
