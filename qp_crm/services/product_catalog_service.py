"""Catalog lifecycle service (artikli status / temporary queue).

The catalogue row has three states (aktivan / privremen / neaktivan) plus a
technical ``merged_into`` marker.  The marker is NOT a fourth status: a
merged-away row keeps whatever status it had and is only hidden from pickers
and search.  Merging itself stays in product_alias_service -- this module
adds lifecycle transitions, selection rules, the temporary queue and the
guarded hard delete.

Everything here is service-layer, short-lived connections, no writes outside
the explicit functions.  Audit rows are produced by the schema triggers; the
queue only READS the 'created' row to show who/when entered a temporary item.
"""

import difflib
import os
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from qp_crm.shared.config import IMAGE_DIR
from qp_crm.shared.db import _sql_norm, get_db
from qp_crm.shared.schema import (
    ITEM_TYPE_VALUES,
    PRODUCT_STATUS_ACTIVE,
    PRODUCT_STATUS_INACTIVE,
    PRODUCT_STATUS_TEMP,
    PRODUCT_STATUS_VALUES,
    TRACKING_BY_ITEM_TYPE,
)
from qp_crm.services.product_alias_service import normalize

# References that mean "this product has been used".  Prices are deliberately
# NOT here: an unused product's prices are deleted with it, exactly like the
# existing delete flow.  The structural references (aliases, merge sources,
# successors) are checked separately because they use different shapes.
USAGE_REFERENCES = (
    ("offer_items", "product_id", "stavke ponude"),
    ("equipment", "product_id", "uređaji"),
    ("stock_movements", "product_id", "promet magacina"),
    ("reservations", "product_id", "rezervacije"),
    ("equipment_shortfalls", "part_product_id", "manjkovi opreme"),
    ("stock_units", "product_id", "uređaji (novi magacin)"),
    ("stock_balances", "product_id", "zalihe (novi magacin)"),
    ("stock_obligations", "product_id", "zaduženja"),
    ("stock_orders", "product_id", "porudžbine"),
    ("stock_ledger", "product_id", "kretanja (novi magacin)"),
)

TRACKABLE_ITEM_TYPES = tuple(
    value for value in ITEM_TYPE_VALUES
    if TRACKING_BY_ITEM_TYPE.get(value) != "untracked"
)


def _utcnow_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _column_exists(cur, table, column):
    exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?;", (table,)
    ).fetchone()
    if exists is None:
        return False
    return any(
        row["name"] == column
        for row in cur.execute(f"PRAGMA table_info({table});").fetchall()
    )


def scope_clauses(alias="p", statuses=None, include_merged=False):
    """SQL clauses + params for a catalogue picker/list.

    `statuses=None` means all statuses.  `include_merged=True` is reserved for
    the archive/direct-id views; normal callers keep the default (merged
    sources are invisible).  Values are constants, never user input.
    """
    clauses = []
    params = []
    if not include_merged:
        clauses.append(f"{alias}.merged_into IS NULL")
    if statuses is not None:
        values = [s for s in statuses if s in PRODUCT_STATUS_VALUES]
        if not values:
            # A caller that asks for no valid status gets an impossible
            # predicate, never the whole catalogue.
            clauses.append("0 = 1")
        else:
            marks = ", ".join("?" for _ in values)
            clauses.append(f"{alias}.status IN ({marks})")
            params.extend(values)
    return clauses, params


def active_scope(alias="p"):
    return scope_clauses(alias, (PRODUCT_STATUS_ACTIVE,))


def warehouse_scope(alias="p", include_inactive=False):
    statuses = tuple(PRODUCT_STATUS_VALUES) if include_inactive else (
        PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP)
    return scope_clauses(alias, statuses)


