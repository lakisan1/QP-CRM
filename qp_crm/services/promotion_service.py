"""Private sale actions (Akcija) for catalogue prices.

An action is deliberately NOT a row in the price history.  The regular price
(cost/margin/rounded final price) stays in ``prices``; an action is a dated
overlay with its own action price.  That lets a regular price change without
silently deleting the running action.

Rules from the user decision (2026-12-15):
  * at most ONE open action per product (scheduled or running);
  * the action price is fixed, the discount % is derived from the current
    regular price;
  * profit is always visible (action price - current cost);
  * if a new regular price becomes equal/lower than the action price while an
    action is open, the action is stopped (kept in history) instead of showing
    an action above the regular price;
  * editing an action creates a new version; the old row remains history.
  * a scheduled action uses the regular price effective on its start date as
    its baseline and must stay below every regular price inside its window.
"""

import math
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from qp_crm.shared.db import get_db

LOCAL_TZ = ZoneInfo("Europe/Belgrade")

PROMOTION_STATUS_LABELS = {
    "scheduled": "Zakazana",
    "active": "Aktivna",
    "expired": "Istekla",
    "canceled": "Prekinuta",
    "superseded": "Zamenjena",
}


def business_today():
    return datetime.now(LOCAL_TZ).date().isoformat()


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# SQL condition for the action visible to the customer today.  local_today()
# is registered on every get_db() connection in shared/db.py.
ACTIVE_CONDITION = (
    "pp.canceled_at IS NULL AND pp.superseded_by IS NULL "
    "AND pp.starts_on <= local_today() AND pp.ends_on >= local_today()"
)
OPEN_CONDITION = (
    "pp.canceled_at IS NULL AND pp.superseded_by IS NULL "
    "AND pp.ends_on >= local_today()"
)
SCHEDULED_CONDITION = (
    "pp.canceled_at IS NULL AND pp.superseded_by IS NULL "
    "AND pp.starts_on > local_today() AND pp.ends_on >= local_today()"
)


def active_sale_price_sql(product_id_expr="p.id"):
    return (
        "(SELECT pp.sale_price FROM product_promotions pp "
        f"WHERE pp.product_id = {product_id_expr} AND {ACTIVE_CONDITION} "
        "ORDER BY pp.id DESC LIMIT 1)"
    )


def active_ends_sql(product_id_expr="p.id"):
    return (
        "(SELECT pp.ends_on FROM product_promotions pp "
        f"WHERE pp.product_id = {product_id_expr} AND {ACTIVE_CONDITION} "
        "ORDER BY pp.id DESC LIMIT 1)"
    )


def scheduled_sale_price_sql(product_id_expr="p.id"):
    return (
        "(SELECT pp.sale_price FROM product_promotions pp "
        f"WHERE pp.product_id = {product_id_expr} AND {SCHEDULED_CONDITION} "
        "ORDER BY pp.starts_on ASC, pp.id DESC LIMIT 1)"
    )


def scheduled_starts_sql(product_id_expr="p.id"):
    return (
        "(SELECT pp.starts_on FROM product_promotions pp "
        f"WHERE pp.product_id = {product_id_expr} AND {SCHEDULED_CONDITION} "
        "ORDER BY pp.starts_on ASC, pp.id DESC LIMIT 1)"
    )


def scheduled_ends_sql(product_id_expr="p.id"):
    return (
        "(SELECT pp.ends_on FROM product_promotions pp "
        f"WHERE pp.product_id = {product_id_expr} AND {SCHEDULED_CONDITION} "
        "ORDER BY pp.starts_on ASC, pp.id DESC LIMIT 1)"
    )


def open_action_exists_sql(product_id_expr="p.id"):
    return (
        "EXISTS (SELECT 1 FROM product_promotions pp "
        f"WHERE pp.product_id = {product_id_expr} AND {OPEN_CONDITION})"
    )


def active_promotion(conn, product_id):
    return conn.execute(
        "SELECT * FROM product_promotions pp "
        f"WHERE pp.product_id = ? AND {ACTIVE_CONDITION} "
        "ORDER BY pp.id DESC LIMIT 1;", (product_id,)
    ).fetchone()


