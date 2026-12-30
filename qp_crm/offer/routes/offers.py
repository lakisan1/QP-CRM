"""Offer CRUD routes: list, new, edit, view, duplicate, delete, reorder."""
from datetime import date

from flask import jsonify, redirect, render_template, request, session, url_for

from ..app import bp, get_country_list, get_db, get_mandatory_fields, recalc_totals
from qp_crm.services import contact_service
from qp_crm.services import price_settings_service
from qp_crm.services import product_catalog_service as catalog
from qp_crm.services.offer_service import renumber_offer_items
from qp_crm.services.offer_naming_service import (
    auto_offer_numbering_enabled,
    generate_offer_number,
)
from qp_crm.shared.auth import get_db as _get_db
from qp_crm.shared.schema import PRODUCT_STATUS_ACTIVE, TRACKING_BY_ITEM_TYPE
from qp_crm.shared.web import fetch_offer_responsible_required


def _directory_party_choices(include_contact_id=None):
    """(id, label) for the offer-form party picker (P5-unification).

    Only active directory contacts with the client role (2026-12-30:
    roles are single-valued, so an employee/supplier must not also appear
    as a musterija). An already linked party stays visible on an old offer
    even if its role later changed. Label: name + PIB/JMBG badge.
    """
    return contact_service.directory_choices(
        roles=["client"], include_contact_id=include_contact_id)


def _contact_prefill(contact):
    """Client snapshot fields for a directory contact (offers)."""
    full_name = " ".join(
        part for part in (contact["first_name"], contact["last_name"]) if part
    ) or contact["display_name"]
    return {
        "client_name": full_name,
        "client_address": contact["billing_address"] or "",
        "client_email": contact["email"] or "",
        "client_phone": contact["phone"] or "",
        "client_pib": contact["pib"] or "",
        "client_mb": contact["mb"] or "",
    }


def _responsible_contact_error(cur, contact_id, current_id=None):
    """Validate the chosen offer owner against the directory.

    The picker only offers active persons with the employee or
    external_collaborator role; this server-side check is the real gate
    (the form's fetch auto-save bypasses HTML validation). An already
    assigned archived person stays acceptable while unchanged so old
    offers can still be saved.
    """
    if not contact_id:
        return None
    cur.execute(
        "SELECT kind, archived FROM contacts WHERE id = ?;", (contact_id,))
    contact = cur.fetchone()
    if contact is None or contact["kind"] != "person":
        return "Zaduženi za ponudu mora biti osoba iz imenika."
    cur.execute(
        "SELECT 1 FROM contact_roles "
        "WHERE contact_id = ? AND role IN (?, ?);",
        (contact_id, *contact_service.OFFER_RESPONSIBLE_ROLES),
    )
    if cur.fetchone() is None:
        return ("Zaduženi za ponudu mora biti zaposleni "
                "ili spoljni saradnik.")
    if contact["archived"] and contact_id != current_id:
        return "Izabrani zaduženi je arhiviran."
    return None


def _append_offer_item(cur, offer_id, product_id, item_name,
                       item_description, item_photo_path, quantity,
                       unit_price, discount_percent):
    """Append one snapshot line to an offer and close the ordinal gaps."""
    line_net = quantity * unit_price * (1 - discount_percent)
    cur.execute("""
        SELECT COALESCE(MAX(line_order), 0) AS max_order
        FROM offer_items
        WHERE offer_id = ?;
    """, (offer_id,))
    row = cur.fetchone()
    next_order = (row["max_order"] or 0) + 1

    cur.execute("""
        INSERT INTO offer_items (
            offer_id, product_id, line_order,
            item_name, item_description, item_photo_path,
            quantity, unit_price, discount_percent, line_net
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    """, (
        offer_id,
        int(product_id) if product_id else None,
        next_order,
        item_name, item_description, item_photo_path,
        quantity, unit_price, discount_percent, line_net
    ))
    renumber_offer_items(cur, offer_id)
    return line_net


def _is_ajax_header_save():
    """True for the offer form's background header save.

    offer_form.html saves the header with fetch() before it submits another
    form (add item / delete item / product-filter change). Those calls must
    NOT get the 302 + re-render error handling used by a normal browser
    submit: fetch follows the redirect, sees 200 and the JS concludes the
    header was saved. That silently dropped a rejected name change (user
    report 2026-11-04: "ime ponude se ne snima"). AJAX callers get JSON with
    a real HTTP error status instead, so the form can show the message.
    """
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


@bp.route("/api/products")
def api_products():
    """Product ids matching a picker query, without returning product codes.

    The offer pickers preload every product they can offer and label each
    option with its product code.  This endpoint tells the client which ids
    match the typed name, alias, numeric id or product code; the client uses
    those ids only as a temporary TomSelect search token, so no code is
    returned by the search response itself.
    """
    query = (request.args.get("q") or "").strip()
    if not query:
        return jsonify({"ids": []})

    brand = (request.args.get("brand") or "").strip()
    category = (request.args.get("category") or "").strip()
    include_inactive = request.args.get("include_inactive") == "1"

    if include_inactive:
        clauses, params = ["p.merged_into IS NULL"], []
    else:
        clauses, params = catalog.active_scope("p")
    if brand:
        clauses.append("p.brand = ?")
        params.append(brand)
    if category:
        clauses.append("p.category = ?")
        params.append(category)

    condition = catalog.name_or_alias_condition("p", query, params)
    if condition:
        clauses.append(condition)

    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT p.id FROM products p WHERE " + " AND ".join(clauses)
            + " ORDER BY p.name LIMIT 200;",
            params,
        ).fetchall()
        return jsonify({"ids": [row["id"] for row in rows]})
    finally:
        conn.close()