def brand_category_filter_options(cur, brand="", category="", *,
                                  scope_clauses=None, scope_params=None):
    """Cascading brand/category filter choices for list pages.

    Returns ``(brand_options, category_options, brand, category)``.

    * with a brand selected, categories are limited to categories that
      actually occur on products of that brand;
    * with a category selected, brands are limited to brands that actually
      occur in that category;
    * with neither selected, both lists are the full scope (all categories
      come from the taxonomy + product rows, as before).

    When both are present but the pair has no product, the category is
    dropped (brand wins), so the UI never shows an impossible combination.
    Callers persist the returned values to their session when needed.
    """
    base_clauses = list(scope_clauses or [])
    base_params = list(scope_params or [])
    brand = (brand or "").strip()
    category = (category or "").strip()

    def _distinct(column, extra_clauses, extra_params, order_column):
        clauses = base_clauses + extra_clauses
        sql = "SELECT DISTINCT " + column + " FROM products p"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY " + order_column + ";"
        cur.execute(sql, base_params + list(extra_params))
        return [row[0] for row in cur.fetchall()]

    def _categories_for_brand(name):
        return _distinct(
            "p.category",
            ["p.brand = ?", "p.category IS NOT NULL", "p.category != ''"],
            [name],
            "p.category",
        )

    def _brands_for_category(name):
        return _distinct(
            "p.brand",
            ["p.category = ?", "p.brand IS NOT NULL", "p.brand != ''"],
            [name],
            "p.brand",
        )

    if brand:
        category_options = _categories_for_brand(brand)
        if category and category not in category_options:
            category = ""
    else:
        category_options = None

    if category:
        brand_options = _brands_for_category(category)
    else:
        brand_options = _distinct(
            "p.brand",
            ["p.brand IS NOT NULL", "p.brand != ''"],
            [],
            "p.brand",
        )

    if category_options is None:
        from qp_crm.services import category_service
        category_options = category_service.list_names(cur)

    return brand_options, category_options, brand, category


def _fuzzy_word_score(term, word):
    if not term or not word:
        return 0
    if term == word:
        return 100
    if len(term) >= 2 and word.startswith(term):
        return 90
    if len(word) >= 2 and term.startswith(word):
        return 85
    if len(term) >= 4 and len(word) >= 4:
        ratio = difflib.SequenceMatcher(None, term, word).ratio()
        if ratio >= 0.72:
            return int(ratio * 80)
    return 0


def fuzzy_product_score(term, name, brand="", category="", product_code="",
                        aliases=(), product_id=None):
    """Soft score for typo- and formatting-tolerant product search.

    Every normalized query word must hit some field word (or compact field
    when the user concatenated words); aliases, brand, category, code and id
    are all searchable.  Returns 0 when the query does not match.
    """
    raw = _sql_norm(term)
    if not raw:
        return 0
    terms = raw.split()
    if not terms:
        return 0
    values = [name, brand, category, product_code, product_id]
    values.extend(list(aliases or []))
    normalized = [
        _sql_norm(value) for value in values
        if value is not None and str(value).strip()
    ]
    if not normalized:
        return 0
    compact_fields = [value.replace(" ", "") for value in normalized]
    word_set = set()
    for value in normalized:
        word_set.update(value.split())
    score = 0
    for term in terms:
        best = 0
        for word in word_set:
            best = max(best, _fuzzy_word_score(term, word))
        if best < 60:
            for field in compact_fields:
                if term in field:
                    best = max(best, 85)
                elif len(term) >= 5 and len(field) >= 5:
                    ratio = difflib.SequenceMatcher(None, term, field).ratio()
                    if ratio >= 0.78:
                        best = max(best, int(ratio * 70))
        if not best:
            return 0
        score += best
    compact_query = raw.replace(" ", "")
    if compact_query and any(compact_query in field for field in compact_fields):
        score += 20
    return score


def name_or_alias_condition(alias, term, params, include_brand_category=False):
    """Search by product name, alias, product code, or numeric product id.

    Matching is done on the shared `norm()` key (casefolded, diacritics,
    punctuation and spaces removed) on both sides, so "ee25", "EE-25" and
    "EE 25" all find the product named "EE-E25".  Product codes are matched
    as a substring; a purely numeric term also matches the exact internal id.

    The EXISTS form cannot duplicate a row when several aliases match.  It is
    the read-time companion to resolve_name: searching the old name returns
    the surviving product exactly once.
    """
    term = (term or "").strip()
    if not term:
        return None
    normalized = _sql_norm(term).replace(" ", "")
    if not normalized:
        # A punctuation-only query has no meaningful key; without this it
        # normalizes to "" and LIKE '%%' matches the whole catalogue.
        return "(0 = 1)"
    escaped = normalized.replace("\\", "\\\\").replace("%", "\\%").replace(
        "_", "\\_")
    pattern = f"%{escaped}%"
    conditions = [
        f"REPLACE(norm({alias}.name), ' ', '') LIKE ? ESCAPE '\\'",
        f"EXISTS (SELECT 1 FROM product_aliases pa "
        f"WHERE pa.product_id = {alias}.id "
        f"AND REPLACE(norm(pa.alias), ' ', '') LIKE ? ESCAPE '\\')",
        f"REPLACE(norm(COALESCE({alias}.product_code, '')), ' ', '') "
        f"LIKE ? ESCAPE '\\'",
    ]
    params.extend([pattern, pattern, pattern])
    if include_brand_category:
        conditions.extend([
            f"REPLACE(norm(COALESCE({alias}.brand, '')), ' ', '') LIKE ? ESCAPE '\\'",
            f"REPLACE(norm(COALESCE({alias}.category, '')), ' ', '') LIKE ? ESCAPE '\\'",
        ])
        params.extend([pattern, pattern])
    if term.isdigit():
        conditions.append(f"{alias}.id = ?")
        params.append(int(term))
    return "(" + " OR ".join(conditions) + ")"


