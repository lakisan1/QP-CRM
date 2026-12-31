"""New Magacin screens (2026-12-30): Menadžer / Magacioner / Servis tabs.

The old device-table routes stay in place until the final cleanup phase;
these routes are the new model's UI and use ``stock_service`` only.
"""

import difflib
import io
import math
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from flask import (abort, flash, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from weasyprint import HTML

from ..app import bp
from qp_crm.services import contact_service, device_service as legacy_devices
from qp_crm.services import stock_service as stock
from qp_crm.services import warehouse_service as catalog
from qp_crm.shared.auth import get_user_by_id, get_user_modules
from qp_crm.shared.db import get_db
from qp_crm.shared.schema import PAYMENT_STATUSES, PAYMENT_STATUS_VALUES


def _parse_id(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _user_id():
    return session.get("user_id")


def _parse_location(value):
    if not value or ":" not in str(value):
        return None, None
    kind, raw_id = str(value).split(":", 1)
    return kind, _parse_id(raw_id)


def _safe_next(default_endpoint, **values):
    candidate = request.form.get("next") or request.args.get("next") or ""
    if candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return url_for(default_endpoint, **values)


def _product_or_404(product_id):
    product = catalog.get_product(product_id) if product_id else None
    if product is None:
        abort(404)
    return dict(product)


def _temp_count():
    conn = get_db()
    try:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM products "
            "WHERE status = 'privremen' AND merged_into IS NULL;"
        ).fetchone()["n"]
    finally:
        conn.close()


def _unpaid_count():
    data = stock.list_unpaid_delivered()
    return len(data["units"]) + len(data["quantities"])


def _unpaid_rows():
    data = stock.list_unpaid_delivered()
    rows = []
    for u in data["units"]:
        rows.append({
            "tip": "Uređaj",
            "product_id": u["product_id"],
            "product_name": u.get("product_name") or "",
            "serial_number": u.get("serial_number") or "",
            "quantity": 1.0,
            "customer_name": u.get("customer_name") or "",
            "payment_status": u["payment_status"],
            "delivered_at": u.get("delivered_at") or "",
            "obligation_id": u["linked_obligation_id"],
        })
    for o in data["quantities"]:
        rows.append({
            "tip": "Količina",
            "product_id": o["product_id"],
            "product_name": o.get("product_name") or "",
            "serial_number": "",
            "quantity": float(o.get("delivered_qty") or 0),
            "customer_name": o.get("customer_name") or "",
            "payment_status": o["payment_status"],
            "delivered_at": o.get("delivered_at") or "",
            "obligation_id": o["id"],
        })
    rows.sort(key=lambda r: (
        r["product_name"].casefold(),
        0 if r["tip"] == "Uređaj" else 1,
        r["serial_number"].casefold(),
        r["customer_name"].casefold(),
    ))
    # Newest deliveries first; rows without a recorded delivery date go last.
    rows.sort(key=lambda r: r["delivered_at"] or "", reverse=True)
    return rows


def _unpaid_status_selection():
    selected = list(dict.fromkeys(
        value for value in request.args.getlist("payment_status")
        if value in PAYMENT_STATUS_VALUES and value != "paid"
    ))
    options = [(value, label) for value, label in PAYMENT_STATUSES
               if value != "paid"]
    return selected, options


def _pdf_response(template, filename, **context):
    """Render a warehouse print template straight to an in-memory PDF."""
    context.setdefault(
        "generated_at",
        datetime.now(ZoneInfo("Europe/Belgrade")).strftime("%d.%m.%Y. %H:%M"),
    )
    html = render_template(template, **context)
    pdf = HTML(string=html).write_pdf()
    return send_file(
        io.BytesIO(pdf), mimetype="application/pdf",
        as_attachment=False, download_name=filename,
    )


def _format_service_time(value):
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(str(value))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ZoneInfo("Europe/Belgrade")).strftime("%d.%m.%Y. %H:%M")
    except (TypeError, ValueError):
        return str(value)


def _decorate_service_times(units):
    for unit in units:
        unit["service_in_display"] = _format_service_time(unit.get("service_in_at"))
    return units


def _location_filter_label(locations, raw_location):
    for loc in locations:
        if f'{loc["kind"]}:{loc["id"]}' == raw_location:
            return loc["label"]
    return raw_location


def _items_per_page():
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT value FROM global_settings "
            "WHERE key = 'default_items_per_page';"
        ).fetchone()
        try:
            return max(1, int(row["value"])) if row else 25
        except (TypeError, ValueError):
            return 25
    finally:
        conn.close()


MANAGER_ITEM_TYPE_LABELS = {
    "proizvod": "Proizvod",
    "deo": "Deo",
    "dodatna_oprema": "Dodatna oprema",
}


def _pricing_allowed():
    user = get_user_by_id(_user_id())
    if user is None:
        return False
    return bool(user["role"] == "admin" or "pricing" in get_user_modules(user["id"]))


def _sites(customer_id):
    return contact_service.location_choices(customer_id) if customer_id else []


def _auto_return_obligation(product_id, customer_id, qty):
    if not product_id or not customer_id or not qty:
        return None
    try:
        need = float(qty)
    except (TypeError, ValueError):
        return None
    for obligation in reversed(stock.list_obligations(
            product_id=product_id, customer_id=customer_id)):
        if obligation["cancelled_at"]:
            continue
        if float(obligation["delivered_qty"]) >= need - 1e-9:
            return obligation["id"]
    return None


def _auto_delivery_obligation(product_id, customer_id, qty):
    """Oldest open obligation for this product/customer that can cover qty.

    Worker delivery no longer has a separate "Spremno za isporuku" table;
    this keeps a normal delivery tied to the existing customer obligation
    when one is available, and falls back to an ad-hoc (new) obligation.
    """
    if not product_id or not customer_id or not qty:
        return None
    try:
        need = float(qty)
    except (TypeError, ValueError):
        return None
    for obligation in reversed(stock.list_obligations(
            product_id=product_id, customer_id=customer_id, open_only=True)):
        if float(obligation["remaining"]) >= need - 1e-9:
            return obligation["id"]
    return None