def _offer_form_settings(cur, selected_contact_id=None):
    """Everything the offer form needs from the DB/global settings.

    ONE source for the GET render and for the two re-renders after a failed
    save (mandatory-field errors, duplicate offer name). Both re-renders used
    to hand the template only a subset: the duplicate branch never bound
    ``current_language`` (UnboundLocalError -> HTTP 500) and did not pass
    ``presets_by_cat``/``mandatory_fields``, so a duplicate offer name
    answered 500 instead of explaining the problem.

    Returns a dict of template variables plus ``defaults`` (preset contents
    marked is_default, consumed by the new-offer defaults).
    """

    def _setting(key, fallback):
        cur.execute("SELECT value FROM global_settings WHERE key = ?;", (key,))
        row = cur.fetchone()
        return row["value"] if row else fallback

    cur.execute("SELECT * FROM text_presets ORDER BY name ASC;")
    presets_by_cat = {'delivery': [], 'payment': [], 'note': [], 'extra': []}
    defaults = {}
    for p in cur.fetchall():
        if p['category'] in presets_by_cat:
            presets_by_cat[p['category']].append(p)
        if p['is_default']:
            defaults[p['category']] = p['content']

    return dict(
        presets_by_cat=presets_by_cat,
        defaults=defaults,
        email_offer_subject=_setting("email_offer_subject", "Ponuda br. {offer_number}"),
        email_offer_body=_setting(
            "email_offer_body",
            "Postovani,\n\nU prilogu vam saljemo ponudu br. {offer_number}.\n\nSrdacan pozdrav,\nVas Tim"),
        current_language=_setting("language", "en"),
        default_vat_percent=float(_setting("default_vat_percent", 20.0)),
        default_validity_days=int(_setting("default_validity_days", 10)),
        default_country=_setting("default_country", "Srbija"),
        auto_offer_numbering=_setting("auto_offer_numbering", "false") == "true",
        mandatory_fields=get_mandatory_fields(),
        responsible_required=fetch_offer_responsible_required(cur),
        responsible_choices=contact_service.offer_responsible_choices(
            recent_first=True),
        countries=get_country_list(),
        party_choices=_directory_party_choices(selected_contact_id),
    )


@bp.route("/offers")
def list_offers():
    # Check if we should clear filters
    if request.args.get("clear"):
        session.pop("offers_filter_search", None)
        session.pop("offers_filter_date_from", None)
        session.pop("offers_filter_date_to", None)
        session.pop("offers_filter_item", None)
        session.pop("offers_filter_view", None)
        session.pop("offers_filter_country", None)
        return redirect(url_for("offer.list_offers"))

    # Load from request or fallback to session
    view = request.args.get("view")
    if view is None:
        view = session.get("offers_filter_view", "offers")
    else:
        session["offers_filter_view"] = view
    search_term = request.args.get("search")
    if search_term is None:
        search_term = session.get("offers_filter_search", "")
    else:
        session["offers_filter_search"] = search_term

    page = request.args.get("page", 1, type=int)

    date_from = request.args.get("date_from")
    if date_from is None:
        date_from = session.get("offers_filter_date_from", "")
    else:
        session["offers_filter_date_from"] = date_from

    date_to = request.args.get("date_to")
    if date_to is None:
        date_to = session.get("offers_filter_date_to", "")
    else:
        session["offers_filter_date_to"] = date_to

    item_filter = request.args.get("item")
    if item_filter is None:
        item_filter = session.get("offers_filter_item", "")
    else:
        session["offers_filter_item"] = item_filter

    country_filter = request.args.get("country")
    if country_filter is None:
        country_filter = session.get("offers_filter_country", "")
    else:
        session["offers_filter_country"] = country_filter

    conn = get_db()
    cur = conn.cursor()
    
    # Fetch default items per page
    cur.execute("SELECT value FROM global_settings WHERE key = 'default_items_per_page';")
    row = cur.fetchone()
    items_per_page = int(row["value"]) if row else 25
    offset = (page - 1) * items_per_page

    # Fetch all countries for the dropdown dynamically
    countries = get_country_list()

    # Fetch all products for the dropdown
    # The offer-list item filter is historical: inactive articles stay
    # filterable, but a merged-away source is not a separate catalogue item.
    cur.execute("""
        SELECT id, name, brand, category, product_code
        FROM products
        WHERE merged_into IS NULL
        ORDER BY name;
    """)
    products = cur.fetchall()

        # Build query with optional item filter
    if item_filter:
        # Join with offer_items to filter by product
        count_query = """
            SELECT COUNT(DISTINCT o.id) AS total_count
            FROM offers o
            INNER JOIN offer_items oi ON o.id = oi.offer_id
        """
        query = """
            SELECT DISTINCT o.*,
                (SELECT c.display_name FROM contacts c
                 WHERE c.id = o.responsible_contact_id) AS responsible_name
            FROM offers o
            INNER JOIN offer_items oi ON o.id = oi.offer_id
        """
        params = []
        clauses = []
        
        # Add item filter
        clauses.append("oi.product_id = ?")
        params.append(item_filter)

        # The Offers/Templates toggle applies here too: it used to be
        # ignored whenever an item filter was active, so the templates tab
        # listed ordinary offers (and vice versa).
        clauses.append("o.is_template = ?")
        params.append(1 if view == "templates" else 0)

        if search_term:
            clauses.append("(o.client_name LIKE ? OR o.offer_number LIKE ?)")
            pattern = f"%{search_term}%"
            params.extend([pattern, pattern])

        if date_from:
            clauses.append("o.date >= ?")
            params.append(date_from)

        if date_to:
            clauses.append("o.date <= ?")
            params.append(date_to)

        if country_filter:
            clauses.append("o.country = ?")
            params.append(country_filter)

        if clauses:
            where_stmt = " WHERE " + " AND ".join(clauses)
            count_query += where_stmt
            query += where_stmt

        query += " ORDER BY o.date DESC, o.id DESC"
        query += f" LIMIT {items_per_page} OFFSET {offset};"
    else:
        # No item filter, use simple query
        count_query = """
            SELECT COUNT(*) AS total_count
            FROM offers
        """
        query = """
            SELECT offers.*,
                (SELECT c.display_name FROM contacts c
                 WHERE c.id = offers.responsible_contact_id) AS responsible_name
            FROM offers
        """
        params = []
        clauses = []

        if view == "templates":
            clauses.append("is_template = 1")
        else:
            clauses.append("is_template = 0")

        if search_term:
            clauses.append("(client_name LIKE ? OR offer_number LIKE ?)")
            pattern = f"%{search_term}%"
            params.extend([pattern, pattern])

        if date_from:
            clauses.append("date >= ?")
            params.append(date_from)

        if date_to:
            clauses.append("date <= ?")
            params.append(date_to)

        if country_filter:
            clauses.append("country = ?")
            params.append(country_filter)

        if clauses:
            where_stmt = " WHERE " + " AND ".join(clauses)
            count_query += where_stmt
            query += where_stmt

        query += " ORDER BY date DESC, id DESC"
        query += f" LIMIT {items_per_page} OFFSET {offset};"

    # Execute count
    cur.execute(count_query, params)
    total_count = cur.fetchone()["total_count"]
    
    import math
    total_pages = math.ceil(total_count / items_per_page) if total_count > 0 else 1

    cur.execute(query, params)
    offers = cur.fetchall()

    cur.execute("SELECT value FROM global_settings WHERE key = 'language';")
    row = cur.fetchone()
    current_language = row["value"] if row else "en"

    conn.close()

    return render_template(
        "offer/offers.html",
        offers=offers,
        search_term=search_term,
        date_from=date_from,
        date_to=date_to,
        item_filter=item_filter,
        country_filter=country_filter,
        products=products,
        countries=countries,
        current_view=view,
        current_language=current_language,
        current_page=page,
        total_pages=total_pages,
        total_count=total_count
    )