# ---------------------------------------------------------------------------
# status transitions
# ---------------------------------------------------------------------------

def _validate_successor(cur, product_id, successor_id):
    if successor_id in (None, ""):
        return None, None
    try:
        successor_id = int(successor_id)
    except (TypeError, ValueError):
        return None, "Naslednik mora biti postojeći artikal."
    if successor_id == product_id:
        return None, "Artikal ne može biti sam sebi naslednik."
    row = cur.execute(
        "SELECT id, name, status, merged_into FROM products WHERE id = ?;",
        (successor_id,),
    ).fetchone()
    if row is None:
        return None, "Izabrani naslednik ne postoji."
    if row["merged_into"] is not None:
        return None, "Izabrani naslednik je spojen u drugi artikal."
    if row["status"] != PRODUCT_STATUS_ACTIVE:
        return None, "Naslednik mora biti aktivan artikal."
    # Follow the successor chain: a new link must not form a cycle.
    seen = {product_id}
    current = successor_id
    for _ in range(1000):
        if current in seen:
            return None, "Naslednik bi napravio ciklus."
        seen.add(current)
        row = cur.execute(
            "SELECT replaced_by FROM products WHERE id = ?;", (current,)
        ).fetchone()
        if row is None or row["replaced_by"] is None:
            break
        current = row["replaced_by"]
    return successor_id, None


def allowed_next_statuses(current):
    """What the edit/status UI may offer from the current state.

    The current state itself is rendered by the template as the default
    ("no change") option, so submitting without picking another value is a
    no-op.  Merged rows are terminal and get no choices.
    """
    current = current or PRODUCT_STATUS_ACTIVE
    if current == PRODUCT_STATUS_ACTIVE:
        return (PRODUCT_STATUS_INACTIVE,)
    if current == PRODUCT_STATUS_INACTIVE:
        return (PRODUCT_STATUS_ACTIVE,)
    if current == PRODUCT_STATUS_TEMP:
        return (PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_INACTIVE)
    return ()


def successor_choices(product_id):
    """Active, non-merged products that may be chosen as a successor."""
    conn = get_db()
    try:
        return conn.execute(
            "SELECT id, name, brand, category FROM products "
            "WHERE merged_into IS NULL AND status = ? AND id <> ? "
            "ORDER BY name;", (PRODUCT_STATUS_ACTIVE, product_id)
        ).fetchall()
    finally:
        conn.close()


def change_status(product_id, new_status, note=None, replaced_by=None,
                  set_replaced_by=False):
    """Controlled status transition. Returns (ok, message).

    Allowed: aktivan->neaktivan, privremen->aktivan/neaktivan,
    neaktivan->aktivan.  A merged source is terminal/read-only.  Activating a
    temporary row requires the same mandatory fields the normal form requires;
    reactivating a legacy inactive row does not invent missing data.
    """
    if new_status not in PRODUCT_STATUS_VALUES:
        return False, "Nepoznat status artikla."
    conn = get_db()
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,)).fetchone()
        if row is None:
            return False, "Artikal ne postoji."
        if row["merged_into"] is not None:
            return False, "Spojen artikal je arhiviran i ne može da menja status."
        current = row["status"] or PRODUCT_STATUS_ACTIVE
        if current == new_status:
            return True, "Status je već podešen."
        allowed = {
            (PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_INACTIVE),
            (PRODUCT_STATUS_TEMP, PRODUCT_STATUS_ACTIVE),
            (PRODUCT_STATUS_TEMP, PRODUCT_STATUS_INACTIVE),
            (PRODUCT_STATUS_INACTIVE, PRODUCT_STATUS_ACTIVE),
        }
        if (current, new_status) not in allowed:
            return False, f"Prelaz {current} → {new_status} nije dozvoljen."

        if new_status == PRODUCT_STATUS_ACTIVE and current == PRODUCT_STATUS_TEMP:
            missing = []
            if not (row["name"] or "").strip():
                missing.append("naziv")
            if not (row["brand"] or "").strip():
                missing.append("brend")
            if not (row["category"] or "").strip():
                missing.append("kategorija")
            if (row["item_type"] or "") not in ITEM_TYPE_VALUES:
                missing.append("vrsta stavke")
            if missing:
                return False, (
                    "Privremeni artikal se ne može proglasiti pravim dok ne "
                    "ima: " + ", ".join(missing) + "."
                )

        successor = row["replaced_by"]
        if set_replaced_by:
            successor, error = _validate_successor(cur, product_id, replaced_by)
            if error:
                return False, error

        if new_status == PRODUCT_STATUS_INACTIVE:
            cur.execute(
                "UPDATE products SET status = ?, deactivated_at = ?, "
                "deactivation_note = ?, replaced_by = ? WHERE id = ?;",
                (
                    new_status,
                    _utcnow_iso(),
                    (note or "").strip() or None,
                    successor if set_replaced_by else row["replaced_by"],
                    product_id,
                ),
            )
        else:
            cur.execute(
                "UPDATE products SET status = ? WHERE id = ?;",
                (new_status, product_id),
            )
        conn.commit()
        return True, "Status artikla je promenjen."
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# guarded hard delete
# ---------------------------------------------------------------------------