# ---------------------------------------------------------------------------
# Menadžer
# ---------------------------------------------------------------------------

@bp.route("/")
def manager():
    raw_search = request.args.get("search")
    if raw_search is None:
        raw_search = request.args.get("q") or ""
    search_term = raw_search.strip()
    brand = (request.args.get("brand") or "").strip()
    category = (request.args.get("category") or "").strip()
    shortage = request.args.get("shortage") == "1"
    ordered = request.args.get("ordered") == "1"
    requested_types = [
        t for t in request.args.getlist("item_type")
        if t in stock.STOCKABLE_ITEM_TYPES
    ]
    item_type_selected = requested_types or list(stock.STOCKABLE_ITEM_TYPES)
    brand_options, category_options, brand, category = (
        stock.list_stock_product_filter_options(
            brand, category, item_type_selected)
    )
    per_page = _items_per_page()
    page = max(1, request.args.get("page", 1, type=int))
    products, total_count = stock.list_stock_products(
        search=search_term, brand=brand, category=category,
        item_types=item_type_selected,
        only_shortage=shortage, only_ordered=ordered, include_empty=True,
        limit=per_page, offset=(page - 1) * per_page, with_total=True,
    )
    total_pages = math.ceil(total_count / per_page) if total_count else 1
    if page > total_pages:
        page = total_pages
        products, total_count = stock.list_stock_products(
            search=search_term, brand=brand, category=category,
            item_types=item_type_selected,
            only_shortage=shortage, only_ordered=ordered, include_empty=True,
            limit=per_page, offset=(page - 1) * per_page, with_total=True,
        )
    unpaid = stock.list_unpaid_delivered()
    context = {
        "products": products,
        "search_term": search_term,
        "brand_filter": brand,
        "category_filter": category,
        "brand_options": brand_options,
        "category_options": category_options,
        "item_types": [
            (value, MANAGER_ITEM_TYPE_LABELS[value])
            for value in stock.STOCKABLE_ITEM_TYPES
        ],
        "item_type_selected": item_type_selected,
        "item_type_labels": MANAGER_ITEM_TYPE_LABELS,
        "shortage": shortage,
        "ordered": ordered,
        "temp_count": _temp_count(),
        "unpaid_count": len(unpaid["units"]) + len(unpaid["quantities"]),
        "pricing_available": _pricing_allowed(),
        "current_page": page,
        "total_pages": total_pages,
        "total_count": total_count,
    }
    if request.args.get("partial") == "1":
        return render_template("warehouse/_manager_results.html", **context)
    return render_template("warehouse/manager.html", **context)


@bp.route("/manager/")
def manager_redirect():
    return redirect(url_for("warehouse.manager"))


@bp.route("/manager/unpaid")
def manager_unpaid():
    selected, options = _unpaid_status_selection()
    rows = _unpaid_rows()
    if selected:
        rows = [r for r in rows if r["payment_status"] in selected]
    return render_template(
        "warehouse/manager_unpaid.html",
        rows=rows,
        payment_values=PAYMENT_STATUSES,
        status_options=options,
        selected_statuses=selected,
        unpaid_count=_unpaid_count(),
    )


@bp.route("/manager/unpaid/print")
def manager_unpaid_print():
    selected, options = _unpaid_status_selection()
    rows = _unpaid_rows()
    if selected:
        rows = [r for r in rows if r["payment_status"] in selected]
    labels = dict(PAYMENT_STATUSES)
    filters = [
        "Plaćanje: " + ", ".join(labels.get(value, value) for value in selected)
    ] if selected else ["Sve neplaćene isporuke"]
    return _pdf_response(
        "warehouse/print_unpaid.html", "isporuceno-neplaceno.pdf",
        rows=rows, filter_summary=filters,
    )


@bp.route("/print")
def manager_print():
    raw_search = request.args.get("search")
    if raw_search is None:
        raw_search = request.args.get("q") or ""
    search_term = raw_search.strip()
    brand = (request.args.get("brand") or "").strip()
    category = (request.args.get("category") or "").strip()
    shortage = request.args.get("shortage") == "1"
    ordered = request.args.get("ordered") == "1"
    item_type_selected = [
        t for t in request.args.getlist("item_type")
        if t in stock.STOCKABLE_ITEM_TYPES
    ] or list(stock.STOCKABLE_ITEM_TYPES)
    _brands, _categories, brand, category = (
        stock.list_stock_product_filter_options(
            brand, category, item_type_selected)
    )
    products = stock.list_stock_products(
        search=search_term, brand=brand, category=category,
        item_types=item_type_selected, only_shortage=shortage,
        only_ordered=ordered, include_empty=True, limit=100000,
    )
    filters = []
    if search_term:
        filters.append("Pretraga: " + search_term)
    if brand:
        filters.append("Brend: " + brand)
    if category:
        filters.append("Kategorija: " + category)
    if item_type_selected != list(stock.STOCKABLE_ITEM_TYPES):
        filters.append("Vrsta: " + ", ".join(
            MANAGER_ITEM_TYPE_LABELS.get(t, t) for t in item_type_selected))
    if shortage:
        filters.append("Treba poručiti")
    if ordered:
        filters.append("Naručeno")
    if not filters:
        filters.append("Svi proizvodi")
    return _pdf_response(
        "warehouse/print_manager.html", "proizvodi.pdf",
        products=products, filter_summary=filters,
        item_type_labels=MANAGER_ITEM_TYPE_LABELS,
    )


