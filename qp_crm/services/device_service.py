"""Device-table services (P5-ROBA, 2026-12-10).

The Excel replacement. One `equipment` row = ONE physical device, and that
row carries the whole commercial story the Excel kept as five columns:

    treba naručiti -> naručeno -> u magacinu -> isporučeno   (+ test/loan/return)

WHY THIS IS A SEPARATE SERVICE
------------------------------
`warehouse_service` owns physical custody (who holds the machine, the
ledger, reservations, shortfall debts). The device table adds the COMMERCIAL
lifecycle on top: the order (ordered_at + expected_at), the
promise (customer + payment state) and the two exact timestamps the user
asked for (arrival in the warehouse, delivery to the customer). Keeping it
apart means the custody invariants stay untouched and the new table can
evolve without destabilising the ledger.

RULES (inherited from the warehouse module's conventions):
  * NO deletes -- a scrapped device keeps its row;
  * every PHYSICAL event appends one `stock_movements` row (receive =
    'purchase_in' in, deliver = 'sale' out, test = 'test_demo', loan =
    'loan', return = 'return', scrap = 'scrap'); pure planning changes
    (to_order -> ordered, customer/payment edits) write no ledger noise;
  * serial numbers stay free text (duplicates visible, no UNIQUE -- imported
    data has gaps);
  * names resolved at read time (JOIN products/contacts); `customer_name`
    is kept as a snapshot only for imported customers that were not matched
    to the Imenik;
  * connections are short-lived and always closed in a finally block --
    a leaked connection holds the WAL read lock and the next write fails
    with "database is locked".
"""
from datetime import date, datetime, timezone

from qp_crm.shared.db import _sql_norm, get_db
from qp_crm.shared.schema import (
    EQUIPMENT_STATUS_LABELS,
    PAYMENT_STATUS_LABELS,
    PAYMENT_STATUS_VALUES,
)

# Statuses that make up the ACTIVE table (the Excel sheet). Delivered and
# scrapped leave it and stay reachable through the registry/history -- the
# user's explicit rule: "kad se isporuči ... nevidljivo u tabeli ali i dalje
# dostupno u modulu za praćenje robe".
ACTIVE_STATUSES = ("to_order", "ordered", "in_stock", "loaned", "test_demo",
                   "in_service")
# Order of the status filter chips / tab badges.
STATUS_ORDER = ("to_order", "ordered", "in_stock", "loaned", "test_demo",
                "in_service", "delivered", "scrapped")


def _utcnow_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today():
    return date.today().isoformat()


# ---------------------------------------------------------------------------
# pickers (fast, indexed; the catalog is expected to reach ~10k rows)
# ---------------------------------------------------------------------------

def search_products(term="", limit=30, trackable_only=False,
                    include_inactive=False):
    """Prefix/substring search over the catalog for the pickers.

    `trackable_only=True` hides products whose regime is 'untracked' --
    services and software (2026-12-11: the item type decides tracking, and
    those two never enter the warehouse). New-entry pickers offer active +
    temporary only; the out-flow picker passes `include_inactive=True` so
    stock already on hand remains manageable. Merged-away rows are never
    offered. Aliases, product codes and the numeric product id are searchable;
    aliases resolve to the surviving row once.  Uses `norm()` (casefold +
    diacritics stripped) so "geodyna" finds "GEODYNA 7100 N". Ordering mirrors
    the device table: brand -> category -> name. LIMIT keeps the JSON small
    for ~10k products.
    """
    term = (term or "").strip()
    limit = max(1, min(int(limit or 30), 100))
    where, params = ["merged_into IS NULL"], []
    if trackable_only:
        where.append("tracking_regime IN ('qty', 'serialized')")
    if not include_inactive:
        where.append("status IN ('aktivan', 'privremen')")
    base_where = list(where)
    base_params = list(params)
    if term:
        from qp_crm.services import product_catalog_service as catalog
        condition = catalog.name_or_alias_condition(
            "products", term, params, include_brand_category=True)
        if condition:
            where.append(condition)
    sql = ("SELECT id, name, brand, category, product_code, tracking_regime, status, "
           "CASE WHEN tracking_regime = 'untracked' THEN 'qty' "
           "     ELSE tracking_regime END AS effective_regime "
           "FROM products")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    conn = get_db()
    try:
        rows = conn.execute(
            sql + where_sql +
            " ORDER BY COALESCE(brand, ''), COALESCE(category, ''), name LIMIT ?;",
            (*params, limit),
        ).fetchall()
        if term and not rows:
            from qp_crm.services import product_catalog_service as catalog
            rows = conn.execute(
                sql + (" WHERE " + " AND ".join(base_where)
                       if base_where else "") +
                " ORDER BY COALESCE(brand, ''), COALESCE(category, ''), name;",
                base_params,
            ).fetchall()
            aliases = {}
            for alias_row in conn.execute(
                    "SELECT product_id, alias FROM product_aliases;"):
                aliases.setdefault(alias_row["product_id"], []).append(
                    alias_row["alias"])
            scored = []
            for row in rows:
                score = catalog.fuzzy_product_score(
                    term, row["name"], row["brand"], row["category"],
                    row["product_code"], aliases.get(row["id"], []), row["id"])
                if score:
                    scored.append((score, row))
            scored.sort(key=lambda pair: (-pair[0], pair[1]["name"].casefold()))
            rows = [row for _score, row in scored[:limit]]
        return [dict(row) for row in rows]
    finally:
        conn.close()