def delete_if_unused(product_id):
    """Delete a product ONLY when it has no real usage (user decision).

    Prices are removed with the product, as before.  Any offer/warehouse
    reference, alias point, merge source/target, successor point or site link
    blocks the delete.  The existing UI/API both call this one function.
    Returns (ok, message, product-or-None).
    """
    conn = get_db()
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,)).fetchone()
        if row is None:
            return False, "Artikal ne postoji.", None

        blockers = []
        if row["merged_into"] is not None:
            blockers.append("spojen je u drugi artikal")
        if row["site_product_id"] is not None:
            blockers.append("povezan je sa proizvodom na sajtu")
        if cur.execute(
            "SELECT 1 FROM products WHERE merged_into = ? LIMIT 1;", (product_id,)
        ).fetchone():
            blockers.append("drugi artikli su spojeni u njega")
        if cur.execute(
            "SELECT 1 FROM products WHERE replaced_by = ? LIMIT 1;", (product_id,)
        ).fetchone():
            blockers.append("drugi artikal ga koristi kao naslednika")
        if cur.execute(
            "SELECT 1 FROM product_aliases WHERE product_id = ? LIMIT 1;", (product_id,)
        ).fetchone():
            blockers.append("ima sačuvane alias nazive")
        for table, column, label in USAGE_REFERENCES:
            if not _column_exists(cur, table, column):
                continue
            if cur.execute(
                f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1;", (product_id,)
            ).fetchone():
                blockers.append(f"koristi se u: {label}")

        if blockers:
            return False, "Brisanje nije dozvoljeno: " + "; ".join(blockers) + ".", None

        # Price history is a satellite of this product, not a cross-reference:
        # it goes with the product, exactly like the pre-existing delete.
        cur.execute("DELETE FROM prices WHERE product_id = ?;", (product_id,))
        cur.execute(
            "DELETE FROM product_suggestion_dismissals "
            "WHERE product_id = ? OR candidate_id = ?;",
            (product_id, product_id),
        )
        cur.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()

        photo_path = row["photo_path"]
        if photo_path:
            other = cur.execute(
                "SELECT 1 FROM products WHERE photo_path = ? LIMIT 1;", (photo_path,)
            ).fetchone()
            if other is None:
                try:
                    os.remove(os.path.join(IMAGE_DIR, photo_path))
                except OSError:
                    pass
        return True, "Artikal je obrisan.", row
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, (
            "Brisanje nije dozvoljeno: artikal ima zavisne zapise. "
            "Koristi status „neaktivan“."
        ), None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# temporary creation + similarity
# ---------------------------------------------------------------------------

def _load_similarity_candidates(cur, statuses):
    clauses = ["merged_into IS NULL"]
    params = []
    if statuses is not None:
        values = tuple(s for s in statuses if s in PRODUCT_STATUS_VALUES)
        if not values:
            clauses.append("0 = 1")
        else:
            clauses.append("status IN (" + ",".join("?" for _ in values) + ")")
            params.extend(values)
    rows = cur.execute(
        "SELECT id, name, brand, category, product_code, item_type, "
        "tracking_regime, status FROM products WHERE " + " AND ".join(clauses) + ";",
        params,
    ).fetchall()
    aliases = {}
    for a in cur.execute("SELECT alias, product_id FROM product_aliases;").fetchall():
        aliases.setdefault(a["product_id"], []).append(a["alias"])
    return rows, aliases


