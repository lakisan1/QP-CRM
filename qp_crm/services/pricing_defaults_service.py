"""Pricing-default helpers (2026-12-20).

Brand defaults are the four supplier-level percentages (import, warranty,
service, margin).  They are stored as fractions on the brands row and may be
NULL ("not set").  A missing value is intentionally not treated as zero: the
price form requires an explicit decision from the user.

The suggestion helper derives a *reviewable proposal* from the latest saved
price of every product of a brand.  It never writes anything by itself; the
Brands page shows the proposal with support counts and the admin accepts it.
"""

import math
from collections import Counter, defaultdict


BRAND_DEFAULT_FIELDS = (
    "import_percent",
    "warranty_percent",
    "service_percent",
    "margin_percent",
)

BRAND_DEFAULT_LABELS = {
    "import_percent": "Uvoz",
    "warranty_percent": "Gar.",
    "service_percent": "Ser.",
    "margin_percent": "Zarada",
}

# Upper limits in percent for the brand-level defaults. Margin follows the
# price form's 10,000% limit (see PRICE_PERCENT_LIMITS); the other fields are
# percentages of cost and stay in 0-100%.
BRAND_DEFAULT_MAX_PERCENT = {
    "import_percent": 100,
    "warranty_percent": 100,
    "service_percent": 100,
    "margin_percent": 10000,
}


def get_brand_defaults(conn, brand):
    """The four stored brand defaults as fractions, or None per field."""
    values = {field: None for field in BRAND_DEFAULT_FIELDS}
    brand = (brand or "").strip()
    if not brand:
        return values
    row = conn.execute(
        "SELECT import_percent, warranty_percent, service_percent, "
        "margin_percent FROM brands WHERE name = ?;",
        (brand,),
    ).fetchone()
    if row is not None:
        for field in BRAND_DEFAULT_FIELDS:
            values[field] = row[field]
    return values


def get_latest_price(conn, product_id):
    """Newest effective price row for a product (date <= today), or None."""
    return conn.execute(
        "SELECT * FROM prices WHERE product_id = ? "
        "AND date <= local_today() "
        "ORDER BY date DESC, id DESC LIMIT 1;",
        (product_id,),
    ).fetchone()


def _valid_fraction(value, max_fraction=1.0):
    """A stored percentage must be a finite fraction in [0, max_fraction]."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number > max_fraction:
        return None
    return round(number, 6)


def brand_default_suggestions(conn):
    """Deterministic proposals from each brand's latest product prices.

    Returns ``{brand: {field: {value, count, total, invalid, alternatives,
    ambiguous}}}``.  ``value`` is None when the field has no valid data or
    when two values tie for the highest support (the admin must choose).
    Invalid stored percentages (e.g. 5999 instead of 59.99%) are counted but
    excluded from the proposal.
    """
    rows = conn.execute("""
        SELECT p.brand,
               pr.import_percent, pr.warranty_percent,
               pr.service_percent, pr.margin_percent
        FROM products p
        JOIN prices pr ON pr.id = (
            SELECT id FROM prices
            WHERE product_id = p.id
              AND date <= local_today()
            ORDER BY date DESC, id DESC
            LIMIT 1
        )
        WHERE p.merged_into IS NULL
          AND p.brand IS NOT NULL AND p.brand != '';
    """).fetchall()

    collected = defaultdict(lambda: {f: [] for f in BRAND_DEFAULT_FIELDS})
    invalid = defaultdict(lambda: Counter())
    for row in rows:
        brand = row["brand"]
        for field in BRAND_DEFAULT_FIELDS:
            raw = row[field]
            value = _valid_fraction(
                raw, BRAND_DEFAULT_MAX_PERCENT[field] / 100.0)
            if value is None:
                if raw is not None:
                    invalid[brand][field] += 1
                continue
            collected[brand][field].append(value)

    result = {}
    for brand, by_field in collected.items():
        field_result = {}
        for field in BRAND_DEFAULT_FIELDS:
            values = by_field[field]
            counter = Counter(values)
            ordered = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
            total = len(values)
            ambiguous = (
                len(ordered) > 1 and ordered[0][1] == ordered[1][1]
            )
            field_result[field] = {
                "value": None if ambiguous or not ordered else ordered[0][0],
                "count": ordered[0][1] if ordered else 0,
                "total": total,
                "invalid": invalid[brand][field],
                "ambiguous": ambiguous,
                "alternatives": [
                    {"value": value, "count": count}
                    for value, count in ordered[:4]
                ],
            }
        result[brand] = field_result
    return result


def apply_brand_suggestions(conn, brand_name):
    """Apply unambiguous suggestions only to fields that are still NULL.

    Returns the dict of applied fields, or None when the brand does not
    exist.  Existing (explicit) defaults are never overwritten.
    """
    brand_name = (brand_name or "").strip()
    row = conn.execute(
        "SELECT name, import_percent, warranty_percent, service_percent, "
        "margin_percent FROM brands WHERE name = ?;",
        (brand_name,),
    ).fetchone()
    if row is None:
        return None
    suggestions = brand_default_suggestions(conn).get(brand_name, {})
    applied = {}
    for field in BRAND_DEFAULT_FIELDS:
        if row[field] is not None:
            continue
        suggestion = suggestions.get(field, {})
        if suggestion.get("value") is None:
            continue
        conn.execute(
            f"UPDATE brands SET {field} = ? WHERE name = ?;",
            (suggestion["value"], brand_name),
        )
        applied[field] = suggestion["value"]
    return applied
