"""Product routes: sync page, list, quick update, add, edit and delete."""

import math
import os
import re

from flask import flash, redirect, render_template, request, session, url_for

from qp_crm.shared.config import IMAGE_DIR
from qp_crm.shared.schema import (
    ITEM_TYPE_VALUES, PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP,
    TRACKING_BY_ITEM_TYPE,
)
from qp_crm.shared.utils import _, format_amount, get_current_language
from qp_crm.services import product_catalog_service as catalog
from qp_crm.services import category_service
from qp_crm.services import product_description_service as description_service
from qp_crm.services import pricing_defaults_service
from qp_crm.services import pricing_service
from qp_crm.services import price_settings_service
from qp_crm.services import promotion_service

from ..app import (
    bp,
    download_image_from_url,
    get_db,
    save_product_image,
)

TEMP_PRODUCT_SQL = (
    "(UPPER(TRIM(COALESCE(p.brand, ''))) = 'TEMP' OR "
    "UPPER(TRIM(COALESCE(p.category, ''))) = 'TEMP')"
)

# ---------- PRODUCT TRACKING HELPERS (P5-T5) ----------
# The products tracking columns are opt-in (schema P5-T1): a row created
# without any tracking field must land on the column default
# tracking_regime='untracked', exactly like the 254 legacy catalog rows.