@bp.route("/manager/product/<int:product_id>")
def manager_product(product_id):
    product = _product_or_404(product_id)
    return render_template(
        "warehouse/manager_product.html",
        product=product,
        summary=stock.product_summary(product_id),
        obligations=stock.list_obligations(product_id=product_id),
        orders=stock.list_orders(product_id=product_id),
        units=stock.list_units(product_id=product_id, limit=500),
        balances=stock.list_balances(product_id=product_id),
        payment_values=PAYMENT_STATUSES,
        pricing_available=_pricing_allowed(),
        unpaid_count=_unpaid_count(),
    )


@bp.route("/manager/product/<int:product_id>/print")
def manager_product_print(product_id):
    product = _product_or_404(product_id)
    return _pdf_response(
        "warehouse/print_product.html",
        f"kartica-proizvoda-{product_id}.pdf",
        product=product,
        summary=stock.product_summary(product_id),
        obligations=stock.list_obligations(product_id=product_id),
        orders=stock.list_orders(product_id=product_id),
        units=stock.list_units(product_id=product_id, limit=500),
        balances=stock.list_balances(product_id=product_id),
        payment_values=PAYMENT_STATUSES,
    )


@bp.route("/manager/product/<int:product_id>/obligation", methods=("POST",))
def manager_add_obligation(product_id):
    ok, result = stock.create_obligation(
        product_id,
        request.form.get("qty"),
        _parse_id(request.form.get("customer_contact_id")),
        payment_status=request.form.get("payment_status") or "unpaid",
        state="open",
        note=(request.form.get("note") or "").strip() or None,
        created_by=_user_id(),
    )
    flash(("Zaduženje je dodato." if ok else str(result)),
          "success" if ok else "error")
    return redirect(_safe_next("warehouse.manager_product", product_id=product_id))


@bp.route("/manager/product/<int:product_id>/order", methods=("POST",))
def manager_add_order(product_id):
    ok, result = stock.create_order(
        product_id,
        request.form.get("qty"),
        expected_at=(request.form.get("expected_at") or "").strip() or None,
        note=(request.form.get("note") or "").strip() or None,
        created_by=_user_id(),
    )
    flash(("Porudžbina je dodata." if ok else str(result)),
          "success" if ok else "error")
    return redirect(_safe_next("warehouse.manager_product", product_id=product_id))


@bp.route("/manager/obligation/<int:obligation_id>/edit",
           methods=("GET", "POST"))
def manager_edit_obligation(obligation_id):
    obligation = stock.get_obligation(obligation_id)
    if obligation is None:
        abort(404)
    product = _product_or_404(obligation["product_id"])
    if obligation["cancelled_at"]:
        flash("Zaduženje je otkazano.", "error")
        return redirect(url_for("warehouse.manager_product",
                                product_id=product["id"]))
    if request.method == "POST":
        ok, result = stock.update_obligation(
            obligation_id, request.form.get("qty"),
            note=request.form.get("note"))
        flash(("Zaduženje je izmenjeno." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.manager_product",
                                    product_id=product["id"]))
        return redirect(url_for("warehouse.manager_edit_obligation",
                                obligation_id=obligation_id))
    return render_template(
        "warehouse/manager_edit_obligation.html",
        obligation=obligation, product=product,
        consumed=float(obligation["delivered_qty"]) + float(
            obligation["returned_qty"]),
        unpaid_count=_unpaid_count(),
    )


@bp.route("/manager/obligation/<int:obligation_id>/cancel",
           methods=("POST",))
def manager_cancel_obligation(obligation_id):
    obligation = stock.get_obligation(obligation_id)
    if obligation is None:
        abort(404)
    ok, result = stock.cancel_obligation(obligation_id)
    flash(("Zaduženje je otkazano." if ok else str(result)),
          "success" if ok else "error")
    return redirect(url_for("warehouse.manager_product",
                            product_id=obligation["product_id"]))


@bp.route("/manager/order/<int:order_id>/edit", methods=("GET", "POST"))
def manager_edit_order(order_id):
    order = stock.get_order(order_id)
    if order is None:
        abort(404)
    product = _product_or_404(order["product_id"])
    if order["cancelled_at"]:
        flash("Porudžbina je otkazana.", "error")
        return redirect(url_for("warehouse.manager_product",
                                product_id=product["id"]))
    if request.method == "POST":
        ok, result = stock.update_order(
            order_id, request.form.get("qty"),
            expected_at=request.form.get("expected_at"),
            note=request.form.get("note"))
        flash(("Porudžbina je izmenjena." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.manager_product",
                                    product_id=product["id"]))
        return redirect(url_for("warehouse.manager_edit_order",
                                order_id=order_id))
    return render_template(
        "warehouse/manager_edit_order.html",
        order=order, product=product,
        unpaid_count=_unpaid_count(),
    )


@bp.route("/manager/order/<int:order_id>/cancel", methods=("POST",))
def manager_cancel_order(order_id):
    order = stock.get_order(order_id)
    if order is None:
        abort(404)
    ok, result = stock.cancel_order(order_id)
    flash(("Porudžbina je otkazana." if ok else str(result)),
          "success" if ok else "error")
    return redirect(url_for("warehouse.manager_product",
                            product_id=order["product_id"]))


@bp.route("/manager/obligation/<int:obligation_id>/ordered", methods=("POST",))
def manager_obligation_ordered(obligation_id):
    ok, result = stock.mark_obligation_ordered(obligation_id)
    flash(("Zaduženje je označeno kao naručeno." if ok else str(result)),
          "success" if ok else "error")
    obligation = stock.get_obligation(obligation_id)
    default = url_for("warehouse.manager")
    if obligation:
        default = url_for("warehouse.manager_product",
                          product_id=obligation["product_id"])
    return redirect(request.form.get("next") if request.form.get("next")
                    and request.form["next"].startswith("/")
                    and not request.form["next"].startswith("//") else default)