@bp.route("/offers/new", methods=["GET", "POST"])
def new_offer():
    # Directory party context (?contact_id=... from the directory's
    # "Nova ponuda" action). Master data PRE-FILLS the client fields only;
    # the saved row keeps the issuance-time snapshot.
    prefill = {}
    prefill_contact_id = request.values.get("contact_id", type=int)
    selected_contact_id = None
    if prefill_contact_id:
        contact = contact_service.get_contact(prefill_contact_id)
        if contact is not None:
            prefill = _contact_prefill(contact)
            selected_contact_id = prefill_contact_id

    if request.method == "POST":
        date_str = request.form.get("date") or date.today().isoformat()
        offer_number = (request.form.get("offer_number") or "").strip()

        client_name = (request.form.get("client_name") or "").strip()
        client_address = (request.form.get("client_address") or "").strip()
        client_email = (request.form.get("client_email") or "").strip()
        client_phone = (request.form.get("client_phone") or "").strip()
        client_pib = (request.form.get("client_pib") or "").strip()
        client_mb = (request.form.get("client_mb") or "").strip()
        country = (request.form.get("country") or "").strip()
        # P5-unification: link to the directory party (NULL = free-typed
        # musterija; the saved row keeps the snapshot the user confirmed).
        contact_id = request.form.get("contact_id", type=int) or None
        if contact_id and contact_service.get_contact(contact_id) is None:
            # A stale/deleted ?contact_id= must not burn an automatic offer
            # number via a foreign-key 500. Fall back to an unlinked offer.
            contact_id = None
        responsible_contact_id = (
            request.form.get("responsible_contact_id", type=int) or None)

        currency = (request.form.get("currency") or "EUR").strip()
        exchange_rate = float(request.form.get("exchange_rate") or 0)

        discount_percent_input = float(request.form.get("discount_percent") or 0)
        special_discount_percent_input = float(request.form.get("special_discount_percent") or 0)
        third_discount_percent_input = float(request.form.get("third_discount_percent") or 0)
        vat_percent_input = float(request.form.get("vat_percent") or 20)

        discount_percent = discount_percent_input / 100.0 if discount_percent_input else 0.0
        special_discount_percent = special_discount_percent_input / 100.0 if special_discount_percent_input else 0.0
        third_discount_percent = third_discount_percent_input / 100.0 if third_discount_percent_input else 0.0
        vat_percent = vat_percent_input / 100.0 if vat_percent_input else 0.0

        payment_terms = (request.form.get("payment_terms") or "").strip()
        delivery_terms = (request.form.get("delivery_terms") or "").strip()
        validity_days = int(request.form.get("validity_days") or 10)
        notes = (request.form.get("notes") or "").strip()
        napomena = (request.form.get("napomena") or "").strip()
        is_template = 1 if request.form.get("is_template") else 0

        # Server-side validation. The offer name lives in offers.offer_number
        # and the form marks it `required`, but the background header save
        # (fetch) and an empty duplicate both bypass HTML validation, and an
        # empty name must never be written (the list then falls back to the
        # numeric id -- user report 2026-11-04).
        conn = get_db()
        cur = conn.cursor()
        auto_numbering = auto_offer_numbering_enabled(cur)
        mandatory = get_mandatory_fields()
        errors = []
        if not auto_numbering and not offer_number:
            errors.append("Offer name is required.")
        if mandatory.get('req_client_address') and not client_address:
            errors.append("Address is required.")
        if mandatory.get('req_client_email') and not client_email:
            errors.append("Email is required.")
        if mandatory.get('req_client_phone') and not client_phone:
            errors.append("Phone is required.")
        if mandatory.get('req_client_pib') and not client_pib:
            errors.append("PIB is required.")
        if mandatory.get('req_client_mb') and not client_mb:
            errors.append("MB is required.")
        if responsible_contact_id:
            responsible_error = _responsible_contact_error(
                cur, responsible_contact_id)
            if responsible_error:
                errors.append(responsible_error)
        if (fetch_offer_responsible_required(cur) and not is_template
                and not responsible_contact_id):
            errors.append("Zaduženi za ponudu je obavezan.")

        # Values that must survive a failed save (validation error or a
        # duplicate name). Deliberately NO "id": this is not a saved offer,
        # so the template's edit-only blocks (items, PDF link, reorder URL)
        # are guarded with `offer and offer.id`.
        preserved_offer = {
            "offer_number": offer_number,
            "date": date_str,
            "client_name": client_name,
            "client_address": client_address,
            "client_email": client_email,
            "client_phone": client_phone,
            "client_pib": client_pib,
            "client_mb": client_mb,
            "currency": currency,
            "exchange_rate": exchange_rate,
            "discount_percent": discount_percent_input / 100.0 if discount_percent_input else None,
            "special_discount_percent": special_discount_percent_input / 100.0 if special_discount_percent_input else None,
            "third_discount_percent": third_discount_percent_input / 100.0 if third_discount_percent_input else None,
            "vat_percent": vat_percent_input / 100.0 if vat_percent_input else None,
            "payment_terms": payment_terms,
            "delivery_terms": delivery_terms,
            "validity_days": validity_days,
            "notes": notes,
            "napomena": napomena,
            "country": country,
            "is_template": is_template,
            "responsible_contact_id": responsible_contact_id,
        }

        if errors:
            form_ctx = _offer_form_settings(cur, selected_contact_id=contact_id)
            conn.close()
            return render_template("offer/offer_form.html", offer=preserved_offer,
                                   today=date.today().isoformat(),
                                   error=" ".join(errors),
                                   selected_contact_id=contact_id,
                                   prefill={},
                                   **form_ctx)

        if auto_numbering:
            # The number is server-owned: ignore any submitted value and use
            # the offer date from this create (it is frozen afterwards).
            offer_number = generate_offer_number(date_str)
        else:
            # Validate duplicates if not allowed
            cur.execute("SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';")
            row_dup = cur.fetchone()
            allow_dup = row_dup["value"] == "true" if row_dup else False

            if not allow_dup:
                cur.execute("SELECT id FROM offers WHERE offer_number = ?;", (offer_number,))
                if cur.fetchone():
                    # Same context as any other form render: the duplicate
                    # branch used to reference current_language before it was
                    # bound and to omit presets_by_cat/mandatory_fields, which
                    # made this path answer HTTP 500 instead of explaining why
                    # the save did not happen.
                    form_ctx = _offer_form_settings(
                        cur, selected_contact_id=contact_id)
                    conn.close()
                    return render_template("offer/offer_form.html", offer=preserved_offer,
                                           today=date.today().isoformat(),
                                           error="Offer name already exists. Duplicate offer names are disabled in Admin -> Settings.",
                                           selected_contact_id=contact_id,
                                           prefill={},
                                           **form_ctx)

        cur.execute("""
            INSERT INTO offers (
                offer_number, date,
                client_name, client_address, client_email, client_phone, client_pib, client_mb,
                currency, exchange_rate,
                discount_percent, special_discount_percent, third_discount_percent, vat_percent,
                total_net, total_discount, total_net_after_discount,
                total_special_discount, total_net_after_special_discount,
                total_third_discount, total_net_after_third_discount,
                total_vat, total_gross,
                payment_terms, delivery_terms, validity_days, notes, napomena, is_template, country,
                contact_id, responsible_contact_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, 0, 0, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            offer_number, date_str,
            client_name, client_address, client_email, client_phone, client_pib, client_mb,
            currency, exchange_rate,
            discount_percent, special_discount_percent, third_discount_percent, vat_percent,
            payment_terms, delivery_terms, validity_days, notes, napomena, is_template, country,
            contact_id, responsible_contact_id
        ))
        offer_id = cur.lastrowid
        conn.commit()
        conn.close()

        return redirect(url_for("offer.edit_offer", offer_id=offer_id,
                                saved=1))

    # GET
    conn = get_db()
    cur = conn.cursor()
    form_ctx = _offer_form_settings(cur, selected_contact_id=selected_contact_id)
    defaults = form_ctx.pop("defaults")
    conn.close()

    # These are the default values if no preset is set to default
    return render_template("offer/offer_form.html",
                           offer=None,
                           today=date.today().isoformat(),
                           default_delivery=defaults.get('delivery', ''),
                           default_napomena=defaults.get('note', ''),
                           default_extra=defaults.get('extra', ''),
                           default_payment=defaults.get('payment', ''),
                           selected_contact_id=selected_contact_id,
                           prefill=prefill,
                           **form_ctx)



@bp.route("/offers/<int:offer_id>/edit", methods=["GET", "POST"])
def edit_offer(offer_id):
    conn = get_db()
    cur = conn.cursor()

    new_prod_id = None
    # Load offer
    cur.execute("SELECT * FROM offers WHERE id = ?;", (offer_id,))
    offer = cur.fetchone()
    if offer is None:
        conn.close()
        return "Offer not found", 404

    # Check if we should clear item filters
    if request.args.get("clear"):
        session.pop("offer_edit_filter_brand", None)
        session.pop("offer_edit_filter_category", None)
        session.pop("offer_edit_filter_search", None)
        return redirect(url_for("offer.edit_offer", offer_id=offer_id))

    if request.method == "POST":
        action = request.form.get("action")
        # Any non-header action on an old offer must not bypass the
        # mandatory owner: the header is the only place the owner can be
        # chosen, so an unassigned offer is rejected until it is set.
        if (action != "update_header"
                and fetch_offer_responsible_required(cur)
                and not offer["is_template"]
                and not offer["responsible_contact_id"]):
            conn.close()
            session["error_message"] = (
                "Ova ponuda nema zaduženog. Izaberi zaduženog za ponudu.")
            return redirect(url_for(
                "offer.edit_offer", offer_id=offer_id))

        if action == "update_header":
            date_str = request.form.get("date") or date.today().isoformat()
            offer_number = (request.form.get("offer_number") or "").strip()
            auto_numbering = auto_offer_numbering_enabled(cur)
            if auto_numbering:
                # The number is frozen: editing the date (or posting a
                # different value) never renames an existing offer. A legacy
                # blank number is filled in once, after validation passes.
                offer_number = (offer["offer_number"] or "").strip()
            client_name = (request.form.get("client_name") or "").strip()
            client_address = (request.form.get("client_address") or "").strip()
            client_email = (request.form.get("client_email") or "").strip()
            client_phone = (request.form.get("client_phone") or "").strip()
            client_pib = (request.form.get("client_pib") or "").strip()
            client_mb = (request.form.get("client_mb") or "").strip()
            country = (request.form.get("country") or "").strip()

            currency = (request.form.get("currency") or "EUR").strip()
            exchange_rate = float(request.form.get("exchange_rate") or 0)

            discount_percent_input = float(request.form.get("discount_percent") or 0)
            special_discount_percent_input = float(request.form.get("special_discount_percent") or 0)
            third_discount_percent_input = float(request.form.get("third_discount_percent") or 0)
            vat_percent_input = float(request.form.get("vat_percent") or 20)

            discount_percent = discount_percent_input / 100.0 if discount_percent_input else 0.0
            special_discount_percent = special_discount_percent_input / 100.0 if special_discount_percent_input else 0.0
            third_discount_percent = third_discount_percent_input / 100.0 if third_discount_percent_input else 0.0
            vat_percent = vat_percent_input / 100.0 if vat_percent_input else 0.0

            payment_terms = (request.form.get("payment_terms") or "").strip()
            delivery_terms = (request.form.get("delivery_terms") or "").strip()
            validity_days = int(request.form.get("validity_days") or 10)
            notes = (request.form.get("notes") or "").strip()
            napomena = (request.form.get("napomena") or "").strip()
            is_template = 1 if request.form.get("is_template") else 0

            new_contact_id = request.form.get("contact_id", type=int) or None
            if "responsible_contact_id" in request.form:
                new_responsible_id = (
                    request.form.get("responsible_contact_id", type=int)
                    or None)
            else:
                # Preserve an existing assignment when the field is absent
                # from the submitted form (legacy clients / partial posts).
                new_responsible_id = offer["responsible_contact_id"]

            # Validate mandatory fields (and the offer name, which the form
            # marks required but the background fetch-save bypasses).
            mandatory = get_mandatory_fields()
            errors = []
            if not auto_numbering and not offer_number:
                errors.append("Offer name is required.")
            if mandatory.get('req_client_address') and not client_address:
                errors.append("Address is required.")
            if mandatory.get('req_client_email') and not client_email:
                errors.append("Email is required.")
            if mandatory.get('req_client_phone') and not client_phone:
                errors.append("Phone is required.")
            if mandatory.get('req_client_pib') and not client_pib:
                errors.append("PIB is required.")
            if mandatory.get('req_client_mb') and not client_mb:
                errors.append("MB is required.")
            if new_responsible_id:
                responsible_error = _responsible_contact_error(
                    cur, new_responsible_id, offer["responsible_contact_id"])
                if responsible_error:
                    errors.append(responsible_error)
            if (fetch_offer_responsible_required(cur) and not is_template
                    and not new_responsible_id):
                errors.append("Zaduženi za ponudu je obavezan.")

            if errors:
                message = " ".join(errors)
                if _is_ajax_header_save():
                    # The form's background save must SEE the rejection:
                    # otherwise fetch follows the redirect, gets 200 and the
                    # JS goes on to submit the next form with the name
                    # silently unsaved.
                    conn.close()
                    return jsonify({"ok": False, "error": message}), 409
                conn.close()
                session["error_message"] = message
                return redirect(url_for("offer.edit_offer", offer_id=offer_id))

            if auto_numbering:
                if not offer_number:
                    offer_number = generate_offer_number(date_str)
            else:
                # Validate duplicates if not allowed
                cur.execute("SELECT value FROM global_settings WHERE key = 'allow_duplicate_names';")
                row_dup = cur.fetchone()
                allow_dup = row_dup["value"] == "true" if row_dup else False

                if not allow_dup:
                    cur.execute("SELECT id FROM offers WHERE offer_number = ? AND id != ?;", (offer_number, offer_id))
                    if cur.fetchone():
                        message = "Offer name already exists. Duplicate offer names are disabled in Admin -> Settings."
                        if _is_ajax_header_save():
                            conn.close()
                            return jsonify({"ok": False, "error": message}), 409
                        conn.close()
                        # For edit, we must use session to persist error across redirect
                        session["error_message"] = message
                        return redirect(url_for("offer.edit_offer", offer_id=offer_id))

            cur.execute("""
                UPDATE offers
                SET offer_number = ?, date = ?,
                    client_name = ?, client_address = ?, client_email = ?, client_phone = ?, client_pib = ?, client_mb = ?,
                    currency = ?, exchange_rate = ?,
                    discount_percent = ?, special_discount_percent = ?, third_discount_percent = ?, vat_percent = ?,
                    payment_terms = ?, delivery_terms = ?, validity_days = ?, notes = ?, napomena = ?, is_template = ?, country = ?,
                    responsible_contact_id = ?
                WHERE id = ?;
            """, (
                offer_number, date_str,
                client_name, client_address, client_email, client_phone, client_pib, client_mb,
                currency, exchange_rate,
                discount_percent, special_discount_percent, third_discount_percent, vat_percent,
                payment_terms, delivery_terms, validity_days, notes, napomena, is_template, country,
                new_responsible_id,
                offer_id
            ))
            conn.commit()
            # recalc with new discount/vat
            recalc_totals(offer_id)

            # Directory party link (P5-unification): pure link update --
            # the snapshot fields above stay what the user confirmed.
            if new_contact_id != offer["contact_id"]:
                conn2 = _get_db()
                conn2.execute(
                    "UPDATE offers SET contact_id = ? WHERE id = ?;",
                    (new_contact_id, offer_id))
                conn2.commit()
                conn2.close()

            if _is_ajax_header_save():
                # Background save finished: the JS now submits the form the
                # user actually clicked (add item / delete / filter).
                conn.close()
                return jsonify({"ok": True})

        elif action == "add_item":
            product_id = request.form.get("product_id")
            quantity = float(request.form.get("quantity") or 1)
            unit_price_input = request.form.get("unit_price")

            # Lookup product info. A new offer line may only use an active,
            # non-merged article; existing lines keep their snapshots.
            prod_row = None
            if product_id:
                cur.execute(
                    "SELECT * FROM products WHERE id = ? AND status = ? "
                    "AND merged_into IS NULL;",
                    (product_id, PRODUCT_STATUS_ACTIVE),
                )
                prod_row = cur.fetchone()
                if prod_row is None:
                    conn.close()
                    return "Artikal nije aktivan i ne može se dodati u novu stavku ponude.", 400

            item_name = (request.form.get("item_name") or "").strip()
            item_description = (request.form.get("item_description") or "").strip()
            item_photo_path = None

            if not product_id and not item_name:
                conn.close()
                session["error_message"] = (
                    "Izaberi proizvod ili unesi naziv slobodne stavke.")
                return redirect(url_for(
                    "offer.edit_offer", offer_id=offer_id))

            if prod_row:
                if not item_name:
                    item_name = prod_row["name"]
                if not item_description:
                    item_description = prod_row["description"] or ""
                item_photo_path = prod_row["photo_path"] or None

                # If unit price is not manually entered, use latest final price
                if not unit_price_input:
                    cur.execute("""
                        SELECT final_price
                        FROM prices
                        WHERE product_id = ?
                          AND date <= local_today()
                        ORDER BY date DESC, id DESC
                        LIMIT 1;
                    """, (product_id,))
                    pr = cur.fetchone()
                    if pr and pr["final_price"] is not None:
                        unit_price = float(pr["final_price"])
                    else:
                        unit_price = 0.0
                else:
                    unit_price = float(unit_price_input or 0)
            else:
                # No product selected – free text line
                unit_price = float(unit_price_input or 0)

            discount_percent_input = float(request.form.get("discount_percent") or 0)
            discount_percent = discount_percent_input / 100.0 if discount_percent_input else 0.0

            # MAX+1 appends after the largest historical ordinal; closing the
            # gaps keeps the displayed "BR." 1..n (see offer_service).
            _append_offer_item(
                cur, offer_id, product_id, item_name, item_description,
                item_photo_path, quantity, unit_price, discount_percent)
            conn.commit()

            # totals in DB
            recalc_totals(offer_id)

            # IMPORTANT: redirect to GET so we reload fresh offer + items
            conn.close()
            return redirect(url_for("offer.edit_offer", offer_id=offer_id,
                                    saved=1))

        elif action == "create_temp_product":
            # Quick-create a minimal product with TEMP brand/category
            new_name = (request.form.get("new_product_name") or "").strip()
            new_desc = (request.form.get("new_product_desc") or "").strip()

            new_prod_id = None
            if not new_name:
                conn.close()
                session["error_message"] = "Naziv novog proizvoda je obavezan."
                return redirect(url_for("offer.edit_offer", offer_id=offer_id))

            # Check if product with same name already exists (case-insensitive)
            cur.execute("""
                SELECT id
                FROM products
                WHERE name = ? COLLATE NOCASE;
            """, (new_name,))
            existing = cur.fetchone()

            if existing:
                new_prod_id = existing["id"]
            else:
                cur.execute("""
                    INSERT INTO products (name, brand, category, description,
                                          item_type, tracking_regime)
                    VALUES (?, ?, ?, ?, 'proizvod', ?);
                """, (new_name, "TEMP", "TEMP", new_desc,
                      TRACKING_BY_ITEM_TYPE["proizvod"]))
                new_prod_id = cur.lastrowid

            # "Kreiraj i dodaj" also appends the product to THIS offer. The
            # quantity/price/discount come from the add-item form above (the
            # temp form carries hidden copies); a blank price falls back to
            # the product's latest price, or 0 for a brand-new TEMP product.
            cur.execute("SELECT * FROM products WHERE id = ?;", (new_prod_id,))
            new_product = cur.fetchone()
            quantity = float(request.form.get("quantity") or 1)
            unit_price_input = (request.form.get("unit_price") or "").strip()
            if unit_price_input:
                unit_price = float(unit_price_input)
            else:
                cur.execute("""
                    SELECT final_price
                    FROM prices
                    WHERE product_id = ?
                      AND date <= local_today()
                    ORDER BY date DESC, id DESC
                    LIMIT 1;
                """, (new_prod_id,))
                pr = cur.fetchone()
                unit_price = float(pr["final_price"]) if pr and pr["final_price"] is not None else 0.0
            discount_percent_input = float(request.form.get("discount_percent") or 0)
            discount_percent = discount_percent_input / 100.0 if discount_percent_input else 0.0

            _append_offer_item(
                cur, offer_id, new_prod_id, new_product["name"],
                new_product["description"] or "", new_product["photo_path"],
                quantity, unit_price, discount_percent)
            conn.commit()
            recalc_totals(offer_id)
            conn.close()
            return redirect(url_for("offer.edit_offer", offer_id=offer_id,
                                    saved=1))

        elif action == "delete_item":
            item_id = int(request.form.get("item_id"))
            cur.execute("DELETE FROM offer_items WHERE id = ? AND offer_id = ?;", (item_id, offer_id))
            renumber_offer_items(cur, offer_id)
            conn.commit()
            recalc_totals(offer_id)

            conn.close()
            return redirect(url_for("offer.edit_offer", offer_id=offer_id))

        # Redirect so that GET can preselect this product in the dropdown
        if new_prod_id:
            return redirect(url_for("offer.edit_offer",
                                    offer_id=offer_id,
                                    product_id=new_prod_id))
        else:
            return redirect(url_for("offer.edit_offer", offer_id=offer_id))

    # GET or after POST: load items
    cur.execute("""
        SELECT *
        FROM offer_items
        WHERE offer_id = ?
        ORDER BY line_order, id;
    """, (offer_id,))
    items = cur.fetchall()

    # --- Product filters for dropdown (brand, category, search name) ---
    # Load from request or fallback to session
    brand_filter = request.args.get("brand")
    if brand_filter is None:
        brand_filter = session.get("offer_edit_filter_brand", "")
    else:
        session["offer_edit_filter_brand"] = brand_filter

    category_filter = request.args.get("category")
    if category_filter is None:
        category_filter = session.get("offer_edit_filter_category", "")
    else:
        session["offer_edit_filter_category"] = category_filter

    search_term = request.args.get("search")
    if search_term is None:
        search_term = session.get("offer_edit_filter_search", "")
    else:
        session["offer_edit_filter_search"] = search_term

    # which product should be pre-selected in dropdown (after quick-add)
    selected_product_id = request.args.get("product_id")

    scope_clauses, scope_params = catalog.active_scope("p")
    brand_options, category_options, brand_filter, category_filter = (
        catalog.brand_category_filter_options(
            cur, brand_filter, category_filter,
            scope_clauses=scope_clauses, scope_params=scope_params))
    session["offer_edit_filter_brand"] = brand_filter
    session["offer_edit_filter_category"] = category_filter

    # Build products query with optional filters (and latest price)
    query = """
        SELECT
            p.id,
            p.name,
            p.brand,
            p.category,
            p.description,
            p.product_code,
            (
                SELECT pr.final_price
                FROM prices pr
                WHERE pr.product_id = p.id
                  AND pr.date <= local_today()
                ORDER BY pr.date DESC, pr.id DESC
                LIMIT 1
            ) AS latest_price,
            (
                SELECT pr.date
                FROM prices pr
                WHERE pr.product_id = p.id
                  AND pr.date <= local_today()
                ORDER BY pr.date DESC, pr.id DESC
                LIMIT 1
            ) AS latest_price_date
        FROM products p
    """
    clauses, params = list(scope_clauses), list(scope_params)

    if brand_filter:
        clauses.append("p.brand = ?")
        params.append(brand_filter)

    if category_filter:
        clauses.append("p.category = ?")
        params.append(category_filter)

    if search_term:
        condition = catalog.name_or_alias_condition("p", search_term, params)
        if condition:
            clauses.append(condition)

    query += " WHERE " + " AND ".join(clauses)

    query += " ORDER BY p.name;"

    cur.execute(query, params)
    products = cur.fetchall()
    stale_settings = price_settings_service.get_settings(conn)
    products = [dict(row) for row in products]
    for product in products:
        product["price_is_stale"] = price_settings_service.is_stale_price(
            product.get("latest_price_date"), stale_settings)


    # Fetch presets for dropdowns
    cur.execute("SELECT * FROM text_presets ORDER BY name ASC;")
    all_presets = cur.fetchall()
    presets_by_cat = {
        'delivery': [], 'payment': [], 'note': [], 'extra': [],
    }
    for p in all_presets:
        if p['category'] in presets_by_cat:
            presets_by_cat[p['category']].append(p)

    # Fetch email templates
    cur.execute("SELECT value FROM global_settings WHERE key = 'email_offer_subject';")
    row = cur.fetchone()
    email_offer_subject = row["value"] if row else "Ponuda br. {offer_number}"

    cur.execute("SELECT value FROM global_settings WHERE key = 'email_offer_body';")
    row = cur.fetchone()
    email_offer_body = row["value"] if row else "Postovani,\n\nU prilogu vam saljemo ponudu br. {offer_number}.\n\nSrdacan pozdrav,\nVas Tim"

    cur.execute("SELECT value FROM global_settings WHERE key = 'language';")
    row = cur.fetchone()
    current_language = row["value"] if row else "en"

    cur.execute("SELECT value FROM global_settings WHERE key = 'auto_offer_numbering';")
    row = cur.fetchone()
    auto_offer_numbering = row["value"] == "true" if row else False

    responsible_required = fetch_offer_responsible_required(cur)
    responsible_choices = contact_service.offer_responsible_choices(
        include_contact_id=offer["responsible_contact_id"],
        recent_first=True)

    conn.close()

    # "Dodaj novu musteriju" returns here with ?contact_id=<new>. Preselect
    # the new contact and show its snapshot data, so saving the header links
    # it. (Previously only the new-offer route consumed this parameter.)
    selected_contact_id = offer["contact_id"]
    returned_contact_id = request.args.get("contact_id", type=int)
    if returned_contact_id:
        contact = contact_service.get_contact(returned_contact_id)
        if contact is not None:
            returned_prefill = _contact_prefill(contact)
            selected_contact_id = returned_contact_id
            offer = dict(offer)
            offer.update(returned_prefill)

    return render_template(
        "offer/offer_form.html",
        offer=offer,
        items=items,
        products=products,
        brand_options=brand_options,
        category_options=category_options,
        brand_filter=brand_filter,
        category_filter=category_filter,
        search_term=search_term,
        selected_product_id=selected_product_id,
        today=date.today().isoformat(),
        new_prod_id=new_prod_id,
        presets_by_cat=presets_by_cat,
        mandatory_fields=get_mandatory_fields(),
        email_offer_subject=email_offer_subject,
        email_offer_body=email_offer_body,
        countries=get_country_list(),
        current_language=current_language,
        auto_offer_numbering=auto_offer_numbering,
        responsible_required=responsible_required,
        responsible_choices=responsible_choices,
        party_choices=_directory_party_choices(selected_contact_id),
        selected_contact_id=selected_contact_id,
        prefill={}
    )


@bp.route("/offers/<int:offer_id>/view")
def view_offer(offer_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM offers WHERE id = ?;", (offer_id,))
    offer = cur.fetchone()
    if offer is None:
        conn.close()
        return "Offer not found", 404

    cur.execute("""
        SELECT *
        FROM offer_items
        WHERE offer_id = ?
        ORDER BY line_order, id;
    """, (offer_id,))
    items = cur.fetchall()

    cur.execute("SELECT value FROM global_settings WHERE key = 'language';")
    row = cur.fetchone()
    current_language = row["value"] if row else "en"

    responsible_name = None
    if offer["responsible_contact_id"]:
        cur.execute(
            "SELECT display_name FROM contacts WHERE id = ?;",
            (offer["responsible_contact_id"],))
        responsible_row = cur.fetchone()
        if responsible_row:
            responsible_name = responsible_row["display_name"]

    conn.close()
    return render_template(
        "offer/offer_view.html",
        offer=offer,
        items=items,
        responsible_name=responsible_name,
        countries=get_country_list(),
        current_language=current_language
    )


@bp.route("/offers/<int:offer_id>/totals-card")
def offer_totals_card(offer_id):
    """Rendered totals card, fetched by the offer form's auto-save so the
    sums refresh without a page reload."""
    conn = get_db()
    row = conn.execute("SELECT * FROM offers WHERE id = ?;", (offer_id,)).fetchone()
    conn.close()
    if row is None:
        return "Offer not found", 404
    return render_template("offer/_totals_card.html", offer=row)


@bp.route("/offers/<int:offer_id>/duplicate", methods=["POST"])
def duplicate_offer(offer_id):
    conn = get_db()
    cur = conn.cursor()

    # 1. Fetch original offer
    cur.execute("SELECT * FROM offers WHERE id = ?;", (offer_id,))
    offer = cur.fetchone()
    if not offer:
        conn.close()
        return "Offer not found", 404

    # 2. Insert new offer based on original
    # We set is_template=0 for the new offer. With automatic numbering the
    # copy gets today's next number; otherwise clear offer_number so the
    # user can set a new one. contact_id is carried over so the copy stays
    # linked to the same directory party as the original.
    today = date.today().isoformat()
    auto_numbering = auto_offer_numbering_enabled(cur)
    new_offer_number = generate_offer_number(today) if auto_numbering else ""

    cur.execute("""
        INSERT INTO offers (
            offer_number, date,
            client_name, client_address, client_email, client_phone, client_pib, client_mb,
            currency, exchange_rate,
            discount_percent, special_discount_percent, third_discount_percent, vat_percent,
            total_net, total_discount, total_net_after_discount,
            total_special_discount, total_net_after_special_discount,
            total_third_discount, total_net_after_third_discount,
            total_vat, total_gross,
            payment_terms, delivery_terms, validity_days, notes, napomena, contact_id, responsible_contact_id, is_template, country
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?);
    """, (
        new_offer_number, today,
        offer["client_name"], offer["client_address"], offer["client_email"], offer["client_phone"], offer["client_pib"], offer["client_mb"],
        offer["currency"], offer["exchange_rate"],
        offer["discount_percent"], offer["special_discount_percent"], offer["third_discount_percent"], offer["vat_percent"],
        offer["total_net"], offer["total_discount"], offer["total_net_after_discount"],
        offer["total_special_discount"], offer["total_net_after_special_discount"],
        offer["total_third_discount"], offer["total_net_after_third_discount"],
        offer["total_vat"], offer["total_gross"],
        offer["payment_terms"], offer["delivery_terms"], offer["validity_days"], offer["notes"], offer["napomena"], offer["contact_id"], offer["responsible_contact_id"], offer["country"]
    ))
    new_offer_id = cur.lastrowid

    # 3. Copy items. The copy gets its own contiguous 1..n ordinals: the
    # source line_order values may carry holes from older add/delete cycles
    # (the duplicate used to inherit them verbatim, so "BR." looked broken
    # again on every copy) or even repeat them.
    cur.execute(
        "SELECT * FROM offer_items WHERE offer_id = ? ORDER BY line_order, id;",
        (offer_id,))
    items = cur.fetchall()
    for position, item in enumerate(items, start=1):
        cur.execute("""
            INSERT INTO offer_items (
                offer_id, product_id, line_order,
                item_name, item_description, item_photo_path,
                quantity, unit_price, discount_percent, line_net
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            new_offer_id, item["product_id"], position,
            item["item_name"], item["item_description"], item["item_photo_path"],
            item["quantity"], item["unit_price"], item["discount_percent"], item["line_net"]
        ))

    conn.commit()
    conn.close()

    return redirect(url_for("offer.edit_offer", offer_id=new_offer_id))

