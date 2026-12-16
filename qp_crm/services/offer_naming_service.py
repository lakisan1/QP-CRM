"""Automatic offer numbering: PO-YYMMNNNN with a yearly sequence reset.

The number is assigned once, from the offer date at the moment of first
assignment, and is never regenerated. YYMM comes from that date; the
four-digit sequence resets every calendar year. A small high-water-mark
table keeps the sequence monotonic even after the last offer of a year is
deleted (and is seeded from any existing manually-numbered offers in that
year, so a manual PO-26... number can never be collided with).
"""

import re
from datetime import date

from qp_crm.shared.db import get_db

AUTO_NUMBERING_KEY = "auto_offer_numbering"

# PO-YYMMNNNN: 2-digit year, 2-digit month, 4-digit fixed-width sequence.
_NUMBER_RE = re.compile(r"^PO-(\d{2})(\d{2})(\d{4})$")


def auto_offer_numbering_enabled(cur):
    cur.execute(
        "SELECT value FROM global_settings WHERE key = ?;",
        (AUTO_NUMBERING_KEY,),
    )
    row = cur.fetchone()
    return bool(row and row["value"] == "true")


def _parse_offer_date(offer_date):
    try:
        return date.fromisoformat(str(offer_date or "")[:10])
    except (TypeError, ValueError):
        return date.today()


def format_offer_number(offer_date, seq):
    """Format the public number, e.g. PO-26010001 (Jan 2026, sequence 1)."""
    d = _parse_offer_date(offer_date)
    return f"PO-{d.year % 100:02d}{d.month:02d}{seq:04d}"


def _max_existing_seq(cur, year):
    """Highest sequence already present for the year in PO-YYMMNNNN rows.

    Existing manually-entered numbers in the same format count too, so the
    generator cannot collide with them. Anything not exactly matching the
    format (or with an invalid month) is ignored.
    """
    yy = f"{year % 100:02d}"
    cur.execute(
        "SELECT offer_number FROM offers WHERE offer_number LIKE ?;",
        (f"PO-{yy}%",),
    )
    highest = 0
    for row in cur.fetchall():
        match = _NUMBER_RE.match(row["offer_number"] or "")
        if not match or match.group(1) != yy:
            continue
        month = int(match.group(2))
        if not 1 <= month <= 12:
            continue
        highest = max(highest, int(match.group(3)))
    return highest


def generate_offer_number(offer_date):
    """Reserve and return the next number for offer_date's calendar year.

    BEGIN IMMEDIATE serializes concurrent creates across gunicorn
    workers/threads before the high-water mark is read, so two offers can
    never receive the same sequence.
    """
    d = _parse_offer_date(offer_date)
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        cur.execute(
            "SELECT last_seq FROM offer_number_counters WHERE year = ?;",
            (d.year,),
        )
        row = cur.fetchone()
        last_seq = int(row["last_seq"]) if row else 0
        last_seq = max(last_seq, _max_existing_seq(cur, d.year))
        next_seq = last_seq + 1
        cur.execute(
            """
            INSERT INTO offer_number_counters (year, last_seq) VALUES (?, ?)
            ON CONFLICT(year) DO UPDATE SET last_seq = excluded.last_seq;
            """,
            (d.year, next_seq),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return format_offer_number(d, next_seq)
