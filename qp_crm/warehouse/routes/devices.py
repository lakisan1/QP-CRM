"""Device-table routes (P5-ROBA): the Excel replacement.

The module root `/warehouse/` is the DEVICE TABLE (one row per machine,
grouped brand -> category -> product), not a redirect to the registry.

Location rules (user answers 2026-12-10):
  * in_stock devices carry a WAREHOUSE from the Admin-managed list;
  * delivered/loaned/test/service devices carry one of the CUSTOMER'S SITES
    (contact_locations, with id 0 = the contact's main address);
  * a customer without any site can get one INLINE on the delivery form
    ("+ Dodaj novu lokaciju") -- or a new site when the existing ones do not
    fit;
  * moving a device later is its own action with a MANDATORY note, recorded
    as a 'transfer' movement;
  * every form that writes history asks for confirmation first.

Lifecycle actions are POSTs that redirect back to the detail page (the repo's
plain-forms pattern; every form carries the app-level CSRF token).
"""
from flask import (flash, jsonify, redirect, render_template, request,
                   session, url_for)

from ..app import bp
from qp_crm.services import device_service as devices
from qp_crm.shared.schema import (
    EQUIPMENT_STATUS_LABELS,
    EQUIPMENT_STATUS_VALUES,
    PAYMENT_STATUS_LABELS,
    PAYMENT_STATUS_VALUES,
    PAYMENT_STATUSES,
)


def _safe_next(default_endpoint, **values):
    """Same-site redirect target (never an open redirect)."""
    candidate = request.form.get("next") or request.args.get("next") or ""
    if candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return url_for(default_endpoint, **values)


def _parse_id(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _default_per_page():
    """Page size for the device table: the same global setting the pricing
    products list uses (`default_items_per_page`, default 25)."""
    from qp_crm.shared.db import get_db
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'default_items_per_page';"
        ).fetchone()
        if row and row["value"]:
            try:
                return max(1, int(row["value"]))
            except (TypeError, ValueError):
                pass
        return 25
    finally:
        conn.close()


def _new_location_from_form(customer_contact_id):
    """Create a customer site typed on the delivery form (inline add).

    Returns (location_id, error). The form fields are prefixed `new_location_`
    so they never clash with the picked location id.
    """
    name = " ".join((request.form.get("new_location_name") or "").split())
    if not name:
        return None, None
    if not customer_contact_id:
        return None, "Izaberi kupca pre dodavanja nove lokacije."
    from qp_crm.services import contact_service
    ok, result = contact_service.create_contact_location(
        customer_contact_id, name,
        address=request.form.get("new_location_address") or "",
        city=request.form.get("new_location_city") or "",
    )
    if not ok:
        return None, result
    return result, None


@bp.route("/")
def index():
    """The device table: active devices only (delivered/scrapped are hidden)."""
    status = request.args.get("status") or None
    brand = request.args.get("brand") or None
    category = request.args.get("category") or None
    search = (request.args.get("q") or "").strip()
    include_delivered = request.args.get("all") == "1"
    customer_id = _parse_id(request.args.get("customer"))
    page = request.args.get("page", 1, type=int) or 1
    data = devices.list_device_groups(
        status=status, brand=brand, category=category, search=search,
        include_delivered=include_delivered, customer_contact_id=customer_id,
        page=page, per_page=_default_per_page(),
    )
    # A quantity row links to the product in Cenovnik; only accounts that can
    # open Cenovnik get that link (admin bypasses the grant).
    from qp_crm.shared.auth import get_user_by_id, get_user_modules
    user = get_user_by_id(session.get("user_id"))
    pricing_available = bool(
        user and (user["role"] == "admin"
                  or "pricing" in get_user_modules(user["id"])))
    return render_template(
        "warehouse/devices.html",
        groups=data["groups"],
        brands=data["brands"],
        total=data["total"],
        total_devices=data["total_devices"],
        total_groups=data["total_groups"],
        page=data["page"],
        per_page=data["per_page"],
        total_pages=data["total_pages"],
        stats=data["stats"],
        filter_options=data["filter_options"],
        statuses=EQUIPMENT_STATUS_VALUES,
        status_labels=EQUIPMENT_STATUS_LABELS,
        payment_values=PAYMENT_STATUSES,
        selected_status=status,
        selected_brand=data["brand_filter"],
        selected_category=data["category_filter"],
        search=search,
        include_delivered=include_delivered,
        customer_id=customer_id,
        pricing_available=pricing_available,
    )