def _score_candidate(name, brand, category, product_code, candidate, alias_names):
    source_key = normalize(name)
    cname_key = normalize(candidate["name"])
    keys = [cname_key] + list(alias_names or [])
    reasons = []
    score = 0
    if source_key and source_key in keys:
        score += 120
        reasons.append("isti naziv")
    else:
        for key in keys:
            if not key:
                continue
            if source_key and (source_key.startswith(key) or key.startswith(source_key)):
                score += max(55, min(100, 35 + min(len(source_key), len(key))))
                reasons.append("sličan naziv")
                break
    if (product_code or "").strip() and candidate["product_code"]:
        if normalize(product_code) == normalize(candidate["product_code"]):
            score += 100
            reasons.append("ista šifra")
    if (brand or "").strip() and candidate["brand"]:
        if normalize(brand) == normalize(candidate["brand"]):
            score += 10
            reasons.append("isti brend")
    if (category or "").strip() and candidate["category"]:
        if normalize(category) == normalize(candidate["category"]):
            score += 10
            reasons.append("ista kategorija")
    return score, reasons


def find_similar_products(name, brand=None, category=None, product_code=None,
                          exclude_id=None, statuses=(PRODUCT_STATUS_ACTIVE,),
                          limit=5, cur=None, include_dismissed_for=None):
    """Rank existing catalogue rows that look like the supplied fields.

    Read-only and bounded by `limit`.  Exact name equality is included (the
    callers decide whether to block or just warn).  A candidate can match via
    one of its aliases too, so the warning works for renamed/merged concepts.
    """
    own_conn = cur is None
    conn = get_db() if own_conn else None
    try:
        if own_conn:
            cur = conn.cursor()
        candidates, aliases = _load_similarity_candidates(cur, statuses)
        dismissed = set()
        if include_dismissed_for is not None:
            dismissed = {
                row["candidate_id"] for row in cur.execute(
                    "SELECT candidate_id FROM product_suggestion_dismissals "
                    "WHERE product_id = ?;", (include_dismissed_for,)
                ).fetchall()
            }
        scored = []
        for candidate in candidates:
            if exclude_id is not None and candidate["id"] == exclude_id:
                continue
            if candidate["id"] in dismissed:
                continue
            score, reasons = _score_candidate(
                name, brand, category, product_code, candidate,
                aliases.get(candidate["id"]),
            )
            if score < 30:
                continue
            scored.append({
                "id": candidate["id"],
                "name": candidate["name"],
                "brand": candidate["brand"],
                "category": candidate["category"],
                "product_code": candidate["product_code"],
                "item_type": candidate["item_type"],
                "tracking_regime": candidate["tracking_regime"],
                "status": candidate["status"],
                "score": score,
                "reasons": reasons,
            })
        scored.sort(key=lambda row: (-row["score"], normalize(row["name"])))
        return scored[:limit]
    finally:
        if own_conn:
            conn.close()


def product_code_key(value):
    """Formatting-insensitive key for duplicate catalog-code checks."""
    return _sql_norm(value).replace(" ", "")


def find_product_by_code(cur, product_code):
    """Return the live (non-merged) product already carrying this code."""
    key = product_code_key(product_code)
    if not key:
        return None
    rows = cur.execute(
        "SELECT * FROM products WHERE merged_into IS NULL;").fetchall()
    for row in rows:
        if product_code_key(row["product_code"]) == key:
            return row
    return None


def find_exact_product(cur, name, brand=None, category=None, product_code=None):
    """Resolve an exact existing name/alias or return None.

    Mirrors resolve_name's alias-wins rule but on the caller's connection.
    Returns the product row (status included), not just an id.
    """
    key = normalize(name)
    if not key:
        return None
    rows = cur.execute("SELECT id, name, status, merged_into FROM products;").fetchall()
    live = None
    for row in rows:
        if normalize(row["name"]) == key:
            live = row
            break
    alias = cur.execute(
        "SELECT product_id FROM product_aliases WHERE alias = ? LIMIT 1;", (key,)
    ).fetchone()
    target_id = live["id"] if live is not None else None
    if alias is not None and (live is None or alias["product_id"] != live["id"]):
        target_id = alias["product_id"]
    if target_id is None:
        return None
    row = cur.execute("SELECT * FROM products WHERE id = ?;", (target_id,)).fetchone()
    # A marker should never be followed by a hidden row in callers that need
    # a usable article. Flatten defensively (the merge service already
    # re-points markers, but legacy/imported rows may predate it).
    seen = set()
    while row is not None and row["merged_into"] is not None and row["id"] not in seen:
        seen.add(row["id"])
        row = cur.execute(
            "SELECT * FROM products WHERE id = ?;", (row["merged_into"],)
        ).fetchone()
    return row