def search_contacts(term="", limit=30):
    """Imenik search for the customer picker (companies AND persons)."""
    from qp_crm.services import contact_service
    limit = max(1, min(int(limit or 30), 100))
    rows, _total = contact_service.list_contacts(
        search=(term or "").strip(), page=1, per_page=limit)
    return [
        {"id": row["id"], "display_name": row["display_name"],
         "kind": row["kind"]}
        for row in rows
    ]


def filter_options(brand=None, category=None):
    """Cascading brand + category values for the table's filter selects."""
    from qp_crm.services import product_catalog_service as catalog
    conn = get_db()
    try:
        brands, categories, _, _ = catalog.brand_category_filter_options(
            conn.cursor(), brand or "", category or "")
        return {"brands": brands, "categories": categories}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# read models
# ---------------------------------------------------------------------------

# One device row with everything the table renders, names resolved live.
_DEVICE_SELECT = """
    SELECT e.*,
           p.name AS product_name, p.brand AS brand, p.category AS category,
           p.photo_path AS product_photo,
           c.display_name AS customer_resolved
    FROM equipment e
    LEFT JOIN products p ON p.id = e.product_id
    LEFT JOIN contacts c ON c.id = e.customer_contact_id
"""


def _customer_label(row):
    """The name the table shows for a device's customer.

    Prefer the live Imenik name (rename-safe); fall back to the import
    snapshot; last resort the custodian name. Never invents a value.
    """
    return (row["customer_resolved"] or row["customer_name"] or "")


def _query_filters(status, brand, category, search, include_delivered,
                   product_id, customer_contact_id):
    """The shared WHERE fragments for device rows + device groups."""
    clauses, params = [], []
    statuses = []
    if status:
        wanted = [s.strip() for s in str(status).split(",") if s.strip()]
        statuses = [s for s in wanted if s in EQUIPMENT_STATUS_LABELS]
    if statuses:
        clauses.append("e.status IN (" + ",".join("?" * len(statuses)) + ")")
        params.extend(statuses)
    elif not include_delivered:
        clauses.append("e.status IN (" + ",".join("?" * len(ACTIVE_STATUSES)) + ")")
        params.extend(ACTIVE_STATUSES)
    if brand:
        clauses.append("p.brand = ?")
        params.append(brand)
    if category:
        clauses.append("p.category = ?")
        params.append(category)
    if product_id is not None:
        clauses.append("e.product_id = ?")
        params.append(product_id)
    if customer_contact_id is not None:
        clauses.append("e.customer_contact_id = ?")
        params.append(customer_contact_id)
    search = (search or "").strip()
    if search:
        pattern = f"%{_sql_norm(search)}%"
        search_clauses = [
            "norm(e.name_snapshot) LIKE ?",
            "norm(COALESCE(e.serial_number, '')) LIKE ?",
            "norm(COALESCE(p.name, '')) LIKE ?",
            "norm(COALESCE(p.product_code, '')) LIKE ?",
            "norm(COALESCE(e.customer_name, '')) LIKE ?",
            "norm(COALESCE(c.display_name, '')) LIKE ?",
        ]
        search_params = [pattern] * 6
        if search.isdigit():
            search_clauses.append("p.id = ?")
            search_params.append(int(search))
        clauses.append("(" + " OR ".join(search_clauses) + ")")
        params.extend(search_params)
    return clauses, params, bool(statuses)


def _qty_groups(conn, brand, category, search):
    """Quantity-tracked products as synthetic table groups (2026-12-10).

    Parts/fluids have no serial number, so they cannot be device rows -- but
    the user wants them on the SAME table, visibly different. One row per
    product: on-hand from the qty ledger, the product's unit and min_stock.
    Products with zero stock AND no min_stock are skipped (nothing to show).
    """
    clauses = ["p.tracking_regime = 'qty'"]
    params = []
    if brand:
        clauses.append("p.brand = ?")
        params.append(brand)
    if category:
        clauses.append("p.category = ?")
        params.append(category)
    search = (search or "").strip()
    if search:
        pattern = f"%{_sql_norm(search)}%"
        search_clauses = [
            "norm(p.name) LIKE ?",
            "norm(COALESCE(p.product_code, '')) LIKE ?",
        ]
        search_params = [pattern, pattern]
        if search.isdigit():
            search_clauses.append("p.id = ?")
            search_params.append(int(search))
        clauses.append("(" + " OR ".join(search_clauses) + ")")
        params.extend(search_params)
    on_hand_expr = ("COALESCE(SUM(CASE m.direction WHEN 'in' THEN m.qty "
                    "ELSE -m.qty END), 0)")
    rows = conn.execute(
        "SELECT p.id AS pid, COALESCE(p.brand, '') AS brand, "
        "COALESCE(p.category, '') AS category, p.name AS product, "
        "p.unit_base, p.min_stock, " + on_hand_expr + " AS on_hand "
        "FROM products p "
        "LEFT JOIN stock_movements m ON m.product_id = p.id "
        "AND m.equipment_id IS NULL "
        "WHERE " + " AND ".join(clauses) + " "
        "GROUP BY p.id "
        "HAVING " + on_hand_expr + " <> 0 OR p.min_stock IS NOT NULL "
        "ORDER BY brand, category, product;", params).fetchall()
    return [{
        "pid": row["pid"], "brand": row["brand"] or "",
        "category": row["category"] or "", "product": row["product"],
        "is_qty": True,
        "qty": {
            "on_hand": row["on_hand"] or 0.0,
            "on_hand_text": f"{row['on_hand'] or 0.0:g}",
            "unit": (row["unit_base"] or "kom"),
            "min_stock": row["min_stock"],
            "min_text": (f"{row['min_stock']:g}"
                         if row["min_stock"] is not None else ""),
            "is_low": (row["min_stock"] is not None
                       and (row["on_hand"] or 0.0) < row["min_stock"]),
        },
    } for row in rows]