# ---------------------------------------------------------------------------
# pickers (JSON; the catalog is expected to reach ~10k products)
# ---------------------------------------------------------------------------

@bp.route("/api/products")
def api_products():
    # The device/intake pickers pass trackable=1: services and software
    # (untracked) must never be offered for the warehouse.
    return jsonify({"items": devices.search_products(
        request.args.get("q"), request.args.get("limit", 30),
        trackable_only=request.args.get("trackable") == "1",
        include_inactive=request.args.get("include_inactive") == "1")})


@bp.route("/api/contacts")
def api_contacts():
    return jsonify({"items": devices.search_contacts(
        request.args.get("q"), request.args.get("limit", 30))})


@bp.route("/api/contact-locations")
def api_contact_locations():
    """The customer's sites for the delivery / give-out / move pickers."""
    contact_id = _parse_id(request.args.get("contact_id"))
    if not contact_id:
        return jsonify({"items": []})
    return jsonify({"items": devices.contact_location_choices(contact_id)})


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------

@bp.route("/devices/new", methods=("GET", "POST"))
def device_new():
    """Add a device row (planned / ordered / already in stock).

    The customer is REQUIRED and always comes from the Imenik (user request
    2026-12-10: "mora da se zna kome ide", no free-text customer). Only
    TRACKABLE products are offered (2026-12-11): the item type decides the
    tracking, and services/software (untracked) can never enter the warehouse.
    """
    product_id = _parse_id(request.values.get("product_id"))
    warehouses = devices.warehouse_choices()

    product = None
    if product_id:
        from qp_crm.services import warehouse_service
        product = warehouse_service.get_product(product_id)
    product_block_reason = None
    if product is not None:
        if product["tracking_regime"] == "untracked":
            product_block_reason = (
                f"„{product['name']}“ se ne prati u magacinu "
                "(usluga/softver). Promeni vrstu stavke u Cenovniku ako je greška."
            )
        elif product["merged_into"] is not None:
            product_block_reason = (
                f"„{product['name']}“ je spojen u drugi artikal i ne može da se "
                "doda kao novi uređaj."
            )
        elif product["status"] == "neaktivan":
            product_block_reason = (
                f"„{product['name']}“ je neaktivan artikal i ne nudi se za novi "
                "unos. Postojeći uređaji ostaju vidljivi u istoriji."
            )
    product_blocked = product_block_reason is not None

    if request.method == "POST":
        customer_contact_id = _parse_id(
            request.form.get("customer_contact_id"))
        status = (request.form.get("status") or "").strip()
        payment_status = (request.form.get("payment_status") or "").strip()
        # Status and payment have NO default: the user must pick both
        # (request 2026-12-11).
        error = None
        if product is None:
            error = "Izaberi proizvod iz kataloga."
        elif product_blocked:
            error = product_block_reason
        elif not customer_contact_id:
            error = "Kupac je obavezan — izaberi ga iz Imenika."
        elif status not in ("to_order", "ordered", "in_stock"):
            error = "Izaberi status."
        elif payment_status not in PAYMENT_STATUS_VALUES:
            error = "Izaberi plaćanje."
        if error:
            flash(error, "error")
        else:
            ok, result = devices.create_device(
                product_id=product_id,
                serial_number=request.form.get("serial_number"),
                status=status,
                ordered_at=request.form.get("ordered_at") or None,
                expected_at=request.form.get("expected_at") or None,
                customer_contact_id=customer_contact_id,
                payment_status=payment_status,
                warehouse_id=_parse_id(request.form.get("warehouse_id")),
                notes=request.form.get("notes"),
                created_by=session.get("user_id"),
                initial_movement=request.form.get("initial_movement") == "1",
            )
            if ok:
                flash("Uređaj je dodat u tabelu.", "success")
                return redirect(url_for("warehouse.equipment_detail",
                                        equipment_id=result))
            flash(result, "error")

    # Preselected customer: the contacts "Kreiraj kupca" flow returns here
    # with ?contact_id=<new>, and an error re-render keeps the posted value.
    preselect_contact_id = _parse_id(
        request.args.get("contact_id")
        or request.form.get("customer_contact_id"))
    preselected_contact = None
    if preselect_contact_id:
        from qp_crm.services import contact_service
        row = contact_service.get_contact(preselect_contact_id)
        if row is not None:
            preselected_contact = {"id": row["id"],
                                   "display_name": row["display_name"]}

    from qp_crm.shared.auth import get_user_by_id, get_user_modules
    user = get_user_by_id(session.get("user_id"))
    modules = set(get_user_modules(user["id"])) if user else set()
    is_admin = bool(user and user["role"] == "admin")
    return render_template(
        "warehouse/device_form.html",
        device=None,
        product=product,
        product_blocked=product_blocked,
        product_block_reason=product_block_reason,
        warehouses=warehouses,
        statuses=("to_order", "ordered", "in_stock"),
        status_labels=EQUIPMENT_STATUS_LABELS,
        payment_values=PAYMENT_STATUSES,
        pricing_available=is_admin or "pricing" in modules,
        contacts_available=is_admin or "contacts" in modules,
        preselected_contact=preselected_contact,
    )


