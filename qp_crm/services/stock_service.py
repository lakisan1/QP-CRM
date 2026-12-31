"""Warehouse v2 core service (2026-12-30).

The new model separates three things the legacy module mixed together:

* physical stock (one row per serialized unit; a quantity balance per
  internal location),
* customer obligations ("zaduženja") at product level, with payment,
* our supply tours ("porudžbine / ture") with partial receipt.

The v2 tabs now use only this model. The legacy ``warehouse_service`` /
``device_service`` tables remain in the schema for migration/audit tests but
are no longer used by the Magacin UI. Nothing here deletes a row: corrections
are reversing movements or explicit state changes.
"""

import re
import sqlite3
from datetime import date, datetime, timezone

from qp_crm.services import product_catalog_service as catalog
from qp_crm.shared.db import get_db
from qp_crm.shared.schema import (
    PAYMENT_STATUS_VALUES,
    STOCK_INTERNAL_LOCATION_KINDS,
    STOCK_LEDGER_REASON_VALUES,
    STOCK_OBLIGATION_STATE_VALUES,
    STOCK_UNIT_STATUS_VALUES,
)

_SERIAL_SEPARATORS = re.compile(r"[\W_]+", re.UNICODE)

# Only physical, trackable item types are warehouse catalogue entries. Services
# and software have regime 'untracked' and never appear here.
STOCKABLE_ITEM_TYPES = ("proizvod", "deo", "dodatna_oprema")


class StockError(ValueError):
    """A rule-level failure the user should see; never a traceback."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today():
    return date.today().isoformat()


def _clean(value):
    return (value or "").strip() or None


def _number(value, field="Količina", *, allow_zero=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise StockError(f"{field} mora biti broj.")
    if number < 0 or (number == 0 and not allow_zero):
        raise StockError(f"{field} mora biti veća od nule.")
    return number


def normalize_serial(value):
    """Case-fold and strip separators; digits/letters stay significant.

    ``UHSD52-252-2552-5`` and ``uhsd5225225525`` are the same serial, while
    one differing digit is a different unit (the user's serials are that
    close to each other).
    """
    return _SERIAL_SEPARATORS.sub("", (value or "").casefold())


def _product(cur, product_id, regime=None):
    if product_id in (None, "", 0):
        raise StockError("Proizvod je obavezan.")
    row = cur.execute(
        "SELECT id, name, item_type, tracking_regime, status, merged_into "
        "FROM products WHERE id = ?;", (product_id,),
    ).fetchone()
    if row is None:
        raise StockError("Proizvod ne postoji.")
    if row["merged_into"] is not None:
        raise StockError("Spojen proizvod se ne može koristiti.")
    if regime == "serialized" and row["tracking_regime"] != "serialized":
        raise StockError("Proizvod se ne prati po serijskom broju.")
    if regime == "qty" and row["tracking_regime"] != "qty":
        raise StockError("Proizvod se ne prati po količini.")
    if regime == "tracked" and row["tracking_regime"] not in ("serialized", "qty"):
        raise StockError("Proizvod se ne prati u magacinu.")
    return row


def _internal_location(cur, kind, loc_id, *, active_only=True):
    kind = (kind or "").strip()
    if kind not in STOCK_INTERNAL_LOCATION_KINDS:
        raise StockError("Lokacija mora biti magacin, vozilo ili zaposleni.")
    if loc_id in (None, "", 0):
        raise StockError("Lokacija je obavezna.")
    if kind == "warehouse":
        row = cur.execute(
            "SELECT id, name, kind, is_active FROM warehouses WHERE id = ?;",
            (loc_id,),
        ).fetchone()
        if row is None or (active_only and not row["is_active"]):
            raise StockError("Izabrani magacin/vozilo ne postoji ili nije aktivan.")
        return row
    row = cur.execute(
        """
        SELECT c.id, c.display_name, r.role
        FROM contacts c
        JOIN contact_roles r ON r.contact_id = c.id
        WHERE c.id = ? AND c.archived = 0
          AND r.role IN ('employee', 'external_collaborator')
        LIMIT 1;
        """,
        (loc_id,),
    ).fetchone()
    if row is None:
        raise StockError("Izabrani zaposleni/spoljni saradnik ne postoji.")
    return row


def _customer(cur, customer_id):
    if customer_id in (None, "", 0):
        raise StockError("Kupac je obavezan.")
    row = cur.execute(
        "SELECT id, display_name, billing_address, city, archived "
        "FROM contacts WHERE id = ?;", (customer_id,),
    ).fetchone()
    if row is None or row["archived"]:
        raise StockError("Kupac ne postoji.")
    return row


def _site_id(cur, customer_id, site_id):
    site = 0 if site_id in (None, "", 0) else site_id
    main = cur.execute(
        "SELECT billing_address FROM contacts WHERE id = ?;", (customer_id,),
    ).fetchone()
    ids = {0} if main is not None and (main["billing_address"] or "").strip() else set()
    ids.update(
        row["id"]
        for row in cur.execute(
            "SELECT id FROM contact_locations WHERE contact_id = ?;",
            (customer_id,),
        ).fetchall()
    )
    if site not in ids:
        raise StockError("Lokacija kupca ne postoji — prvo je dodaj u Imeniku.")
    return site


def _payment(value):
    if value is None:
        return None
    if value not in PAYMENT_STATUS_VALUES:
        raise StockError("Nepoznat status plaćanja.")
    return value


def _state(value):
    if value not in STOCK_OBLIGATION_STATE_VALUES:
        raise StockError("Nepoznato stanje zaduženja.")
    return value


def _ledger(cur, *, product_id, reason, qty, from_kind=None, from_id=None,
            to_kind=None, to_id=None, unit_id=None, obligation_id=None,
            order_id=None, note=None, moved_by=None, moved_at=None):
    if reason not in STOCK_LEDGER_REASON_VALUES:
        raise StockError("Nepoznat razlog kretanja.")
    cur.execute(
        """
        INSERT INTO stock_ledger (product_id, unit_id, qty,
                                  from_kind, from_id, to_kind, to_id,
                                  reason, note, obligation_id, order_id,
                                  moved_at, moved_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (product_id, unit_id, qty, from_kind, from_id, to_kind, to_id,
         reason, note, obligation_id, order_id, moved_at or _now(), moved_by),
    )


def _balance(cur, product_id, kind, loc_id):
    row = cur.execute(
        "SELECT qty FROM stock_balances WHERE product_id = ? "
        "AND location_kind = ? AND location_id = ?;",
        (product_id, kind, loc_id),
    ).fetchone()
    return float(row["qty"]) if row is not None else 0.0


def _change_balance(cur, product_id, kind, loc_id, delta):
    current = _balance(cur, product_id, kind, loc_id)
    new = current + delta
    if new < -1e-9:
        raise StockError("Nema dovoljno na stanju na izabranoj lokaciji.")
    if abs(new) < 1e-9:
        new = 0.0
    cur.execute(
        "INSERT INTO stock_balances (product_id, location_kind, location_id, qty) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(product_id, location_kind, location_id) "
        "DO UPDATE SET qty = excluded.qty;",
        (product_id, kind, loc_id, new),
    )
    return new


def _unit_by_id(cur, unit_id):
    row = cur.execute("SELECT * FROM stock_units WHERE id = ?;", (unit_id,)).fetchone()
    if row is None:
        raise StockError("Uređaj ne postoji.")
    return row


def _obligation_by_id(cur, obligation_id):
    row = cur.execute(
        "SELECT * FROM stock_obligations WHERE id = ?;", (obligation_id,),
    ).fetchone()
    if row is None:
        raise StockError("Zaduženje ne postoji.")
    return row


def _open_qty(obligation):
    if obligation["cancelled_at"]:
        return 0.0
    return float(obligation["qty"]) - float(obligation["delivered_qty"]) - float(
        obligation["returned_qty"]
    )