def list_device_groups(status=None, brand=None, category=None, search="",
                       include_delivered=False, product_id=None,
                       customer_contact_id=None, page=1, per_page=None,
                       include_qty=True):
    """The device table, grouped brand -> category -> product.

    Serialized devices: one row per unit. Quantity-tracked products (parts,
    fluids) are merged in as ONE synthetic row per product with the on-hand
    quantity and the min-stock indicator -- the user explicitly asked for them
    on the same table, visibly different (no S/N). They only appear when no
    status filter is active, because they have no lifecycle status.

    Pagination is by PRODUCT GROUP (see the 2026-12-10 request); the qty
    products count as groups too.
    """
    # Cascading filter options: a brand limits the category list to its own
    # categories and a category limits the brand list to brands that have it.
    from qp_crm.services import product_catalog_service as catalog
    opt_conn = get_db()
    try:
        brand_options, category_options, brand, category = (
            catalog.brand_category_filter_options(
                opt_conn.cursor(), brand or "", category or ""))
    finally:
        opt_conn.close()
    filter_options_data = {"brands": brand_options, "categories": category_options}

    clauses, params, explicit_status = _query_filters(
        status, brand, category, search, include_delivered, product_id,
        customer_contact_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    group_order = ("COALESCE(p.brand, ''), COALESCE(p.category, ''), "
                   "COALESCE(p.name, e.name_snapshot)")

    conn = get_db()
    try:
        total_devices = conn.execute(
            "SELECT COUNT(*) FROM equipment e "
            "LEFT JOIN products p ON p.id = e.product_id "
            "LEFT JOIN contacts c ON c.id = e.customer_contact_id" + where,
            params).fetchone()[0]
        device_keys = [dict(row) for row in conn.execute(
            "SELECT e.product_id AS pid, COALESCE(p.brand, '') AS brand, "
            "COALESCE(p.category, '') AS category, "
            "COALESCE(p.name, e.name_snapshot, '') AS product, COUNT(*) AS n "
            "FROM equipment e "
            "LEFT JOIN products p ON p.id = e.product_id "
            "LEFT JOIN contacts c ON c.id = e.customer_contact_id" + where +
            " GROUP BY e.product_id, COALESCE(p.brand, ''), "
            "COALESCE(p.category, ''), COALESCE(p.name, e.name_snapshot) "
            "ORDER BY " + group_order + ", e.product_id;", params).fetchall()]

        combined = list(device_keys)
        if include_qty and not explicit_status:
            combined.extend(_qty_groups(conn, brand, category, search))
        combined.sort(key=lambda key: (key["brand"], key["category"],
                                       key["product"], key.get("pid") or 0))

        page = max(1, int(page or 1))
        per_page = int(per_page) if per_page else None
        total_groups = len(combined)
        if per_page:
            total_pages = max(1, (total_groups + per_page - 1) // per_page)
            page = min(page, total_pages)
            selected = combined[(page - 1) * per_page: page * per_page]
        else:
            total_pages = 1
            selected = combined

        device_pids = [key["pid"] for key in selected
                       if not key.get("is_qty") and key["pid"] is not None]
        device_names = [key["product"] for key in selected
                        if not key.get("is_qty") and key["pid"] is None]
        rows = []
        if device_pids or device_names:
            key_clauses, key_params = [], []
            if device_pids:
                key_clauses.append("e.product_id IN ("
                                   + ",".join("?" * len(device_pids)) + ")")
                key_params.extend(device_pids)
            if device_names:
                key_clauses.append(
                    "(e.product_id IS NULL AND e.name_snapshot IN ("
                    + ",".join("?" * len(device_names)) + "))")
                key_params.extend(device_names)
            combined_keys = "(" + " OR ".join(key_clauses) + ")"
            row_where = ((where + " AND " + combined_keys) if where
                         else (" WHERE " + combined_keys))
            rows = [dict(row) for row in conn.execute(
                _DEVICE_SELECT + row_where
                + " ORDER BY " + group_order + ", e.id DESC;",
                params + key_params).fetchall()]
    finally:
        conn.close()

    groups = []
    index = {}
    for key in selected:
        group = {"brand": key["brand"], "category": key["category"],
                 "product": key["product"], "product_id": key["pid"],
                 "devices": []}
        if key.get("is_qty"):
            group["qty"] = key["qty"]
            group["is_qty"] = True
        groups.append(group)
        index[(key["pid"], key["product"])] = group

    for row in rows:
        row["customer_label"] = _customer_label(row)
        row["status_label"] = EQUIPMENT_STATUS_LABELS.get(row["status"], row["status"])
        row["payment_label"] = PAYMENT_STATUS_LABELS.get(
            row["payment_status"] or "unpaid", row["payment_status"])
        key = (row["product_id"],
               row["product_name"] or row["name_snapshot"] or "")
        group = index.get(key)
        if group is None:
            group = {"brand": row["brand"] or "", "category": row["category"] or "",
                     "product": key[1], "product_id": row["product_id"],
                     "devices": []}
            index[key] = group
            groups.append(group)
        group["devices"].append(row)

    for group in groups:
        group["count"] = len(group["devices"])
        group["in_stock"] = sum(1 for d in group["devices"]
                                if d["status"] == "in_stock")
        group["ordered"] = sum(1 for d in group["devices"]
                               if d["status"] == "ordered")
        group["to_order"] = sum(1 for d in group["devices"]
                                if d["status"] == "to_order")
        group["loaned"] = sum(1 for d in group["devices"]
                              if d["status"] in ("loaned", "test_demo", "in_service"))

    # Nest into BREND -> Kategorija -> (devices | qty row)
    brands, brand_index = [], {}
    for group in groups:
        brand_key = group["brand"] or "(bez brenda)"
        block = brand_index.get(brand_key)
        if block is None:
            block = {"brand": brand_key, "categories": [], "count": 0,
                     "in_stock": 0, "ordered": 0, "to_order": 0, "loaned": 0}
            brand_index[brand_key] = block
            brands.append(block)
        category_key = group["category"] or "(bez kategorije)"
        category = next((c for c in block["categories"]
                         if c["category"] == category_key), None)
        if category is None:
            category = {"category": category_key, "groups": [], "count": 0,
                        "in_stock": 0, "ordered": 0, "to_order": 0, "loaned": 0}
            block["categories"].append(category)
        category["groups"].append(group)
        for field in ("count", "in_stock", "ordered", "to_order", "loaned"):
            category[field] += group[field]
            block[field] += group[field]

    return {"groups": groups, "brands": brands, "total": len(rows),
            "total_devices": total_devices, "total_groups": total_groups,
            "page": page, "per_page": per_page or max(total_groups, 1),
            "total_pages": total_pages, "stats": device_stats(),
            "filter_options": filter_options_data,
            "brand_filter": brand, "category_filter": category}


def device_stats():
    """Counts per status (tab badges) + the active total."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM equipment GROUP BY status;"
        ).fetchall()
    finally:
        conn.close()
    counts = {status: 0 for status in STATUS_ORDER}
    for row in rows:
        if row["status"] in counts:
            counts[row["status"]] = row["n"]
    counts["active"] = sum(counts[s] for s in ACTIVE_STATUSES)
    counts["total"] = sum(counts[s] for s in STATUS_ORDER)
    return counts


def get_device(device_id):
    """One device row with resolved product + customer names."""
    conn = get_db()
    try:
        row = conn.execute(_DEVICE_SELECT + " WHERE e.id = ?;",
                           (device_id,)).fetchone()
        if row is None:
            return None
        device = dict(row)
        device["customer_label"] = _customer_label(device)
        device["status_label"] = EQUIPMENT_STATUS_LABELS.get(
            device["status"], device["status"])
        device["payment_label"] = PAYMENT_STATUS_LABELS.get(
            device["payment_status"] or "unpaid", device["payment_status"])
        return device
    finally:
        conn.close()


def _movement_with_current_warehouse_name(row):
    """Swap the warehouse name inside a movement note for its CURRENT name.

    The note is the evidence text written at the event (snapshot), so it must
    not be rewritten in the database. The display, however, follows the
    warehouse id: after "Magacin 1" -> "Glavni magacin" old history reads with
    the new name.
    """
    data = dict(row)
    snapshot = data.get("warehouse_name_snapshot")
    current = data.get("warehouse_name")
    if snapshot and current and snapshot != current and data.get("note"):
        data["note"] = data["note"].replace(snapshot, current)
    return data


def device_history(device_id, limit=200):
    """The device's movement ledger, newest first (names resolved)."""
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT m.*, c.display_name AS contact_name,
                   w.name AS warehouse_name
            FROM stock_movements m
            LEFT JOIN contacts c ON c.id = m.contact_id
            LEFT JOIN warehouses w ON w.id = m.warehouse_id
            WHERE m.equipment_id = ?
            ORDER BY m.moved_at DESC, m.id DESC LIMIT ?;
            """,
            (device_id, limit),
        ).fetchall()
        return [_movement_with_current_warehouse_name(row) for row in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# write model
# ---------------------------------------------------------------------------

def _movement(conn, device, direction, reason, contact_id=None, note=None,
              moved_by=None, when=None, warehouse=None):
    """Append the evidence movement for a physical event (never deleted).

    `warehouse` is the active warehouse row the event belongs to (destination
    for in/return/transfer). The note keeps the name written NOW; the history
    view uses warehouse_id + warehouse_name_snapshot to show the current name
    after a later rename.
    """
    conn.execute(
        """
        INSERT INTO stock_movements (product_id, equipment_id, name_snapshot,
                                     qty, direction, reason, contact_id, note,
                                     moved_at, moved_by, warehouse_id,
                                     warehouse_name_snapshot)
        VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (device["product_id"], device["id"], device["name_snapshot"],
         direction, reason, contact_id, note, when or _utcnow_iso(), moved_by,
         warehouse["id"] if warehouse else None,
         warehouse["name"] if warehouse else None),
    )


def _clean(value):
    return (value or "").strip() or None


def _valid_payment(payment_status):
    return payment_status if payment_status in PAYMENT_STATUS_VALUES else "unpaid"


def warehouse_choices(only_active=True):
    """The Admin-managed warehouse/vans pick list (closed set, no free text)."""
    conn = get_db()
    try:
        sql = "SELECT id, name, is_active FROM warehouses"
        if only_active:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY name;"
        return [dict(row) for row in conn.execute(sql)]
    finally:
        conn.close()


def get_warehouse(warehouse_id):
    if not warehouse_id:
        return None
    conn = get_db()
    try:
        return conn.execute("SELECT * FROM warehouses WHERE id = ?;",
                            (warehouse_id,)).fetchone()
    finally:
        conn.close()


def contact_location_choices(contact_id):
    """The customer's sites: main address (id 0) + extra contact_locations."""
    from qp_crm.services import contact_service
    return contact_service.location_choices(contact_id)


def _warehouse_row(warehouse_id):
    """The active warehouse row for a picker id, or None (validation)."""
    row = get_warehouse(warehouse_id)
    if row is None or not row["is_active"]:
        return None
    return row


def _warehouse_name(warehouse_id):
    row = _warehouse_row(warehouse_id)
    return row["name"] if row is not None else None


def _location_snapshot(contact_id, location_id):
    """Human snapshot of a customer site ("Vinogradska 283B, Beograd").

    location_id 0 = the contact's main billing address (virtual). Returns
    None when the site does not exist for THAT contact or has no address.
    """
    from qp_crm.services import contact_service
    resolved = contact_service.resolve_location(contact_id, location_id)
    if resolved is None:
        return None
    parts = [resolved.get("address") or "", resolved.get("city") or ""]
    text = ", ".join(part.strip() for part in parts if part.strip())
    return text or None


def create_device(product_id=None, serial_number=None, status="in_stock",
                  ordered_at=None, expected_at=None,
                  arrived_at=None, delivered_at=None,
                  customer_contact_id=None, customer_name=None,
                  payment_status="unpaid", notes=None, since_date=None,
                  created_by=None, initial_movement=False,
                  warehouse_id=None, contact_location_id=None):
    """Add one device row. Returns (ok, id-or-message).

    `status` is the lifecycle state the device is born in:
      * to_order -- planned/committed, no order placed yet (no location);
      * ordered  -- ordered (ordered_at defaults to today; no location);
      * in_stock -- physically here: a WAREHOUSE is required (user request
                    2026-12-10 -- location may never be free text again);
      * delivered/... -- a CUSTOMER SITE is required, exactly like delivering
                    later through deliver_device().
    """
    from qp_crm.shared.schema import EQUIPMENT_STATUS_VALUES

    if status not in EQUIPMENT_STATUS_VALUES:
        return False, "Nepoznat status uređaja."
    if product_id is None:
        return False, "Uređaj mora biti vezan za proizvod iz kataloga."
    serial = _clean(serial_number)
    customer_name = _clean(customer_name)
    payment_status = _valid_payment(payment_status)

    location = None
    contact_location_id = None
    warehouse = None
    needs_warehouse = status == "in_stock"
    needs_customer_site = status in ("delivered", "loaned", "test_demo",
                                     "in_service")
    if needs_warehouse:
        warehouse = _warehouse_row(warehouse_id)
        if warehouse is None:
            return False, "Izaberi magacin (lokacija je obavezna za uređaj u magacinu)."
        location = warehouse["name"]
    if needs_customer_site:
        if not customer_contact_id:
            return False, "Status kod kupca zahteva kupca iz Imenika (zbog lokacije)."
        contact_location_id = contact_location_id if contact_location_id is not None else None
        if contact_location_id is None:
            return False, "Izaberi lokaciju kupca."
        location = _location_snapshot(customer_contact_id, contact_location_id)
        if location is None:
            return False, "Izabrana lokacija kupca nema adresu — dodaj lokaciju u Imeniku."
    if status == "ordered" and not ordered_at:
        ordered_at = _today()
    if needs_customer_site and not arrived_at:
        arrived_at = _utcnow_iso()

    conn = get_db()
    try:
        product = conn.execute(
            "SELECT id, name, tracking_regime FROM products WHERE id = ?;",
            (product_id,)).fetchone()
        if product is None:
            return False, "Proizvod ne postoji."
        if serial:
            existing = conn.execute(
                "SELECT id, serial_number FROM equipment "
                "WHERE LOWER(serial_number) = LOWER(?) LIMIT 1;", (serial,)
            ).fetchone()
            if existing is not None:
                return False, (f"Serijski broj '{serial}' već postoji u registru "
                               f"(uređaj #{existing['id']}).")
        custodian_type = {
            "to_order": "supplier", "ordered": "supplier",
            "delivered": "customer", "scrapped": "scrap",
            "loaned": "customer", "test_demo": "customer",
            "in_service": "customer",
        }.get(status, "warehouse")
        custodian_contact_id = (customer_contact_id
                                if custodian_type == "customer" else None)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO equipment (product_id, name_snapshot, serial_number,
                                   custodian_type, custodian_contact_id,
                                   since_date, status, expected_return_at,
                                   notes, created_at, customer_contact_id,
                                   contact_location_id, customer_name,
                                   payment_status, ordered_at,
                                   expected_at, arrived_at, delivered_at,
                                   location, warehouse_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (product_id, product["name"], serial, custodian_type,
             custodian_contact_id, since_date or _today(), status, notes,
             _utcnow_iso(), customer_contact_id, contact_location_id,
             customer_name, payment_status, ordered_at,
             expected_at, arrived_at, delivered_at, location,
             warehouse["id"] if warehouse else None),
        )
        device_id = cur.lastrowid
        device = {"id": device_id, "product_id": product_id,
                  "name_snapshot": product["name"]}
        if initial_movement and status == "in_stock":
            _movement(conn, device, "in", "purchase_in", None,
                      f"{notes or 'Početno stanje'} — {location}", created_by,
                      arrived_at, warehouse=warehouse)
        conn.commit()
        return True, device_id
    finally:
        conn.close()


def update_device(device_id, serial_number=None, customer_contact_id=None,
                  customer_name=None, payment_status=None,
                  ordered_at=None, expected_at=None, arrived_at=None,
                  delivered_at=None, notes=None):
    """Edit the commercial/organisational fields of one device.

    Location is deliberately NOT editable here: moving a device is a physical
    event that must be recorded (see change_location), so it has its own
    action with a mandatory note.
    """
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    fields, params = [], []
    for column, value in (
        ("serial_number", serial_number),
        ("customer_name", customer_name),
        ("payment_status", payment_status),
        ("ordered_at", ordered_at),
        ("expected_at", expected_at),
        ("arrived_at", arrived_at),
        ("delivered_at", delivered_at),
        ("notes", notes),
    ):
        if value is None:
            continue
        if column == "payment_status":
            value = _valid_payment(value)
        else:
            value = _clean(value)
        fields.append(f"{column} = ?")
        params.append(value)
    if customer_contact_id is not None:
        fields.append("customer_contact_id = ?")
        params.append(customer_contact_id or None)
    if not fields:
        return True, device_id
    params.append(device_id)
    conn = get_db()
    try:
        conn.execute(f"UPDATE equipment SET {', '.join(fields)} WHERE id = ?;",
                     params)
        conn.commit()
        return True, device_id
    finally:
        conn.close()


def _set_state(conn, device_id, **values):
    """Small helper: UPDATE equipment with the given column values."""
    assignments = ", ".join(f"{column} = ?" for column in values)
    conn.execute(f"UPDATE equipment SET {assignments} WHERE id = ?;",
                 (*values.values(), device_id))


def mark_to_order(device_id):
    """Move a device back to 'treba naručiti' (planning state)."""
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] not in ("to_order", "ordered"):
        return False, "Samo uređaj koji još nije stigao može nazad u plan."
    conn = get_db()
    try:
        _set_state(conn, device_id, status="to_order", custodian_type="supplier",
                   custodian_contact_id=None, ordered_at=None, location=None,
                   contact_location_id=None, warehouse_id=None)
        conn.commit()
        return True, None
    finally:
        conn.close()