# ---------------------------------------------------------------------------
# lifecycle actions (POST only)
# ---------------------------------------------------------------------------

@bp.route("/devices/<int:device_id>/order", methods=("POST",))
def device_order(device_id):
    ok, message = devices.mark_ordered(
        device_id,
        ordered_at=request.form.get("ordered_at") or None,
        expected_at=request.form.get("expected_at") or None,
    )
    if ok:
        flash("Uređaj je naručen.", "success")
    else:
        flash(message, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/plan", methods=("POST",))
def device_plan(device_id):
    ok, message = devices.mark_to_order(device_id)
    if ok:
        flash("Uređaj je vraćen u plan (treba naručiti).", "success")
    else:
        flash(message, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/receive", methods=("POST",))
def device_receive(device_id):
    ok, message = devices.receive_device(
        device_id,
        warehouse_id=_parse_id(request.form.get("warehouse_id")),
        serial_number=request.form.get("serial_number"),
        arrived_at=request.form.get("arrived_at") or None,
        note=request.form.get("note"),
        moved_by=session.get("user_id"),
    )
    if ok:
        flash("Uređaj je primljen u magacin.", "success")
    else:
        flash(message, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/assign", methods=("POST",))
def device_assign(device_id):
    ok, message = devices.assign_customer(
        device_id,
        customer_contact_id=_parse_id(request.form.get("customer_contact_id")),
        customer_name=request.form.get("customer_name"),
        payment_status=request.form.get("payment_status"),
    )
    if ok:
        flash("Kupac i plaćanje su sačuvani.", "success")
    else:
        flash(message, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/deliver", methods=("POST",))
def device_deliver(device_id):
    customer_id = _parse_id(request.form.get("customer_contact_id"))
    location_id = _parse_id(request.form.get("contact_location_id"))
    new_id, error = _new_location_from_form(customer_id)
    if error:
        flash(error, "error")
        return redirect(url_for("warehouse.equipment_detail", equipment_id=device_id))
    if new_id is not None:
        location_id = new_id
    ok, result = devices.deliver_device(
        device_id,
        customer_contact_id=customer_id,
        contact_location_id=location_id,
        payment_status=request.form.get("payment_status"),
        delivered_at=request.form.get("delivered_at") or None,
        note=request.form.get("note"),
        moved_by=session.get("user_id"),
    )
    if ok:
        flash(f"Uređaj je isporučen — {result}.", "success")
        return redirect(url_for("warehouse.equipment_detail",
                                equipment_id=device_id))
    flash(result, "error")
    return redirect(url_for("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/out", methods=("POST",))
def device_out(device_id):
    customer_id = _parse_id(request.form.get("customer_contact_id"))
    location_id = _parse_id(request.form.get("contact_location_id"))
    new_id, error = _new_location_from_form(customer_id)
    if error:
        flash(error, "error")
        return redirect(url_for("warehouse.equipment_detail", equipment_id=device_id))
    if new_id is not None:
        location_id = new_id
    ok, result = devices.give_out(
        device_id, request.form.get("kind"),
        customer_contact_id=customer_id,
        contact_location_id=location_id,
        note=request.form.get("note"),
        moved_by=session.get("user_id"),
        expected_return_at=request.form.get("expected_return_at") or None,
    )
    if ok:
        flash(f"Uređaj je izdat — {result}.", "success")
    else:
        flash(result, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/return", methods=("POST",))
def device_return(device_id):
    ok, message = devices.return_device(
        device_id,
        warehouse_id=_parse_id(request.form.get("warehouse_id")),
        note=request.form.get("note"),
        moved_by=session.get("user_id"))
    if ok:
        flash("Uređaj je vraćen u magacin.", "success")
    else:
        flash(message, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/move", methods=("POST",))
def device_move(device_id):
    """Move between warehouses / customer sites, WITH a mandatory note."""
    ok, message = devices.change_location(
        device_id,
        warehouse_id=_parse_id(request.form.get("warehouse_id")),
        contact_location_id=_parse_id(request.form.get("contact_location_id")),
        note=request.form.get("note"),
        moved_by=session.get("user_id"))
    if ok:
        flash(f"Lokacija je promenjena — {message}.", "success")
    else:
        flash(message, "error")
    return redirect(_safe_next("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/payment", methods=("POST",))
def device_payment(device_id):
    """Quick payment-status switch from the device header (user request
    2026-12-10). It is an audited change (as every DB write is) but not a
    physical movement, so no ledger row is written."""
    payment_status = request.form.get("payment_status")
    if payment_status not in PAYMENT_STATUS_VALUES:
        flash("Nepoznat status plaćanja.", "error")
    else:
        ok, message = devices.update_device(device_id,
                                            payment_status=payment_status)
        if ok:
            flash(f"Plaćanje je promenjeno: "
                  f"{PAYMENT_STATUS_LABELS.get(payment_status, payment_status)}.",
                  "success")
        else:
            flash(message, "error")
    return redirect(url_for("warehouse.equipment_detail",
                            equipment_id=device_id))


@bp.route("/devices/<int:device_id>/scrap", methods=("POST",))
def device_scrap(device_id):
    ok, message = devices.scrap_device(
        device_id, note=request.form.get("note"),
        moved_by=session.get("user_id"))
    if ok:
        flash("Uređaj je rashodovan.", "success")
        return redirect(url_for("warehouse.equipment_detail",
                                equipment_id=device_id))
    flash(message, "error")
    return redirect(url_for("warehouse.equipment_detail", equipment_id=device_id))


@bp.route("/devices/<int:device_id>/update", methods=("POST",))
def device_update(device_id):
    ok, message = devices.update_device(
        device_id,
        serial_number=request.form.get("serial_number"),
        customer_contact_id=_parse_id(request.form.get("customer_contact_id")),
        customer_name=request.form.get("customer_name"),
        payment_status=request.form.get("payment_status"),
        ordered_at=request.form.get("ordered_at"),
        expected_at=request.form.get("expected_at"),
        arrived_at=request.form.get("arrived_at"),
        delivered_at=request.form.get("delivered_at"),
        notes=request.form.get("notes"),
    )
    if ok:
        flash("Podaci uređaja su sačuvani.", "success")
    else:
        flash(message, "error")
    return redirect(url_for("warehouse.equipment_detail", equipment_id=device_id))