def open_promotion(conn, product_id, exclude_id=None):
    sql = (
        "SELECT * FROM product_promotions pp "
        f"WHERE pp.product_id = ? AND {OPEN_CONDITION}"
    )
    params = [product_id]
    if exclude_id is not None:
        sql += " AND pp.id <> ?"
        params.append(exclude_id)
    sql += " ORDER BY pp.id DESC LIMIT 1;"
    return conn.execute(sql, params).fetchone()


def latest_price(conn, product_id):
    return conn.execute(
        "SELECT * FROM prices WHERE product_id = ? "
        "AND date <= local_today() "
        "ORDER BY date DESC, id DESC LIMIT 1;", (product_id,)
    ).fetchone()


def effective_price_on(conn, product_id, on_date):
    """Regular price row that is in force on ``on_date`` (including future rows)."""
    return conn.execute(
        "SELECT * FROM prices WHERE product_id = ? "
        "AND date <= ? "
        "ORDER BY date DESC, id DESC LIMIT 1;", (product_id, on_date)
    ).fetchone()


def price_schedule(conn, product_id):
    """All regular prices, oldest first, for an on-start-date preview."""
    return conn.execute(
        "SELECT date, final_price, cost_total FROM prices "
        "WHERE product_id = ? ORDER BY date ASC, id ASC;", (product_id,)
    ).fetchall()


def _price_conflict_in_window(conn, product_id, starts, ends, sale):
    return conn.execute(
        "SELECT date, final_price FROM prices "
        "WHERE product_id = ? AND date > ? AND date <= ? "
        "AND (final_price IS NULL OR final_price <= ?) "
        "ORDER BY date ASC, id ASC LIMIT 1;",
        (product_id, starts, ends, sale),
    ).fetchone()


def promotion_conflict(conn, product_id, row):
    """Return why an action would not be a discount, or None.

    The action is compared with the regular price that is in force on its
    start date and with every later regular price inside its window.
    """
    start_price = effective_price_on(conn, product_id, row["starts_on"])
    if start_price is None or start_price["final_price"] is None:
        return {"reason": "start_missing", "start_price": start_price}
    sale = float(row["sale_price"])
    if sale >= float(start_price["final_price"]):
        return {"reason": "start", "start_price": start_price}
    window = _price_conflict_in_window(
        conn, product_id, row["starts_on"], row["ends_on"], sale)
    if window is not None:
        return {
            "reason": "window",
            "start_price": start_price,
            "window_price": window,
        }
    return None


def open_promotion_conflicts(conn, product_id):
    """[(row, conflict), ...] for open actions invalid under the price schedule."""
    rows = conn.execute(
        "SELECT * FROM product_promotions WHERE product_id = ? "
        "AND canceled_at IS NULL AND superseded_by IS NULL "
        "AND ends_on >= local_today() ORDER BY id;", (product_id,)
    ).fetchall()
    result = []
    for row in rows:
        conflict = promotion_conflict(conn, product_id, row)
        if conflict is not None:
            result.append((dict(row), conflict))
    return result


def describe_conflict(row, conflict):
    if conflict["reason"] == "start_missing":
        return (
            "Akcija nije sačuvana: nema redovne cene koja važi na dan "
            f"početka akcije ({row['starts_on']})."
        )
    if conflict["reason"] == "start":
        regular = float(conflict["start_price"]["final_price"])
        return (
            "Akcijska cena mora biti manja od redovne cene "
            f"{regular:g} koja važi na dan početka ({row['starts_on']})."
        )
    if conflict["reason"] == "window":
        window = conflict["window_price"]
        return (
            "Akcijska cena mora biti manja od redovne cene. "
            f"Na dan {window['date']} redovna cena je "
            f"{float(window['final_price']):g}."
        )
    return "Akcija nije u skladu sa rasporedom redovnih cena."


def refresh_scheduled_promotion_snapshots(conn, product_id):
    """Keep provisional "at start" figures current before an action begins.

    Once an action is active its snapshot is history and must not be rewritten;
    scheduled actions, however, still depend on future regular prices.
    """
    today = business_today()
    rows = conn.execute(
        "SELECT * FROM product_promotions WHERE product_id = ? "
        "AND canceled_at IS NULL AND superseded_by IS NULL "
        "AND ends_on >= local_today();", (product_id,)
    ).fetchall()
    changed = 0
    for row in rows:
        if promotion_status(row, today) != "scheduled":
            continue
        if promotion_conflict(conn, product_id, row) is not None:
            continue
        start_price = effective_price_on(conn, product_id, row["starts_on"])
        sale = float(row["sale_price"])
        regular = float(start_price["final_price"])
        cost = start_price["cost_total"]
        conn.execute(
            "UPDATE product_promotions SET regular_price = ?, cost_total = ?, "
            "discount_percent = ?, profit_discount = ? WHERE id = ?;",
            (
                regular,
                cost,
                1 - (sale / regular),
                (sale - float(cost)) if cost is not None else None,
                row["id"],
            ),
        )
        changed += 1
    return changed


