import os
import math
import sqlite3
import html
from flask import Blueprint, Flask, render_template, request, redirect, url_for, send_from_directory, session, abort
import markdown

from qp_crm.shared.config import STATIC_DIR, IMAGE_DIR
from qp_crm.shared.db import get_db
from qp_crm.shared.utils import format_amount
from qp_crm.shared.schema import ITEM_TYPES, ITEM_TYPE_LABELS, ITEM_TYPE_VALUES
from qp_crm.shared.web import get_theme, register_product_image, require_module
from qp_crm.services import product_catalog_service as catalog
from qp_crm.services import category_service
from qp_crm.services import price_settings_service
from qp_crm.services import promotion_service

# ---------------------------------------------------------------------------
# Phase 2 stage 1: sale is a Blueprint on the single QP-CRM app.
#
# The Flask(...) instance, secret key and SESSION_COOKIE_NAME moved to
# main.py (one session/secret/cookie for the whole stack; SALE_SECRET_KEY
# and the sale_readonly_session cookie are no longer used). Routes keep the
# same URLs via the blueprint's /sale prefix in main.py; endpoints are
# namespaced (sale.list_sale, ...) in Python and templates. Templates live
# under sale/templates/sale/ because the unified Jinja environment resolves
# same-name templates by blueprint registration order (every module ships a
# base.html).
# ---------------------------------------------------------------------------

bp = Blueprint("sale", __name__, template_folder="templates")

# Per-user app access gate (v2 rollout): sale joined the modules an admin
# grants per user; previously it was public read-only. Admins bypass.
bp.before_request(require_module("sale"))

@bp.context_processor
def inject_helpers():
    return dict(
        format_amount=format_amount,
        theme=get_theme(),
        item_types=ITEM_TYPES,
        item_type_labels=ITEM_TYPE_LABELS,
    )

# Legacy per-app URLs (same pattern as pricing/offer/rent): the unified
# /login + /logout replaced the per-module pages, but the old addresses
# stay alive as redirects so existing bookmarks keep working.
@bp.route("/login", methods=["GET", "POST"])
def login():
    return redirect(url_for("auth.login", next=url_for("sale.list_sale")))

@bp.route("/logout")
def logout():
    return redirect(url_for("auth.logout"))

# /product-image route: shared implementation (also on pricing and offer)
register_product_image(bp)

@bp.route("/")
def index():
    return redirect(url_for("sale.list_sale"))

