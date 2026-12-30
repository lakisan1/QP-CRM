"""Directory routes (P5-pre): list, add/edit, detail, archive, locations.

Contacts archive normally. A contact may be hard-deleted only when it has
no linked documents/goods anywhere and the user types the confirmation
word "delete". Documents keep resolving archived contacts by id.
"""
from flask import flash, jsonify, redirect, render_template, request, session, url_for

from ..app import bp
from qp_crm.services import contact_service, stock_service
from qp_crm.shared.auth import get_user_by_id, get_user_modules
from qp_crm.shared.countries import get_country_list
from qp_crm.shared.schema import (
    CONTACT_KINDS, CONTACT_ROLES, PAYMENT_STATUS_LABELS,
    STOCK_OBLIGATION_STATE_LABELS, STOCK_UNIT_STATUS_LABELS,
)


def _form_fields():
    """Whitelisted field bag from the request form (service owns defaults)."""
    return {
        "first_name": request.form.get("first_name"),
        "last_name": request.form.get("last_name"),
        "jmbg": request.form.get("jmbg"),
        "pib": request.form.get("pib"),
        "mb": request.form.get("mb"),
        "account": request.form.get("account"),
        "billing_address": request.form.get("billing_address"),
        "city": request.form.get("city"),
        "postal_code": request.form.get("postal_code"),
        "country": request.form.get("country"),
        "email": request.form.get("email"),
        "phone": request.form.get("phone"),
        "job_title": request.form.get("job_title"),
        "notes": request.form.get("notes"),
    }


def _form_roles():
    """Checked role boxes (unknown values ignored by the service)."""
    return request.form.getlist("roles")


@bp.route("/")
def index():
    return redirect(url_for("contacts.list_contacts"))


@bp.route("/contacts")
def list_contacts():
    search = request.args.get("search", "")
    show_archived = request.args.get("archived") == "1"
    kind = request.args.get("kind") or None
    role = request.args.get("role") or None
    country = request.args.get("country") or None
    roles = [role] if role in CONTACT_ROLES else None
    # Pagination (2026-09-24 user request): the 2000+ contact list renders
    # one page at a time -- same model as the offer list, page size from
    # the shared 'default_items_per_page' setting (Settings app). An
    # out-of-range page (stale ?page= after a delete or filter change)
    # clamps to the LAST page instead of rendering an empty table.
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = _items_per_page()
    contacts, total_count = contact_service.list_contacts(
        include_archived=show_archived, search=search, roles=roles, kind=kind,
        country=country, page=page, per_page=per_page)
    import math
    total_pages = math.ceil(total_count / per_page) if total_count > 0 else 1
    if page > total_pages:
        return redirect(url_for("contacts.list_contacts", page=total_pages,
                                search=search, kind=kind, role=role,
                                country=country,
                                archived=(1 if show_archived else 0)))
    # Role badges resolve in bulk (one query, not one per row).
    contacts = [dict(c) for c in contacts]
    for c in contacts:
        c["roles"] = contact_service.roles_of(c["id"])
    partial = request.args.get("partial") == "1"
    return render_template(
        "contacts/_contacts_results.html" if partial else "contacts/list.html",
        contacts=contacts,
        search=search,
        show_archived=show_archived,
        kind=kind or "",
        role=role or "",
        country=country or "",
        countries=get_country_list(),
        kinds=CONTACT_KINDS,
        all_roles=CONTACT_ROLES,
        current_page=page,
        total_pages=total_pages,
        total_count=total_count,
    )


def _items_per_page():
    """Shared page size (Settings -> default_items_per_page), offer-list
    fallback of 25 when the setting is absent or unparsable."""
    from qp_crm.shared.auth import get_db
    conn = get_db()
    row = conn.execute(
        "SELECT value FROM global_settings WHERE key = 'default_items_per_page';"
    ).fetchone()
    conn.close()
    try:
        return max(int(row["value"]), 1) if row else 25
    except (ValueError, TypeError):
        return 25


def _safe_return_to():
    """Validated ?return_to= target (musterija-first flow, P5-unification).

    Only same-site absolute paths under /offer, /rent or /warehouse are
    accepted -- the picker consumers -- so the param cannot smuggle an open
    redirect (same discipline as shared.web.safe_next_url). The create
    form re-submits the value as a hidden field, so request.values (GET
    arg or POST field) carries the return target through the round-trip.
    """
    candidate = request.values.get("return_to") or ""
    if (candidate.startswith("/offer/") or candidate.startswith("/rent/")
            or candidate.startswith("/warehouse/")) \
            and not candidate.startswith("//"):
        return candidate
    return None