@bp.route("/manager/obligation/<int:obligation_id>/payment", methods=("POST",))
def manager_obligation_payment(obligation_id):
    ok, result = stock.set_obligation_payment(
        obligation_id, request.form.get("payment_status"))
    flash(("Plaćanje je ažurirano." if ok else str(result)),
          "success" if ok else "error")
    obligation = stock.get_obligation(obligation_id)
    default = url_for("warehouse.manager")
    if obligation:
        default = url_for("warehouse.manager_product",
                          product_id=obligation["product_id"])
    candidate = request.form.get("next") or ""
    if not (candidate.startswith("/") and not candidate.startswith("//")):
        candidate = default
    return redirect(candidate)


# ---------------------------------------------------------------------------
# Magacioner
# ---------------------------------------------------------------------------

@bp.route("/worker/")
def worker_home():
    orders = stock.list_orders(open_only=True)
    orders.sort(key=lambda o: (
        not (o.get("expected_at") or "").strip(),
        (o.get("expected_at") or "").strip(),
        o["id"],
    ))
    return render_template(
        "warehouse/worker_home.html",
        orders=orders,
    )


def _worker_stock_query():
    raw_location = request.args.get("location") or ""
    kind, loc_id = _parse_location(raw_location)
    raw_search = request.args.get("search")
    if raw_search is None:
        raw_search = request.args.get("q") or ""
    query = raw_search.strip()
    serial_query = (request.args.get("sn") or "").strip()
    brand = (request.args.get("brand") or "").strip()
    category = (request.args.get("category") or "").strip()
    brand_options, category_options, brand, category = (
        stock.list_stock_product_filter_options(brand, category)
    )

    units = stock.list_units(
        status="in_stock", location_kind=kind, location_id=loc_id, limit=5000)
    balances = stock.list_balances(location_kind=kind, location_id=loc_id)

    # Product search uses the manager's name/alias/code matching. A serial
    # query is a separate, narrower lookup and is only meaningful for units.
    if query or brand or category:
        matches = stock.list_stock_products(
            search=query, brand=brand, category=category,
            include_empty=True, limit=5000)
        product_ids = {p["id"] for p in matches}
        units = [u for u in units if u["product_id"] in product_ids]
        balances = [b for b in balances if b["product_id"] in product_ids]
    if serial_query:
        needle = stock.normalize_serial(serial_query)
        exact = [u for u in units
                 if needle and needle in (
                     u.get("serial_norm")
                     or stock.normalize_serial(u.get("serial_number") or ""))]
        if exact:
            units = exact
        else:
            scored = []
            for u in units:
                serial = (u.get("serial_norm")
                          or stock.normalize_serial(u.get("serial_number") or ""))
                if not serial or len(needle) < 4:
                    continue
                ratio = difflib.SequenceMatcher(None, needle, serial).ratio()
                if ratio >= 0.78:
                    scored.append((ratio, u))
            scored.sort(key=lambda pair: -pair[0])
            units = [u for _ratio, u in scored]
        balances = []

    product_ids = ({u["product_id"] for u in units}
                   | {b["product_id"] for b in balances})
    totals = stock.totals_by_product(product_ids)
    rows = []
    for u in units:
        total = totals.get(u["product_id"], {})
        rows.append({
            "tip": "Uređaj",
            "product_id": u["product_id"],
            "product_name": u.get("product_name") or "",
            "serial_number": u.get("serial_number") or "",
            "location_name": u.get("location_name") or "",
            "qty": 1.0,
            "obligations": total.get("obligations", 0.0),
            "stock": total.get("stock", 0.0),
        })
    for b in balances:
        total = totals.get(b["product_id"], {})
        rows.append({
            "tip": "Količina",
            "product_id": b["product_id"],
            "product_name": b.get("product_name") or "",
            "serial_number": "",
            "location_name": b.get("location_name") or "",
            "qty": float(b.get("qty") or 0.0),
            "obligations": total.get("obligations", 0.0),
            "stock": total.get("stock", 0.0),
        })
    rows.sort(key=lambda r: (
        r["product_name"].casefold(),
        r["product_id"],
        0 if r["tip"] == "Uređaj" else 1,
        r["location_name"].casefold(),
        r["serial_number"].casefold(),
    ))
    previous_product = None
    for row in rows:
        row["group_start"] = row["product_id"] != previous_product
        previous_product = row["product_id"]
    return {
        "rows": rows,
        "locations": stock.list_internal_locations(),
        "selected_location": raw_location,
        "location_filter_label": _location_filter_label(
            stock.list_internal_locations(), raw_location),
        "query": query,
        "serial_query": serial_query,
        "brand_options": brand_options,
        "category_options": category_options,
        "brand_filter": brand,
        "category_filter": category,
    }


@bp.route("/worker/stock")
def worker_stock():
    context = _worker_stock_query()
    rows = context["rows"]
    total_count = len(rows)
    per_page = _items_per_page()
    page = max(1, request.args.get("page", 1, type=int))
    total_pages = math.ceil(total_count / per_page) if total_count else 1
    if page > total_pages:
        page = total_pages
    start = (page - 1) * per_page
    context.update({
        "rows": rows[start:start + per_page],
        "total_count": total_count,
        "current_page": page,
        "total_pages": total_pages,
    })
    if request.args.get("partial") == "1":
        return render_template("warehouse/_worker_stock_results.html",
                               **context)
    return render_template("warehouse/worker_stock.html", **context)




@bp.route("/worker/stock/print")
def worker_stock_print():
    context = _worker_stock_query()
    filters = []
    if context["query"]:
        filters.append("Proizvod: " + context["query"])
    if context["serial_query"]:
        filters.append("S/N: " + context["serial_query"])
    if context["brand_filter"]:
        filters.append("Brend: " + context["brand_filter"])
    if context["category_filter"]:
        filters.append("Kategorija: " + context["category_filter"])
    if context["selected_location"]:
        filters.append("Lokacija: " + context["location_filter_label"])
    if not filters:
        filters.append("Sve lokacije")
    return _pdf_response(
        "warehouse/print_worker_stock.html", "stanje-magacina.pdf",
        rows=context["rows"], filter_summary=filters,
    )