@bp.route("/pricelist")
def list_sale():
    # Check if we should clear filters
    if request.args.get("clear"):
        session.pop("sale_filter_brand", None)
        session.pop("sale_filter_category", None)
        session.pop("sale_filter_search", None)
        session.pop("sale_filter_item_type", None)
        session.pop("sale_filter_item_types", None)
        session.pop("sale_filter_stale_price", None)
        session.pop("sale_sort_option", None)
        return redirect(url_for("sale.list_sale"))

    # Load from request or fallback to session
    brand_filter = request.args.get("brand")
    if brand_filter is None:
        brand_filter = session.get("sale_filter_brand", "")
    else:
        session["sale_filter_brand"] = brand_filter

    category_filter = request.args.get("category")
    if category_filter is None:
        category_filter = session.get("sale_filter_category", "")
    else:
        session["sale_filter_category"] = category_filter

    search_term = request.args.get("search")
    if search_term is None:
        search_term = session.get("sale_filter_search", "")
    else:
        session["sale_filter_search"] = search_term

    # Item types are multi-select chips like /pricing/products: nothing
    # ticked means "show everything" (the default). The hidden
    # item_type_filter=1 marker tells a real submission (possibly with every
    # box unticked) apart from a fresh visit, where the session decides.
    # A plain ?item_type=usluga link keeps working without the marker.
    requested_types = [t for t in request.args.getlist("item_type")
                       if t in ITEM_TYPE_VALUES]
    if request.args.get("item_type_filter") == "1":
        item_type_selected = requested_types or list(ITEM_TYPE_VALUES)
        session["sale_filter_item_types"] = item_type_selected
    elif requested_types:
        item_type_selected = requested_types
        session["sale_filter_item_types"] = item_type_selected
    else:
        item_type_selected = session.get("sale_filter_item_types",
                                         list(ITEM_TYPE_VALUES))
    # canonical order, never empty
    item_type_selected = [t for t in ITEM_TYPE_VALUES
                          if t in item_type_selected]
    if not item_type_selected:
        item_type_selected = list(ITEM_TYPE_VALUES)

    stale_price_requested = request.args.get("stale_price") == "1"
    if (request.args.get("stale_price_filter") == "1"
            or request.args.get("stale_price") is not None):
        stale_price_filter = stale_price_requested
        session["sale_filter_stale_price"] = (
            "1" if stale_price_filter else "")
    else:
        stale_price_filter = (
            session.get("sale_filter_stale_price", "") == "1")

    page = request.args.get("page", 1, type=int)

    conn = get_db()
    cur = conn.cursor()
    stale_price_enabled = False
    stale_price_cutoff = None

    # BUG fix (phase-2 bug-fix stage, card "BUG - sale module:
    # list_sale 500s on uninitialized schema"): a bare/recreated schema
    # (restore_db edge cases, future split deployments, fresh test DBs)
    # used to 500 with sqlite3.OperationalError; render a clean empty
    # state instead. Sane defaults: 25 items/page, empty filters.
    try:
        cur = conn.cursor()

        stale_settings = price_settings_service.get_settings(conn)
        stale_price_enabled = stale_settings["enabled"]
        stale_price_filter = stale_price_filter and stale_price_enabled
        stale_price_cutoff = (
            price_settings_service.cutoff_date(stale_settings)
            if stale_price_enabled else None)

        # Fetch default items per page
        cur.execute("SELECT value FROM global_settings WHERE key = 'default_items_per_page';")
        row = cur.fetchone()
        items_per_page = int(row["value"]) if row else 25
        offset = (page - 1) * items_per_page

        # Base query: count total
        count_query = """
            SELECT COUNT(*) AS total_count
            FROM products p
            LEFT JOIN prices pr
              ON pr.id = (
                  SELECT MAX(id) FROM prices WHERE product_id = p.id
              )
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
                   {promotion_service.scheduled_ends_sql("p.id")} AS scheduled_promotion_ends
            FROM products p
            LEFT JOIN prices pr
              ON pr.id = (
                  SELECT MAX(id) FROM prices WHERE product_id = p.id
              )
        """
        params = []

        # The public catalogue only offers usable articles. A merged-away
        # source is never a separate product; temporary/inactive stay visible
        # in pricing and history, not here.
        where_clauses, params = catalog.active_scope("p")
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

        # One canonical order, same as /pricing/products (the unused sort
        # dropdown was removed there on 2026-12-11 and from Sale now).
        query += " ORDER BY p.name ASC"

        query += f" LIMIT {items_per_page} OFFSET {offset};"

        cur.execute(query, params)
        products = cur.fetchall()

        # Distinct brands for dropdown
        cur.execute("""
            SELECT DISTINCT brand
            FROM products
            WHERE brand IS NOT NULL AND brand != ''
            ORDER BY brand;
        """)
        brand_rows = cur.fetchall()
        brand_options = [row["brand"] for row in brand_rows]

        # Categories for dropdown (pure taxonomy; no pricing role)
        category_options = category_service.list_names(cur)


    except sqlite3.OperationalError:
        products = []
        total_count = 0
        total_pages = 1
        brand_options = []
        category_options = []
    finally:
        conn.close()

    partial = request.args.get("partial") == "1"
    template = "sale/_sale_results.html" if partial else "sale/sale.html"
    return render_template(
        template,
        products=products,
        brand_filter=brand_filter,
        category_filter=category_filter,
        brand_options=brand_options,
        category_options=category_options,
        search_term=search_term,
        item_type_selected=item_type_selected,
        stale_price_filter=stale_price_filter,
        stale_price_enabled=stale_price_enabled,
        stale_price_cutoff=stale_price_cutoff,
        current_page=page,
        total_pages=total_pages,
        total_count=total_count
    )

@bp.route("/product/<int:product_id>")
def view_product(product_id):
    conn = get_db()
    cur = conn.cursor()

    query = f"""
        SELECT p.*,
               pr.final_price AS current_price,
               {promotion_service.active_sale_price_sql("p.id")} AS current_discount_price,
               {promotion_service.active_ends_sql("p.id")} AS promotion_ends_on
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = (
              SELECT MAX(id) FROM prices WHERE product_id = p.id
          )
        WHERE p.id = ?
    """
    try:
        cur.execute(query, (product_id,))
        product = cur.fetchone()
    except sqlite3.OperationalError:
        # BUG fix (same card): bare schema degrades to not-found, not 500.
        product = None
    finally:
        conn.close()

    if not product:
        abort(404)

    # Convert markdown description to HTML safely
    description_html = ""
    if product["description"]:
        # Escape raw HTML/JS in the source before Markdown conversion to prevent XSS
        description_html = markdown.markdown(html.escape(product["description"]))

    return render_template(
        "sale/view_product.html",
        product=product,
        description_html=description_html
    )

if __name__ == "__main__":
    # Standalone dev run (python -m qp_crm.sale.app) -- previously this module's own
    # Flask instance; now the blueprint mounted on a throwaway app with the
    # same URL prefix and port.
    standalone = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")
    standalone.register_blueprint(bp, url_prefix="/sale")
    standalone.secret_key = os.environ.get("SALE_SECRET_KEY", "sale_readonly_secret_change_me")
    standalone.config['SESSION_COOKIE_NAME'] = 'sale_readonly_session'
    standalone.run(host="0.0.0.0", port=5001, debug=True)