@bp.route("/contacts/new", methods=["GET", "POST"])
def new_contact():
    return_to = _safe_return_to()
    if request.method == "POST":
        kind = request.form.get("kind")
        # Vrsta is the first decision on the form (like the offer customer
        # step): never silently default a new contact to "company".
        if kind not in CONTACT_KINDS:
            return render_template("contacts/form.html",
                                   contact=None,
                                   error="Vrsta kontakta je obavezna.",
                                   countries=get_country_list(),
                                   return_to=return_to,
                                   selected_kind=""), 200
        ok, result = contact_service.create_contact(
            request.form.get("display_name"),
            kind=kind,
            roles=_form_roles(),
            fields=_form_fields(),
        )
        if not ok:
            return render_template("contacts/form.html",
                                   contact=None, error=result,
                                   countries=get_country_list(),
                                   return_to=return_to,
                                   selected_kind=kind), 200
        flash("Kontakt sačuvan.", "success")
        # Musterija-first flow: when the user came from a document form
        # (Ponude/Rent 'Dodaj novu musteriju'), land back there with the
        # new party already selected -- the document form pre-fills the
        # musterija fields from ?contact_id (offers) / picker autofill
        # (rent). Without return_to the normal directory detail follows.
        if return_to:
            separator = "&" if "?" in return_to else "?"
            return redirect(f"{return_to}{separator}contact_id={result}")
        return redirect(url_for("contacts.view_contact", contact_id=result))
    return render_template(
        "contacts/form.html",
        contact=None,
        countries=get_country_list(),
        return_to=return_to,
        selected_kind="",
    )