def mark_ordered(device_id, ordered_at=None, expected_at=None):
    """Order the device (to_order/ordered -> ordered). No ledger row: the
    machine has not moved -- only the commitment changed."""
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] not in ("to_order", "ordered"):
        return False, "Uređaj je već stigao — ne može se ponovo naručiti."
    conn = get_db()
    try:
        _set_state(conn, device_id, status="ordered",
                   custodian_type="supplier", custodian_contact_id=None,
                   ordered_at=_clean(ordered_at) or device["ordered_at"] or _today(),
                   expected_at=_clean(expected_at) or device["expected_at"],
                   location=None, contact_location_id=None, warehouse_id=None)
        conn.commit()
        return True, None
    finally:
        conn.close()


def receive_device(device_id, warehouse_id=None, serial_number=None,
                   arrived_at=None, note=None, moved_by=None):
    """The device physically arrived: ordered/to_order -> in_stock.

    A WAREHOUSE is mandatory (user request 2026-12-10): the device enters a
    concrete place, not a free-text field. Sets `arrived_at` (exact time) and
    appends the inbound ledger movement. The customer/payment promise is
    untouched -- the device may already be reserved for somebody.
    """
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] not in ("to_order", "ordered"):
        return False, "Samo naručen/planiran uređaj može da stigne."
    warehouse = _warehouse_row(warehouse_id)
    if warehouse is None:
        return False, "Izaberi magacin u koji uređaj stiže."
    location = warehouse["name"]
    serial = _clean(serial_number)
    if serial:
        conn = get_db()
        try:
            clash = conn.execute(
                "SELECT id FROM equipment WHERE LOWER(serial_number) = LOWER(?) "
                "AND id <> ?;", (serial, device_id)).fetchone()
        finally:
            conn.close()
        if clash is not None:
            return False, f"Serijski broj '{serial}' već postoji (uređaj #{clash['id']})."
    arrived_at = arrived_at or _utcnow_iso()
    conn = get_db()
    try:
        _set_state(conn, device_id, status="in_stock", custodian_type="warehouse",
                   custodian_contact_id=None, since_date=arrived_at[:10],
                   arrived_at=arrived_at, location=location,
                   contact_location_id=None, warehouse_id=warehouse["id"])
        if serial:
            _set_state(conn, device_id, serial_number=serial)
        _movement(conn, device, "in", "purchase_in", None,
                  f"{note or 'Prijem u magacin'} — {location}", moved_by, arrived_at,
                  warehouse=warehouse)
        conn.commit()
        return True, None
    finally:
        conn.close()