@bp.route("/offers/<int:offer_id>/delete", methods=["POST"])
def delete_offer(offer_id):
    conn = get_db()
    cur = conn.cursor()

    # First delete items for this offer
    cur.execute("DELETE FROM offer_items WHERE offer_id = ?;", (offer_id,))

    # Then delete the offer itself
    cur.execute("DELETE FROM offers WHERE id = ?;", (offer_id,))

    conn.commit()
    conn.close()
    return redirect(url_for("offer.list_offers"))

@bp.route("/offers/<int:offer_id>/reorder", methods=["POST"])
def update_item_order(offer_id):
    """Persist the drag-and-drop order of an offer's items.

    The JS posts the ids of the rows it rendered. A stale page (an item was
    added or deleted in another tab) may post a partial list, and the old
    code wrote 1..k only for those ids -- the rows it did not know about kept
    their old ordinals, producing duplicates/gaps ("BR." broken). The posted
    ids now go first in their posted order and EVERY remaining item of the
    offer follows in its current order, so the result is always 1..n.
    """
    data = request.get_json(silent=True) or {}
    item_ids = data.get("item_ids", [])
    if not item_ids:
        return jsonify({"success": False, "message": "No item IDs provided"}), 400

    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT id FROM offer_items WHERE offer_id = ? ORDER BY line_order, id;",
            (offer_id,))
        existing = [row[0] for row in cur.fetchall()]
        wanted = []
        for raw in item_ids:
            try:
                item_id = int(raw)
            except (TypeError, ValueError):
                continue
            if item_id in existing and item_id not in wanted:
                wanted.append(item_id)
        ordered = wanted + [item_id for item_id in existing if item_id not in wanted]
        for position, item_id in enumerate(ordered, start=1):
            cur.execute("""
                UPDATE offer_items
                SET line_order = ?
                WHERE id = ? AND offer_id = ?;
            """, (position, item_id, offer_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "message": str(e)}), 500
    finally:
        conn.close()

    return jsonify({"success": True})