def promotion_status(row, today=None):
    today = today or business_today()
    if row["superseded_by"] is not None:
        return "superseded"
    if row["canceled_at"] is not None:
        return "canceled"
    if today < row["starts_on"]:
        return "scheduled"
    if today > row["ends_on"]:
        return "expired"
    return "active"


def promotions_for_product(product_id):
    """All action versions for the history table, newest first."""
    conn = get_db()
    try:
        # An existing scheduled action may have been created before the
        # effective-date rule; keep its provisional start-date snapshot fresh.
        refresh_scheduled_promotion_snapshots(conn, product_id)
        conn.commit()
        rows = conn.execute(
            "SELECT * FROM product_promotions WHERE product_id = ? "
            "ORDER BY id DESC;", (product_id,)
        ).fetchall()
        price = latest_price(conn, product_id)
        regular_now = price["final_price"] if price else None
        cost_now = price["cost_total"] if price else None
        today = business_today()
        result = []
        for row in rows:
            item = dict(row)
            item["status"] = promotion_status(row, today)
            item["status_label"] = PROMOTION_STATUS_LABELS.get(
                item["status"], item["status"])
            item["live_discount_percent"] = None
            item["live_profit"] = None
            if regular_now and regular_now > 0:
                item["live_discount_percent"] = (
                    1 - float(row["sale_price"]) / float(regular_now))
                if cost_now is not None:
                    item["live_profit"] = (
                        float(row["sale_price"]) - float(cost_now))
            item["can_edit"] = item["status"] in ("scheduled", "active")
            item["can_cancel"] = item["status"] in ("scheduled", "active")
            result.append(item)
        return result
    finally:
        conn.close()


def _parse_date(value):
    value = (value or "").strip()
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed.isoformat()