def _create_obligation(cur, product_id, qty, customer_id, payment_status,
                       state, note, created_by, ordered_at=None):
    product = _product(cur, product_id, regime="tracked")
    qty = _number(qty)
    _customer(cur, customer_id)
    payment_status = payment_status or "unpaid"
    _payment(payment_status)
    _state(state)
    if state == "ordered" and not ordered_at:
        ordered_at = _today()
    cur.execute(
        """
        INSERT INTO stock_obligations (product_id, qty, customer_contact_id,
                                       payment_status, state, ordered_at, note,
                                       created_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (product["id"], qty, customer_id, payment_status, state, ordered_at,
         note, _now(), created_by),
    )
    return cur.lastrowid


def _insert_unit(cur, *, product_id, serial_number, location_kind, location_id,
                 reason, order_id=None, moved_by=None, arrived_at=None,
                 note=None, moved_at=None):
    serial = _clean(serial_number)
    if not serial:
        raise StockError("Serijski broj je obavezan.")
    norm = normalize_serial(serial)
    if cur.execute("SELECT 1 FROM stock_units WHERE serial_norm = ?;", (norm,)).fetchone():
        raise StockError("Serijski broj već postoji.")
    _internal_location(cur, location_kind, location_id)
    cur.execute(
        """
        INSERT INTO stock_units (product_id, serial_number, serial_norm,
                                 status, location_kind, location_id,
                                 created_at, created_by, arrived_at, note)
        VALUES (?, ?, ?, 'in_stock', ?, ?, ?, ?, ?, ?);
        """,
        (product_id, serial, norm, location_kind, location_id, _now(),
         moved_by, arrived_at or _now(), note),
    )
    unit_id = cur.lastrowid
    _ledger(cur, product_id=product_id, unit_id=unit_id, qty=1,
            to_kind=location_kind, to_id=location_id, reason=reason,
            order_id=order_id, note=note, moved_by=moved_by, moved_at=moved_at)
    return unit_id


# ---------------------------------------------------------------------------
# queries
# ---------------------------------------------------------------------------

def list_internal_locations():
    """Active warehouses/vans + employees/external associates."""
    conn = get_db()
    try:
        out = []
        for row in conn.execute(
            "SELECT id, name, kind FROM warehouses WHERE is_active = 1 ORDER BY name;"
        ):
            out.append({
                "kind": "warehouse",
                "id": row["id"],
                "name": row["name"],
                "label": row["name"],
                "warehouse_kind": row["kind"] or "warehouse",
            })
        seen = set()
        for row in conn.execute(
            """
            SELECT c.id, c.display_name, r.role
            FROM contacts c
            JOIN contact_roles r ON r.contact_id = c.id
            WHERE c.archived = 0
              AND r.role IN ('employee', 'external_collaborator')
            ORDER BY c.display_name;
            """
        ):
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            out.append({
                "kind": "employee",
                "id": row["id"],
                "name": row["display_name"],
                "label": row["display_name"],
                "role": row["role"],
            })
        return out
    finally:
        conn.close()


def find_unit_by_serial(serial_number):
    norm = normalize_serial(serial_number)
    if not norm:
        return None
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT * FROM stock_units WHERE serial_norm = ?;", (norm,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def unit_lookup(serial_number):
    """Serial lookup for the smart entry screens (unit + current place)."""
    norm = normalize_serial(serial_number)
    if not norm:
        return None
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT u.*, p.name AS product_name, p.tracking_regime, "
            "c.display_name AS owner_name, "
            "CASE u.location_kind "
            " WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = u.location_id) "
            " WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = u.location_id) "
            " WHEN 'customer' THEN (SELECT display_name FROM contacts WHERE id = u.location_id) "
            " ELSE NULL END AS location_name "
            "FROM stock_units u "
            "LEFT JOIN products p ON p.id = u.product_id "
            "LEFT JOIN contacts c ON c.id = u.owner_contact_id "
            "WHERE u.serial_norm = ?;", (norm,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def quantity_balance(product_id, location_kind, location_id):
    conn = get_db()
    try:
        return _balance(conn.cursor(), product_id, location_kind, location_id)
    finally:
        conn.close()


def list_units(product_id=None, status=None, location_kind=None,
               location_id=None, owner_contact_id=None, search=None,
               limit=500, offset=0, with_total=False):
    conn = get_db()
    try:
        clauses, params = [], []
        if product_id:
            clauses.append("u.product_id = ?")
            params.append(product_id)
        if status:
            clauses.append("u.status = ?")
            params.append(status)
        if location_kind:
            clauses.append("u.location_kind = ?")
            params.append(location_kind)
        if location_id:
            clauses.append("u.location_id = ?")
            params.append(location_id)
        if owner_contact_id:
            clauses.append("u.owner_contact_id = ?")
            params.append(owner_contact_id)
        if search and search.strip():
            needle = f"%{search.strip()}%"
            clauses.append("(u.serial_number LIKE ? OR p.name LIKE ?)")
            params.extend([needle, needle])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        total = conn.execute(
            "SELECT COUNT(*) FROM stock_units u "
            "LEFT JOIN products p ON p.id = u.product_id" + where,
            params,
        ).fetchone()[0]
        query = (
            "SELECT u.*, p.name AS product_name, c.display_name AS owner_name, "
            "(SELECT MAX(l.moved_at) FROM stock_ledger l "
            " WHERE l.unit_id = u.id AND l.reason = 'service_in') AS service_in_at, "
            "CASE u.location_kind "
            " WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = u.location_id) "
            " WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = u.location_id) "
            " WHEN 'customer' THEN (SELECT display_name FROM contacts WHERE id = u.location_id) "
            " ELSE NULL END AS location_name "
            "FROM stock_units u "
            "LEFT JOIN products p ON p.id = u.product_id "
            "LEFT JOIN contacts c ON c.id = u.owner_contact_id" + where +
            " ORDER BY u.id DESC"
        )
        query_params = list(params)
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            query_params.extend([int(limit), int(offset)])
        rows = conn.execute(query, query_params).fetchall()
        result = [dict(r) for r in rows]
        if with_total:
            return result, total
        return result
    finally:
        conn.close()


def list_orders(product_id=None, open_only=False):
    conn = get_db()
    try:
        clauses, params = [], []
        if product_id:
            clauses.append("o.product_id = ?")
            params.append(product_id)
        if open_only:
            clauses.append("o.cancelled_at IS NULL AND o.received_qty < o.qty")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            "SELECT o.*, p.name AS product_name, "
            "CASE WHEN o.cancelled_at IS NULL THEN (o.qty - o.received_qty) "
            "ELSE 0 END AS remaining "
            "FROM stock_orders o LEFT JOIN products p ON p.id = o.product_id" +
            where + " ORDER BY o.id DESC;",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_obligations(product_id=None, customer_id=None, open_only=False):
    conn = get_db()
    try:
        clauses, params = [], []
        if product_id:
            clauses.append("o.product_id = ?")
            params.append(product_id)
        if customer_id:
            clauses.append("o.customer_contact_id = ?")
            params.append(customer_id)
        if open_only:
            clauses.append("o.cancelled_at IS NULL")
            clauses.append("(o.qty - o.delivered_qty - o.returned_qty) > 0")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            "SELECT o.*, p.name AS product_name, p.tracking_regime, "
            "c.display_name AS customer_name, "
            "CASE WHEN o.cancelled_at IS NULL "
            "THEN (o.qty - o.delivered_qty - o.returned_qty) "
            "ELSE 0 END AS remaining "
            "FROM stock_obligations o "
            "LEFT JOIN products p ON p.id = o.product_id "
            "LEFT JOIN contacts c ON c.id = o.customer_contact_id" + where +
            " ORDER BY o.id DESC;",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def unit_history(unit_id):
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM stock_ledger WHERE unit_id = ? ORDER BY id DESC;",
            (unit_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def product_history(product_id, limit=500):
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM stock_ledger WHERE product_id = ? "
            "ORDER BY id DESC LIMIT ?;", (product_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _product_summary(cur, product_id):
    product = cur.execute(
        "SELECT id, name, tracking_regime FROM products WHERE id = ?;",
        (product_id,),
    ).fetchone()
    if product is None:
        return None
    if product["tracking_regime"] == "serialized":
        stock = cur.execute(
            "SELECT COUNT(*) AS n FROM stock_units WHERE product_id = ? "
            "AND status = 'in_stock' AND location_kind IN ('warehouse','employee');",
            (product_id,),
        ).fetchone()["n"]
    elif product["tracking_regime"] == "qty":
        stock = cur.execute(
            "SELECT COALESCE(SUM(qty), 0) AS n FROM stock_balances "
            "WHERE product_id = ?;", (product_id,),
        ).fetchone()["n"]
    else:
        stock = 0
    obligations = cur.execute(
        "SELECT COALESCE(SUM(qty - delivered_qty - returned_qty), 0) AS n "
        "FROM stock_obligations WHERE product_id = ? "
        "AND cancelled_at IS NULL "
        "AND (qty - delivered_qty - returned_qty) > 0;",
        (product_id,),
    ).fetchone()["n"]
    incoming = cur.execute(
        "SELECT COALESCE(SUM(qty - received_qty), 0) AS n FROM stock_orders "
        "WHERE product_id = ? AND cancelled_at IS NULL "
        "AND received_qty < qty;", (product_id,),
    ).fetchone()["n"]
    stock = float(stock)
    obligations = float(obligations)
    incoming = float(incoming)
    return {
        "product_id": product_id,
        "name": product["name"],
        "tracking_regime": product["tracking_regime"],
        "stock": stock,
        "obligations": obligations,
        "incoming": incoming,
        "shortage": max(0.0, obligations - stock - incoming),
        "free": stock - obligations,
    }


def product_summary(product_id):
    conn = get_db()
    try:
        return _product_summary(conn.cursor(), product_id)
    finally:
        conn.close()


def list_stock_products(search="", brand=None, category=None,
                        item_types=None, temp_only=False, only_shortage=False,
                        only_ordered=False,
                        include_empty=False, only_in_stock=False, limit=300,
                        offset=0, with_total=False):
    """Manager's product cards: stock / obligations / incoming per product.

    Search and page filtering mirror the price-app product list: name, alias,
    code and numeric id through ``catalog.name_or_alias_condition``. Services,
    software, merged rows and archived (``neaktivan``) rows are never listed.
    Filtering, ordering and pagination run in SQL; the fuzzy fallback scores
    only the candidate ids and then paginates the resulting id set in SQL.
    """
    conn = get_db()
    try:
        cur = conn.cursor()
        base_clauses = [
            "p.merged_into IS NULL",
            "p.status <> 'neaktivan'",
            "p.item_type IN (" + ",".join("?" * len(STOCKABLE_ITEM_TYPES)) + ")",
        ]
        base_params = list(STOCKABLE_ITEM_TYPES)
        if brand:
            base_clauses.append("p.brand = ?")
            base_params.append(brand)
        if category:
            base_clauses.append("p.category = ?")
            base_params.append(category)
        if item_types:
            selected = [t for t in STOCKABLE_ITEM_TYPES if t in item_types]
            if selected:
                base_clauses.append(
                    "p.item_type IN (" + ",".join("?" * len(selected)) + ")")
                base_params.extend(selected)
        if temp_only:
            base_clauses.append("p.status = 'privremen'")
        term = (search or "").strip()
        clauses = list(base_clauses)
        params = list(base_params)
        if term:
            condition = catalog.name_or_alias_condition(
                "p", term, params, include_brand_category=True)
            if condition:
                clauses.append(condition)

        current_expr = (
            "(CASE p.tracking_regime "
            "WHEN 'serialized' THEN (SELECT COUNT(*) FROM stock_units u "
            " WHERE u.product_id = p.id AND u.status = 'in_stock' "
            " AND u.location_kind IN ('warehouse','employee')) "
            "WHEN 'qty' THEN (SELECT COALESCE(SUM(b.qty), 0) FROM stock_balances b "
            " WHERE b.product_id = p.id) ELSE 0 END)"
        )
        owed_expr = (
            "(SELECT COALESCE(SUM(o.qty - o.delivered_qty - o.returned_qty), 0) "
            "FROM stock_obligations o WHERE o.product_id = p.id "
            "AND o.cancelled_at IS NULL "
            "AND (o.qty - o.delivered_qty - o.returned_qty) > 0)"
        )
        arriving_expr = (
            "(SELECT COALESCE(SUM(o.qty - o.received_qty), 0) "
            "FROM stock_orders o WHERE o.product_id = p.id "
            "AND o.cancelled_at IS NULL AND o.received_qty < o.qty)"
        )
        select_sql = (
            "SELECT p.id, p.name, p.brand, p.category, p.product_code, "
            "p.item_type, p.tracking_regime, p.status, "
            f"{current_expr} AS stock_value, {owed_expr} AS obligations_value, "
            f"{arriving_expr} AS incoming_value"
        )
        select_sql_base = select_sql
        join_sql = ""
        params_for_query = list(params)

        def build_query(where_clauses, query_params):
            inner = (
                select_sql + " FROM products p " + join_sql +
                " WHERE " + " AND ".join(where_clauses)
            )
            outer = []
            if not include_empty:
                outer.append(
                    "(stock_value > 0 OR obligations_value > 0 OR incoming_value > 0)")
            if only_in_stock:
                outer.append("stock_value > 0")
            if only_shortage:
                outer.append(
                    "(obligations_value - stock_value - incoming_value) > 0")
            if only_ordered:
                outer.append("incoming_value > 0")
            outer_sql = (" WHERE " + " AND ".join(outer)) if outer else ""
            return inner, outer_sql, query_params

        if term:
            exact_inner = (
                select_sql + " FROM products p WHERE " + " AND ".join(clauses))
            exact_count = cur.execute(
                "SELECT COUNT(*) FROM (" + exact_inner + ");", params
            ).fetchone()[0]
        else:
            exact_count = None

        use_fuzzy = bool(term and exact_count == 0)
        if use_fuzzy:
            candidates = cur.execute(
                "SELECT p.id, p.name, p.brand, p.category, p.product_code "
                "FROM products p WHERE " + " AND ".join(base_clauses) +
                " ORDER BY p.name ASC;", base_params,
            ).fetchall()
            aliases = {}
            for alias_row in cur.execute(
                    "SELECT product_id, alias FROM product_aliases;"):
                aliases.setdefault(alias_row["product_id"], []).append(
                    alias_row["alias"])
            scored = []
            for row in candidates:
                score = catalog.fuzzy_product_score(
                    term, row["name"], row["brand"], row["category"],
                    row["product_code"], aliases.get(row["id"], []), row["id"],
                )
                if score:
                    scored.append((row["id"], score))
            scored.sort(key=lambda pair: (-pair[1], pair[0]))
            if not scored:
                return ([], 0) if with_total else []
            cur.execute("DROP TABLE IF EXISTS _stock_fuzzy_products;")
            cur.execute(
                "CREATE TEMP TABLE _stock_fuzzy_products "
                "(id INTEGER PRIMARY KEY, score REAL);")
            cur.executemany(
                "INSERT INTO _stock_fuzzy_products (id, score) VALUES (?, ?);",
                scored,
            )
            join_sql = "JOIN _stock_fuzzy_products fp ON fp.id = p.id"
            select_sql = select_sql_base + ", fp.score AS fuzzy_score"
            clauses = list(base_clauses)
            params_for_query = list(base_params)
            order_sql = " ORDER BY q.fuzzy_score DESC, q.name ASC"
        else:
            order_sql = " ORDER BY q.name ASC"

        inner, outer_sql, query_params = build_query(clauses, params_for_query)
        count_sql = (
            "SELECT COUNT(*) FROM (" + inner + ") q" + outer_sql)
        total = cur.execute(count_sql, query_params).fetchone()[0]
        rows_sql = (
            "SELECT q.* FROM (" + inner + ") q" + outer_sql + order_sql)
        row_params = list(query_params)
        if limit is not None:
            rows_sql += " LIMIT ? OFFSET ?"
            row_params.extend([int(limit), int(offset)])
        rows = cur.execute(rows_sql, row_params).fetchall()
        out = []
        for row in rows:
            current = float(row["stock_value"] or 0.0)
            owed = float(row["obligations_value"] or 0.0)
            arriving = float(row["incoming_value"] or 0.0)
            out.append({
                "id": row["id"],
                "name": row["name"],
                "brand": row["brand"],
                "category": row["category"],
                "product_code": row["product_code"],
                "item_type": row["item_type"],
                "tracking_regime": row["tracking_regime"],
                "status": row["status"],
                "stock": current,
                "obligations": owed,
                "incoming": arriving,
                "shortage": max(0.0, owed - current - arriving),
                "free": current - owed,
            })
        if with_total:
            return out, total
        return out
    finally:
        conn.close()

def list_stock_product_filter_options(brand="", category="", item_types=None):
    """Cascading brand/category options for the manager search.

    Scoped to the same catalogue rows the list shows: active/temporary
    physical products only, no services/software, no archived rows.
    """
    conn = get_db()
    try:
        cur = conn.cursor()
        selected = [t for t in STOCKABLE_ITEM_TYPES if t in (item_types or [])]
        if not selected:
            selected = list(STOCKABLE_ITEM_TYPES)
        scope_clauses = [
            "p.merged_into IS NULL",
            "p.status <> 'neaktivan'",
            "p.item_type IN (" + ",".join("?" * len(selected)) + ")",
        ]
        return catalog.brand_category_filter_options(
            cur, brand, category, scope_clauses=scope_clauses,
            scope_params=selected,
        )
    finally:
        conn.close()


def list_return_products(search="", customer_id=None, limit=50):
    """Products that this customer actually holds.

    Serialized: a unit located at this customer. Quantity: an obligation of
    this customer with delivered quantity. The return flow asks for the
    customer first, then searches this scoped list.
    """
    if not customer_id:
        return []
    conn = get_db()
    try:
        cur = conn.cursor()
        clauses = [
            "p.merged_into IS NULL",
            "p.status <> 'neaktivan'",
            "p.item_type IN (" + ",".join("?" * len(STOCKABLE_ITEM_TYPES)) + ")",
            "(EXISTS (SELECT 1 FROM stock_units u WHERE u.product_id = p.id "
            "AND u.location_kind = 'customer' AND u.location_id = ? "
            "AND u.status IN ('delivered', 'loaned', 'test_demo')) "
            "OR EXISTS (SELECT 1 FROM stock_obligations o "
            "WHERE o.product_id = p.id AND o.customer_contact_id = ? "
            "AND o.cancelled_at IS NULL AND o.delivered_qty > 0))",
        ]
        params = list(STOCKABLE_ITEM_TYPES) + [customer_id, customer_id]
        base_clauses = list(clauses)
        base_params = list(params)
        term = (search or "").strip()
        if term:
            condition = catalog.name_or_alias_condition(
                "p", term, params, include_brand_category=True)
            if condition:
                clauses.append(condition)
        rows = cur.execute(
            "SELECT p.id, p.name, p.brand, p.category, p.product_code, "
            "p.item_type, p.tracking_regime, p.status FROM products p "
            "WHERE " + " AND ".join(clauses) + " ORDER BY p.name ASC LIMIT ?;",
            (*params, int(limit)),
        ).fetchall()
        if term and not rows:
            rows = cur.execute(
                "SELECT p.id, p.name, p.brand, p.category, p.product_code, "
                "p.item_type, p.tracking_regime, p.status FROM products p "
                "WHERE " + " AND ".join(base_clauses) +
                " ORDER BY p.name ASC;",
                base_params,
            ).fetchall()
            aliases = {}
            for alias_row in cur.execute(
                    "SELECT product_id, alias FROM product_aliases;"):
                aliases.setdefault(alias_row["product_id"], []).append(
                    alias_row["alias"])
            scored = []
            for row in rows:
                score = catalog.fuzzy_product_score(
                    term, row["name"], row["brand"], row["category"],
                    row["product_code"], aliases.get(row["id"], []), row["id"],
                )
                if score:
                    scored.append((score, row))
            scored.sort(key=lambda pair: (-pair[0], pair[1]["name"].casefold()))
            rows = [row for _score, row in scored[:int(limit)]]
        return [dict(row) for row in rows]
    finally:
        conn.close()


def list_balances(product_id=None, location_kind=None, location_id=None):
    conn = get_db()
    try:
        clauses, params = ["b.qty > 0"], []
        if product_id:
            clauses.append("b.product_id = ?")
            params.append(product_id)
        if location_kind:
            clauses.append("b.location_kind = ?")
            params.append(location_kind)
        if location_id:
            clauses.append("b.location_id = ?")
            params.append(location_id)
        rows = conn.execute(
            "SELECT b.*, p.name AS product_name, p.brand, p.category, "
            "CASE b.location_kind "
            " WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = b.location_id) "
            " WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = b.location_id) "
            " ELSE NULL END AS location_name "
            "FROM stock_balances b LEFT JOIN products p ON p.id = b.product_id "
            "WHERE " + " AND ".join(clauses) + " ORDER BY p.name, location_name;",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_stock_view(product_ids=None, location_kind=None, location_id=None,
                    serial_search=None, limit=500, offset=0, with_total=False):
    """Unified paginated rows for the worker Stanje screen.

    The old screen loaded up to 5000 units plus every balance and sliced in
    Python.  This query does filtering, ordering and LIMIT/OFFSET in SQLite;
    product totals are fetched only for the rows on the requested page.
    Serial search stays deterministic (normalized substring, no fuzzy).
    """
    if product_ids is not None:
        filter_ids = sorted({int(pid) for pid in product_ids if pid})
        if not filter_ids:
            return ([], 0) if with_total else []
    else:
        filter_ids = None
    needle = normalize_serial(serial_search) if serial_search else ""
    if serial_search and not needle:
        return ([], 0) if with_total else []
    conn = get_db()
    try:
        cur = conn.cursor()
        if filter_ids is not None:
            cur.execute("DROP TABLE IF EXISTS _stock_view_filter;")
            cur.execute(
                "CREATE TEMP TABLE _stock_view_filter (id INTEGER PRIMARY KEY);")
            cur.executemany(
                "INSERT INTO _stock_view_filter (id) VALUES (?);",
                [(pid,) for pid in filter_ids],
            )
        unit_clauses = [
            "u.status = 'in_stock'",
            "u.location_kind IN ('warehouse', 'employee')",
        ]
        balance_clauses = [
            "b.qty > 0",
            "b.location_kind IN ('warehouse', 'employee')",
        ]
        unit_params, balance_params = [], []
        if location_kind:
            unit_clauses.append("u.location_kind = ?")
            unit_params.append(location_kind)
            balance_clauses.append("b.location_kind = ?")
            balance_params.append(location_kind)
        if location_id:
            unit_clauses.append("u.location_id = ?")
            unit_params.append(location_id)
            balance_clauses.append("b.location_id = ?")
            balance_params.append(location_id)
        if filter_ids is not None:
            unit_clauses.append(
                "u.product_id IN (SELECT id FROM _stock_view_filter)")
            balance_clauses.append(
                "b.product_id IN (SELECT id FROM _stock_view_filter)")
        if needle:
            unit_clauses.append("COALESCE(u.serial_norm, '') LIKE ?")
            unit_params.append(f"%{needle}%")

        unit_sql = (
            "SELECT u.product_id, COALESCE(p.name, '') AS product_name, "
            "'' AS serial_number, "
            "CASE u.location_kind "
            " WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = u.location_id) "
            " WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = u.location_id) "
            " ELSE NULL END AS location_name, "
            "'Uređaj' AS tip, 0 AS tip_order, u.location_kind, u.location_id, "
            "1.0 AS qty "
            "FROM stock_units u LEFT JOIN products p ON p.id = u.product_id "
            "WHERE " + " AND ".join(unit_clauses)
        )
        parts = [unit_sql]
        params = list(unit_params)
        if not needle:
            balance_sql = (
                "SELECT b.product_id, COALESCE(p.name, '') AS product_name, "
                "'' AS serial_number, "
                "CASE b.location_kind "
                " WHEN 'warehouse' THEN (SELECT name FROM warehouses WHERE id = b.location_id) "
                " WHEN 'employee' THEN (SELECT display_name FROM contacts WHERE id = b.location_id) "
                " ELSE NULL END AS location_name, "
                "'Količina' AS tip, 1 AS tip_order, b.location_kind, b.location_id, "
                "b.qty AS qty "
                "FROM stock_balances b LEFT JOIN products p ON p.id = b.product_id "
                "WHERE " + " AND ".join(balance_clauses)
            )
            parts.append(balance_sql)
            params.extend(balance_params)
        union_sql = " UNION ALL ".join(parts)
        total = None
        if with_total:
            total = cur.execute(
                "SELECT COUNT(*) FROM (" + union_sql + ");", params
            ).fetchone()[0]
        order_sql = (
            " ORDER BY product_name COLLATE NOCASE, product_id, tip_order, "
            "location_name COLLATE NOCASE, serial_number COLLATE NOCASE"
        )
        query_sql = "SELECT * FROM (" + union_sql + ")" + order_sql
        row_params = list(params)
        if limit is not None:
            query_sql += " LIMIT ? OFFSET ?"
            row_params.extend([int(limit), int(offset or 0)])
        rows = [dict(row) for row in cur.execute(query_sql, row_params).fetchall()]
    finally:
        conn.close()

    totals = totals_by_product({row["product_id"] for row in rows})
    previous_product = None
    for row in rows:
        total_info = totals.get(row["product_id"], {})
        row["obligations"] = total_info.get("obligations", 0.0)
        row["stock"] = total_info.get("stock", 0.0)
        row["group_start"] = row["product_id"] != previous_product
        previous_product = row["product_id"]
    if with_total:
        return rows, total
    return rows


def totals_by_product(product_ids):
    """Stock and open obligations for an arbitrary set of products.

    Used by the worker stock page, which must also show physical stock for
    archived products (unlike the manager's product list).  A product is
    either serialized or quantity-tracked, so only its matching stock type
    contributes to the total.
    """
    ids = sorted({int(pid) for pid in product_ids if pid})
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    conn = get_db()
    try:
        regimes = {
            row["id"]: row["tracking_regime"]
            for row in conn.execute(
                f"SELECT id, tracking_regime FROM products WHERE id IN ({marks});",
                ids,
            )
        }
        unit_counts = {
            row["product_id"]: float(row["n"])
            for row in conn.execute(
                f"SELECT product_id, COUNT(*) AS n FROM stock_units "
                f"WHERE status = 'in_stock' "
                f"AND location_kind IN ('warehouse','employee') "
                f"AND product_id IN ({marks}) GROUP BY product_id;",
                ids,
            )
        }
        balance_sums = {
            row["product_id"]: float(row["n"])
            for row in conn.execute(
                f"SELECT product_id, COALESCE(SUM(qty), 0) AS n "
                f"FROM stock_balances WHERE qty > 0 "
                f"AND product_id IN ({marks}) GROUP BY product_id;",
                ids,
            )
        }
        obligations = {
            row["product_id"]: float(row["n"])
            for row in conn.execute(
                f"SELECT product_id, "
                f"COALESCE(SUM(qty - delivered_qty - returned_qty), 0) AS n "
                f"FROM stock_obligations WHERE cancelled_at IS NULL "
                f"AND (qty - delivered_qty - returned_qty) > 0 "
                f"AND product_id IN ({marks}) GROUP BY product_id;",
                ids,
            )
        }
        result = {}
        for pid in ids:
            regime = regimes.get(pid)
            if regime == "serialized":
                stock_total = unit_counts.get(pid, 0.0)
            elif regime == "qty":
                stock_total = balance_sums.get(pid, 0.0)
            else:
                stock_total = 0.0
            result[pid] = {
                "stock": stock_total,
                "obligations": obligations.get(pid, 0.0),
            }
        return result
    finally:
        conn.close()


def get_unit(unit_id):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM stock_units WHERE id = ?;", (unit_id,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def get_order(order_id):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT o.*, p.name AS product_name, "
            "CASE WHEN o.cancelled_at IS NULL THEN (o.qty - o.received_qty) "
            "ELSE 0 END AS remaining FROM stock_orders o "
            "LEFT JOIN products p ON p.id = o.product_id WHERE o.id = ?;",
            (order_id,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def get_obligation(obligation_id):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT o.*, p.name AS product_name, c.display_name AS customer_name, "
            "CASE WHEN o.cancelled_at IS NULL "
            "THEN (o.qty - o.delivered_qty - o.returned_qty) "
            "ELSE 0 END AS remaining "
            "FROM stock_obligations o "
            "LEFT JOIN products p ON p.id = o.product_id "
            "LEFT JOIN contacts c ON c.id = o.customer_contact_id "
            "WHERE o.id = ?;", (obligation_id,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def list_unpaid_rows(payment_statuses=None, limit=None, offset=0,
                     with_total=False):
    """Delivered units and quantity obligations that are not paid yet.

    The two sources are unified in SQL so the manager screen can paginate
    without loading every unpaid delivery into Python.
    """
    statuses = [value for value in (payment_statuses or [])
                if value in PAYMENT_STATUS_VALUES and value != "paid"]
    unit_clauses = [
        "u.status = 'delivered'",
        "o.payment_status <> 'paid'",
        "o.cancelled_at IS NULL",
    ]
    quantity_clauses = [
        "o.delivered_qty > 0",
        "o.payment_status <> 'paid'",
        "o.cancelled_at IS NULL",
        "p.tracking_regime = 'qty'",
    ]
    params = []
    if statuses:
        marks = ",".join("?" for _ in statuses)
        unit_clauses.append(f"o.payment_status IN ({marks})")
        quantity_clauses.append(f"o.payment_status IN ({marks})")
        params.extend(statuses)
        params.extend(statuses)
    unit_sql = (
        "SELECT 'Uređaj' AS tip, u.product_id, "
        "COALESCE(p.name, '') AS product_name, "
        "COALESCE(u.serial_number, '') AS serial_number, 1.0 AS quantity, "
        "COALESCE(c.display_name, '') AS customer_name, o.payment_status, "
        "COALESCE(u.delivered_at, '') AS delivered_at, o.id AS obligation_id, "
        "0 AS tip_order "
        "FROM stock_units u "
        "LEFT JOIN products p ON p.id = u.product_id "
        "LEFT JOIN contacts c ON c.id = u.owner_contact_id "
        "JOIN stock_obligations o ON o.id = u.obligation_id "
        "WHERE " + " AND ".join(unit_clauses)
    )
    quantity_sql = (
        "SELECT 'Količina' AS tip, o.product_id, "
        "COALESCE(p.name, '') AS product_name, '' AS serial_number, "
        "o.delivered_qty AS quantity, "
        "COALESCE(c.display_name, '') AS customer_name, o.payment_status, "
        "COALESCE((SELECT MAX(l.moved_at) FROM stock_ledger l "
        " WHERE l.obligation_id = o.id AND l.reason = 'sale'), '') "
        "AS delivered_at, o.id AS obligation_id, 1 AS tip_order "
        "FROM stock_obligations o "
        "LEFT JOIN products p ON p.id = o.product_id "
        "LEFT JOIN contacts c ON c.id = o.customer_contact_id "
        "WHERE " + " AND ".join(quantity_clauses)
    )
    union_sql = unit_sql + " UNION ALL " + quantity_sql
    conn = get_db()
    try:
        cur = conn.cursor()
        total = None
        if with_total:
            total = cur.execute(
                "SELECT COUNT(*) FROM (" + union_sql + ");", params
            ).fetchone()[0]
        query = (
            "SELECT * FROM (" + union_sql + ") ORDER BY "
            "delivered_at DESC, product_name COLLATE NOCASE, tip_order, "
            "serial_number COLLATE NOCASE, customer_name COLLATE NOCASE"
        )
        query_params = list(params)
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            query_params.extend([int(limit), int(offset or 0)])
        rows = [dict(row) for row in cur.execute(query, query_params).fetchall()]
    finally:
        conn.close()
    if with_total:
        return rows, total
    return rows


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def create_unit(product_id, serial_number, location_kind, location_id,
                note=None, moved_by=None, arrived_at=None, reason="initial"):
    conn = get_db()
    try:
        cur = conn.cursor()
        _product(cur, product_id, regime="serialized")
        unit_id = _insert_unit(
            cur, product_id=product_id, serial_number=serial_number,
            location_kind=location_kind, location_id=location_id,
            reason=reason, moved_by=moved_by, arrived_at=arrived_at, note=note,
        )
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, "Serijski broj već postoji."
    finally:
        conn.close()


def transfer_unit(unit_id, to_kind, to_id, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] != "in_stock":
            raise StockError("Samo uređaj na stanju može da se premešta.")
        source_kind, source_id = unit["location_kind"], unit["location_id"]
        if source_kind not in STOCK_INTERNAL_LOCATION_KINDS:
            raise StockError("Uređaj nije na internoj lokaciji.")
        _internal_location(cur, to_kind, to_id)
        if (source_kind, source_id) == (to_kind, to_id):
            raise StockError("Uređaj je već na toj lokaciji.")
        cur.execute(
            "UPDATE stock_units SET location_kind = ?, location_id = ? "
            "WHERE id = ?;", (to_kind, to_id, unit_id),
        )
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind=source_kind, from_id=source_id,
                to_kind=to_kind, to_id=to_id, reason="transfer",
                note=note, moved_by=moved_by)
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def transfer_quantity(product_id, qty, from_kind, from_id, to_kind, to_id,
                      note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        _product(cur, product_id, regime="qty")
        qty = _number(qty)
        _internal_location(cur, from_kind, from_id, active_only=False)
        _internal_location(cur, to_kind, to_id)
        if (from_kind, from_id) == (to_kind, to_id):
            raise StockError("Izaberi drugu lokaciju.")
        _change_balance(cur, product_id, from_kind, from_id, -qty)
        _change_balance(cur, product_id, to_kind, to_id, qty)
        _ledger(cur, product_id=product_id, qty=qty,
                from_kind=from_kind, from_id=from_id,
                to_kind=to_kind, to_id=to_id, reason="transfer",
                note=note, moved_by=moved_by)
        conn.commit()
        return True, True
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def add_quantity_stock(product_id, qty, location_kind, location_id,
                       note=None, moved_by=None, reason="initial"):
    conn = get_db()
    try:
        cur = conn.cursor()
        _product(cur, product_id, regime="qty")
        qty = _number(qty)
        if reason not in ("initial", "purchase_in", "stocktake_adjustment"):
            raise StockError("Nepoznat razlog ulaza.")
        _internal_location(cur, location_kind, location_id)
        _change_balance(cur, product_id, location_kind, location_id, qty)
        _ledger(cur, product_id=product_id, qty=qty,
                to_kind=location_kind, to_id=location_id, reason=reason,
                note=note, moved_by=moved_by)
        conn.commit()
        return True, True
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def create_obligation(product_id, qty, customer_id, payment_status="unpaid",
                      state="open", note=None, created_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        obligation_id = _create_obligation(
            cur, product_id, qty, customer_id, payment_status, state, note,
            created_by,
        )
        conn.commit()
        return True, obligation_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def mark_obligation_ordered(obligation_id, ordered_at=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        obligation = _obligation_by_id(cur, obligation_id)
        if obligation["cancelled_at"]:
            raise StockError("Zaduženje je otkazano.")
        summary = _product_summary(cur, obligation["product_id"])
        if summary is not None and summary["shortage"] > 0:
            raise StockError(
                "Zaduženje se ne može označiti kao naručeno — potražnja "
                f"nije pokrivena. Nedostaje još {summary['shortage']:g} "
                f"(potražnja {summary['obligations']:g}, na stanju "
                f"{summary['stock']:g}, naručeno {summary['incoming']:g}). "
                "Dodaj porudžbinu pre označavanja."
            )
        cur.execute(
            "UPDATE stock_obligations SET state = 'ordered', "
            "ordered_at = COALESCE(?, ordered_at) WHERE id = ?;",
            (ordered_at or _today(), obligation_id),
        )
        conn.commit()
        return True, obligation_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def set_obligation_payment(obligation_id, payment_status):
    conn = get_db()
    try:
        cur = conn.cursor()
        obligation = _obligation_by_id(cur, obligation_id)
        if obligation["cancelled_at"]:
            raise StockError("Zaduženje je otkazano.")
        status = _payment(payment_status)
        if status is None:
            raise StockError("Status plaćanja je obavezan.")
        cur.execute(
            "UPDATE stock_obligations SET payment_status = ? WHERE id = ?;",
            (status, obligation_id),
        )
        conn.commit()
        return True, obligation_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def _reopen_uncovered_obligations(cur, product_id):
    """If the product is short again, no obligation may stay 'ordered'."""
    summary = _product_summary(cur, product_id)
    if summary is None or summary["shortage"] <= 0:
        return 0
    cur.execute(
        "UPDATE stock_obligations SET state = 'open', ordered_at = NULL "
        "WHERE product_id = ? AND state = 'ordered' "
        "AND cancelled_at IS NULL;", (product_id,),
    )
    return cur.rowcount


def update_obligation(obligation_id, qty, note=None):
    """Edit an obligation's quantity/note.

    Quantity may only go DOWN: a customer who changes their mind from 5 to 2
    is an edit; wanting more is a new obligation. It may never go below what
    has already been delivered/returned.
    """
    conn = get_db()
    try:
        cur = conn.cursor()
        obligation = _obligation_by_id(cur, obligation_id)
        if obligation["cancelled_at"]:
            raise StockError("Zaduženje je otkazano.")
        new_qty = _number(qty)
        if new_qty > float(obligation["qty"]) + 1e-9:
            raise StockError(
                "Količina se ne može povećati — za veću količinu dodaj "
                "novo zaduženje."
            )
        consumed = float(obligation["delivered_qty"]) + float(
            obligation["returned_qty"])
        if new_qty < consumed - 1e-9:
            raise StockError(
                "Količina ne može biti manja od već isporučene/vraćene "
                f"količine ({consumed:g})."
            )
        cur.execute(
            "UPDATE stock_obligations SET qty = ?, note = ? WHERE id = ?;",
            (new_qty, _clean(note), obligation_id),
        )
        conn.commit()
        return True, obligation_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def cancel_obligation(obligation_id):
    conn = get_db()
    try:
        cur = conn.cursor()
        obligation = _obligation_by_id(cur, obligation_id)
        if obligation["cancelled_at"]:
            raise StockError("Zaduženje je već otkazano.")
        if float(obligation["delivered_qty"]) > 0 or float(
                obligation["returned_qty"]) > 0:
            raise StockError(
                "Zaduženje ima isporučenu/vraćenu robu — smanji količinu "
                "na isporučeno umesto otkazivanja."
            )
        cur.execute(
            "UPDATE stock_obligations SET cancelled_at = ? WHERE id = ?;",
            (_now(), obligation_id),
        )
        conn.commit()
        return True, obligation_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def create_order(product_id, qty, expected_at=None, ordered_at=None,
                 note=None, created_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        _product(cur, product_id, regime="tracked")
        qty = _number(qty)
        cur.execute(
            """
            INSERT INTO stock_orders (product_id, qty, ordered_at,
                                      expected_at, note, created_at, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (product_id, qty, ordered_at or _today(), expected_at, note,
             _now(), created_by),
        )
        order_id = cur.lastrowid
        conn.commit()
        return True, order_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def update_order(order_id, qty, expected_at=None, note=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        order = cur.execute(
            "SELECT * FROM stock_orders WHERE id = ?;", (order_id,),
        ).fetchone()
        if order is None:
            raise StockError("Porudžbina ne postoji.")
        if order["cancelled_at"]:
            raise StockError("Porudžbina je otkazana.")
        new_qty = _number(qty)
        if new_qty < float(order["received_qty"]) - 1e-9:
            raise StockError(
                "Količina ne može biti manja od već primljene količine "
                f"({float(order['received_qty']):g})."
            )
        cur.execute(
            "UPDATE stock_orders SET qty = ?, expected_at = ?, note = ? "
            "WHERE id = ?;",
            (new_qty, _clean(expected_at), _clean(note), order_id),
        )
        _reopen_uncovered_obligations(cur, order["product_id"])
        conn.commit()
        return True, order_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def cancel_order(order_id):
    conn = get_db()
    try:
        cur = conn.cursor()
        order = cur.execute(
            "SELECT * FROM stock_orders WHERE id = ?;", (order_id,),
        ).fetchone()
        if order is None:
            raise StockError("Porudžbina ne postoji.")
        if order["cancelled_at"]:
            raise StockError("Porudžbina je već otkazana.")
        if float(order["received_qty"]) >= float(order["qty"]) - 1e-9:
            raise StockError("Porudžbina je već u celosti primljena.")
        cur.execute(
            "UPDATE stock_orders SET cancelled_at = ? WHERE id = ?;",
            (_now(), order_id),
        )
        _reopen_uncovered_obligations(cur, order["product_id"])
        conn.commit()
        return True, order_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def receive_order(order_id, qty, location_kind, location_id, serials=None,
                  note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        order = cur.execute(
            "SELECT * FROM stock_orders WHERE id = ?;", (order_id,),
        ).fetchone()
        if order is None:
            raise StockError("Porudžbina ne postoji.")
        if order["cancelled_at"]:
            raise StockError("Porudžbina je otkazana.")
        qty = _number(qty)
        remaining = float(order["qty"]) - float(order["received_qty"])
        if qty > remaining + 1e-9:
            raise StockError("Količina prelazi ono što još nije stiglo.")
        product = _product(cur, order["product_id"], regime="tracked")
        _internal_location(cur, location_kind, location_id)
        if product["tracking_regime"] == "serialized":
            if abs(qty - round(qty)) > 1e-9:
                raise StockError("Serijska roba se prima u celim komadima.")
            qty = int(round(qty))
            serials = serials or []
            if len(serials) != qty:
                raise StockError("Broj serijskih brojeva mora da odgovara količini.")
            norms = []
            for serial in serials:
                if not _clean(serial):
                    raise StockError("Serijski broj je obavezan.")
                norm = normalize_serial(serial)
                if norm in norms:
                    raise StockError("Isti serijski broj je unet više puta.")
                norms.append(norm)
                if cur.execute(
                    "SELECT 1 FROM stock_units WHERE serial_norm = ?;", (norm,),
                ).fetchone():
                    raise StockError("Serijski broj već postoji.")
            for serial in serials:
                _insert_unit(
                    cur, product_id=product["id"], serial_number=serial,
                    location_kind=location_kind, location_id=location_id,
                    reason="purchase_in", order_id=order_id, moved_by=moved_by,
                    note=note,
                )
        else:
            _change_balance(cur, product["id"], location_kind, location_id, qty)
            _ledger(cur, product_id=product["id"], qty=qty,
                    to_kind=location_kind, to_id=location_id,
                    reason="purchase_in", order_id=order_id, note=note,
                    moved_by=moved_by)
        cur.execute(
            "UPDATE stock_orders SET received_qty = received_qty + ? WHERE id = ?;",
            (qty, order_id),
        )
        conn.commit()
        return True, order_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, "Serijski broj već postoji."
    finally:
        conn.close()


def import_existing_unit(product_id, serial_number, customer_id,
                         contact_location_id=0, payment_status="paid",
                         imported_at=None, note=None, moved_by=None):
    """Record a pre-system device already delivered to a customer.

    It is not physical internal stock: the unit is created directly as
    delivered to the customer, with a paid obligation by default and an
    ``initial`` ledger movement (the date introduced = today unless given).
    """
    conn = get_db()
    try:
        cur = conn.cursor()
        product = _product(cur, product_id, regime="serialized")
        _customer(cur, customer_id)
        site = _site_id(cur, customer_id, contact_location_id)
        serial = _clean(serial_number)
        if not serial:
            raise StockError("Serijski broj je obavezan.")
        norm = normalize_serial(serial)
        if cur.execute(
            "SELECT 1 FROM stock_units WHERE serial_norm = ?;", (norm,)
        ).fetchone():
            raise StockError("Serijski broj već postoji.")
        day = (imported_at or "").strip() or _today()
        note_text = _clean(note) or "Postojeće stanje"
        obligation_id = _create_obligation(
            cur, product["id"], 1, customer_id, payment_status or "paid",
            "open", note_text, moved_by,
        )
        cur.execute(
            "UPDATE stock_obligations SET delivered_qty = 1 WHERE id = ?;",
            (obligation_id,),
        )
        cur.execute(
            """
            INSERT INTO stock_units (product_id, serial_number, serial_norm,
                                     status, location_kind, location_id,
                                     contact_location_id, owner_contact_id,
                                     obligation_id, created_at, created_by,
                                     arrived_at, delivered_at, note)
            VALUES (?, ?, ?, 'delivered', 'customer', ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (product["id"], serial, norm, customer_id, site, customer_id,
             obligation_id, _now(), moved_by, day, day, note_text),
        )
        unit_id = cur.lastrowid
        _ledger(
            cur, product_id=product["id"], unit_id=unit_id, qty=1,
            to_kind="customer", to_id=customer_id, reason="initial",
            obligation_id=obligation_id, note=note_text, moved_by=moved_by,
            moved_at=day,
        )
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def deliver_unit(unit_id, customer_id, contact_location_id=0,
                 payment_status=None, obligation_id=None, note=None,
                 moved_by=None, delivered_at=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] != "in_stock":
            raise StockError("Isporučiti se može samo uređaj na stanju.")
        if unit["location_kind"] not in STOCK_INTERNAL_LOCATION_KINDS:
            raise StockError("Uređaj nije na internoj lokaciji.")
        _customer(cur, customer_id)
        site = _site_id(cur, customer_id, contact_location_id)
        if obligation_id is None:
            payment = _payment(payment_status or "unpaid")
            obligation_id = _create_obligation(
                cur, unit["product_id"], 1, customer_id, payment, "open",
                note, moved_by,
            )
        else:
            obligation = _obligation_by_id(cur, obligation_id)
            if obligation["cancelled_at"]:
                raise StockError("Zaduženje je otkazano.")
            if obligation["product_id"] != unit["product_id"]:
                raise StockError("Zaduženje je za drugi proizvod.")
            if obligation["customer_contact_id"] != customer_id:
                raise StockError("Zaduženje je za drugog kupca.")
            if _open_qty(obligation) < 1 - 1e-9:
                raise StockError("Ovo zaduženje je već ispunjeno.")
            if payment_status is not None:
                _payment(payment_status)
                cur.execute(
                    "UPDATE stock_obligations SET payment_status = ? WHERE id = ?;",
                    (payment_status, obligation_id),
                )
        source_kind, source_id = unit["location_kind"], unit["location_id"]
        cur.execute(
            """
            UPDATE stock_units
            SET status = 'delivered', owner_contact_id = ?,
                location_kind = 'customer', location_id = ?,
                contact_location_id = ?, obligation_id = ?,
                delivered_at = ?
            WHERE id = ?;
            """,
            (customer_id, customer_id, site, obligation_id,
             delivered_at or _now(), unit_id),
        )
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind=source_kind, from_id=source_id,
                to_kind="customer", to_id=customer_id, reason="sale",
                obligation_id=obligation_id, note=note, moved_by=moved_by)
        cur.execute(
            "UPDATE stock_obligations SET delivered_qty = delivered_qty + 1 "
            "WHERE id = ?;", (obligation_id,),
        )
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def deliver_quantity(product_id, qty, from_kind, from_id, customer_id,
                     contact_location_id=0, payment_status=None,
                     obligation_id=None, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        product = _product(cur, product_id, regime="qty")
        qty = _number(qty)
        _internal_location(cur, from_kind, from_id, active_only=False)
        _customer(cur, customer_id)
        _site_id(cur, customer_id, contact_location_id)
        if obligation_id is None:
            payment = _payment(payment_status or "unpaid")
            obligation_id = _create_obligation(
                cur, product["id"], qty, customer_id, payment, "open",
                note, moved_by,
            )
        else:
            obligation = _obligation_by_id(cur, obligation_id)
            if obligation["product_id"] != product["id"]:
                raise StockError("Zaduženje je za drugi proizvod.")
            if obligation["customer_contact_id"] != customer_id:
                raise StockError("Zaduženje je za drugog kupca.")
            if _open_qty(obligation) + 1e-9 < qty:
                raise StockError("Zaduženje je manje od količine koja se isporučuje.")
            if payment_status is not None:
                _payment(payment_status)
                cur.execute(
                    "UPDATE stock_obligations SET payment_status = ? WHERE id = ?;",
                    (payment_status, obligation_id),
                )
        _change_balance(cur, product["id"], from_kind, from_id, -qty)
        _ledger(cur, product_id=product["id"], qty=qty,
                from_kind=from_kind, from_id=from_id,
                to_kind="customer", to_id=customer_id, reason="sale",
                obligation_id=obligation_id, note=note, moved_by=moved_by)
        cur.execute(
            "UPDATE stock_obligations SET delivered_qty = delivered_qty + ? "
            "WHERE id = ?;", (qty, obligation_id),
        )
        conn.commit()
        return True, obligation_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def issue_unit_to_customer(unit_id, customer_id, status="loaned",
                           contact_location_id=0, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        if status not in ("loaned", "test_demo"):
            raise StockError("Status mora biti pozajmica ili test/demo.")
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] != "in_stock":
            raise StockError("Izdati se može samo uređaj na stanju.")
        if unit["location_kind"] not in STOCK_INTERNAL_LOCATION_KINDS:
            raise StockError("Uređaj nije na internoj lokaciji.")
        _customer(cur, customer_id)
        site = _site_id(cur, customer_id, contact_location_id)
        source_kind, source_id = unit["location_kind"], unit["location_id"]
        cur.execute(
            "UPDATE stock_units SET status = ?, location_kind = 'customer', "
            "location_id = ?, contact_location_id = ?, delivered_at = ? "
            "WHERE id = ?;",
            (status, customer_id, site, _now(), unit_id),
        )
        reason = "loan" if status == "loaned" else "test_demo"
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind=source_kind, from_id=source_id,
                to_kind="customer", to_id=customer_id, reason=reason,
                note=note, moved_by=moved_by)
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def return_unit_to_service(unit_id, to_kind, to_id, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] != "delivered":
            raise StockError("Na servis se vraća isporučen uređaj.")
        if not unit["owner_contact_id"]:
            raise StockError("Servisni uređaj mora imati vlasnika (kupca).")
        if unit["location_kind"] != "customer":
            raise StockError("Uređaj nije kod kupca.")
        _internal_location(cur, to_kind, to_id)
        cur.execute(
            "UPDATE stock_units SET status = 'in_service', location_kind = ?, "
            "location_id = ? WHERE id = ?;",
            (to_kind, to_id, unit_id),
        )
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind="customer", from_id=unit["location_id"],
                to_kind=to_kind, to_id=to_id, reason="service_in",
                note=note, moved_by=moved_by)
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def return_service_unit_to_customer(unit_id, contact_location_id=0,
                                    note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] != "in_service":
            raise StockError("Uređaj nije na servisu.")
        customer_id = unit["owner_contact_id"]
        if not customer_id:
            raise StockError("Uređaj nema vlasnika (kupca).")
        _customer(cur, customer_id)
        site = _site_id(cur, customer_id, contact_location_id)
        cur.execute(
            "UPDATE stock_units SET status = 'delivered', location_kind = 'customer', "
            "location_id = ?, contact_location_id = ? WHERE id = ?;",
            (customer_id, site, unit_id),
        )
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind=unit["location_kind"], from_id=unit["location_id"],
                to_kind="customer", to_id=customer_id, reason="service_out",
                note=note, moved_by=moved_by)
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def permanent_return_unit(unit_id, to_kind, to_id, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] not in ("delivered", "loaned", "test_demo"):
            raise StockError("Trajno se vraća uređaj kod kupca.")
        if unit["location_kind"] != "customer":
            raise StockError("Uređaj nije kod kupca.")
        _internal_location(cur, to_kind, to_id)
        obligation_id = unit["obligation_id"]
        if obligation_id:
            obligation = _obligation_by_id(cur, obligation_id)
            if float(obligation["delivered_qty"]) >= 1 - 1e-9:
                cur.execute(
                    "UPDATE stock_obligations "
                    "SET delivered_qty = delivered_qty - 1, "
                    "returned_qty = returned_qty + 1 WHERE id = ?;",
                    (obligation_id,),
                )
        old_status = unit["status"]
        source_id = unit["location_id"]
        cur.execute(
            "UPDATE stock_units SET status = 'in_stock', owner_contact_id = NULL, "
            "location_kind = ?, location_id = ?, contact_location_id = NULL, "
            "obligation_id = NULL WHERE id = ?;",
            (to_kind, to_id, unit_id),
        )
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind="customer", from_id=source_id,
                to_kind=to_kind, to_id=to_id,
                reason="permanent_return" if old_status == "delivered" else "return",
                obligation_id=obligation_id, note=note, moved_by=moved_by)
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def permanent_return_quantity(product_id, qty, customer_id, to_kind, to_id,
                              obligation_id=None, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        _product(cur, product_id, regime="qty")
        qty = _number(qty)
        _customer(cur, customer_id)
        _internal_location(cur, to_kind, to_id)
        allocations = []
        if obligation_id:
            obligation = _obligation_by_id(cur, obligation_id)
            if obligation["cancelled_at"]:
                raise StockError("Zaduženje je otkazano.")
            if obligation["product_id"] != product_id:
                raise StockError("Zaduženje je za drugi proizvod.")
            if obligation["customer_contact_id"] != customer_id:
                raise StockError("Zaduženje je za drugog kupca.")
            if float(obligation["delivered_qty"]) + 1e-9 < qty:
                raise StockError("Zaduženje nema isporučenu količinu za povrat.")
            cur.execute(
                "UPDATE stock_obligations "
                "SET delivered_qty = delivered_qty - ?, "
                "returned_qty = returned_qty + ? WHERE id = ?;",
                (qty, qty, obligation_id),
            )
            allocations.append((obligation_id, qty))
        else:
            obligations = cur.execute(
                "SELECT id, delivered_qty FROM stock_obligations "
                "WHERE product_id = ? AND customer_contact_id = ? "
                "AND cancelled_at IS NULL AND delivered_qty > 0 "
                "ORDER BY id ASC;",
                (product_id, customer_id),
            ).fetchall()
            available = sum(float(row["delivered_qty"]) for row in obligations)
            if available + 1e-9 < qty:
                raise StockError("Kupac nema dovoljno isporučene količine za povrat.")
            remaining = qty
            for row in obligations:
                if remaining <= 1e-9:
                    break
                take = min(float(row["delivered_qty"]), remaining)
                if take <= 0:
                    continue
                cur.execute(
                    "UPDATE stock_obligations "
                    "SET delivered_qty = delivered_qty - ?, "
                    "returned_qty = returned_qty + ? WHERE id = ?;",
                    (take, take, row["id"]),
                )
                allocations.append((row["id"], take))
                remaining -= take
            if remaining > 1e-9:
                raise StockError("Kupac nema dovoljno isporučene količine za povrat.")
        _change_balance(cur, product_id, to_kind, to_id, qty)
        for allocated_id, allocated_qty in allocations:
            _ledger(cur, product_id=product_id, qty=allocated_qty,
                    from_kind="customer", from_id=customer_id,
                    to_kind=to_kind, to_id=to_id, reason="permanent_return",
                    obligation_id=allocated_id, note=note, moved_by=moved_by)
        conn.commit()
        return True, True
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()


def scrap_unit(unit_id, note=None, moved_by=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        unit = _unit_by_id(cur, unit_id)
        if unit["status"] != "in_stock":
            raise StockError("Rashodovati se može samo uređaj na stanju.")
        source_kind, source_id = unit["location_kind"], unit["location_id"]
        cur.execute(
            "UPDATE stock_units SET status = 'scrapped', owner_contact_id = NULL, "
            "location_kind = NULL, location_id = NULL, contact_location_id = NULL, "
            "scrapped_at = ? WHERE id = ?;",
            (_now(), unit_id),
        )
        _ledger(cur, product_id=unit["product_id"], unit_id=unit_id, qty=1,
                from_kind=source_kind, from_id=source_id, to_kind=None,
                to_id=None, reason="scrap", note=note, moved_by=moved_by)
        conn.commit()
        return True, unit_id
    except StockError as exc:
        conn.rollback()
        return False, str(exc)
    finally:
        conn.close()