def create_temporary(name, item_type, brand=None, category=None, product_code=None,
                     description=None, confirm_similar=False):
    """Create a minimal temporary row from the warehouse quick-entry screen.

    The regime is derived from item_type (never entered by the operator).
    Exact existing names/aliases do not create a duplicate; a caller can
    choose that existing product.  Similar-but-not-identical candidates need
    explicit confirmation.  Returns (ok, result-or-message).
    """
    name = (name or "").strip()
    brand = (brand or "").strip() or None
    category = (category or "").strip() or None
    product_code = (product_code or "").strip() or None
    description = (description or "").strip() or None
    if not name:
        return False, "Naziv artikla je obavezan."
    if item_type not in TRACKABLE_ITEM_TYPES:
        return False, "Privremeni artikal iz magacina mora biti vrsta koja se prati u magacinu."

    conn = get_db()
    try:
        cur = conn.cursor()
        existing = find_exact_product(cur, name)
        if existing is not None:
            return True, {
                "created": False, "existing": True, "product_id": existing["id"],
                "name": existing["name"], "status": existing["status"],
                "message": "Artikal sa tim nazivom već postoji.",
            }
        code_existing = find_product_by_code(cur, product_code)
        if code_existing is not None:
            return False, (
                f"Artikal sa šifrom „{product_code}“ već postoji: "
                f"{code_existing['name']}."
            )
        similar = find_similar_products(
            name, brand, category, product_code,
            statuses=(PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP),
            limit=5, cur=cur,
        )
        if similar and not confirm_similar:
            return False, {
                "needs_confirm": True, "similar": similar,
                "message": "Postoje slični artikli. Proveri da li je ovo isti.",
            }
        tracking_regime = TRACKING_BY_ITEM_TYPE.get(item_type, "untracked")
        cur.execute(
            "INSERT INTO products (name, description, brand, category, "
            "product_code, item_type, tracking_regime, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            (name, description, brand, category, product_code, item_type,
             tracking_regime, PRODUCT_STATUS_TEMP),
        )
        pid = cur.lastrowid
        conn.commit()
        return True, {
            "created": True, "existing": False, "product_id": pid,
            "name": name, "status": PRODUCT_STATUS_TEMP,
            "message": "Privremeni artikal je sačuvan.",
        }
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, "Artikal sa tim nazivom već postoji."
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# queue helpers
# ---------------------------------------------------------------------------

LOCAL_TZ = ZoneInfo("Europe/Belgrade")


def _local_label(ts):
    dt = _parse_utc(ts)
    if dt is None:
        return None
    return dt.astimezone(LOCAL_TZ).strftime("%d.%m.%Y %H:%M")