def assign_customer(device_id, customer_contact_id=None, customer_name=None,
                    payment_status=None):
    """Set/clear who the device is for and how it is paid (no movement)."""
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    conn = get_db()
    try:
        _set_state(conn, device_id,
                   customer_contact_id=customer_contact_id or None,
                   customer_name=_clean(customer_name),
                   payment_status=_valid_payment(payment_status
                                                 or device["payment_status"]))
        conn.commit()
        return True, None
    finally:
        conn.close()


def deliver_device(device_id, customer_contact_id=None, contact_location_id=None,
                   payment_status=None, delivered_at=None, note=None,
                   moved_by=None):
    """Hand the device to the customer: -> delivered, leaves the active table.

    Requires the customer AND one of their SITES (user request 2026-12-10):
    a delivered machine must show a concrete customer location, never a stale
    warehouse. Sets the exact delivery timestamp and writes the 'sale'
    movement out of the warehouse with the location in the note.
    """
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] in ("delivered", "scrapped"):
        return False, "Uređaj je već isporučen ili rashodovan."
    customer_contact_id = customer_contact_id or device["customer_contact_id"]
    if not customer_contact_id:
        return False, "Isporuka zahteva kupca iz Imenika (zbog lokacije)."
    if contact_location_id is None:
        return False, "Izaberi lokaciju kupca."
    location = _location_snapshot(customer_contact_id, contact_location_id)
    if location is None:
        return False, ("Izabrana lokacija nema adresu — dodaj lokaciju kupca "
                       "(naziv i adresu) pa pokušaj ponovo.")
    when = delivered_at or _utcnow_iso()
    conn = get_db()
    try:
        _set_state(conn, device_id, status="delivered",
                   custodian_type="customer",
                   custodian_contact_id=customer_contact_id,
                   customer_contact_id=customer_contact_id,
                   contact_location_id=contact_location_id,
                   payment_status=_valid_payment(payment_status
                                                 or device["payment_status"]),
                   since_date=when[:10], delivered_at=when, location=location,
                   warehouse_id=None)
        _movement(conn, device, "out", "sale", customer_contact_id,
                  f"{note or 'Isporuka kupcu'} — {location}", moved_by, when)
        conn.commit()
        return True, location
    finally:
        conn.close()