def _optional_float(form_value):
    """Form value -> float, or None when empty/unparsable.

    Never raises: a garbage number clears the field instead of 500-ing the
    form. The Serbian decimal comma is accepted ('1,5').
    """
    text = (form_value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None

def _optional_text(form_value):
    """Form value -> stripped text, or None when empty."""
    return (form_value or "").strip() or None


def _image_used_outside_product(cur, filename, product_id):
    """True when another row (product or offer snapshot) uses this image."""
    if not filename:
        return False
    if cur.execute(
            "SELECT 1 FROM products WHERE photo_path = ? AND id <> ? LIMIT 1;",
            (filename, product_id)).fetchone():
        return True
    return cur.execute(
        "SELECT 1 FROM offer_items WHERE item_photo_path = ? LIMIT 1;",
        (filename,)).fetchone() is not None

def _tracking_for_item_type(item_type):
    """The stock tracking implied by what the catalog row IS.

    The form no longer has a regime selector (user request 2026-12-11):
    proizvod -> serialized, deo/dodatna_oprema -> qty, usluga/softver ->
    untracked. Editing the item type is also how a wrongly classified row is
    fixed.
    """
    return TRACKING_BY_ITEM_TYPE.get(item_type, "untracked")


# ---------- STRUCTURED PRODUCT DESCRIPTION (2026-12-15) ----------
# The description form manages structured fields; the generated Markdown stays
# in products.description for every existing consumer (offers, API, search).
# Rows with description_data IS NULL keep their old free-text description as
# "legacy" until the user explicitly converts them.

def _stored_description_data(product):
    if product is None:
        return None
    try:
        raw = product["description_data"]
    except (KeyError, IndexError, TypeError):
        raw = None
    return description_service.parse_stored_description_data(raw)


def _description_context(product, *, structured_override=None,
                         conversion_pending=False):
    if structured_override is not None:
        return {
            "structured_description":
                description_service.normalize_description_data(structured_override),
            "is_legacy_description": False,
            "legacy_description": "",
            "description_conversion_pending": conversion_pending,
        }
    stored = _stored_description_data(product)
    if stored is not None:
        return {
            "structured_description": stored,
            "is_legacy_description": False,
            "legacy_description": "",
            "description_conversion_pending": conversion_pending,
        }
    legacy = ""
    if product is not None:
        try:
            legacy = product["description"] or ""
        except (KeyError, IndexError, TypeError):
            legacy = ""
    if legacy.strip():
        return {
            "structured_description":
                description_service.empty_description_data(),
            "is_legacy_description": True,
            "legacy_description": legacy,
            "description_conversion_pending": False,
        }
    return {
        "structured_description":
            description_service.empty_description_data(),
        "is_legacy_description": False,
        "legacy_description": "",
        "description_conversion_pending": False,
    }


def _extra_urls_from_product(product):
    values = []
    for index in range(1, 4):
        try:
            values.append(product[f"extra_url_{index}"] or "")
        except (KeyError, IndexError, TypeError):
            values.append("")
    return values


def _render_product_form(product, categories, brand_options, **extra):
    structured_override = extra.pop("structured_override", None)
    conversion_pending = extra.pop("conversion_pending", False)
    conversion_unrecognized = extra.pop("conversion_unrecognized", False)
    legacy_source_description = extra.pop("legacy_source_description", None)
    extra_urls = extra.pop("extra_urls", None)
    if legacy_source_description is None:
        legacy_source_description = request.form.get("conversion_source") or None
    if request.form.get("conversion_unrecognized") == "1":
        conversion_unrecognized = True
    if legacy_source_description:
        conversion_pending = True
    if extra_urls is None:
        extra_urls = _extra_urls_from_product(product)
    context = _description_context(
        product,
        structured_override=structured_override,
        conversion_pending=conversion_pending,
    )
    return render_template(
        "pricing/product_form.html",
        categories=categories,
        brand_options=brand_options,
        product=product,
        extra_urls=extra_urls,
        legacy_source_description=legacy_source_description or "",
        conversion_unrecognized=conversion_unrecognized,
        **context,
        **extra,
    )


def _description_from_post(form, product, name):
    """Resolve the posted description into generated text + stored JSON.

    The new form always posts ``description_mode=structured``.  Direct
    posts that only carry the old ``description`` field stay legacy so API /
    import-style callers keep their old behaviour.
    """
    hint = (form.get("description_mode") or "").strip().lower()
    has_structured = description_service.form_has_structured_fields(form)
    current = _stored_description_data(product)

    if hint == "structured" or (hint != "legacy" and has_structured):
        structured = description_service.extract_description_form(form)
        return (
            description_service.build_description(name, structured),
            description_service.dump_description_data(structured),
        )
    if hint == "legacy" or "description" in form:
        raw = (form.get("description") or "") if "description" in form else ""
        if not raw and product is not None and "description" not in form:
            raw = product["description"] or ""
        return raw, None
    if current is not None:
        return (
            description_service.build_description(name, current),
            description_service.dump_description_data(current),
        )
    if product is not None:
        return product["description"] or "", None
    structured = description_service.empty_description_data()
    return (
        description_service.build_description(name, structured),
        description_service.dump_description_data(structured),
    )


# ---------- PRICE CALCULATION HELPERS ----------
# quick_update_save has always derived every price from the same coefficients
# and discount. The mass update below must use exactly that formula, so both
# paths share these helpers instead of keeping two copies that could drift.

PRICE_COEFFICIENT_FIELDS = (
    "import_percent",
    "margin_percent",
    "warranty_percent",
    "service_percent",
    "domestic_transport",
    "instalation",
    "traning",
    "other",
)

_PRICE_INSERT_SQL = """
    INSERT INTO prices (
        product_id, date,
        base_price, extras,
        import_percent, margin_percent,
        warranty_percent, service_percent,
        domestic_transport, instalation, traning, other,
        base_total, cost_total,
        calculated_price, final_price,
        profit_final
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
"""


def _coefficients_from_row(row):
    """The eight pricing coefficients of a price/default row, or zeros."""
    if row is None:
        return {field: 0.0 for field in PRICE_COEFFICIENT_FIELDS}
    return {field: row[field] or 0.0 for field in PRICE_COEFFICIENT_FIELDS}


def _pct_display(value):
    """Stored fraction -> percent shown in the UI, or None."""
    return None if value is None else round(float(value) * 100, 2)


def _compute_price_values(base_price, extras, coefficients):
    """All derived regular-price fields for one new prices row.

    The private sale action is a separate dated overlay; price history no
    longer carries a second (discount) price.
    """
    computed = pricing_service.calculate_price(
        base_price,
        extras,
        coefficients,
    )
    values = dict(coefficients)
    values.update({
        "base_price": base_price,
        "extras": extras,
        "base_total": computed["base_total"],
        "cost_total": computed["cost_total"],
        "calculated_price": computed["calculated_price"],
        "final_price": computed["final_price"],
        "profit_final": computed["profit_final"],
        "has_loss": computed["has_loss"],
        "loss_amount": computed["loss_amount"],
    })
    return values


def _insert_price_row(cur, product_id, date_str, values):
    cur.execute(_PRICE_INSERT_SQL, (
        product_id, date_str,
        values["base_price"], values["extras"],
        values["import_percent"], values["margin_percent"],
        values["warranty_percent"], values["service_percent"],
        values["domestic_transport"], values["instalation"],
        values["traning"], values["other"],
        values["base_total"], values["cost_total"],
        values["calculated_price"], values["final_price"],
        values["profit_final"],
    ))


def _product_filter_options(cur, brand_filter="", category_filter="",
                            include_inactive=True):
    """Cascading brand/category dropdowns for the product list / quick update.

    A selected brand limits the category choices to that brand's categories;
    a selected category limits the brand choices to that category's brands.
    The product list hides inactive rows by default, so their brands /
    categories must not appear as filter options unless "Prikaži neaktivne"
    is on (otherwise a brand/category can be selected and the list is empty).
    """
    scope_clauses = ["p.merged_into IS NULL"]
    if not include_inactive:
        scope_clauses.append("p.status <> 'neaktivan'")
    return catalog.brand_category_filter_options(
        cur, brand_filter, category_filter,
        scope_clauses=scope_clauses)


def _bulk_price_rows(conn, brand, category, search, stale_price=False):
    """Every product matching the current filters, with its latest price.

    The correlated subquery uses the same "latest" rule as the single-row
    save route (newest date, then id) so a preview and the applied result
    always start from the same stored purchase price.
    """
    query = """
        SELECT p.id AS product_id, p.name, p.brand, p.category,
               pr.id AS price_id,
               pr.base_price AS old_base_price,
               pr.extras AS old_extras,
               pr.import_percent, pr.margin_percent,
               pr.warranty_percent, pr.service_percent,
               pr.domestic_transport, pr.instalation, pr.traning, pr.other,
               pr.final_price AS old_final_price
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = (
              SELECT id FROM prices
              WHERE product_id = p.id
                AND date <= local_today()
              ORDER BY date DESC, id DESC
              LIMIT 1
          )
    """
    where_clauses = ["p.merged_into IS NULL"]
    params = []
    if brand:
        where_clauses.append("p.brand = ?")
        params.append(brand)
    if category:
        where_clauses.append("p.category = ?")
        params.append(category)
    if search:
        condition = catalog.name_or_alias_condition("p", search, params)
        if condition:
            where_clauses.append(condition)
    if stale_price:
        stale_settings = price_settings_service.get_settings(conn)
        condition, stale_params = price_settings_service.sql_condition(
            stale_settings, alias="pr")
        if condition:
            where_clauses.append(condition)
            params.extend(stale_params)
    query += " WHERE " + " AND ".join(where_clauses)
    query += " ORDER BY p.name, p.category;"

    cur = conn.cursor()
    cur.execute(query, params)
    return cur.fetchall()


def _bulk_candidates(conn, brand, category, search, percent,
                     stale_price=False, brand_params=None):
    """Rows the bulk percent can change, plus the rows it must skip."""
    candidates = []
    skipped = []
    for row in _bulk_price_rows(
            conn, brand, category, search, stale_price=stale_price):
        old_base = row["old_base_price"]
        if old_base is None or float(old_base) <= 0:
            skipped.append({
                "name": row["name"],
                "reason": "no_price",
            })
            continue
        old_base = float(old_base)
        if percent is None:
            new_base = old_base
        else:
            new_base = round(
                max(0.0, old_base * (1.0 + percent / 100.0)), 2)
        coefficients = _coefficients_from_row(row)
        if brand_params:
            coefficients.update(brand_params)
        values = _compute_price_values(
            new_base,
            float(row["old_extras"] or 0),
            coefficients,
        )
        if values["has_loss"]:
            skipped.append({
                "name": row["name"],
                "reason": "loss",
                "loss_amount": values["loss_amount"],
            })
            continue
        candidates.append((row, new_base, values))
    return candidates, skipped


def _bulk_percent(raw_percent, required=True):
    """Parse the bulk percentage, returning (value, English error key)."""
    text = (raw_percent or "").strip().replace(",", ".")
    if not text:
        if required:
            return None, "Enter a percentage."
        return None, None
    try:
        value = float(text)
    except ValueError:
        return None, "The percentage must be a number."
    if not math.isfinite(value):
        return None, "The percentage must be a finite number."
    if value == 0:
        return None, "The percentage must not be zero."
    if value < -100 or value > 10000:
        return None, "The percentage must be between -100 and 10000."
    return value, None


def _selected_brand_fields(source):
    """Brand-default fields ticked in the bulk form (query or POST data)."""
    return [
        field for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
        if (source.get(field) or "").strip().lower() in ("1", "on", "true", "yes")
    ]

# ---------- PRODUCTS ----------

@bp.route("/products/product_sync")
def product_sync():
    """Sajt <-> CRM product comparison/sync page (manual sync only).

    The page's JS calls /api/v1 same-origin; since the legacy global API
    key was removed, api_v1 authenticates those calls by the logged-in
    session (the user already passed require_module('pricing') to reach
    this page) -- no API key is embedded in the page anymore.
    """
    return render_template("pricing/product_sync.html")

@bp.route("/products")
def list_products():
    # Check if we should clear filters
    if request.args.get("clear"):
        session.pop("products_filter_brand", None)
        session.pop("products_filter_category", None)
        session.pop("products_filter_search", None)
        session.pop("products_filter_item_type", None)
        session.pop("products_filter_item_types", None)
        session.pop("products_filter_tracking", None)
        session.pop("products_filter_no_cost", None)
        session.pop("products_filter_show_inactive", None)
        session.pop("products_filter_with_action", None)
        session.pop("products_filter_stale_price", None)
        session.pop("products_filter_temp", None)
        session.pop("products_filter_status", None)
        return redirect(url_for("pricing.list_products"))

    # Load from request or fallback to session
    brand_filter = request.args.get("brand")
    if brand_filter is None:
        brand_filter = session.get("products_filter_brand", "")
    else:
        session["products_filter_brand"] = brand_filter

    category_filter = request.args.get("category")
    if category_filter is None:
        category_filter = session.get("products_filter_category", "")
    else:
        session["products_filter_category"] = category_filter

    search_term = request.args.get("search")
    if search_term is None:
        search_term = session.get("products_filter_search", "")
    else:
        session["products_filter_search"] = search_term

    # Item types are MULTI-select checkboxes (user request 2026-12-10):
    # nothing ticked means "show everything" (the default). The hidden
    # item_type_filter=1 marker tells a real submission (possibly with every
    # box unticked) apart from a fresh visit, where the session decides.
    requested_types = [t for t in request.args.getlist("item_type")
                       if t in ITEM_TYPE_VALUES]
    if request.args.get("item_type_filter") == "1":
        item_type_selected = requested_types or list(ITEM_TYPE_VALUES)
        session["products_filter_item_types"] = item_type_selected
    elif requested_types:
        item_type_selected = requested_types
        session["products_filter_item_types"] = item_type_selected
    else:
        item_type_selected = session.get("products_filter_item_types",
                                         list(ITEM_TYPE_VALUES))
    # canonical order, never empty
    item_type_selected = [t for t in ITEM_TYPE_VALUES if t in item_type_selected]
    if not item_type_selected:
        item_type_selected = list(ITEM_TYPE_VALUES)

    # "No purchase price" is a single checkbox. The hidden no_cost_filter=1
    # marker distinguishes an unticked submission (clear the session flag)
    # from a fresh visit (fall back to the stored flag).
    no_cost_requested = request.args.get("no_cost") == "1"
    if (request.args.get("no_cost_filter") == "1"
            or request.args.get("no_cost") is not None):
        no_cost_filter = no_cost_requested
        session["products_filter_no_cost"] = "1" if no_cost_filter else ""
    else:
        no_cost_filter = session.get("products_filter_no_cost", "") == "1"

    # Inactive articles are hidden by default. The explicit option next to
    # "Without purchase price" expands the list; the hidden marker follows
    # the same session pattern as the other checkboxes.
    show_inactive_requested = request.args.get("show_inactive") == "1"
    if (request.args.get("show_inactive_filter") == "1"
            or request.args.get("show_inactive") is not None):
        show_inactive = show_inactive_requested
        session["products_filter_show_inactive"] = "1" if show_inactive else ""
    else:
        show_inactive = session.get("products_filter_show_inactive", "") == "1"

    with_action_requested = request.args.get("with_action") == "1"
    if (request.args.get("with_action_filter") == "1"
            or request.args.get("with_action") is not None):
        with_action = with_action_requested
        session["products_filter_with_action"] = "1" if with_action else ""
    else:
        with_action = session.get("products_filter_with_action", "") == "1"

    temp_requested = request.args.get("temp") == "1"
    if (request.args.get("temp_filter") == "1"
            or request.args.get("temp") is not None):
        temp_filter = temp_requested
        session["products_filter_temp"] = "1" if temp_filter else ""
    else:
        temp_filter = session.get("products_filter_temp", "") == "1"

    stale_price_requested = request.args.get("stale_price") == "1"
    if (request.args.get("stale_price_filter") == "1"
            or request.args.get("stale_price") is not None):
        stale_price_filter = stale_price_requested
        session["products_filter_stale_price"] = (
            "1" if stale_price_filter else "")
    else:
        stale_price_filter = (
            session.get("products_filter_stale_price", "") == "1")

    page = request.args.get("page", 1, type=int)

    conn = get_db()
    cur = conn.cursor()
    stale_settings = price_settings_service.get_settings(conn)
    stale_price_enabled = stale_settings["enabled"]
    stale_price_filter = stale_price_filter and stale_price_enabled
    stale_price_cutoff = (
        price_settings_service.cutoff_date(stale_settings)
        if stale_price_enabled else None)

    brand_options, category_options, brand_filter, category_filter = (
        _product_filter_options(cur, brand_filter, category_filter,
                                include_inactive=show_inactive))
    session["products_filter_brand"] = brand_filter
    session["products_filter_category"] = category_filter

    cur.execute(
        "SELECT COUNT(*) FROM products p "
        "WHERE p.merged_into IS NULL AND p.status <> 'neaktivan' AND "
        + TEMP_PRODUCT_SQL
    )
    temp_count = cur.fetchone()[0]

    # Fetch default items per page
    cur.execute("SELECT value FROM global_settings WHERE key = 'default_items_per_page';")
    row = cur.fetchone()
    items_per_page = int(row["value"]) if row else 25
    offset = (page - 1) * items_per_page

    # Base query: count total. The latest-price join is also used by the
    # "without purchase price" filter below, so both queries share it.
    current_price_sql = pricing_service.current_price_id_subquery("p.id")
    count_query = f"""
        SELECT COUNT(*) AS total_count
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = {current_price_sql}
    """

    # Base query: products + latest price
    query = f"""
        SELECT p.*,
               pr.final_price AS current_price,
               pr.date AS current_price_date,
               {promotion_service.active_sale_price_sql("p.id")} AS current_discount_price,
               {promotion_service.active_ends_sql("p.id")} AS promotion_ends_on,
               {promotion_service.scheduled_sale_price_sql("p.id")} AS scheduled_promotion_price,
               {promotion_service.scheduled_starts_sql("p.id")} AS scheduled_promotion_starts,
               {promotion_service.scheduled_ends_sql("p.id")} AS scheduled_promotion_ends,
               (SELECT pr.final_price FROM prices pr
                 WHERE pr.product_id = p.id AND pr.date > local_today()
                 ORDER BY pr.date ASC, pr.id DESC LIMIT 1) AS scheduled_price,
               (SELECT pr.date FROM prices pr
                 WHERE pr.product_id = p.id AND pr.date > local_today()
                 ORDER BY pr.date ASC, pr.id DESC LIMIT 1) AS scheduled_price_date
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = {current_price_sql}
    """
    params = []

    # The management list never shows a merged-away source row. Temporary
    # rows remain visible for triage; inactive rows require the explicit
    # "Show inactive" option.
    where_clauses = ["p.merged_into IS NULL"]
    if not show_inactive:
        where_clauses.append("p.status <> 'neaktivan'")
    if with_action:
        where_clauses.append(promotion_service.open_action_exists_sql("p.id"))
    if brand_filter:
        where_clauses.append("p.brand = ?")
        params.append(brand_filter)
    if category_filter:
        where_clauses.append("p.category = ?")
        params.append(category_filter)
    if search_term:
        condition = catalog.name_or_alias_condition("p", search_term, params)
        if condition:
            where_clauses.append(condition)
    if set(item_type_selected) != set(ITEM_TYPE_VALUES):
        where_clauses.append(
            "p.item_type IN (" + ",".join("?" * len(item_type_selected)) + ")")
        params.extend(item_type_selected)
    if no_cost_filter:
        where_clauses.append("(pr.base_price IS NULL OR pr.base_price <= 0)")
    if stale_price_filter:
        condition, stale_params = price_settings_service.sql_condition(
            stale_settings)
        if condition:
            where_clauses.append(condition)
            params.extend(stale_params)
    if temp_filter:
        where_clauses.append(TEMP_PRODUCT_SQL)
        # An archived TEMP product is no longer TEMP; keep it out even when
        # "show inactive" is enabled.
        where_clauses.append("p.status <> 'neaktivan'")
    if where_clauses:
        where_stmt = " WHERE " + " AND ".join(where_clauses)
        count_query += where_stmt
        query += where_stmt

    # Execute count before applying sort/limit
    cur.execute(count_query, params)
    total_count = cur.fetchone()["total_count"]

    total_pages = math.ceil(total_count / items_per_page) if total_count > 0 else 1

    # One canonical order (the sort dropdown was removed on user request
    # 2026-12-11 -- it was never used).
    query += " ORDER BY p.name ASC"

    query += f" LIMIT {items_per_page} OFFSET {offset};"

    cur.execute(query, params)
    products = cur.fetchall()

    partial = request.args.get("partial") == "1"
    context = {
        "products": products,
        "brand_filter": brand_filter,
        "category_filter": category_filter,
        "search_term": search_term,
        "show_inactive": show_inactive,
        "with_action": with_action,
        "stale_price_filter": stale_price_filter,
        "stale_price_enabled": stale_price_enabled,
        "stale_price_cutoff": stale_price_cutoff,
        "temp_filter": temp_filter,
        "temp_count": temp_count,
        "item_type_selected": item_type_selected,
        "no_cost_filter": no_cost_filter,
        "current_page": page,
        "total_pages": total_pages,
        "total_count": total_count,
    }
    context.update(
        brand_options=brand_options,
        category_options=category_options,
    )

    conn.close()
    template = ("pricing/_products_results.html" if partial
                else "pricing/products.html")
    return render_template(template, **context)
@bp.route("/products/quick_update")
def quick_update_products():
    # Check if we should clear filters
    if request.args.get("clear"):
        session.pop("products_filter_brand", None)
        session.pop("products_filter_category", None)
        session.pop("products_filter_search", None)
        session.pop("products_filter_stale_price", None)
        return redirect(url_for("pricing.quick_update_products"))

    # Load from request or fallback to session
    brand_filter = request.args.get("brand")
    if brand_filter is None:
        brand_filter = session.get("products_filter_brand", "")
    else:
        session["products_filter_brand"] = brand_filter

    category_filter = request.args.get("category")
    if category_filter is None:
        category_filter = session.get("products_filter_category", "")
    else:
        session["products_filter_category"] = category_filter

    search_term = request.args.get("search")
    if search_term is None:
        search_term = session.get("products_filter_search", "")
    else:
        session["products_filter_search"] = search_term

    stale_price_requested = request.args.get("stale_price") == "1"
    if (request.args.get("stale_price_filter") == "1"
            or request.args.get("stale_price") is not None):
        stale_price_filter = stale_price_requested
        session["products_filter_stale_price"] = (
            "1" if stale_price_filter else "")
    else:
        stale_price_filter = (
            session.get("products_filter_stale_price", "") == "1")

    page = request.args.get("page", 1, type=int)

    conn = get_db()
    cur = conn.cursor()
    stale_settings = price_settings_service.get_settings(conn)
    stale_price_enabled = stale_settings["enabled"]
    stale_price_filter = stale_price_filter and stale_price_enabled
    stale_price_cutoff = (
        price_settings_service.cutoff_date(stale_settings)
        if stale_price_enabled else None)

    brand_options, category_options, brand_filter, category_filter = (
        _product_filter_options(cur, brand_filter, category_filter))
    session["products_filter_brand"] = brand_filter
    session["products_filter_category"] = category_filter

    # Fetch default items per page
    cur.execute("SELECT value FROM global_settings WHERE key = 'default_items_per_page';")
    row = cur.fetchone()
    items_per_page = int(row["value"]) if row else 25
    offset = (page - 1) * items_per_page

    current_price_sql = pricing_service.current_price_id_subquery("p.id")
    count_query = f"""
        SELECT COUNT(*) AS total_count
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = {current_price_sql}
    """

    # Base query: products + latest base_price + latest extras + current prices
    query = f"""
        SELECT p.*,
               pr.base_price AS latest_base_price,
               pr.extras AS latest_extras,
               pr.final_price AS current_price,
               pr.date AS current_price_date,
               {promotion_service.active_sale_price_sql("p.id")} AS current_discount_price,
               {promotion_service.active_ends_sql("p.id")} AS promotion_ends_on
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = {current_price_sql}
    """
    params = []

    where_clauses = ["p.merged_into IS NULL"]
    if brand_filter:
        where_clauses.append("p.brand = ?")
        params.append(brand_filter)
    if category_filter:
        where_clauses.append("p.category = ?")
        params.append(category_filter)
    if search_term:
        condition = catalog.name_or_alias_condition("p", search_term, params)
        if condition:
            where_clauses.append(condition)
    if stale_price_filter:
        condition, stale_params = price_settings_service.sql_condition(
            stale_settings)
        if condition:
            where_clauses.append(condition)
            params.extend(stale_params)

    where_stmt = " WHERE " + " AND ".join(where_clauses)
    count_query += where_stmt
    query += where_stmt

    # Execute count before applying sort/limit
    cur.execute(count_query, params)
    total_count = cur.fetchone()["total_count"]

    total_pages = math.ceil(total_count / items_per_page) if total_count > 0 else 1

    query += " ORDER BY p.name, p.category"
    query += f" LIMIT {items_per_page} OFFSET {offset};"

    cur.execute(query, params)
    products = cur.fetchall()

    partial = request.args.get("partial") == "1"
    context = {
        "products": products,
        "brand_filter": brand_filter,
        "category_filter": category_filter,
        "search_term": search_term,
        "stale_price_filter": stale_price_filter,
        "stale_price_enabled": stale_price_enabled,
        "stale_price_cutoff": stale_price_cutoff,
        "current_page": page,
        "total_pages": total_pages,
        "total_count": total_count,
        "bulk_updated": request.args.get("bulk_updated", type=int),
        "bulk_skipped": request.args.get("bulk_skipped", type=int),
    }
    context.update(
        brand_options=brand_options,
        category_options=category_options,
    )

    raw_brand_defaults = (
        pricing_defaults_service.get_brand_defaults(conn, brand_filter)
        if brand_filter else {}
    )
    context["brand_default_options"] = [
        {
            "field": field,
            "label": pricing_defaults_service.BRAND_DEFAULT_LABELS[field],
            "value": _pct_display(raw_brand_defaults.get(field)),
        }
        for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
    ]

    conn.close()
    template = ("pricing/_quick_update_results.html" if partial
                else "pricing/quick_update.html")
    return render_template(template, **context)

@bp.route("/products/<int:product_id>/quick_update_save", methods=["POST"])
def quick_update_save(product_id):
    if request.method != "POST":
        return redirect(url_for("pricing.quick_update_products"))
        
    conn = get_db()
    cur = conn.cursor()

    ref_brand = request.form.get("ref_brand", "")
    ref_category = request.form.get("ref_category", "")
    ref_search = request.form.get("ref_search", "")
    ref_stale_price = request.form.get("ref_stale_price", "")

    def _money_input(field, label):
        raw = (request.form.get(field) or "").strip().replace(",", ".")
        if not raw:
            return 0.0, None
        try:
            value = float(raw)
        except ValueError:
            return None, f"Polje „{label}“ mora biti broj."
        if not math.isfinite(value):
            return None, f"Polje „{label}“ mora biti konačan broj."
        if value < 0:
            return None, f"Polje „{label}“ ne sme biti negativno."
        return value, None

    # 1. Get new inputs
    new_base_price, error = _money_input("base_price", "Cena")
    new_extras, extras_error = _money_input("extras", "Dodaci")
    if error or extras_error:
        conn.close()
        flash(error or extras_error, "error")
        return redirect(url_for(
            "pricing.quick_update_products",
            brand=ref_brand, category=ref_category, search=ref_search,
            stale_price=ref_stale_price))

    # Optional PERCENT adjustment of the purchase price (user request
    # 2026-11-06): "+7" / "-7" means the CURRENT stored base price +/- 7%.
    # Applied server-side (not only by the page JS) so the saved result never
    # depends on the browser: while a valid percent is present the absolute
    # base_price field is ignored and the new base is computed from the
    # latest stored price. An unparsable value falls back to the absolute
    # field instead of rejecting the row.
    raw_percent = (request.form.get("base_price_percent") or "").strip().replace(",", ".")
    percent_delta = None
    if raw_percent:
        try:
            percent_delta = float(raw_percent)
        except ValueError:
            percent_delta = None
        if percent_delta is not None and not math.isfinite(percent_delta):
            conn.close()
            flash("Procenat promene cene mora biti konačan broj.", "error")
            return redirect(url_for(
                "pricing.quick_update_products",
                brand=ref_brand, category=ref_category, search=ref_search,
                stale_price=ref_stale_price))

    # 2. Get existing latest price for coefficients
    cur.execute(
        "SELECT * FROM prices WHERE product_id = ? AND date <= local_today() "
        "ORDER BY date DESC, id DESC LIMIT 1;", (product_id,))
    latest_price = cur.fetchone()

    if latest_price is None:
        conn.close()
        flash(
            "Proizvod još nema cenu. Prvu cenu unesi preko forme „Nova cena“.",
            "error",
        )
        return redirect(url_for("pricing.new_price", product_id=product_id))

    coefficients = _coefficients_from_row(latest_price)

    # Percent adjustment of the purchase price (see the parse above): only
    # meaningful when a stored price exists to adjust. A -100 % (or more)
    # adjustment clamps to 0 instead of producing a negative purchase price.
    if percent_delta is not None and latest_price is not None:
        stored_base = float(latest_price["base_price"] or 0)
        new_base_price = round(
            max(0.0, stored_base * (1.0 + percent_delta / 100.0)), 2)

    values = _compute_price_values(
        new_base_price,
        new_extras,
        coefficients,
    )
    if values["has_loss"]:
        conn.close()
        flash(
            "Cena nije sačuvana: prodaja bi bila ispod troška "
            f"(gubitak {format_amount(values['loss_amount'])}). "
            "Povećaj maržu ili ispravi troškove.",
            "error",
        )
        return redirect(url_for(
            "pricing.quick_update_products",
            brand=ref_brand, category=ref_category, search=ref_search,
            stale_price=ref_stale_price))

    date_str = price_settings_service.business_today().isoformat()
    _insert_price_row(cur, product_id, date_str, values)
    ended_promotions = promotion_service.end_invalid_open_promotions(cur, product_id)
    
    conn.commit()
    if ended_promotions:
        flash("Nova redovna cena je prekinula akciju; ostala je u istoriji.", "info")
    conn.close()
    
    return redirect(url_for(
        "pricing.quick_update_products",
        brand=ref_brand, category=ref_category, search=ref_search,
        stale_price=ref_stale_price))


def _bulk_brand_params(conn, brand, selected_fields):
    """Selected brand defaults that the bulk operation will apply."""
    if not selected_fields:
        return {}, None
    if not brand:
        return None, "Select a brand to apply its brand parameters."
    defaults = pricing_defaults_service.get_brand_defaults(conn, brand)
    missing = [field for field in selected_fields if defaults[field] is None]
    if missing:
        labels = ", ".join(
            pricing_defaults_service.BRAND_DEFAULT_LABELS[field]
            for field in missing
        )
        return None, (
            f"Brend „{brand}“ nema podešenu vrednost za: {labels}."
        )
    return {field: defaults[field] for field in selected_fields}, None


def _bulk_preview_redirect_kwargs(brand, category, search, stale_price,
                                  raw_percent, selected_fields):
    kwargs = {
        "brand": brand,
        "category": category,
        "search": search,
        "stale_price": ("1" if stale_price else ""),
        "percent": raw_percent or "",
    }
    for field in selected_fields:
        kwargs[field] = "1"
    return kwargs


@bp.route("/products/quick_update_bulk")
def quick_update_bulk_preview():
    """Review a bulk purchase-price/parameter change before writing.

    The page reuses the quick-update filters (brand / category / search), so
    "brand + category" is an intersection. The preview only reads; the confirm
    POST below is the only place that inserts prices rows.
    """
    brand = request.args.get("brand") or ""
    category = request.args.get("category") or ""
    search = request.args.get("search") or ""
    stale_price = request.args.get("stale_price") == "1"
    selected_fields = _selected_brand_fields(request.args)

    percent, error = _bulk_percent(
        request.args.get("percent"), required=not selected_fields)
    if not brand and not category:
        error = "Select at least one brand or category."
        percent = None

    previews = []
    skipped = []
    brand_params = {}
    if not error:
        conn = get_db()
        try:
            brand_params, brand_error = _bulk_brand_params(
                conn, brand, selected_fields)
            if brand_error:
                error = brand_error
                candidates = []
            else:
                candidates, skipped = _bulk_candidates(
                    conn, brand, category, search, percent,
                    stale_price=stale_price, brand_params=brand_params)
        finally:
            conn.close()
        if not error and not candidates and not skipped:
            error = "No products match these filters."
        if not error:
            for row, new_base, values in candidates:
                param_changes = []
                for field in selected_fields:
                    param_changes.append({
                        "label": pricing_defaults_service.BRAND_DEFAULT_LABELS[field],
                        "old_pct": _pct_display(row[field]),
                        "new_pct": _pct_display(brand_params.get(field)),
                    })
                previews.append({
                    "name": row["name"],
                    "brand": row["brand"],
                    "category": row["category"],
                    "old_base": float(row["old_base_price"]),
                    "new_base": new_base,
                    "old_final": row["old_final_price"],
                    "new_final": values["final_price"],
                    "param_changes": param_changes,
                })

    percent_label = ""
    if percent is not None:
        percent_label = f"{percent:+g}%"

    return render_template(
        "pricing/quick_update_bulk_preview.html",
        brand=brand,
        category=category,
        search=search,
        stale_price=stale_price,
        percent=percent,
        percent_label=percent_label,
        selected_fields=selected_fields,
        selected_field_labels=[
            pricing_defaults_service.BRAND_DEFAULT_LABELS[field]
            for field in selected_fields
        ],
        previews=previews,
        skipped=skipped,
        error=error,
        back_url=url_for(
            "pricing.quick_update_products",
            brand=brand, category=category, search=search,
            stale_price=("1" if stale_price else "")),
    )


@bp.route("/products/quick_update_bulk_apply", methods=["POST"])
def quick_update_bulk_apply():
    """Apply the reviewed percentage to every matching product.

    The set is re-queried at confirm time (it can have changed since the
    preview), and all new prices rows are written in one transaction.
    """
    brand = request.form.get("brand") or ""
    category = request.form.get("category") or ""
    search = request.form.get("search") or ""
    stale_price = request.form.get("stale_price") == "1"
    raw_percent = request.form.get("percent") or ""
    selected_fields = _selected_brand_fields(request.form)

    percent, error = _bulk_percent(raw_percent, required=not selected_fields)
    if error or (not brand and not category):
        # The preview route renders the same validation messages.
        return redirect(url_for(
            "pricing.quick_update_bulk_preview",
            **_bulk_preview_redirect_kwargs(
                brand, category, search, stale_price,
                raw_percent, selected_fields),
        ))

    conn = get_db()
    try:
        brand_params, brand_error = _bulk_brand_params(
            conn, brand, selected_fields)
        if brand_error:
            return redirect(url_for(
                "pricing.quick_update_bulk_preview",
                **_bulk_preview_redirect_kwargs(
                    brand, category, search, stale_price,
                    raw_percent, selected_fields),
            ))
        candidates, skipped = _bulk_candidates(
            conn, brand, category, search, percent,
            stale_price=stale_price, brand_params=brand_params)
        if not candidates and not skipped:
            return redirect(url_for(
                "pricing.quick_update_bulk_preview",
                **_bulk_preview_redirect_kwargs(
                    brand, category, search, stale_price,
                    raw_percent, selected_fields),
            ))
        cur = conn.cursor()
        date_str = price_settings_service.business_today().isoformat()
        ended = 0
        for row, _new_base, values in candidates:
            _insert_price_row(cur, row["product_id"], date_str, values)
            ended += len(promotion_service.end_invalid_open_promotions(
                cur, row["product_id"]))
        conn.commit()
        updated = len(candidates)
        if ended:
            flash("Nova redovna cena je prekinula akcije; ostale su u istoriji.", "info")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return redirect(url_for(
        "pricing.quick_update_products",
        brand=brand, category=category, search=search,
        stale_price=("1" if stale_price else ""),
        bulk_updated=updated, bulk_skipped=len(skipped),
    ))


@bp.route("/products/add", methods=["GET", "POST"])
def add_product():
    conn = get_db()
    cur = conn.cursor()

    # Optional return target (2026-12-10): the Magacin "Dodaj proizvod"
    # shortcut sends the user here with ?return_to=/warehouse/devices/new?...;
    # after saving we go back there with the new product preselected.
    return_to = request.values.get("return_to") or ""
    if not (return_to.startswith("/") and not return_to.startswith("//")):
        return_to = ""

    if request.method == "POST":
        lang = get_current_language()
        name = (request.form.get("name") or "").strip()
        description, description_data = _description_from_post(
            request.form, None, name)
        extra_urls = description_service.extract_extra_urls(request.form)
        category = request.form.get("category") or ""
        brand = request.form.get("brand") or ""
        # website_url is derived from the site link (product_sync); a
        # manually posted value is ignored server-side.
        website_url = None
        manufacturer_url = (request.form.get("manufacturer_url") or "").strip() or None
        product_code = (request.form.get("product_code") or "").strip() or None
        item_type = request.form.get("item_type") or ""
        tracking_regime = _tracking_for_item_type(item_type)
        min_stock = _optional_float(request.form.get("min_stock"))
        unit_base = _optional_text(request.form.get("unit_base"))
        pack_size = _optional_float(request.form.get("pack_size"))

        # reload categories/brands for error cases
        cur.execute("SELECT name FROM brands ORDER BY name;")
        brand_rows = cur.fetchall()

        categories = category_service.list_names(cur)
        brand_options = [row["name"] for row in brand_rows]

        if item_type not in ITEM_TYPE_VALUES:
            conn.close()
            return _render_product_form(
                product={
                    "name": name, "description": description, "category": category,
                    "description_data": description_data,
                    "brand": brand, "website_url": website_url,
                    "manufacturer_url": manufacturer_url, "product_code": product_code,
                    "item_type": item_type, "id": None,
                    "tracking_regime": tracking_regime, "min_stock": min_stock,
                    "unit_base": unit_base, "pack_size": pack_size,
                    "extra_url_1": extra_urls[0],
                    "extra_url_2": extra_urls[1],
                    "extra_url_3": extra_urls[2],
                },
                categories=categories,
                brand_options=brand_options,
                error="Vrsta stavke je obavezna: fizički proizvod ili usluga."
            )

        if not category:
            conn.close()
            return _render_product_form(
                product={
                    "name": name, "description": description, "category": category,
                    "description_data": description_data,
                    "brand": brand, "website_url": website_url,
                    "manufacturer_url": manufacturer_url, "product_code": product_code,
                    "item_type": item_type, "id": None,
                    "tracking_regime": tracking_regime, "min_stock": min_stock,
                    "unit_base": unit_base, "pack_size": pack_size,
                    "extra_url_1": extra_urls[0],
                    "extra_url_2": extra_urls[1],
                    "extra_url_3": extra_urls[2],
                },
                categories=categories,
                brand_options=brand_options,
                error="Kategorija je obavezna."
            )

        if not brand:
            conn.close()
            return _render_product_form(
                product={
                    "name": name, "description": description, "category": category,
                    "description_data": description_data,
                    "brand": brand, "website_url": website_url,
                    "manufacturer_url": manufacturer_url, "product_code": product_code,
                    "item_type": item_type, "id": None,
                    "tracking_regime": tracking_regime, "min_stock": min_stock,
                    "unit_base": unit_base, "pack_size": pack_size,
                    "extra_url_1": extra_urls[0],
                    "extra_url_2": extra_urls[1],
                    "extra_url_3": extra_urls[2],
                },
                categories=categories,
                brand_options=brand_options,
                error="Brend je obavezan."
            )

        # 1) check duplicate name, including a name that is an alias of an
        # existing product (otherwise resolve_name would become ambiguous).
        existing = catalog.find_exact_product(cur, name)

        brand_options = [row["name"] for row in brand_rows]

        if existing:
            conn.close()
            return _render_product_form(
                product={
                    "name": name, "description": description, "category": category,
                    "description_data": description_data,
                    "brand": brand, "website_url": website_url,
                    "manufacturer_url": manufacturer_url, "product_code": product_code,
                    "item_type": item_type, "id": None,
                    "tracking_regime": tracking_regime, "min_stock": min_stock,
                    "unit_base": unit_base, "pack_size": pack_size,
                    "extra_url_1": extra_urls[0],
                    "extra_url_2": extra_urls[1],
                    "extra_url_3": extra_urls[2],
                },
                categories=categories,
                brand_options=brand_options,
                error=_("A product with this name already exists.", lang)
            )

        # Similar-but-not-identical names are a warning, not a hard block.
        similar = catalog.find_similar_products(
            name, brand, category, product_code,
            statuses=(PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP),
            cur=cur, limit=5,
        )
        if similar and request.form.get("confirm_similar") != "1":
            temp_product = {
                "name": name, "description": description, "category": category,
                "description_data": description_data,
                "brand": brand, "website_url": None,
                "manufacturer_url": manufacturer_url, "product_code": product_code,
                "item_type": item_type, "id": None,
                "tracking_regime": tracking_regime, "min_stock": min_stock,
                "unit_base": unit_base, "pack_size": pack_size,
                "extra_url_1": extra_urls[0],
                "extra_url_2": extra_urls[1],
                "extra_url_3": extra_urls[2],
            }
            conn.close()
            return _render_product_form(
                temp_product,
                categories=categories,
                brand_options=brand_options,
                similar_products=similar,
                needs_similar_confirm=True,
            )

        # 2) handle photo upload (file or URL)
        photo_file = request.files.get("photo_file")
        photo_url = (request.form.get("photo_url") or "").strip()
        photo_path = None
        
        try:
            if photo_file and photo_file.filename:
                # Priority 1: Manual file upload
                photo_path = save_product_image(
                    photo_file.stream, photo_file.filename, name,
                    error_ext=_("Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png or .webp).", lang),
                    error_process_prefix=_("Error processing image: ", lang))
            elif photo_url:
                # Priority 2: Download from URL
                stream, orig_filename = download_image_from_url(
                    photo_url,
                    error_content_type=_("URL does not point to a JPG, PNG or WEBP image.", lang),
                    error_request_prefix=_("Error downloading image from URL: ", lang))
                photo_path = save_product_image(
                    stream, orig_filename, name,
                    error_ext=_("Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png or .webp).", lang),
                    error_process_prefix=_("Error processing image: ", lang))
        except ValueError as e:
            # Create a temporary product object to preserve form data
            temp_product = {
                "name": name,
                "description": description,
                "description_data": description_data,
                "category": category,
                "brand": brand,
                "website_url": website_url,
                "manufacturer_url": manufacturer_url,
                "product_code": product_code,
                "photo_url": photo_url,
                "tracking_regime": tracking_regime,
                "min_stock": min_stock,
                "unit_base": unit_base,
                "pack_size": pack_size,
                "extra_url_1": extra_urls[0],
                "extra_url_2": extra_urls[1],
                "extra_url_3": extra_urls[2],
                "id": None
            }
            conn.close()
            return _render_product_form(
                temp_product,
                categories=categories,
                brand_options=brand_options,
                error=str(e)
            )

        cur.execute("""
            INSERT INTO products (name, description, category, brand, photo_path,
                                  manufacturer_url, product_code, item_type,
                                  tracking_regime, min_stock, unit_base, pack_size,
                                  description_data, extra_url_1, extra_url_2,
                                  extra_url_3)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (name, description, category, brand, photo_path,
              manufacturer_url, product_code, item_type,
              tracking_regime, min_stock, unit_base, pack_size,
              description_data, extra_urls[0] or None,
              extra_urls[1] or None, extra_urls[2] or None))
        
        new_product_id = cur.lastrowid
        category_service.ensure(cur, category)
        conn.commit()
        conn.close()

        if return_to:
            separator = "&" if "?" in return_to else "?"
            return redirect(f"{return_to}{separator}product_id={new_product_id}")

        # Check which button was clicked
        action = request.form.get("action")
        if action == "save_add_price":
            return redirect(url_for("pricing.new_price", product_id=new_product_id))

        return redirect(url_for("pricing.list_products"))

    # GET – load existing categories and brands
    cur.execute("SELECT name FROM brands ORDER BY name;")
    brand_rows = cur.fetchall()
    
    product = None
    duplicate_id = request.args.get("duplicate_id", type=int)
    if duplicate_id:
        cur.execute("SELECT * FROM products WHERE id = ?;", (duplicate_id,))
        row = cur.fetchone()
        if row:
            product = dict(row)
            product["name"] = ""
            product["photo_path"] = None
            product["photo_url"] = ""
            product["id"] = None
            if (product.get("description_data") is None
                    and (product.get("description") or "").strip()):
                converted = description_service.parse_legacy_description(
                    product["description"], row["name"])
                product["description_data"] = (
                    description_service.dump_description_data(converted))
            
    categories = category_service.list_names(cur)
    conn.close()

    brand_options = [row["name"] for row in brand_rows]

    return _render_product_form(
        product,
        categories=categories,
        brand_options=brand_options,
    )

@bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
def edit_product(product_id):
    conn = get_db()
    cur = conn.cursor()

    # Load existing product
    cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,))
    product = cur.fetchone()
    if product is None:
        conn.close()
        return "Product not found", 404
    if product["merged_into"] is not None:
        target_id = product["merged_into"]
        conn.close()
        flash(
            f"Artikal „{product['name']}“ je spojen u artikal #{target_id}; "
            "otvoren je preživeli artikal.", "info",
        )
        return redirect(url_for("pricing.edit_product", product_id=target_id))

    if request.method == "POST":
        lang = get_current_language()
        name = (request.form.get("name") or "").strip()
        description, description_data = _description_from_post(
            request.form, product, name)
        extra_urls = description_service.extract_extra_urls(request.form)
        category = request.form.get("category") or ""
        brand = request.form.get("brand") or ""
        # Keep the site-derived cache; never accept a manual URL.
        website_url = product["website_url"]
        manufacturer_url = (request.form.get("manufacturer_url") or "").strip() or None
        product_code = (request.form.get("product_code") or "").strip() or None
        item_type = request.form.get("item_type") or ""
        tracking_regime = _tracking_for_item_type(item_type)
        min_stock = _optional_float(request.form.get("min_stock"))
        unit_base = _optional_text(request.form.get("unit_base"))
        pack_size = _optional_float(request.form.get("pack_size"))
        if item_type not in ITEM_TYPE_VALUES:
            # The error re-render needs the form's dropdowns. They used to be
            # loaded far below, in the duplicate-name branch, so this path
            # raised UnboundLocalError (a 500) instead of showing the
            # validation message. Load them here, before first use; the
            # later branches re-load them anyway and stay correct.
            categories = category_service.list_names(cur)
            cur.execute("SELECT name FROM brands ORDER BY name;")
            brand_options = [row["name"] for row in cur.fetchall()]
            product_dict = dict(product)
            product_dict.update({
                "name": name, "description": description, "category": category,
                "description_data": description_data,
                "brand": brand, "website_url": website_url,
                "manufacturer_url": manufacturer_url, "product_code": product_code,
                "item_type": item_type,
                "tracking_regime": tracking_regime, "min_stock": min_stock,
                "unit_base": unit_base, "pack_size": pack_size,
                "extra_url_1": extra_urls[0],
                "extra_url_2": extra_urls[1],
                "extra_url_3": extra_urls[2],
            })
            return _render_product_form(
                product_dict,
                categories=categories,
                brand_options=brand_options,
                error="Vrsta stavke je obavezna: fizički proizvod ili usluga."
            )

        if not category:
            product_dict = dict(product)
            product_dict.update({
                "name": name, "description": description, "category": category,
                "description_data": description_data,
                "brand": brand, "website_url": website_url,
                "manufacturer_url": manufacturer_url, "product_code": product_code,
                "item_type": item_type,
                "tracking_regime": tracking_regime, "min_stock": min_stock,
                "unit_base": unit_base, "pack_size": pack_size,
                "extra_url_1": extra_urls[0],
                "extra_url_2": extra_urls[1],
                "extra_url_3": extra_urls[2],
            })
            return _render_product_form(
                product_dict,
                categories=categories,
                brand_options=brand_options,
                error="Kategorija je obavezna."
            )

        if not brand:
            product_dict = dict(product)
            product_dict.update({
                "name": name, "description": description, "category": category,
                "description_data": description_data,
                "brand": brand, "website_url": website_url,
                "manufacturer_url": manufacturer_url, "product_code": product_code,
                "item_type": item_type,
                "tracking_regime": tracking_regime, "min_stock": min_stock,
                "unit_base": unit_base, "pack_size": pack_size,
                "extra_url_1": extra_urls[0],
                "extra_url_2": extra_urls[1],
                "extra_url_3": extra_urls[2],
            })
            return _render_product_form(
                product_dict,
                categories=categories,
                brand_options=brand_options,
                error="Brend je obavezan."
            )

        # check duplicate name (including an alias) but ignore this row
        existing = catalog.find_exact_product(cur, name)
        if existing is not None and existing["id"] == product_id:
            existing = None

        # reload categories/brands in case of error
        categories = category_service.list_names(cur)

        cur.execute("SELECT name FROM brands ORDER BY name;")
        brand_rows = cur.fetchall()
        brand_options = [row["name"] for row in brand_rows]

        if existing:
            conn.close()
            # Convert row to dict to safely modify/pass back
            product_dict = dict(product)
            product_dict["name"] = name
            product_dict["description"] = description
            product_dict["description_data"] = description_data
            product_dict["category"] = category
            product_dict["brand"] = brand
            product_dict["website_url"] = website_url
            product_dict["manufacturer_url"] = manufacturer_url
            product_dict["product_code"] = product_code
            product_dict["item_type"] = item_type
            product_dict["tracking_regime"] = tracking_regime
            product_dict["min_stock"] = min_stock
            product_dict["unit_base"] = unit_base
            product_dict["pack_size"] = pack_size
            product_dict["extra_url_1"] = extra_urls[0]
            product_dict["extra_url_2"] = extra_urls[1]
            product_dict["extra_url_3"] = extra_urls[2]
            
            return _render_product_form(
                product_dict,
                categories=categories,
                brand_options=brand_options,
                error=_("Another product with this name already exists.", lang)
            )

        identity_changed = any((
            name != (product["name"] or ""),
            brand != (product["brand"] or ""),
            category != (product["category"] or ""),
            product_code != product["product_code"],
        ))
        similar = catalog.find_similar_products(
            name, brand, category, product_code,
            exclude_id=product_id,
            statuses=(PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP),
            cur=cur, limit=5,
        ) if identity_changed else []
        if similar and request.form.get("confirm_similar") != "1":
            product_dict = dict(product)
            product_dict.update({
                "name": name, "description": description, "category": category,
                "description_data": description_data,
                "brand": brand, "website_url": website_url,
                "manufacturer_url": manufacturer_url, "product_code": product_code,
                "item_type": item_type,
                "tracking_regime": tracking_regime, "min_stock": min_stock,
                "unit_base": unit_base, "pack_size": pack_size,
                "extra_url_1": extra_urls[0],
                "extra_url_2": extra_urls[1],
                "extra_url_3": extra_urls[2],
            })
            conn.close()
            return _render_product_form(
                product_dict,
                categories=categories,
                brand_options=brand_options,
                similar_products=similar,
                needs_similar_confirm=True,
            )

        # handle photo upload (file or URL)
        photo_file = request.files.get("photo_file")
        photo_url = (request.form.get("photo_url") or "").strip()
        photo_path = product["photo_path"] # default to existing
        
        try:
            if photo_file and photo_file.filename:
                photo_path = save_product_image(
                    photo_file.stream, photo_file.filename, name,
                    error_ext=_("Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png or .webp).", lang),
                    error_process_prefix=_("Error processing image: ", lang))
            elif photo_url:
                stream, orig_filename = download_image_from_url(
                    photo_url,
                    error_content_type=_("URL does not point to a JPG, PNG or WEBP image.", lang),
                    error_request_prefix=_("Error downloading image from URL: ", lang))
                photo_path = save_product_image(
                    stream, orig_filename, name,
                    error_ext=_("Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png or .webp).", lang),
                    error_process_prefix=_("Error processing image: ", lang))
            else:
                # No new photo provided. Check if name changed and photo exists.
                if photo_path and product["name"] != name:
                    ext = os.path.splitext(photo_path)[1].lower()
                    if not ext:
                        ext = ".jpg"

                    base = (name or "").strip().lower()
                    base = re.sub(r"\s+", "_", base)
                    base = re.sub(r"[^a-z0-9_-]", "", base)
                    if not base:
                        base = "product"

                    new_filename = base + ext

                    if new_filename != photo_path:
                        old_full_path = os.path.join(IMAGE_DIR, photo_path)
                        new_full_path = os.path.join(IMAGE_DIR, new_filename)

                        # An offer snapshot (or another product) may still
                        # reference this exact filename. Renaming it would
                        # silently remove the photo from historical offers.
                        # Also never overwrite a different existing image.
                        if (_image_used_outside_product(cur, photo_path, product_id)
                                or os.path.exists(new_full_path)):
                            pass
                        elif os.path.exists(old_full_path):
                            try:
                                os.rename(old_full_path, new_full_path)
                                photo_path = new_filename
                            except Exception as e:
                                print(f"Error renaming image {old_full_path} to {new_full_path}: {e}")

        except ValueError as e:
            # Create a temporary product object to preserve form data, keeping original ID/path
            # Convert to dict to allow assignment (sqlite3.Row is immutable)
            product = dict(product)
            product["name"] = name
            product["description"] = description
            product["description_data"] = description_data
            product["category"] = category
            product["brand"] = brand
            product["website_url"] = website_url
            product["manufacturer_url"] = manufacturer_url
            product["product_code"] = product_code
            product["item_type"] = item_type
            product["tracking_regime"] = tracking_regime
            product["min_stock"] = min_stock
            product["unit_base"] = unit_base
            product["pack_size"] = pack_size
            product["extra_url_1"] = extra_urls[0]
            product["extra_url_2"] = extra_urls[1]
            product["extra_url_3"] = extra_urls[2]
            product["photo_url"] = photo_url # Carry over the failed URL so user can see/fix it
            
            conn.close()
            return _render_product_form(
                product,
                categories=categories,
                brand_options=brand_options,
                error=str(e)
            )

        # Delete old photo if it was replaced and has a different name
        if product["photo_path"] and photo_path != product["photo_path"]:
            old_full_path = os.path.join(IMAGE_DIR, product["photo_path"])
            if (os.path.exists(old_full_path)
                    and not _image_used_outside_product(
                        cur, product["photo_path"], product_id)):
                try:
                    os.remove(old_full_path)
                except Exception as e:
                    print(f"Error removing replaced image {old_full_path}: {e}")

        cur.execute("""
            UPDATE products
            SET name = ?, description = ?, category = ?, brand = ?, photo_path = ?,
                manufacturer_url = ?, product_code = ?, item_type = ?,
                tracking_regime = ?, min_stock = ?, unit_base = ?, pack_size = ?,
                description_data = ?, extra_url_1 = ?, extra_url_2 = ?,
                extra_url_3 = ?
            WHERE id = ?;
        """, (name, description, category, brand, photo_path,
              manufacturer_url, product_code, item_type,
              tracking_regime, min_stock, unit_base, pack_size,
              description_data, extra_urls[0] or None,
              extra_urls[1] or None, extra_urls[2] or None,
              product_id))
        category_service.ensure(cur, category)
        conn.commit()
        conn.close()

        # Check which button was clicked
        action = request.form.get("action")
        if action == "save_add_price":
            return redirect(url_for("pricing.new_price", product_id=product_id))

        return redirect(url_for("pricing.list_products"))

    # GET – load categories and brands for dropdowns
    categories = category_service.list_names(cur)

    cur.execute("SELECT name FROM brands ORDER BY name;")
    brand_rows = cur.fetchall()
    brand_options = [row["name"] for row in brand_rows]

    conversion_pending = False
    conversion_unrecognized = False
    legacy_source_description = ""
    if (request.args.get("convert_description")
            and product["description_data"] is None
            and (product["description"] or "").strip()):
        legacy_source_description = product["description"]
        converted = description_service.parse_legacy_description(
            product["description"], product["name"])
        conversion_unrecognized = (
            not converted["specs"] and not converted["scope"])
        product = dict(product)
        product["description_data"] = (
            description_service.dump_description_data(converted))
        conversion_pending = True

    conn.close()

    return _render_product_form(
        product,
        categories=categories,
        brand_options=brand_options,
        conversion_pending=conversion_pending,
        conversion_unrecognized=conversion_unrecognized,
        legacy_source_description=legacy_source_description,
    )


@bp.route("/products/<int:product_id>/delete", methods=["POST"])
def delete_product(product_id):
    """Hard delete only an unused product (user decision 2026-12-15)."""
    ok, message, _product = catalog.delete_if_unused(product_id)
    flash(message, "success" if ok else "error")
    return redirect(url_for("pricing.list_products"))