def _parse_utc(ts):
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _age_label(created_ts):
    dt = _parse_utc(created_ts)
    if dt is None:
        return None
    seconds = max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
    days, hours = divmod(seconds // 3600, 24)
    if days:
        return f"{days} dana"
    if hours:
        return f"{hours} h"
    return "upravo"


def find_suggestions(product_id, limit=5):
    """Suggest an active target for a temporary row, including serial context."""
    conn = get_db()
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,)).fetchone()
        if row is None or row["status"] != PRODUCT_STATUS_TEMP:
            return []
        suggestions = find_similar_products(
            row["name"], row["brand"], row["category"], row["product_code"],
            exclude_id=product_id, statuses=(PRODUCT_STATUS_ACTIVE,),
            limit=limit, cur=cur, include_dismissed_for=product_id,
        )
        dismissed = {
            r["candidate_id"] for r in cur.execute(
                "SELECT candidate_id FROM product_suggestion_dismissals "
                "WHERE product_id = ?;", (product_id,)
            ).fetchall()
        }
        by_id = {s["id"]: s for s in suggestions}

        def _add_candidate(candidate, points, reason):
            if candidate["id"] in dismissed:
                return
            entry = by_id.get(candidate["id"])
            if entry is None:
                entry = {
                    "id": candidate["id"], "name": candidate["name"],
                    "brand": candidate["brand"], "category": candidate["category"],
                    "product_code": candidate["product_code"],
                    "item_type": candidate["item_type"],
                    "tracking_regime": candidate["tracking_regime"],
                    "status": candidate["status"], "score": 0, "reasons": [],
                }
                suggestions.append(entry)
                by_id[candidate["id"]] = entry
            entry["score"] += points
            if reason not in entry["reasons"]:
                entry["reasons"].append(reason)

        # A serial already seen on another product is strong context even when
        # the descriptions differ (operator may have typed a generic name).
        serials = [r["serial_number"] for r in cur.execute(
            "SELECT DISTINCT serial_number FROM stock_units "
            "WHERE product_id = ? AND TRIM(COALESCE(serial_number, '')) <> '';",
            (product_id,),
        ).fetchall()]
        if serials:
            marks = ",".join("?" for _ in serials)
            serial_rows = cur.execute(
                f"SELECT DISTINCT p.id, p.name, p.brand, p.category, "
                f"p.product_code, p.item_type, p.tracking_regime, p.status "
                f"FROM stock_units e JOIN products p ON p.id = e.product_id "
                f"WHERE e.product_id IS NOT NULL AND e.product_id <> ? "
                f"AND e.serial_number IN ({marks}) AND p.merged_into IS NULL "
                f"AND p.status = ? LIMIT ?;",
                (product_id, *serials, PRODUCT_STATUS_ACTIVE, limit),
            ).fetchall()
            for candidate in serial_rows:
                _add_candidate(candidate, 90, "isti serijski broj")

        # Same warehouse + same brand/category is weaker than the name/serial
        # signals but still useful when the operator typed a generic name.
        warehouse_ids = [r["location_id"] for r in cur.execute(
            "SELECT DISTINCT location_id FROM stock_units "
            "WHERE product_id = ? AND location_kind = 'warehouse' "
            "AND location_id IS NOT NULL "
            "UNION SELECT DISTINCT location_id FROM stock_balances "
            "WHERE product_id = ? AND location_kind = 'warehouse' "
            "AND location_id IS NOT NULL;",
            (product_id, product_id),
        ).fetchall()]
        if warehouse_ids and (row["brand"] or row["category"]):
            clauses = ["p.merged_into IS NULL", "p.status = ?", "p.id <> ?"]
            params = [PRODUCT_STATUS_ACTIVE, product_id]
            if row["brand"] and row["category"]:
                clauses.append("p.brand = ? AND p.category = ?")
                params.extend([row["brand"], row["category"]])
            elif row["brand"]:
                clauses.append("p.brand = ?")
                params.append(row["brand"])
            else:
                clauses.append("p.category = ?")
                params.append(row["category"])
            marks = ",".join("?" for _ in warehouse_ids)
            clauses.append(
                "(EXISTS (SELECT 1 FROM stock_units e WHERE e.product_id = p.id "
                "AND e.location_kind = 'warehouse' AND e.location_id IN (" + marks + ")) OR "
                "EXISTS (SELECT 1 FROM stock_balances m WHERE m.product_id = p.id "
                "AND m.location_kind = 'warehouse' AND m.location_id IN (" + marks + ")))"
            )
            params.extend(warehouse_ids)
            params.extend(warehouse_ids)
            params.append(limit)
            warehouse_rows = cur.execute(
                "SELECT p.id, p.name, p.brand, p.category, p.product_code, "
                "p.item_type, p.tracking_regime, p.status FROM products p "
                "WHERE " + " AND ".join(clauses) +
                " ORDER BY p.name LIMIT ?;", params,
            ).fetchall()
            for candidate in warehouse_rows:
                _add_candidate(candidate, 35, "isti magacin")

        suggestions.sort(key=lambda row: (-row["score"], normalize(row["name"])))
        return suggestions[:limit]
    finally:
        conn.close()


def temp_context(product_id):
    """Read-only warehouse context for one temporary product."""
    conn = get_db()
    try:
        cur = conn.cursor()
        equipment = [dict(r) for r in cur.execute(
            """
            SELECT e.id, p.name AS name_snapshot, e.serial_number, e.status,
                   e.location_kind, e.location_id,
                   CASE e.location_kind
                     WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = e.location_id)
                     WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = e.location_id)
                     WHEN 'customer' THEN (SELECT display_name FROM contacts WHERE id = e.location_id)
                     ELSE NULL END AS warehouse_name,
                   c.display_name AS customer_name
            FROM stock_units e
            LEFT JOIN products p ON p.id = e.product_id
            LEFT JOIN contacts c ON c.id = e.owner_contact_id
            WHERE e.product_id = ? ORDER BY e.id;
            """, (product_id,)
        ).fetchall()]
        stock = [dict(r) for r in cur.execute(
            """
            SELECT b.location_kind, b.location_id,
                   CASE b.location_kind
                     WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = b.location_id)
                     WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = b.location_id)
                     ELSE NULL END AS warehouse_name,
                   SUM(b.qty) AS on_hand
            FROM stock_balances b
            WHERE b.product_id = ?
            GROUP BY b.location_kind, b.location_id, warehouse_name
            HAVING ABS(on_hand) > 0
            ORDER BY warehouse_name;
            """, (product_id,)
        ).fetchall()]
        reservations = cur.execute(
            "SELECT COUNT(*) AS n, "
            "COALESCE(SUM(qty - delivered_qty - returned_qty), 0) AS qty "
            "FROM stock_obligations WHERE product_id = ? "
            "AND cancelled_at IS NULL "
            "AND (qty - delivered_qty - returned_qty) > 0;",
            (product_id,),
        ).fetchone()
        return {
            "equipment": equipment,
            "serials": [e["serial_number"] for e in equipment if e["serial_number"]],
            "stock": stock,
            "reservations": {"count": reservations["n"], "qty": reservations["qty"]},
        }
    finally:
        conn.close()