def give_out(device_id, kind, customer_contact_id=None, contact_location_id=None,
             note=None, moved_by=None, expected_return_at=None):
    """Give the device to a customer temporarily: test/demo, loan or service.

    `kind` is one of 'test_demo', 'loaned', 'in_service'. Customer AND site are
    mandatory (same rule as delivery), and the evidence movement says why the
    device left and where it went.
    """
    if kind not in ("test_demo", "loaned", "in_service"):
        return False, "Nepoznat način izdavanja."
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] in ("delivered", "scrapped"):
        return False, "Isporučen/rashodovan uređaj se ne izdaje."
    customer_contact_id = customer_contact_id or device["customer_contact_id"]
    if not customer_contact_id:
        return False, "Izdavanje zahteva kupca iz Imenika (zbog lokacije)."
    if contact_location_id is None:
        return False, "Izaberi lokaciju kupca."
    location = _location_snapshot(customer_contact_id, contact_location_id)
    if location is None:
        return False, "Izabrana lokacija nema adresu — dodaj lokaciju kupca."
    reason = {"test_demo": "test_demo", "loaned": "loan",
              "in_service": "service_in"}[kind]
    conn = get_db()
    try:
        _set_state(conn, device_id, status=kind, custodian_type="customer",
                   custodian_contact_id=customer_contact_id,
                   customer_contact_id=customer_contact_id,
                   contact_location_id=contact_location_id,
                   location=location, since_date=_today(),
                   expected_return_at=expected_return_at, warehouse_id=None)
        _movement(conn, device, "out", reason, customer_contact_id,
                  f"{note or 'Izdato kupcu'} — {location}", moved_by)
        conn.commit()
        return True, location
    finally:
        conn.close()