@bp.route("/contacts/<int:contact_id>")
def view_contact(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return "Kontakt nije pronađen.", 404
    locations = contact_service.list_contact_locations(contact_id)
    documents_page = max(request.args.get("page", 1, type=int), 1)
    documents_result = contact_service.linked_documents_page(
        contact_id, page=documents_page, per_page=_items_per_page())
    if documents_page > documents_result["total_pages"]:
        return redirect(url_for(
            "contacts.view_contact", contact_id=contact_id,
            page=documents_result["total_pages"]))
    documents = documents_result["documents"]
    delete_blockers = contact_service.contact_delete_blockers(contact_id)
    # display label for the account link (read-only display here; the link
    # itself is managed in Admin -> Users -> 'Kontakt u imeniku'). Falls back
    # to the stable login username when no display name is set.
    linked_username = None
    if contact["user_id"]:
        linked_user = get_user_by_id(contact["user_id"])
        if linked_user:
            linked_username = linked_user["display_name"] or linked_user["username"]
    # Warehouse stock/obligations tab: only for users who may open Magacin.
    # Customers see what is with them (and their obligations); employees and
    # external collaborators see what is currently held by them.
    current_user = get_user_by_id(session.get("user_id"))
    can_warehouse = bool(
        current_user and (
            current_user["role"] == "admin"
            or "warehouse" in get_user_modules(current_user["id"])
        )
    )
    roles = set(contact.get("roles") or [])
    stock_units_at_customer = []
    stock_units_service = []
    stock_obligations = []
    stock_employee_units = []
    stock_employee_balances = []
    stock_locations = []
    if can_warehouse:
        stock_locations = stock_service.list_internal_locations()
        if "client" in roles:
            stock_units_at_customer = stock_service.list_units(
                location_kind="customer", location_id=contact_id, limit=500)
            stock_units_service = [
                u for u in stock_service.list_units(
                    owner_contact_id=contact_id, limit=500)
                if u["status"] == "in_service"
            ]
            stock_obligations = [
                o for o in stock_service.list_obligations(customer_id=contact_id)
                if o["remaining"] > 0 or o["delivered_qty"] > 0
            ]
        if roles & {"employee", "external_collaborator"}:
            stock_employee_units = stock_service.list_units(
                location_kind="employee", location_id=contact_id, limit=500)
            stock_employee_balances = stock_service.list_balances(
                location_kind="employee", location_id=contact_id)
    return render_template(
        "contacts/detail.html",
        contact=contact,
        locations=locations,
        documents=documents,
        documents_page=documents_result["page"],
        documents_total_pages=documents_result["total_pages"],
        documents_total_count=documents_result["total_count"],
        linked_username=linked_username,
        countries=get_country_list(),
        can_delete=not any(delete_blockers.values()),
        can_warehouse=can_warehouse,
        stock_locations=stock_locations,
        stock_units_at_customer=stock_units_at_customer,
        stock_units_service=stock_units_service,
        stock_obligations=stock_obligations,
        stock_employee_units=stock_employee_units,
        stock_employee_balances=stock_employee_balances,
        payment_status_labels=PAYMENT_STATUS_LABELS,
        stock_unit_status_labels=STOCK_UNIT_STATUS_LABELS,
        stock_obligation_state_labels=STOCK_OBLIGATION_STATE_LABELS,
    )


@bp.route("/contacts/<int:contact_id>/edit", methods=["GET", "POST"])
def edit_contact(contact_id):
    contact = contact_service.get_contact(contact_id)
    if contact is None:
        return "Kontakt nije pronađen.", 404
    if request.method == "POST":
        ok, result = contact_service.update_contact(
            contact_id,
            request.form.get("display_name"),
            # Missing/invalid kind must preserve the stored kind; a person
            # must never be silently converted to a company by a partial POST.
            kind=request.form.get("kind") or None,
            roles=_form_roles(),
            fields=_form_fields(),
        )
        if not ok:
            contact = dict(contact)
            contact["roles"] = contact_service.roles_of(contact_id)
            return render_template("contacts/form.html",
                                   contact=contact, error=result,
                                   countries=get_country_list(),
                                   selected_kind=request.form.get("kind")
                                   or contact["kind"]), 200
        # Archive is its own toggle on the detail page; the form does not
        # touch it (explicit archive route below).
        flash("Kontakt sačuvan.", "success")
        return redirect(url_for("contacts.view_contact", contact_id=contact_id))
    return render_template(
        "contacts/form.html",
        contact=contact,
        countries=get_country_list(),
        selected_kind=contact["kind"],
    )


@bp.route("/contacts/<int:contact_id>/archive", methods=["POST"])
def archive_contact(contact_id):
    archive = request.form.get("archive") == "1"
    ok, message = contact_service.set_contact_archived(contact_id, archive)
    if not ok:
        flash(message, "error")
    return redirect(url_for("contacts.view_contact", contact_id=contact_id))


@bp.route("/contacts/<int:contact_id>/delete", methods=["POST"])
def delete_contact(contact_id):
    if request.form.get("confirm_delete") != "delete":
        flash('Za brisanje kontakta ukucaj "delete".', "error")
        return redirect(url_for("contacts.view_contact", contact_id=contact_id))
    ok, message = contact_service.delete_contact(contact_id)
    flash(message, "success" if ok else "error")
    if ok:
        return redirect(url_for("contacts.list_contacts"))
    return redirect(url_for("contacts.view_contact", contact_id=contact_id))


# ---------------------------------------------------------------------------
# locations (sites of one contact)
# ---------------------------------------------------------------------------

@bp.route("/contacts/<int:contact_id>/locations/new", methods=["POST"])
def create_contact_location(contact_id):
    ok, result = contact_service.create_contact_location(
        contact_id,
        request.form.get("name"),
        address=request.form.get("address"),
        city=request.form.get("city"),
        postal_code=request.form.get("postal_code"),
        country=request.form.get("country"),
        contact_name=request.form.get("contact_name"),
        contact_phone=request.form.get("contact_phone"),
        notes=request.form.get("notes"),
    )
    if not ok:
        flash(result, "error")
    else:
        flash("Lokacija sačuvana.", "success")
    return redirect(url_for("contacts.view_contact", contact_id=contact_id))


@bp.route("/contacts/locations/<int:location_id>/edit", methods=["POST"])
def edit_contact_location(location_id):
    ok, message = contact_service.update_contact_location(
        location_id,
        request.form.get("name"),
        address=request.form.get("address"),
        city=request.form.get("city"),
        postal_code=request.form.get("postal_code"),
        country=request.form.get("country"),
        contact_name=request.form.get("contact_name"),
        contact_phone=request.form.get("contact_phone"),
        notes=request.form.get("notes"),
    )
    if not ok:
        flash(message, "error")
        return redirect(url_for("contacts.list_contacts"))
    from qp_crm.shared.auth import get_db
    conn = get_db()
    row = conn.execute(
        "SELECT contact_id FROM contact_locations WHERE id = ?;", (location_id,)
    ).fetchone()
    conn.close()
    if row:
        return redirect(url_for("contacts.view_contact",
                                contact_id=row["contact_id"]))
    return redirect(url_for("contacts.list_contacts"))


# ---------------------------------------------------------------------------
# Duplikati (T3, user request 2026-10-02): skener + merge + brisanje
# ---------------------------------------------------------------------------

@bp.route("/contacts/duplicates")
def duplicates():
    view = request.args.get("view") or "active"
    if view not in ("active", "ignored"):
        view = "active"
    if request.args.get("partial") == "1":
        if view == "ignored":
            return render_template(
                "contacts/_duplicates_ignored_results.html",
                pairs=contact_service.list_ignored_duplicate_pairs(),
            )
        groups = contact_service.find_duplicate_groups()
        return render_template(
            "contacts/_duplicates_results.html",
            groups=groups,
        )
    return render_template(
        "contacts/duplicates.html",
        ignored_count=contact_service.count_ignored_duplicate_pairs(),
        view=view,
    )


@bp.route("/contacts/duplicates/ignore", methods=["POST"])
def ignore_duplicate():
    ok, message = contact_service.ignore_duplicate_pair(
        request.form.get("contact_a"), request.form.get("contact_b"))
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": ok, "message": message}), (200 if ok else 400)
    flash(message, "success" if ok else "error")
    return redirect(url_for("contacts.duplicates"))


@bp.route("/contacts/duplicates/ignore/clear", methods=["POST"])
def clear_ignored_duplicates():
    count = contact_service.clear_ignored_duplicate_pairs()
    flash(f"Vraćeno u skeniranje: {count} ignorisanih parova.", "success")
    return redirect(url_for("contacts.duplicates"))


@bp.route("/contacts/duplicates/ignore/remove", methods=["POST"])
def unignore_duplicate():
    ok, message = contact_service.unignore_duplicate_pair(
        request.form.get("contact_a"), request.form.get("contact_b"))
    flash(message, "success" if ok else "error")
    return redirect(url_for("contacts.duplicates", view="ignored"))


@bp.route("/contacts/duplicates/merge", methods=["GET", "POST"])
def merge_duplicates():
    if request.method == "GET":
        keep_id = request.args.get("keep_id", type=int)
        drop_id = request.args.get("drop_id", type=int)
        keep = contact_service.get_contact(keep_id) if keep_id else None
        drop = contact_service.get_contact(drop_id) if drop_id else None
        if (keep is None or drop is None or keep_id == drop_id):
            flash("Odaberi dva različita kontakta za spajanje.", "error")
            return redirect(url_for("contacts.duplicates"))
        conflicts, auto_fill = contact_service.merge_field_plan(keep, drop)
        address_plan = contact_service.merge_address_plan(keep, drop)
        return render_template(
            "contacts/duplicates_merge.html",
            keep=keep,
            drop=drop,
            conflicts=conflicts,
            auto_fill=auto_fill,
            address_plan=address_plan,
        )

    keep_id = request.form.get("keep_id", type=int)
    drop_id = request.form.get("drop_id", type=int)
    choices = {}
    for field, _label in contact_service.MERGE_FIELDS:
        selected = request.form.get("field_" + field)
        if selected in ("keep", "drop"):
            choices[field] = selected
    main_address = request.form.get("main_address")
    if main_address not in ("keep", "drop"):
        main_address = None
    ok, message = contact_service.merge_contacts(
        keep_id, drop_id, field_choices=choices,
        main_address_choice=main_address,
        add_other_address_as_location=(
            request.form.get("add_other_address_as_location") == "1"))
    flash(message, "success" if ok else "error")
    return redirect(url_for("contacts.duplicates"))


@bp.route("/contacts/merge", methods=["POST"])
def merge_contacts():
    keep_id = request.form.get("keep_id", type=int)
    drop_id = request.form.get("drop_id", type=int)
    ok, message = contact_service.merge_contacts(keep_id, drop_id)
    flash(message, "success" if ok else "error")
    return redirect(url_for("contacts.duplicates"))


@bp.route("/contacts/duplicates/delete", methods=["POST"])
def delete_duplicate():
    contact_id = request.form.get("contact_id", type=int)
    ok, message = contact_service.delete_duplicate(contact_id)
    flash(message, "success" if ok else "error")
    return redirect(url_for("contacts.duplicates"))