def save_promotion(product_id, sale_price, starts_on, ends_on, name=None,
                   editing_id=None):
    """Create a new action version (or replace an open one with a new row).

    Returns (ok, new_id_or_message).  The previous version is never deleted:
    it is marked ``superseded_by`` the new row.
    """
    starts = _parse_date(starts_on)
    ends = _parse_date(ends_on)
    try:
        sale = float(str(sale_price).replace(",", "."))
    except (TypeError, ValueError):
        return False, "Akcijska cena nije broj."
    if not math.isfinite(sale):
        return False, "Akcijska cena mora biti konačan broj."
    if starts is None or ends is None:
        return False, "Datumi „od“ i „do“ su obavezni i moraju biti ispravni."
    if starts > ends:
        return False, "Datum „do“ ne može biti pre datuma „od“."
    if ends < business_today():
        return False, "Akcija ne može da se sačuva ako je datum „do“ već prošao."
    if sale <= 0:
        return False, "Akcijska cena mora biti veća od 0."

    conn = get_db()
    try:
        cur = conn.cursor()
        product = cur.execute(
            "SELECT id, name, status, merged_into FROM products WHERE id = ?;",
            (product_id,)
        ).fetchone()
        if product is None:
            return False, "Artikal ne postoji."
        if product["merged_into"] is not None:
            return False, "Spojen artikal ne može da ima akciju."
        if product["status"] != "aktivan":
            return False, "Akcija može da se pravi samo za aktivan artikal."

        price = effective_price_on(conn, product_id, starts)
        if price is None or price["final_price"] is None or price["final_price"] <= 0:
            return False, (
                "Nema redovne cene koja važi na dan početka akcije "
                f"({starts}). Prvo unesi redovnu cenu sa datumom na taj dan "
                "ili pre."
            )
        regular = float(price["final_price"])
        if sale >= regular:
            return False, (
                "Akcijska cena mora biti manja od redovne cene "
                f"{regular:g} koja važi na dan početka ({starts})."
            )
        window_conflict = _price_conflict_in_window(
            conn, product_id, starts, ends, sale)
        if window_conflict is not None:
            return False, (
                "Akcijska cena mora biti manja od redovne cene. "
                f"Na dan {window_conflict['date']} redovna cena je "
                f"{float(window_conflict['final_price']):g}."
            )

        old = None
        if editing_id is not None:
            old = cur.execute(
                "SELECT * FROM product_promotions WHERE id = ? AND product_id = ?;",
                (editing_id, product_id)
            ).fetchone()
            if old is None:
                return False, "Akcija ne postoji."
            if old["superseded_by"] is not None:
                return False, "Ova verzija akcije je već zamenjena."
            if old["canceled_at"] is not None:
                return False, "Prekinuta akcija se ne može menjati; napravi novu."
            if promotion_status(old) == "expired":
                return False, "Istekla akcija se ne može menjati; napravi novu."

        other = open_promotion(conn, product_id, exclude_id=editing_id)
        if other is not None:
            return False, (
                "Artikal već ima akciju koja traje ili je zakazana. "
                "Izmeni je ili je prekini pre nove."
            )

        discount_percent = 1 - (sale / regular)
        cost = price["cost_total"]
        profit_discount = (sale - float(cost)) if cost is not None else None
        cur.execute("""
            INSERT INTO product_promotions
                (product_id, name, sale_price, discount_percent, regular_price,
                 cost_total, profit_discount, starts_on, ends_on)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            product_id, (name or "").strip() or None, sale, discount_percent,
            regular, cost, profit_discount, starts, ends,
        ))
        new_id = cur.lastrowid
        if old is not None:
            cur.execute(
                "UPDATE product_promotions SET superseded_by = ?, "
                "superseded_at = ? WHERE id = ?;",
                (new_id, _now_iso(), editing_id),
            )
        conn.commit()
        return True, new_id
    finally:
        conn.close()


def cancel_promotion(promotion_id, note=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT * FROM product_promotions WHERE id = ?;", (promotion_id,)
        ).fetchone()
        if row is None:
            return False, "Akcija ne postoji."
        if row["superseded_by"] is not None:
            return False, "Zamenjena verzija se ne može prekinuti."
        if row["canceled_at"] is not None:
            return False, "Akcija je već prekinuta."
        if promotion_status(row) == "expired":
            return False, "Akcija je već istekla."
        cur.execute(
            "UPDATE product_promotions SET canceled_at = ?, cancel_note = ? "
            "WHERE id = ?;",
            (_now_iso(), (note or "").strip() or None, promotion_id),
        )
        conn.commit()
        return True, "Akcija je prekinuta."
    finally:
        conn.close()


def end_invalid_open_promotions(cur, product_id):
    """Stop open actions that are no longer a valid discount.

    Called inside the price-write transaction after the new regular price row
    is stored.  Uses the full date schedule, including future rows: an action
    is invalid when its sale price is not below the regular price on its
    start date or anywhere inside its window.  The row stays in history with
    canceled_at and a clear note.  Scheduled actions that remain valid get
    their provisional start-date snapshot refreshed.  Returns ended action ids.
    """
    rows = cur.execute(
        "SELECT * FROM product_promotions pp "
        "WHERE pp.product_id = ? AND pp.canceled_at IS NULL "
        "AND pp.superseded_by IS NULL AND pp.ends_on >= local_today();",
        (product_id,),
    ).fetchall()
    ended = []
    for row in rows:
        conflict = promotion_conflict(cur, product_id, row)
        if conflict is None:
            continue
        if conflict["reason"] == "start":
            note = (
                "Prekinuto jer je nova redovna cena "
                f"{float(conflict['start_price']['final_price']):g}."
            )
        elif conflict["reason"] == "window":
            window = conflict["window_price"]
            note = (
                "Prekinuto jer je redovna cena od "
                f"{window['date']} {float(window['final_price']):g}."
            )
        else:
            note = "Prekinuto jer nema redovne cene za datum početka akcije."
        cur.execute(
            "UPDATE product_promotions SET canceled_at = ?, cancel_note = ? "
            "WHERE id = ?;",
            (_now_iso(), note, row["id"]),
        )
        ended.append(row["id"])
    refresh_scheduled_promotion_snapshots(cur, product_id)
    return ended