def return_device(device_id, warehouse_id=None, note=None, moved_by=None):
    """The customer returned the device: back to in_stock (no delete).

    A WAREHOUSE is mandatory (where it is put back). The commercial promise is
    cleared; the customer and the site are kept in the return movement note so
    the history stays readable.
    """
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] not in ("delivered", "loaned", "test_demo", "in_service"):
        return False, "Uređaj nije kod kupca — nema šta da se vrati."
    warehouse = _warehouse_row(warehouse_id)
    if warehouse is None:
        return False, "Izaberi magacin u koji se uređaj vraća."
    location = warehouse["name"]
    customer_contact_id = device["customer_contact_id"]
    customer_label = device["customer_label"]
    previous_site = device["location"]
    when = _utcnow_iso()
    conn = get_db()
    try:
        _set_state(conn, device_id, status="in_stock", custodian_type="warehouse",
                   custodian_contact_id=None, customer_contact_id=None,
                   customer_name=None, contact_location_id=None,
                   payment_status="unpaid", since_date=when[:10],
                   arrived_at=when, delivered_at=None, expected_return_at=None,
                   location=location, warehouse_id=warehouse["id"])
        return_note = note or "Vraćeno od kupca"
        if customer_label:
            return_note = f"{return_note} ({customer_label})"
        if previous_site:
            return_note = f"{return_note} sa lokacije: {previous_site}"
        _movement(conn, device, "in", "return", customer_contact_id,
                  f"{return_note} → {location}", moved_by, when,
                  warehouse=warehouse)
        conn.commit()
        return True, None
    finally:
        conn.close()