def dismiss_suggestion(product_id, candidate_id):
    """Remember a per-pair 'nije isto' decision (no deletion/merge)."""
    conn = get_db()
    try:
        cur = conn.cursor()
        if cur.execute("SELECT 1 FROM products WHERE id = ?;", (product_id,)).fetchone() is None:
            return False, "Artikal ne postoji."
        if cur.execute("SELECT 1 FROM products WHERE id = ?;", (candidate_id,)).fetchone() is None:
            return False, "Predlog ne postoji."
        cur.execute(
            "INSERT OR IGNORE INTO product_suggestion_dismissals "
            "(product_id, candidate_id, created_at) VALUES (?, ?, ?);",
            (product_id, candidate_id, _utcnow_iso()),
        )
        conn.commit()
        return True, "Predlog je odbijen."
    finally:
        conn.close()


def queue_page(page=1, per_page=25):
    """One queue page + batched audit/context/suggestion data.

    The audit lookup uses the (table_name, action, row_id, ts) index and a
    single IN query for the page — never one audit query per product.
    """
    page = max(1, int(page or 1))
    per_page = max(1, min(int(per_page or 25), 100))
    conn = get_db()
    try:
        cur = conn.cursor()
        total = cur.execute(
            "SELECT COUNT(*) AS n FROM products "
            "WHERE status = ? AND merged_into IS NULL;",
            (PRODUCT_STATUS_TEMP,),
        ).fetchone()["n"]
        pages = max(1, (total + per_page - 1) // per_page)
        page = min(page, pages)
        rows = cur.execute(
            "SELECT id, name, brand, category, product_code, item_type, "
            "tracking_regime, status FROM products "
            "WHERE status = ? AND merged_into IS NULL "
            "ORDER BY id LIMIT ? OFFSET ?;",
            (PRODUCT_STATUS_TEMP, per_page, (page - 1) * per_page),
        ).fetchall()
        ids = [r["id"] for r in rows]
        created = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            audit_rows = cur.execute(
                f"SELECT row_id, user_id, username, source, ts FROM audit_log "
                f"WHERE table_name = 'products' AND action = 'created' "
                f"AND row_id IN ({marks}) ORDER BY ts ASC, id ASC;", ids
            ).fetchall()
            names = {
                r["username"]: r["display_name"] or r["username"]
                for r in cur.execute(
                    "SELECT username, display_name FROM users;"
                ).fetchall()
            }
            for a in audit_rows:
                # earliest created row wins (normally there is exactly one)
                created.setdefault(a["row_id"], {
                    "username": names.get(a["username"], a["username"]),
                    "source": a["source"],
                    "ts": a["ts"],
                    "ts_local": _local_label(a["ts"]),
                    "age": _age_label(a["ts"]),
                })
        result = []
        for row in rows:
            item = dict(row)
            item["created"] = created.get(row["id"])
            item["context"] = temp_context(row["id"])
            item["suggestions"] = find_suggestions(row["id"])
            result.append(item)
        return {
            "rows": result, "total": total, "page": page, "pages": pages,
            "per_page": per_page,
        }
    finally:
        conn.close()


def active_products_for_pick(query="", limit=50):
    """Picker/search list for the merge-target screen (active only)."""
    conn = get_db()
    try:
        cur = conn.cursor()
        clauses, params = active_scope("p")
        query = (query or "").strip()
        if query:
            cond = name_or_alias_condition("p", query, params)
            if cond:
                clauses.append(cond)
        params.append(max(1, min(int(limit or 50), 200)))
        return [dict(r) for r in cur.execute(
            "SELECT p.id, p.name, p.brand, p.category, p.product_code, "
            "p.item_type, p.tracking_regime, p.status FROM products p "
            "WHERE " + " AND ".join(clauses) +
            " ORDER BY p.name LIMIT ?;", params
        ).fetchall()]
    finally:
        conn.close()