@bp.route("/worker/in/new", methods=("GET", "POST"))
def worker_in_new():
    product_id = _parse_id(request.values.get("product_id"))
    product = _product_or_404(product_id) if product_id else None
    if request.method == "POST":
        if product is None:
            flash("Izaberi proizvod.", "error")
            return redirect(url_for("warehouse.worker_in_new"))
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi lokaciju.", "error")
            return render_template(
                "warehouse/worker_in_new.html", product=product,
                locations=stock.list_internal_locations(), preset=product_id,
            )
        note = (request.form.get("note") or "").strip() or None
        if product["tracking_regime"] == "serialized":
            ok, result = stock.create_unit(
                product_id, request.form.get("serial_number"), kind, loc_id,
                note=note, moved_by=_user_id(), reason="initial",
            )
        else:
            ok, result = stock.add_quantity_stock(
                product_id, request.form.get("qty"), kind, loc_id,
                note=note, moved_by=_user_id(), reason="initial",
            )
        flash(("Roba je dodata na stanje." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_stock"))
        return render_template(
            "warehouse/worker_in_new.html", product=product,
            locations=stock.list_internal_locations(), preset=product_id,
        )
    return render_template(
        "warehouse/worker_in_new.html", product=product,
        locations=stock.list_internal_locations(),
        preset=product_id,
    )


@bp.route("/worker/import/existing", methods=("GET", "POST"))
def worker_import_existing():
    customer_id = _parse_id(request.values.get("customer_contact_id"))
    if request.method == "POST":
        site = _parse_id(request.form.get("contact_location_id"))
        ok, result = stock.import_existing_unit(
            _parse_id(request.form.get("product_id")),
            request.form.get("serial_number"), customer_id, site,
            payment_status=request.form.get("payment_status") or "paid",
            imported_at=(request.form.get("imported_at") or "").strip() or None,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Postojeći uređaj je uvezen." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.service_home"))
        return redirect(url_for("warehouse.worker_import_existing"))
    product_id = _parse_id(request.values.get("product_id"))
    product = _product_or_404(product_id) if product_id else None
    return render_template(
        "warehouse/worker_import_existing.html",
        product=product,
        customer_id=customer_id, sites=_sites(customer_id),
        payment_values=PAYMENT_STATUSES,
        today=date.today().isoformat(),
        serial=request.args.get("serial") or "",
    )


@bp.route("/worker/order/<int:order_id>/receive", methods=("GET", "POST"))
def worker_receive_order(order_id):
    order = stock.get_order(order_id)
    if order is None:
        abort(404)
    product = _product_or_404(order["product_id"])
    locations = stock.list_internal_locations()
    if request.method == "POST":
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi lokaciju.", "error")
            return redirect(url_for("warehouse.worker_receive_order", order_id=order_id))
        ok, result = stock.receive_order(
            order_id, request.form.get("qty"), kind, loc_id,
            serials=request.form.getlist("serials"),
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Prijem je zabeležen." if ok else str(result)),
              "success" if ok else "error")
        return redirect(url_for("warehouse.worker_receive_order", order_id=order_id))
    return render_template(
        "warehouse/worker_receive_order.html",
        order=order, product=product, locations=locations,
        remaining=float(order["qty"]) - float(order["received_qty"]),
        remaining_count=max(0, int(float(order["qty"]) - float(order["received_qty"]))),
    )


@bp.route("/worker/deliver", methods=("GET", "POST"))
def worker_deliver():
    """Single exit form: product search decides serial vs quantity."""
    if request.method == "POST":
        product_id = _parse_id(request.form.get("product_id"))
        product = _product_or_404(product_id) if product_id else None
        if product is None:
            flash("Izaberi proizvod.", "error")
            return redirect(url_for("warehouse.worker_deliver"))
        customer = _parse_id(request.form.get("customer_contact_id"))
        site = _parse_id(request.form.get("contact_location_id"))
        note = (request.form.get("note") or "").strip() or None
        if product["tracking_regime"] == "serialized":
            unit = stock.find_unit_by_serial(request.form.get("serial_number"))
            if unit is None:
                flash("Serijski broj nije nađen.", "error")
                return redirect(url_for("warehouse.worker_deliver"))
            if unit["product_id"] != product["id"]:
                flash("Serijski broj pripada drugom proizvodu.", "error")
                return redirect(url_for("warehouse.worker_deliver"))
            obligation_id = _auto_delivery_obligation(
                product["id"], customer, 1)
            ok, result = stock.deliver_unit(
                unit["id"], customer, site, obligation_id=obligation_id,
                note=note, moved_by=_user_id())
        else:
            kind, loc_id = _parse_location(request.form.get("location"))
            if not kind:
                flash("Izaberi izvornu lokaciju.", "error")
                return redirect(url_for("warehouse.worker_deliver"))
            obligation_id = _auto_delivery_obligation(
                product["id"], customer, request.form.get("qty"))
            ok, result = stock.deliver_quantity(
                product["id"], request.form.get("qty"), kind, loc_id,
                customer, site, obligation_id=obligation_id,
                note=note, moved_by=_user_id())
        flash(("Roba je isporučena." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return redirect(url_for("warehouse.worker_deliver"))
    return render_template(
        "warehouse/worker_deliver.html",
        locations=stock.list_internal_locations(),
    )


@bp.route("/worker/transfer", methods=("GET", "POST"))
def worker_transfer():
    """Single internal-transfer form: product search decides serial vs qty."""
    if request.method == "POST":
        product_id = _parse_id(request.form.get("product_id"))
        product = _product_or_404(product_id) if product_id else None
        if product is None:
            flash("Izaberi proizvod.", "error")
            return redirect(url_for("warehouse.worker_transfer"))
        note = (request.form.get("note") or "").strip() or None
        if product["tracking_regime"] == "serialized":
            unit = stock.find_unit_by_serial(request.form.get("serial_number"))
            if unit is None:
                flash("Serijski broj nije nađen.", "error")
                return redirect(url_for("warehouse.worker_transfer"))
            if unit["product_id"] != product["id"]:
                flash("Serijski broj pripada drugom proizvodu.", "error")
                return redirect(url_for("warehouse.worker_transfer"))
            to_kind = (request.form.get("to_kind") or "").strip()
            to_id = _parse_id(request.form.get("to_id"))
            if to_kind not in ("warehouse", "employee") or not to_id:
                flash("Izaberi lokaciju.", "error")
                return redirect(url_for("warehouse.worker_transfer"))
            ok, result = stock.transfer_unit(
                unit["id"], to_kind, to_id, note=note, moved_by=_user_id())
        else:
            raw_from = request.form.get("from_location")
            if raw_from:
                from_kind, from_id = _parse_location(raw_from)
            else:
                from_kind = (request.form.get("from_kind") or "").strip()
                from_id = _parse_id(request.form.get("from_id"))
            to_kind = (request.form.get("to_kind") or "").strip()
            to_id = _parse_id(request.form.get("to_id"))
            if (from_kind not in ("warehouse", "employee") or not from_id
                    or to_kind not in ("warehouse", "employee") or not to_id):
                flash("Izaberi obe lokacije.", "error")
                return redirect(url_for("warehouse.worker_transfer"))
            ok, result = stock.transfer_quantity(
                product["id"], request.form.get("qty"),
                from_kind, from_id, to_kind, to_id,
                note=note, moved_by=_user_id())
        flash(("Roba je premeštena." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return redirect(url_for("warehouse.worker_transfer"))
    return render_template(
        "warehouse/worker_transfer.html",
        locations=stock.list_internal_locations(),
    )


@bp.route("/worker/return", methods=("GET", "POST"))
def worker_return():
    """Customer first, then their products, then S/N or quantity."""
    customer_id = _parse_id(request.values.get("customer_contact_id"))
    customer = contact_service.get_contact(customer_id) if customer_id else None
    if customer_id and customer is None:
        customer_id = None

    def back():
        if customer_id:
            return redirect(url_for("warehouse.worker_return",
                                    customer_contact_id=customer_id))
        return redirect(url_for("warehouse.worker_return"))

    if request.method == "POST":
        if not customer_id:
            flash("Prvo izaberi kupca.", "error")
            return back()
        product_id = _parse_id(request.form.get("product_id"))
        product = _product_or_404(product_id) if product_id else None
        if product is None:
            flash("Izaberi proizvod.", "error")
            return back()
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi lokaciju.", "error")
            return back()
        note = (request.form.get("note") or "").strip() or None
        if product["tracking_regime"] == "serialized":
            unit = stock.find_unit_by_serial(request.form.get("serial_number"))
            if unit is None:
                flash("Serijski broj nije nađen.", "error")
                return back()
            if unit["product_id"] != product["id"]:
                flash("Serijski broj pripada drugom proizvodu.", "error")
                return back()
            if unit["location_kind"] != "customer" or unit["location_id"] != customer_id:
                flash("Uređaj nije kod izabranog kupca.", "error")
                return back()
            action = request.form.get("action") or "permanent"
            if action == "service":
                ok, result = stock.return_unit_to_service(
                    unit["id"], kind, loc_id, note=note, moved_by=_user_id())
            else:
                ok, result = stock.permanent_return_unit(
                    unit["id"], kind, loc_id, note=note, moved_by=_user_id())
        else:
            obligation_id = _auto_return_obligation(
                product["id"], customer_id, request.form.get("qty"))
            ok, result = stock.permanent_return_quantity(
                product["id"], request.form.get("qty"), customer_id,
                kind, loc_id, obligation_id=obligation_id, note=note,
                moved_by=_user_id())
        flash(("Povrat je zabeležen." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return back()
    return render_template(
        "warehouse/worker_return.html",
        locations=stock.list_internal_locations(),
        customer=customer, customer_id=customer_id,
    )


@bp.route("/worker/return/unit", methods=("GET", "POST"))
def worker_return_unit():
    locations = stock.list_internal_locations()
    if request.method == "POST":
        unit = stock.find_unit_by_serial(request.form.get("serial_number"))
        if unit is None:
            flash("Serijski broj nije nađen.", "error")
            return render_template(
                "warehouse/worker_return_unit.html", locations=locations,
                serial=request.form.get("serial_number") or "",
            )
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi lokaciju.", "error")
            return render_template(
                "warehouse/worker_return_unit.html", locations=locations,
                serial=unit["serial_number"],
            )
        action = request.form.get("action") or "permanent"
        note = (request.form.get("note") or "").strip() or None
        if action == "service":
            ok, result = stock.return_unit_to_service(
                unit["id"], kind, loc_id, note=note, moved_by=_user_id())
        else:
            ok, result = stock.permanent_return_unit(
                unit["id"], kind, loc_id, note=note, moved_by=_user_id())
        flash(("Povrat je zabeležen." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return render_template(
            "warehouse/worker_return_unit.html", locations=locations,
            serial=unit["serial_number"],
        )
    return render_template(
        "warehouse/worker_return_unit.html", locations=locations,
        serial=request.args.get("serial") or "",
    )


@bp.route("/worker/return/qty", methods=("GET", "POST"))
def worker_return_qty():
    locations = stock.list_internal_locations()
    if request.method == "POST":
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi lokaciju.", "error")
            return redirect(url_for("warehouse.worker_return_qty"))
        ok, result = stock.permanent_return_quantity(
            _parse_id(request.form.get("product_id")),
            request.form.get("qty"),
            _parse_id(request.form.get("customer_contact_id")),
            kind, loc_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Povrat je zabeležen." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return redirect(url_for("warehouse.worker_return_qty"))
    return render_template(
        "warehouse/worker_return_qty.html", locations=locations,
    )


@bp.route("/worker/deliver/unit", methods=("GET", "POST"))
def worker_deliver_unit():
    obligation_id = _parse_id(request.values.get("obligation_id"))
    obligation = stock.get_obligation(obligation_id) if obligation_id else None
    if obligation_id and obligation is None:
        abort(404)
    customer_id = obligation["customer_contact_id"] if obligation else _parse_id(
        request.values.get("customer_contact_id"))
    if request.method == "POST":
        unit = stock.find_unit_by_serial(request.form.get("serial_number"))
        if unit is None:
            flash("Serijski broj nije nađen.", "error")
            return redirect(url_for("warehouse.worker_deliver_unit",
                                    obligation_id=obligation_id or None))
        selected_customer = (obligation["customer_contact_id"] if obligation
                             else _parse_id(request.form.get("customer_contact_id")))
        site = _parse_id(request.form.get("contact_location_id"))
        ok, result = stock.deliver_unit(
            unit["id"], selected_customer, site,
            obligation_id=obligation_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Uređaj je isporučen." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return redirect(url_for("warehouse.worker_deliver_unit",
                                obligation_id=obligation_id or None))
    return render_template(
        "warehouse/worker_deliver_unit.html",
        obligation=obligation, customer_id=customer_id,
        sites=_sites(customer_id),
        serial=request.args.get("serial") or "",
    )


@bp.route("/worker/deliver/qty", methods=("GET", "POST"))
def worker_deliver_qty():
    obligation_id = _parse_id(request.values.get("obligation_id"))
    obligation = stock.get_obligation(obligation_id) if obligation_id else None
    if obligation_id and obligation is None:
        abort(404)
    product_id = obligation["product_id"] if obligation else _parse_id(
        request.values.get("product_id"))
    customer_id = obligation["customer_contact_id"] if obligation else _parse_id(
        request.values.get("customer_contact_id"))
    if request.method == "POST":
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi izvornu lokaciju.", "error")
            return redirect(url_for("warehouse.worker_deliver_qty",
                                    obligation_id=obligation_id or None))
        selected_customer = (obligation["customer_contact_id"] if obligation
                             else _parse_id(request.form.get("customer_contact_id")))
        ok, result = stock.deliver_quantity(
            obligation["product_id"] if obligation else _parse_id(request.form.get("product_id")),
            request.form.get("qty"), kind, loc_id, selected_customer,
            _parse_id(request.form.get("contact_location_id")),
            obligation_id=obligation_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Roba je isporučena." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_home"))
        return redirect(url_for("warehouse.worker_deliver_qty",
                                obligation_id=obligation_id or None))
    return render_template(
        "warehouse/worker_deliver_qty.html",
        obligation=obligation, product_id=product_id, customer_id=customer_id,
        sites=_sites(customer_id), locations=stock.list_internal_locations(),
    )


@bp.route("/worker/transfer/unit", methods=("GET", "POST"))
def worker_transfer_unit():
    locations = stock.list_internal_locations()
    if request.method == "POST":
        unit = stock.find_unit_by_serial(request.form.get("serial_number"))
        if unit is None:
            flash("Serijski broj nije nađen.", "error")
            return redirect(url_for("warehouse.worker_transfer_unit"))
        kind, loc_id = _parse_location(request.form.get("location"))
        if not kind:
            flash("Izaberi lokaciju.", "error")
            return redirect(url_for("warehouse.worker_transfer_unit"))
        ok, result = stock.transfer_unit(
            unit["id"], kind, loc_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Uređaj je premešten." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_stock"))
        return redirect(url_for("warehouse.worker_transfer_unit"))
    return render_template(
        "warehouse/worker_transfer_unit.html", locations=locations,
        serial=request.args.get("serial") or "",
    )


@bp.route("/worker/transfer/qty", methods=("GET", "POST"))
def worker_transfer_qty():
    locations = stock.list_internal_locations()
    if request.method == "POST":
        from_kind, from_id = _parse_location(request.form.get("from_location"))
        to_kind, to_id = _parse_location(request.form.get("to_location"))
        if not from_kind or not to_kind:
            flash("Izaberi obe lokacije.", "error")
            return redirect(url_for("warehouse.worker_transfer_qty"))
        ok, result = stock.transfer_quantity(
            _parse_id(request.form.get("product_id")), request.form.get("qty"),
            from_kind, from_id, to_kind, to_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id(),
        )
        flash(("Roba je premeštena." if ok else str(result)),
              "success" if ok else "error")
        if ok:
            return redirect(url_for("warehouse.worker_stock"))
        return redirect(url_for("warehouse.worker_transfer_qty"))
    return render_template(
        "warehouse/worker_transfer_qty.html", locations=locations,
    )


# ---------------------------------------------------------------------------
# Servis
# ---------------------------------------------------------------------------

@bp.route("/service/")
def service_home():
    at_us = _decorate_service_times(
        stock.list_units(status="in_service", limit=500))
    return render_template("warehouse/service.html", at_us=at_us)


@bp.route("/service/print")
def service_print():
    at_us = _decorate_service_times(
        stock.list_units(status="in_service", limit=500))
    return _pdf_response(
        "warehouse/print_service.html", "servis.pdf",
        at_us=at_us, filter_summary=["Uređaji na servisu"],
    )


@bp.route("/service/unit/<int:unit_id>/return", methods=("POST",))
def service_return(unit_id):
    kind, loc_id = _parse_location(request.form.get("location"))
    if not kind:
        flash("Izaberi lokaciju.", "error")
        return redirect(url_for("warehouse.service_home"))
    action = request.form.get("action") or "permanent"
    if action == "service":
        ok, result = stock.return_unit_to_service(
            unit_id, kind, loc_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id())
    else:
        ok, result = stock.permanent_return_unit(
            unit_id, kind, loc_id,
            note=(request.form.get("note") or "").strip() or None,
            moved_by=_user_id())
    flash(("Povrat je zabeležen." if ok else str(result)),
          "success" if ok else "error")
    candidate = request.form.get("next") or ""
    if not (candidate.startswith("/") and not candidate.startswith("//")):
        candidate = url_for("warehouse.service_home")
    return redirect(candidate)


@bp.route("/service/quantity/return", methods=("POST",))
def service_return_quantity():
    kind, loc_id = _parse_location(request.form.get("location"))
    if not kind:
        flash("Izaberi lokaciju.", "error")
        return redirect(request.form.get("next") or url_for("warehouse.service_home"))
    ok, result = stock.permanent_return_quantity(
        _parse_id(request.form.get("product_id")),
        request.form.get("qty"),
        _parse_id(request.form.get("customer_contact_id")),
        kind, loc_id,
        obligation_id=_parse_id(request.form.get("obligation_id")),
        note=(request.form.get("note") or "").strip() or None,
        moved_by=_user_id(),
    )
    flash(("Povrat količine je zabeležen." if ok else str(result)),
          "success" if ok else "error")
    candidate = request.form.get("next") or ""
    if not (candidate.startswith("/") and not candidate.startswith("//")):
        candidate = url_for("warehouse.service_home")
    return redirect(candidate)


@bp.route("/service/unit/<int:unit_id>/to-customer", methods=("POST",))
def service_to_customer(unit_id):
    ok, result = stock.return_service_unit_to_customer(
        unit_id, _parse_id(request.form.get("contact_location_id")) or 0,
        note=(request.form.get("note") or "").strip() or None,
        moved_by=_user_id(),
    )
    flash(("Uređaj je vraćen kod kupca." if ok else str(result)),
          "success" if ok else "error")
    return redirect(url_for("warehouse.service_home"))


# ---------------------------------------------------------------------------
# small JSON lookups used by the shared stock-v2.js
# ---------------------------------------------------------------------------

@bp.route("/api/stock/products")
def api_stock_products():
    """Product picker for worker exit/transfer: only products with stock."""
    limit = _parse_id(request.args.get("limit")) or 80
    rows = stock.list_stock_products(
        search=request.args.get("q"),
        item_types=stock.STOCKABLE_ITEM_TYPES,
        include_empty=False, only_in_stock=True,
        limit=max(1, min(limit, 120)),
    )
    return jsonify({"items": rows})


@bp.route("/api/stock/return-quantity")
def api_stock_return_quantity():
    """Delivered quantity a customer currently holds for one product."""
    product_id = _parse_id(request.args.get("product_id"))
    customer_id = _parse_id(request.args.get("customer_id"))
    if not product_id or not customer_id:
        return jsonify({"qty": 0})
    qty = sum(
        float(o["delivered_qty"] or 0)
        for o in stock.list_obligations(
            product_id=product_id, customer_id=customer_id)
        if not o["cancelled_at"]
    )
    return jsonify({"qty": max(0.0, qty)})


@bp.route("/api/stock/qty-locations")
def api_stock_qty_locations():
    """Internal locations where one quantity product currently has stock."""
    product_id = _parse_id(request.args.get("product_id"))
    if not product_id:
        return jsonify({"items": []})
    items = []
    for b in stock.list_balances(product_id=product_id):
        if b["location_kind"] not in ("warehouse", "employee"):
            continue
        qty = float(b["qty"] or 0)
        if qty <= 0:
            continue
        items.append({
            "value": f'{b["location_kind"]}:{b["location_id"]}',
            "label": b["location_name"] or "",
            "qty": qty,
        })
    return jsonify({"items": items})


@bp.route("/api/stock/units")
def api_stock_units():
    """In-stock serial numbers for one serialized product."""
    product_id = _parse_id(request.args.get("product_id"))
    if not product_id:
        return jsonify({"items": []})
    units = stock.list_units(product_id=product_id, status="in_stock", limit=200)
    return jsonify({"items": [
        {
            "serial_number": u["serial_number"],
            "location_name": u.get("location_name"),
        }
        for u in units
    ]})


@bp.route("/api/stock/return-products")
def api_stock_return_products():
    return jsonify({"items": stock.list_return_products(
        search=request.args.get("q"),
        customer_id=_parse_id(request.args.get("customer_id")),
        limit=100)})


@bp.route("/api/stock/return-units")
def api_stock_return_units():
    """Serial numbers currently at a customer for one product."""
    product_id = _parse_id(request.args.get("product_id"))
    customer_id = _parse_id(request.args.get("customer_id"))
    if not product_id or not customer_id:
        return jsonify({"items": []})
    units = stock.list_units(
        product_id=product_id, location_kind="customer",
        location_id=customer_id, limit=200)
    return jsonify({"items": [
        {
            "serial_number": u["serial_number"],
            "location_name": u.get("location_name"),
            "status": u.get("status"),
        }
        for u in units
        if u.get("status") in ("delivered", "loaned", "test_demo")
    ]})


@bp.route("/api/stock/unit")
def api_stock_unit():
    return jsonify({"item": stock.unit_lookup(request.args.get("serial"))})


@bp.route("/api/stock/obligations")
def api_stock_obligations():
    return jsonify({"items": stock.list_obligations(
        product_id=_parse_id(request.args.get("product_id")),
        customer_id=_parse_id(request.args.get("customer_id")),
        open_only=True,
    )})


@bp.route("/api/products")
def api_products():
    return jsonify({"items": legacy_devices.search_products(
        request.args.get("q"), request.args.get("limit", 30),
        trackable_only=request.args.get("trackable") == "1",
        include_inactive=request.args.get("include_inactive") == "1")})


@bp.route("/api/contacts")
def api_contacts():
    return jsonify({"items": legacy_devices.search_contacts(
        request.args.get("q"), request.args.get("limit", 30))})


@bp.route("/api/contact-locations")
def api_contact_locations():
    contact_id = _parse_id(request.args.get("contact_id"))
    if not contact_id:
        return jsonify({"items": []})
    return jsonify({"items": legacy_devices.contact_location_choices(contact_id)})