def change_location(device_id, warehouse_id=None, contact_location_id=None,
                    note=None, moved_by=None):
    """Move a device between warehouses / customer sites WITHOUT a status change.

    "Naknadna promena lokacije da ali je upis neophodan" (user answer
    2026-12-10): the note is required, and the move is recorded as a
    'transfer' movement so the device history shows it.
    """
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    note = _clean(note)
    if not note:
        return False, "Napomena je obavezna za promenu lokacije."
    status = device["status"]
    old_location = device["location"] or "(bez lokacije)"
    when = _utcnow_iso()

    if status in ("in_stock",) or device["custodian_type"] == "warehouse":
        warehouse = _warehouse_row(warehouse_id)
        if warehouse is None:
            return False, "Izaberi magacin."
        new_location = warehouse["name"]
        if new_location == device["location"]:
            return False, f"Uređaj je već u „{new_location}“."
        conn = get_db()
        try:
            _set_state(conn, device_id, location=new_location,
                       contact_location_id=None, warehouse_id=warehouse["id"])
            _movement(conn, device, "in", "transfer", None,
                      f"{old_location} → {new_location} | {note}", moved_by, when,
                      warehouse=warehouse)
            conn.commit()
            return True, new_location
        finally:
            conn.close()

    if status in ("delivered", "loaned", "test_demo", "in_service"):
        customer = device["customer_contact_id"]
        if not customer:
            return False, "Uređaj nema kupca iz Imenika — lokacija se ne može promeniti."
        if contact_location_id is None:
            return False, "Izaberi lokaciju kupca."
        new_location = _location_snapshot(customer, contact_location_id)
        if new_location is None:
            return False, "Izabrana lokacija nema adresu — dodaj lokaciju kupca."
        if new_location == device["location"]:
            return False, f"Uređaj je već na lokaciji „{new_location}“."
        conn = get_db()
        try:
            _set_state(conn, device_id, location=new_location,
                       contact_location_id=contact_location_id,
                       warehouse_id=None)
            _movement(conn, device, "out", "transfer", customer,
                      f"{old_location} → {new_location} | {note}", moved_by, when)
            conn.commit()
            return True, new_location
        finally:
            conn.close()

    return False, "Lokacija se menja samo za uređaj u magacinu ili kod kupca."


def scrap_device(device_id, note=None, moved_by=None):
    """Terminal write-off. The row stays forever (convention: no deletes)."""
    device = get_device(device_id)
    if device is None:
        return False, "Uređaj ne postoji."
    if device["status"] == "scrapped":
        return False, "Uređaj je već rashodovan."
    conn = get_db()
    try:
        _set_state(conn, device_id, status="scrapped", custodian_type="scrap",
                   custodian_contact_id=None, since_date=_today(),
                   contact_location_id=None, location=None, warehouse_id=None)
        _movement(conn, device, "out", "scrap", None, note or "Rashod",
                  moved_by)
        conn.commit()
        return True, None
    finally:
        conn.close()
