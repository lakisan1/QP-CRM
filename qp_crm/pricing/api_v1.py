"""
AI-Friendly REST API v1 for QP-CRM
Provides endpoints for Products, Categories, and Brands management.
Authentication: Bearer token (API key).
"""

import os
import re
import io
import html as _html
from functools import wraps
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, g, request, jsonify, url_for

from qp_crm.shared.db import get_db
from qp_crm.shared.auth import (
    get_user_by_id, log_api_call, resolve_api_identity, user_has_module,
)
from qp_crm.shared.config import IMAGE_DIR
from qp_crm.shared.web import save_product_image, download_image_from_url
from qp_crm.shared.http_pacing import pace, sleep_backoff
from qp_crm.shared.schema import (
    ITEM_TYPE_VALUES, PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_VALUES,
    TRACKING_BY_ITEM_TYPE,
)
from qp_crm.services import product_catalog_service as catalog
from qp_crm.services import category_service
from qp_crm.services import product_description_service as description_service
from qp_crm.services import pricing_service
from qp_crm.services import promotion_service
from qp_crm.services import site_product_match_service as site_match

from PIL import Image
import requests as http_requests


# ---------- Photo/image helpers (replicated from pricing/app.py to avoid circular imports) ----------

api_v1 = Blueprint("api_v1", __name__)


def _normalize_api_extra_urls(value):
    """Validate/format up to three extra URLs for the product API."""
    if value is None:
        return [None, None, None]
    if not isinstance(value, (list, tuple)):
        raise ValueError("extra_urls must be an array of at most 3 URL strings.")
    if len(value) > 3:
        raise ValueError("extra_urls may contain at most 3 URLs.")
    urls = []
    for item in value:
        text = str(item).strip() if item is not None else ""
        urls.append(text or None)
    urls.extend([None] * (3 - len(urls)))
    return urls


def _api_extra_urls(product):
    return [
        product[f"extra_url_{index}"] or None
        for index in range(1, 4)
    ]


def _api_description_structured(product):
    structured = description_service.parse_stored_description_data(
        product["description_data"])
    if structured is None:
        return None
    return description_service.api_description_payload(structured)


def _api_bool(value, default):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in {
        "1", "true", "yes", "on", "da",
    }


def _legacy_conversion_preview(description, product_name):
    structured = description_service.parse_legacy_description(
        description, product_name)
    generated = description_service.build_description(product_name, structured)
    recognized_sections = {
        "specifications": bool(structured["specs"]),
        "scope_of_delivery": bool(structured["scope"]),
    }
    recognized = any(recognized_sections.values())
    warnings = []
    if not recognized:
        warnings.append(
            "No technical specifications or scope-of-delivery section was "
            "recognized; the entire legacy text was placed into the intro.")
    return {
        "structured": structured,
        "description_structured":
            description_service.api_description_payload(structured),
        "description": generated,
        "recognized": recognized,
        "recognized_sections": recognized_sections,
        "warnings": warnings,
    }


# ---------- Auth Decorator ----------

def require_api_key(f):
    """Authenticate a /api/v1 request by per-user Bearer key OR session.

    Two accepted identities (the legacy global api_key was removed
    2026-09-16):

    1. Per-user key: Authorization: Bearer <key> -> resolve_api_identity()
       -> ('user', username, user_id). External integrations use this.
    2. Logged-in session with the pricing app grant: the product_sync page
       calls /api/v1 from its own JS while the user is already
       authenticated (require_module('pricing') established the session).
       The identity is the session user; CSRF does not apply because these
       are same-origin GETs/JSON POSTs issued by first-party JS (the CSRF
       shield has always exempted api_v1 endpoints).

       Admin-role users bypass the grant check exactly like the web
       require_module() gate does (they open every app): without this an
       admin on /pricing/products/product_sync got 403 "Your account has
       no pricing app access." on every /api/v1/sync/* call.

    Everything else is 401 (no credentials) / 403 (bad credentials).
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]  # Strip "Bearer "
            identity = resolve_api_identity(token)
            if identity is None:
                return jsonify({"success": False, "error": "Invalid API key."}), 403
            g.api_key_kind = identity[0]
            g.api_key_username = identity[1]
            g.api_key_user_id = identity[2]
            # Audit context (P-6): attribute data writes to the KEY HOLDER.
            g.audit_user_id = identity[2]
            g.audit_username = identity[1]
            g.audit_source = "api"
            if identity[0] == "user-denied":
                # The key hashes to a revoked key / deactivated holder: refuse,
                # but still audit it with the holder's username (security signal).
                return jsonify({"success": False, "error": "Invalid API key."}), 403
            # A valid key inherits the holder's UI permissions. All current
            # business API routes operate on the pricing catalogue, so the
            # holder needs the pricing grant unless they are an admin
            # (admins bypass module grants exactly like the web UI). Without
            # this check, a staff member with only offer/contacts/warehouse
            # access could mutate the catalogue through their API key.
            user = get_user_by_id(identity[2])
            if user is None:
                return jsonify({
                    "success": False,
                    "error": "API key holder is inactive. Issue a new key.",
                }), 403
            if user["role"] != "admin" and not user_has_module(
                    identity[2], "pricing"):
                return jsonify({
                    "success": False,
                    "error": "The API key holder has no pricing app access.",
                }), 403
            return f(*args, **kwargs)
        # No Bearer header: fall back to the logged-in session (same-origin
        # first-party JS, e.g. product_sync). Identity must carry a username
        # so the audit log stays attributed.
        from flask import session as _session
        user_id = _session.get("user_id")
        if not user_id:
            return jsonify({"success": False, "error": "Missing Authorization header and no session. Use: Bearer <api_key>"}), 401
        user = get_user_by_id(user_id)
        if user is None:
            return jsonify({"success": False, "error": "Session user is inactive. Log in again."}), 403
        # Admins bypass the per-user app grant (superset), same as the web
        # require_module() gate -- the product_sync page is reachable for
        # them, so its /api/v1/sync/* calls must work too.
        if user["role"] != "admin" and not user_has_module(user_id, "pricing"):
            return jsonify({"success": False, "error": "Your account has no pricing app access."}), 403
        g.api_key_kind = "user"
        g.api_key_username = user["username"]
        # Same-origin session fallback: attribute to the session user (web).
        g.audit_user_id = user["id"]
        g.audit_username = user["username"]
        g.audit_source = "web"
        return f(*args, **kwargs)
    return decorated


@api_v1.after_request
def _audit_api_call(response):
    """Audit every AUTHENTICATED /api/v1 request (Phase 3 step 7).

    require_api_key stamps g.api_key_kind / g.api_key_username; requests
    that never reached an authenticated endpoint (401 before the decorator
    ran, /health) leave no attribution and are not audited.
    """
    kind = g.get("api_key_kind")
    if kind:
        try:
            log_api_call(request.method, request.path, kind,
                         g.get("api_key_username"), response.status_code)
        except Exception:
            pass  # auditing must never break the API response
    return response


def require_admin_api(f):
    """Admin-only API endpoint (e.g. changing system-wide sync settings).

    Must be applied BELOW @require_api_key so g carries the authenticated
    actor (Bearer key holder or same-origin session user). A staff key or
    staff session with the pricing grant can still READ sync state, but may
    not change where the CRM pulls products from.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id = g.get("api_key_user_id") or g.get("audit_user_id")
        user = get_user_by_id(user_id) if user_id else None
        if user is None or user["role"] != "admin":
            return jsonify({
                "success": False,
                "error": "Admin role required.",
            }), 403
        return f(*args, **kwargs)
    return decorated


# ---------- Health ----------

@api_v1.route("/health")
def health():
    return jsonify({"success": True, "message": "API v1 is running", "version": "1.0.0"})


# ---------- PRODUCTS ----------

@api_v1.route("/products")
@require_api_key
def list_products():
    """List/search products with optional filters."""
    search = request.args.get("search", "").strip()
    brand = request.args.get("brand", "").strip()
    category = request.args.get("category", "").strip()
    # Catalogue API defaults to usable articles. A management caller can
    # pass ?status=all or one concrete status; merged sources are always
    # excluded from this endpoint.
    requested_status = (request.args.get("status") or "aktivan").strip()
    if requested_status == "all":
        statuses = None
    elif requested_status in PRODUCT_STATUS_VALUES:
        statuses = (requested_status,)
    else:
        statuses = (PRODUCT_STATUS_ACTIVE,)
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 25, type=int)
    if per_page < 1:
        per_page = 25
    if per_page > 500:
        per_page = 500
    if page < 1:
        page = 1
    offset = (page - 1) * per_page

    conn = get_db()
    cur = conn.cursor()

    # Count query
    count_query = "SELECT COUNT(*) AS total FROM products p"
    query = f"""
        SELECT p.*,
               pr.final_price AS current_price,
               {promotion_service.active_sale_price_sql("p.id")} AS current_discount_price,
               {promotion_service.active_ends_sql("p.id")} AS promotion_ends_on
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = {pricing_service.current_price_id_subquery("p.id")}
    """
    params = []
    where_clauses, status_params = catalog.scope_clauses("p", statuses)
    params.extend(status_params)

    if brand:
        where_clauses.append("p.brand = ?")
        params.append(brand)
    if category:
        where_clauses.append("p.category = ?")
        params.append(category)
    # Link dialogs only offer products that are not already paired with the
    # other side.  Both spellings are accepted for API clients; the sync page
    # uses ?unlinked=1.
    if (_api_bool(request.args.get("unlinked"), False)
            or _api_bool(request.args.get("exclude_linked"), False)):
        where_clauses.append("p.site_product_id IS NULL")
    if search:
        condition = catalog.name_or_alias_condition("p", search, params)
        if condition:
            where_clauses.append(condition)

    where_stmt = " WHERE " + " AND ".join(where_clauses)
    count_query += where_stmt
    query += where_stmt

    cur.execute(count_query, params)
    total = cur.fetchone()["total"]

    query += " ORDER BY p.name ASC"
    query += f" LIMIT {per_page} OFFSET {offset}"

    cur.execute(query, params)
    rows = cur.fetchall()
    conn.close()

    products = []
    for p in rows:
        photo_url = None
        if p["photo_path"]:
            # We return a relative path; base URL can be constructed by the client
            photo_url = f"/api/v1/products/{p['id']}/photo"
        products.append({
            "id": p["id"],
            "name": p["name"],
            "description": p["description"],
            "description_structured": _api_description_structured(p),
            "category": p["category"],
            "brand": p["brand"],
            "website_url": p["website_url"],
            "manufacturer_url": p["manufacturer_url"],
            "product_code": p["product_code"],
            "item_type": p["item_type"],
            "extra_urls": _api_extra_urls(p),
            "status": p["status"],
            "merged_into": p["merged_into"],
            "photo_path": p["photo_path"],
            "photo_url": photo_url,
            "current_price": p["current_price"],
            "current_discount_price": p["current_discount_price"],
            "promotion_ends_on": p["promotion_ends_on"],
        })

    total_pages = -(-total // per_page)  # ceil division

    return jsonify({
        "success": True,
        "data": products,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        }
    })


@api_v1.route("/products/<int:product_id>")
@require_api_key
def get_product(product_id):
    """Get a single product by ID with full details."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute(f"""
        SELECT p.*,
               pr.final_price AS current_price,
               {promotion_service.active_sale_price_sql("p.id")} AS current_discount_price,
               {promotion_service.active_ends_sql("p.id")} AS promotion_ends_on
        FROM products p
        LEFT JOIN prices pr
          ON pr.id = {pricing_service.current_price_id_subquery("p.id")}
        WHERE p.id = ?;
    """, (product_id,))
    row = cur.fetchone()
    conn.close()

    if not row:
        return jsonify({"success": False, "error": f"Product with id {product_id} not found."}), 404

    photo_url = None
    if row["photo_path"]:
        photo_url = f"/api/v1/products/{row['id']}/photo"

    return jsonify({
        "success": True,
        "data": {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "description_structured": _api_description_structured(row),
            "category": row["category"],
            "brand": row["brand"],
            "website_url": row["website_url"],
            "manufacturer_url": row["manufacturer_url"],
            "product_code": row["product_code"],
            "item_type": row["item_type"],
            "extra_urls": _api_extra_urls(row),
            "status": row["status"],
            "merged_into": row["merged_into"],
            "photo_path": row["photo_path"],
            "photo_url": photo_url,
            "current_price": row["current_price"],
            "current_discount_price": row["current_discount_price"],
            "promotion_ends_on": row["promotion_ends_on"],
        }
    })


@api_v1.route("/products/<int:product_id>/photo")
@require_api_key
def get_product_photo(product_id):
    """Serve the product photo directly."""
    from flask import send_from_directory
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT photo_path FROM products WHERE id = ?;", (product_id,))
    row = cur.fetchone()
    conn.close()
    if not row or not row["photo_path"]:
        return jsonify({"success": False, "error": "No photo found for this product."}), 404
    return send_from_directory(IMAGE_DIR, row["photo_path"])


@api_v1.route("/products", methods=["POST"])
@require_api_key
def create_product():
    """Create a new product. Accepts multipart/form-data or JSON."""
    conn = get_db()
    cur = conn.cursor()
    structured_payload = None
    structured_provided = False
    extra_urls_payload = None
    extra_urls_provided = False

    # Handle both multipart and JSON
    if request.is_json:
        data = request.get_json() or {}
        name = (data.get("name") or "").strip()
        description = data.get("description") or ""
        structured_payload = data.get("description_structured")
        structured_provided = (
            "description_structured" in data and structured_payload is not None)
        extra_urls_payload = data.get("extra_urls")
        extra_urls_provided = "extra_urls" in data
        category = data.get("category") or ""
        brand = data.get("brand") or ""
        # website_url is derived from product_sync, never accepted here.
        website_url = None
        manufacturer_url = (data.get("manufacturer_url") or "").strip() or None
        product_code = (data.get("product_code") or "").strip() or None
        item_type = (data.get("item_type") or "").strip()
        if item_type not in ITEM_TYPE_VALUES:
            return jsonify({"success": False, "error":
                            "item_type is required: one of "
                            + ", ".join(ITEM_TYPE_VALUES) + "."}), 400
        photo_url_field = (data.get("photo_url") or "").strip()
        photo_file = None
    else:
        name = (request.form.get("name") or "").strip()
        description = request.form.get("description") or ""
        category = request.form.get("category") or ""
        brand = request.form.get("brand") or ""
        website_url = None
        manufacturer_url = (request.form.get("manufacturer_url") or "").strip() or None
        product_code = (request.form.get("product_code") or "").strip() or None
        item_type = (request.form.get("item_type") or "").strip()
        if item_type not in ITEM_TYPE_VALUES:
            return jsonify({"success": False, "error":
                            "item_type is required: one of "
                            + ", ".join(ITEM_TYPE_VALUES) + "."}), 400
        photo_url_field = (request.form.get("photo_url") or "").strip()
        photo_file = request.files.get("photo")

    if not name:
        conn.close()
        return jsonify({"success": False, "error": "Product name is required."}), 400

    # Check duplicate name (including a resolved alias)
    existing = catalog.find_exact_product(cur, name)
    if existing:
        conn.close()
        return jsonify({"success": False, "error": f"A product with name '{name}' already exists."}), 409

    structured = None
    description_data = None
    if structured_provided:
        if not isinstance(structured_payload, dict):
            conn.close()
            return jsonify({
                "success": False,
                "error": "description_structured must be a JSON object.",
            }), 400
        structured = description_service.normalize_description_data(
            structured_payload)
        description = description_service.build_description(name, structured)
        description_data = description_service.dump_description_data(structured)
    try:
        extra_urls = _normalize_api_extra_urls(extra_urls_payload)
    except ValueError as exc:
        conn.close()
        return jsonify({"success": False, "error": str(exc)}), 400

    # Handle photo
    photo_path = None
    try:
        if photo_file and photo_file.filename:
            photo_path = save_product_image(
            photo_file.stream, photo_file.filename, name,
            error_ext="Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png, or .webp).",
            error_process_prefix="Error processing image: ")
        elif photo_url_field:
            stream, orig_filename = download_image_from_url(
            photo_url_field,
            error_content_type="URL does not point to a JPG, PNG or WEBP image.",
            error_request_prefix="Error downloading image from URL: ")
            photo_path = save_product_image(
            stream, orig_filename, name,
            error_ext="Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png, or .webp).",
            error_process_prefix="Error processing image: ")
    except ValueError as e:
        conn.close()
        return jsonify({"success": False, "error": str(e)}), 400

    # Tracking follows the item type (2026-12-11): proizvod = serialized,
    # deo/dodatna_oprema = qty, usluga/softver = untracked.
    tracking_regime = TRACKING_BY_ITEM_TYPE.get(item_type, "untracked")
    cur.execute("""
        INSERT INTO products (name, description, category, brand, photo_path,
                              manufacturer_url, product_code, item_type,
                              tracking_regime, description_data, extra_url_1,
                              extra_url_2, extra_url_3)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    """, (name, description, category, brand, photo_path,
          manufacturer_url, product_code, item_type,
          tracking_regime, description_data, extra_urls[0], extra_urls[1],
          extra_urls[2]))
    new_id = cur.lastrowid
    category_service.ensure(cur, category)
    conn.commit()
    conn.close()

    photo_url = f"/api/v1/products/{new_id}/photo" if photo_path else None
    return jsonify({
        "success": True,
        "data": {
            "id": new_id,
            "name": name,
            "description": description,
            "description_structured": (
                description_service.api_description_payload(structured)
                if structured is not None else None
            ),
            "category": category,
            "brand": brand,
            "website_url": website_url,
            "manufacturer_url": manufacturer_url,
            "product_code": product_code,
            "item_type": item_type,
            "extra_urls": extra_urls,
            "photo_path": photo_path,
            "photo_url": photo_url,
        }
    }), 201


@api_v1.route("/products/<int:product_id>", methods=["PUT"])
@require_api_key
def update_product(product_id):
    """Update an existing product. Accepts multipart/form-data or JSON."""
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,))
    product = cur.fetchone()
    if not product:
        conn.close()
        return jsonify({"success": False, "error": f"Product with id {product_id} not found."}), 404
    if product["merged_into"] is not None:
        conn.close()
        return jsonify({
            "success": False,
            "error": "Merged-away products are read-only archive rows.",
        }), 409

    description_structured_payload = None
    description_structured_provided = False
    extra_urls_payload = None
    extra_urls_provided = False
    if request.is_json:
        data = request.get_json() or {}
        name = (data.get("name") or "").strip()
        description = data.get("description")
        description_structured_payload = data.get("description_structured")
        description_structured_provided = (
            "description_structured" in data
            and description_structured_payload is not None
        )
        extra_urls_payload = data.get("extra_urls")
        extra_urls_provided = (
            "extra_urls" in data and extra_urls_payload is not None)
        category = data.get("category")
        brand = data.get("brand")
        # Ignore a manually posted website_url; it is derived from the link.
        manufacturer_url = data.get("manufacturer_url")
        product_code = data.get("product_code")
        item_type = data.get("item_type")
        photo_url_field = (data.get("photo_url") or "").strip()
        photo_file = None
    else:
        name = (request.form.get("name") or "").strip()
        description = request.form.get("description")
        category = request.form.get("category")
        brand = request.form.get("brand")
        manufacturer_url = request.form.get("manufacturer_url")
        product_code = request.form.get("product_code")
        item_type = request.form.get("item_type")
        photo_url_field = (request.form.get("photo_url") or "").strip()
        photo_file = request.files.get("photo")

    # Only validate name if provided
    if name and name != product["name"]:
        existing = catalog.find_exact_product(cur, name)
        if existing is not None and existing["id"] != product_id:
            conn.close()
            return jsonify({"success": False, "error": f"Another product with name '{name}' already exists."}), 409

    # Use existing values for fields not provided
    final_name = name if name else product["name"]
    structured = None
    if description_structured_provided:
        if not isinstance(description_structured_payload, dict):
            conn.close()
            return jsonify({
                "success": False,
                "error": "description_structured must be a JSON object.",
            }), 400
        structured = description_service.normalize_description_data(
            description_structured_payload)
        final_description_data = description_service.dump_description_data(
            structured)
        final_description = description_service.build_description(
            final_name, structured)
    elif description is not None:
        # A direct description write is the legacy path: it replaces the
        # generated text and drops the structured source-of-truth payload.
        final_description = description
        final_description_data = None
    else:
        stored_structured = description_service.parse_stored_description_data(
            product["description_data"])
        if stored_structured is not None:
            structured = stored_structured
            final_description_data = description_service.dump_description_data(
                stored_structured)
            final_description = description_service.build_description(
                final_name, stored_structured)
        else:
            final_description = product["description"]
            final_description_data = None
    try:
        if extra_urls_provided:
            final_extra_urls = _normalize_api_extra_urls(extra_urls_payload)
        else:
            final_extra_urls = _api_extra_urls(product)
    except ValueError as exc:
        conn.close()
        return jsonify({"success": False, "error": str(exc)}), 400
    final_category = category if category is not None else product["category"]
    final_brand = brand if brand is not None else product["brand"]
    # website_url is derived from the site link (product_sync) and never
    # accepted from a caller. Absent manufacturer URL keeps the current one.
    final_website_url = product["website_url"]
    final_manufacturer_url = (manufacturer_url.strip() or None) if manufacturer_url is not None else product["manufacturer_url"]
    # product_code: absent -> keep current; present -> empty string clears it
    final_product_code = (product_code.strip() or None) if product_code is not None else product["product_code"]
    # item_type: absent -> keep current; present -> must be a valid choice
    if item_type is not None and item_type not in ITEM_TYPE_VALUES:
        conn.close()
        return jsonify({"success": False, "error":
                        "item_type must be one of "
                        + ", ".join(ITEM_TYPE_VALUES) + "."}), 400
    final_item_type = item_type if item_type is not None else product["item_type"]

    # Handle photo
    photo_path = product["photo_path"]
    try:
        if photo_file and photo_file.filename:
            photo_path = save_product_image(
            photo_file.stream, photo_file.filename, final_name,
            error_ext="Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png, or .webp).",
            error_process_prefix="Error processing image: ")
            # Delete old photo if different
            if product["photo_path"] and photo_path != product["photo_path"]:
                old_path = os.path.join(IMAGE_DIR, product["photo_path"])
                if os.path.exists(old_path):
                    try:
                        os.remove(old_path)
                    except Exception:
                        pass
        elif photo_url_field:
            stream, orig_filename = download_image_from_url(
            photo_url_field,
            error_content_type="URL does not point to a JPG, PNG or WEBP image.",
            error_request_prefix="Error downloading image from URL: ")
            photo_path = save_product_image(
            stream, orig_filename, final_name,
            error_ext="Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png, or .webp).",
            error_process_prefix="Error processing image: ")
            if product["photo_path"] and photo_path != product["photo_path"]:
                old_path = os.path.join(IMAGE_DIR, product["photo_path"])
                if os.path.exists(old_path):
                    try:
                        os.remove(old_path)
                    except Exception:
                        pass
        elif final_name != product["name"] and photo_path:
            # Rename photo to match new product name
            ext = os.path.splitext(photo_path)[1].lower() or ".jpg"
            base = re.sub(r"\s+", "_", final_name.strip().lower())
            base = re.sub(r"[^a-z0-9_-]", "", base) or "product"
            new_filename = base + ext
            if new_filename != photo_path:
                old_full = os.path.join(IMAGE_DIR, photo_path)
                new_full = os.path.join(IMAGE_DIR, new_filename)
                if os.path.exists(old_full):
                    try:
                        os.rename(old_full, new_full)
                        photo_path = new_filename
                    except Exception:
                        pass
    except ValueError as e:
        conn.close()
        return jsonify({"success": False, "error": str(e)}), 400

    final_tracking_regime = TRACKING_BY_ITEM_TYPE.get(final_item_type, "untracked")
    cur.execute("""
        UPDATE products
        SET name = ?, description = ?, category = ?, brand = ?, photo_path = ?,
            manufacturer_url = ?, product_code = ?, item_type = ?,
            tracking_regime = ?, description_data = ?, extra_url_1 = ?,
            extra_url_2 = ?, extra_url_3 = ?
        WHERE id = ?;
    """, (final_name, final_description, final_category, final_brand, photo_path,
          final_manufacturer_url, final_product_code,
          final_item_type, final_tracking_regime, final_description_data,
          final_extra_urls[0], final_extra_urls[1], final_extra_urls[2],
          product_id))
    category_service.ensure(cur, final_category)
    conn.commit()
    conn.close()

    photo_url = f"/api/v1/products/{product_id}/photo" if photo_path else None
    return jsonify({
        "success": True,
        "data": {
            "id": product_id,
            "name": final_name,
            "description": final_description,
            "description_structured": (
                description_service.api_description_payload(structured)
                if structured is not None else None
            ),
            "category": final_category,
            "brand": final_brand,
            "website_url": final_website_url,
            "manufacturer_url": final_manufacturer_url,
            "product_code": final_product_code,
            "item_type": final_item_type,
            "extra_urls": final_extra_urls,
            "photo_path": photo_path,
            "photo_url": photo_url,
        }
    })


@api_v1.route("/products/<int:product_id>", methods=["DELETE"])
@require_api_key
def delete_product(product_id):
    """Delete an unused product and its associated photo.

    A product with any real usage, alias/merge/successor relation or site link
    is refused; prices are removed with the product, as before.
    """
    ok, message, _product = catalog.delete_if_unused(product_id)
    if not ok and message == "Artikal ne postoji.":
        return jsonify({
            "success": False,
            "error": f"Product with id {product_id} not found.",
        }), 404
    if not ok:
        return jsonify({"success": False, "error": message}), 409
    return jsonify({"success": True, "message": f"Product #{product_id} deleted."})


@api_v1.route("/products/parse-description", methods=["POST"])
@require_api_key
def parse_description():
    """Parse a legacy free-text description without touching a product.

    Useful for MCP/AI clients that want to inspect the structured result before
    sending it through PUT /api/v1/products/<id>.
    """
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Request body must be a JSON object.",
        }), 400
    description = data.get("description")
    if not isinstance(description, str):
        return jsonify({
            "success": False,
            "error": "description is required and must be a string.",
        }), 400
    product_name = (data.get("product_name") or "").strip()
    preview = _legacy_conversion_preview(description, product_name)
    return jsonify({
        "success": True,
        "data": {
            "description_structured": preview["description_structured"],
            "description": preview["description"],
            "recognized": preview["recognized"],
            "recognized_sections": preview["recognized_sections"],
            "warnings": preview["warnings"],
        },
    })


@api_v1.route(
    "/products/<int:product_id>/convert-description", methods=["POST"])
@require_api_key
def convert_product_description(product_id):
    """Convert one legacy product description into structured fields.

    ``dry_run`` defaults to true: the response previews the conversion and
    writes nothing. Send ``{"dry_run": false}`` to save.
    """
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Request body must be a JSON object.",
        }), 400
    dry_run = _api_bool(data.get("dry_run"), True)

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,))
    product = cur.fetchone()
    if not product:
        conn.close()
        return jsonify({
            "success": False,
            "error": f"Product with id {product_id} not found.",
        }), 404
    if product["merged_into"] is not None:
        conn.close()
        return jsonify({
            "success": False,
            "error": "Merged-away products are read-only archive rows.",
        }), 409
    if product["description_data"] is not None:
        conn.close()
        return jsonify({
            "success": False,
            "error": (
                "Product already has a structured description. Use "
                "PUT /api/v1/products/<id> with description_structured to "
                "edit it."),
        }), 409
    legacy_description = product["description"] or ""
    if not legacy_description.strip():
        conn.close()
        return jsonify({
            "success": False,
            "error": "Product has no legacy description to convert.",
        }), 409

    preview = _legacy_conversion_preview(
        legacy_description, product["name"])
    saved = False
    if not dry_run:
        cur.execute(
            "UPDATE products SET description = ?, description_data = ? "
            "WHERE id = ?;",
            (
                preview["description"],
                description_service.dump_description_data(
                    preview["structured"]),
                product_id,
            ),
        )
        conn.commit()
        saved = True
    conn.close()
    return jsonify({
        "success": True,
        "data": {
            "product_id": product_id,
            "name": product["name"],
            "dry_run": dry_run,
            "saved": saved,
            "original_description": legacy_description,
            "description": preview["description"],
            "description_structured": preview["description_structured"],
            "recognized": preview["recognized"],
            "recognized_sections": preview["recognized_sections"],
            "warnings": preview["warnings"],
        },
    })


@api_v1.route("/products/convert-descriptions", methods=["POST"])
@require_api_key
def convert_product_descriptions():
    """Preview or apply conversion for many legacy descriptions.

    With ``product_ids`` the order of that list is kept. Without it, every
    non-merged product that still has a legacy description is selected.
    ``dry_run`` defaults to true.
    """
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Request body must be a JSON object.",
        }), 400
    dry_run = _api_bool(data.get("dry_run"), True)
    raw_ids = data.get("product_ids")
    product_ids = None
    if raw_ids is not None:
        if not isinstance(raw_ids, list):
            return jsonify({
                "success": False,
                "error": "product_ids must be an array of product IDs.",
            }), 400
        product_ids = []
        seen = set()
        for raw_id in raw_ids:
            try:
                product_id = int(raw_id)
            except (TypeError, ValueError):
                return jsonify({
                    "success": False,
                    "error": "product_ids must be an array of product IDs.",
                }), 400
            if product_id not in seen:
                seen.add(product_id)
                product_ids.append(product_id)

    conn = get_db()
    cur = conn.cursor()
    try:
        if product_ids is not None:
            if product_ids:
                marks = ",".join("?" for _ in product_ids)
                cur.execute(
                    f"SELECT * FROM products WHERE id IN ({marks});",
                    product_ids,
                )
                by_id = {row["id"]: row for row in cur.fetchall()}
                products = [(pid, by_id.get(pid)) for pid in product_ids]
            else:
                products = []
        else:
            cur.execute(
                "SELECT * FROM products WHERE merged_into IS NULL "
                "AND description_data IS NULL "
                "AND TRIM(COALESCE(description, '')) <> '' "
                "ORDER BY id;"
            )
            products = [(row["id"], row) for row in cur.fetchall()]

        results = []
        processed = 0
        saved = 0
        skipped = 0
        for requested_id, product in products:
            if product is None:
                skipped += 1
                results.append({
                    "product_id": requested_id,
                    "skipped": True,
                    "reason": "not_found",
                })
                continue
            if product["merged_into"] is not None:
                skipped += 1
                results.append({
                    "product_id": product["id"],
                    "name": product["name"],
                    "skipped": True,
                    "reason": "merged_archive_row",
                })
                continue
            if product["description_data"] is not None:
                skipped += 1
                results.append({
                    "product_id": product["id"],
                    "name": product["name"],
                    "skipped": True,
                    "reason": "already_structured",
                })
                continue
            legacy_description = product["description"] or ""
            if not legacy_description.strip():
                skipped += 1
                results.append({
                    "product_id": product["id"],
                    "name": product["name"],
                    "skipped": True,
                    "reason": "no_legacy_description",
                })
                continue
            preview = _legacy_conversion_preview(
                legacy_description, product["name"])
            processed += 1
            row_saved = False
            if not dry_run:
                cur.execute(
                    "UPDATE products SET description = ?, description_data = ? "
                    "WHERE id = ?;",
                    (
                        preview["description"],
                        description_service.dump_description_data(
                            preview["structured"]),
                        product["id"],
                    ),
                )
                saved += 1
                row_saved = True
            results.append({
                "product_id": product["id"],
                "name": product["name"],
                "dry_run": dry_run,
                "saved": row_saved,
                "description": preview["description"],
                "description_structured": preview["description_structured"],
                "recognized": preview["recognized"],
                "recognized_sections": preview["recognized_sections"],
                "warnings": preview["warnings"],
            })
        if not dry_run:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return jsonify({
        "success": True,
        "data": {
            "dry_run": dry_run,
            "processed": processed,
            "saved": saved,
            "skipped": skipped,
            "results": results,
        },
    })


# ---------- CATEGORIES ----------

@api_v1.route("/categories")
@require_api_key
def list_categories():
    """List all categories (pure taxonomy; pricing defaults live on brands)."""
    search = request.args.get("search", "").strip()
    conn = get_db()
    try:
        names = category_service.list_names(conn.cursor())
    finally:
        conn.close()

    if search:
        needle = search.lower()
        names = [name for name in names if needle in name.lower()]
    categories = [{"category": name} for name in names]

    return jsonify({"success": True, "data": categories})


@api_v1.route("/categories", methods=["POST"])
@require_api_key
def create_or_update_category():
    """Create a category. Pricing parameters now live on the brand, not the
    category; any legacy pricing fields in the payload are ignored."""
    data = request.get_json(silent=True) or {}
    category = (data.get("category") or "").strip()
    if not category:
        return jsonify({"success": False, "error": "Category name is required."}), 400

    conn = get_db()
    cur = conn.cursor()
    category_service.ensure(cur, category)
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "data": {"category": category}
    })


@api_v1.route("/categories/<path:category_name>", methods=["DELETE"])
@require_api_key
def delete_category(category_name):
    """Delete a category. Fails if any products use it."""
    conn = get_db()
    cur = conn.cursor()

    # URL-decode the category name
    from urllib.parse import unquote
    cat_name = unquote(category_name)

    cur.execute("SELECT id FROM products WHERE category = ? LIMIT 1;", (cat_name,))
    if cur.fetchone():
        conn.close()
        return jsonify({
            "success": False,
            "error": f"Cannot delete category '{cat_name}' because it is used by one or more products."
        }), 409

    cur.execute("DELETE FROM categories WHERE name = ?;", (cat_name,))
    if cur.rowcount == 0:
        conn.close()
        return jsonify({"success": False, "error": f"Category '{cat_name}' not found."}), 404

    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": f"Category '{cat_name}' deleted."})


# ---------- BRANDS ----------

@api_v1.route("/brands")
@require_api_key
def list_brands():
    """List all brands.

    By default returns brand names (backwards-compatible). Pass
    `?with_about=1` to get objects with `name` and `about`.
    """
    search = request.args.get("search", "").strip()
    with_about = request.args.get("with_about", "").strip().lower() in (
        "1", "true", "yes")
    conn = get_db()
    cur = conn.cursor()

    if search:
        cur.execute(
            "SELECT name, about FROM brands WHERE name LIKE ? ORDER BY name;",
            (f"%{search}%",),
        )
    else:
        cur.execute("SELECT name, about FROM brands ORDER BY name;")
    rows = cur.fetchall()
    conn.close()

    if with_about:
        brands = [
            {"name": r["name"], "about": r["about"] or ""}
            for r in rows
        ]
    else:
        brands = [r["name"] for r in rows]
    return jsonify({"success": True, "data": brands})


@api_v1.route("/brands", methods=["POST"])
@require_api_key
def create_brand():
    """Create a new brand. Accepts JSON {name, about?}."""
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    about = (data.get("about") or "").strip()
    if not name:
        return jsonify({"success": False, "error": "Brand name is required."}), 400

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO brands (name, about) VALUES (?, ?)
        ON CONFLICT(name) DO NOTHING;
        """,
        (name, about),
    )
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "data": {"name": name, "about": about},
    }), 201


@api_v1.route("/brands/<path:brand_name>", methods=["GET"])
@require_api_key
def get_brand(brand_name):
    """Get one brand including its "O proizvođaču" text."""
    from urllib.parse import unquote
    name = unquote(brand_name)
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT name, about FROM brands WHERE name = ?;", (name,))
    row = cur.fetchone()
    conn.close()
    if row is None:
        return jsonify({"success": False, "error": f"Brand '{name}' not found."}), 404
    return jsonify({
        "success": True,
        "data": {"name": row["name"], "about": row["about"] or ""},
    })


@api_v1.route("/brands/<path:brand_name>", methods=["PUT"])
@require_api_key
def update_brand(brand_name):
    """Update a brand's "O proizvođaču" text.

    Body: JSON {"about": "..."} — an empty string clears the text.
    """
    from urllib.parse import unquote
    name = unquote(brand_name)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "about" not in data:
        return jsonify({
            "success": False,
            "error": "about is required.",
        }), 400
    about = data.get("about")
    about = "" if about is None else str(about).strip()

    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE brands SET about = ? WHERE name = ?;", (about, name))
    if cur.rowcount == 0:
        conn.close()
        return jsonify({"success": False, "error": f"Brand '{name}' not found."}), 404
    conn.commit()
    conn.close()
    return jsonify({
        "success": True,
        "data": {"name": name, "about": about},
    })


@api_v1.route("/brands/<path:brand_name>", methods=["DELETE"])
@require_api_key
def delete_brand(brand_name):
    """Delete a brand. Fails if any products use it."""
    from urllib.parse import unquote
    name = unquote(brand_name)

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM products WHERE brand = ? LIMIT 1;", (name,))
    if cur.fetchone():
        conn.close()
        return jsonify({
            "success": False,
            "error": f"Cannot delete brand '{name}' because it is used by one or more products."
        }), 409

    cur.execute("DELETE FROM brands WHERE name = ?;", (name,))
    if cur.rowcount == 0:
        conn.close()
        return jsonify({"success": False, "error": f"Brand '{name}' not found."}), 404

    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": f"Brand '{name}' deleted."})


# ---------- SITE SYNC (Sajt <-> CRM product sync, manual only) ----------

import datetime as _dt
from qp_crm.shared.site_sync_settings import (
    SITE_SYNC_SETTING_KEYS,
    WOO_CREDENTIAL_SETTING_KEYS,
    WP_CREDENTIAL_SETTING_KEYS,
    clear_woocommerce_credentials,
    clear_wordpress_credentials,
    get_push_schedule,
    get_site_sync_settings,
    get_woocommerce_public_info,
    get_wordpress_public_info,
    normalize_push_schedule,
    save_push_schedule,
    save_site_sync_settings,
    save_woocommerce_credentials,
    save_wordpress_credentials,
    validate_site_sync_updates,
)
from qp_crm.services import site_price_sync_service as price_sync
from qp_crm.services import site_product_push_service as product_push

def _clean_html(raw):
    """Strip all HTML tags, decode common entities, collapse whitespace."""
    if not raw:
        return ""
    # Remove tags
    text = re.sub(r"<[^>]+>", "", raw)
    # Decode common HTML entities (e.g. &, ", &#39;, &nbsp;)
    text = _html.unescape(text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _html_to_plain_text(raw):
    """Convert site HTML to readable plain text for manual description mapping."""
    if not raw:
        return ""
    text = str(raw)
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", text)
    text = re.sub(r"(?s)<!--.*?-->", "", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", text)
    text = re.sub(
        r"(?i)</(p|div|li|tr|h[1-6]|blockquote|section|article|ul|ol)>",
        "\n",
        text,
    )
    text = re.sub(r"(?i)</t[dh]>", " | ", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = _html.unescape(text).replace("\xa0", " ")
    lines = []
    for line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()
        line = re.sub(r"\s+\|\s*$", "", line)
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    result = "\n".join(lines).strip()
    result = re.sub(r"\n{3,}", "\n\n", result)
    result = re.sub(r"\n\n(?=- )", "\n", result)
    return result

# Common emoji ranges (kept compact but broad enough to cover pictographs,
# emoticons, flags, transport, supplemental symbols, and variation selectors)
_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"   # Emoticons
    "\U0001F300-\U0001F5FF"   # Misc Symbols and Pictographs
    "\U0001F680-\U0001F6FF"   # Transport and Map
    "\U0001F1E0-\U0001F1FF"   # Regional Indicator Symbols (flags)
    "\U00002700-\U000027BF"   # Dingbats
    "\U0001F900-\U0001F9FF"   # Supplemental Symbols and Pictographs
    "\U00002600-\U000026FF"   # Miscellaneous Symbols
    "\U00002B00-\U00002BFF"   # Miscellaneous Symbols and Arrows
    "\U0001FA00-\U0001FAFF"   # Extended Pictographs
    "\U0000FE00-\U0000FE0F"   # Variation Selectors
    "\U0001F000-\U0001F0FF"   # Geometric Shapes
    "\U0001F170-\U0001F17F"
    "\U0001F180-\U0001F189"
    "\U0001F190-\U0001F19A"
    "\U0001F1A0-\U0001F1A9"
    "\U0001F1B0-\U0001F1B9"
    "\U0001F1C0-\U0001F1CF"
    "\U0001F1D0-\U0001F1DF"
    "\U0001F1E0-\U0001F1EF"
    "\U0001F1F0-\U0001F1FF"
    "\U0001F200-\U0001F2FF"
    "\U0001F700-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U000020D0-\U000020D7"
    "\U0000FE20-\U0000FE2F"
    "\U0000FE0F"
    "]+"
)

# Words that mark noisy lines we want to drop (prices, manufacturer blurb, etc.)
_NOISE_TERMS = [
    "o proizvođaču", "o proizvodjaču", "o proizvodacu", "o proizvodjacu",
    "o proizvodacu", "o brendu", "o marki", "o nama", "o proizvodu",
    "cena:", "cena ", "price:", "rsd", "din", "€", "$", "novo",
    "akcija", "sale", "popust", "preuzmi", "download",
]

def _strip_noise(text):
    """
    Remove emoji, URLs, and drop whole lines that carry prices/manufacturer
    blurbs/'o proizvođaču' boilerplate. Returns cleaned single-line text.
    """
    if not text:
        return ""
    # Remove emoji
    text = _EMOJI_RE.sub("", text)
    # Remove URLs (http/https/www)
    text = re.sub(r"https?://[^\s]+", "", text)
    text = re.sub(r"www\.[^\s]+", "", text)
    # Split into lines, drop noisy lines, then rejoin with single spaces
    lines = text.split("\n")
    kept = []
    for line in lines:
        low = line.lower()
        if any(term in low for term in _NOISE_TERMS):
            continue
        kept.append(line.strip())
    return " ".join(k for k in kept if k)

def _parse_specs(content_raw):
    """
    Parse spec lines of form 'label: value' from content HTML.
    Returns list of [label, value] pairs if 3+ found, else None.
    """
    text = _clean_html(content_raw)
    if not text:
        return None
    pairs = []
    for line in text.split("\n"):
        # A line can contain multiple 'label: value' segments
        for match in re.finditer(r"([A-Za-z][^:]{2,40}?):\s*(.{1,80})", line):
            label = match.group(1).strip()
            value = match.group(2).strip()
            # Avoid treating URLs/HTML leftovers as specs
            if label and value and not label.lower().startswith("http"):
                pairs.append((label, value))
    # Only keep unique labels (first occurrence wins), cap at 30 rows
    seen = {}
    uniq = []
    for label, value in pairs:
        key = label.lower()
        if key not in seen:
            seen[key] = True
            uniq.append((label, value))
        if len(uniq) >= 30:
            break
    if len(uniq) < 3:
        return None
    return uniq

def build_product_description(site_product, max_len=None):
    """
    Deterministic server-side description from site product data (no AI).
    Format:
      NAME
      <blank>
      Paragraph (2-4 sentences) from excerpt, HTML cleaned.
      <blank>
      **KARAKTERISTIKE:**            (only if 3+ 'label: value' pairs found)
      | Parametar | Specifikacija |
      | ... |
    Returns text <= max_len chars (default: effective max_desc_len setting).
    """
    name = _clean_html(site_product.get("name") or "")
    excerpt = _clean_html(site_product.get("excerpt") or "")
    content = _clean_html(site_product.get("content") or "")

    lines = []
    lines.append(name or "Proizvod")
    lines.append("")

    # Paragraph: take up to 2-4 sentences from excerpt, cleaned of emoji/URLs/noise
    if excerpt:
        excerpt_clean = _strip_noise(excerpt)
        sentences = re.findall(r"[^.!?]+[.!?]", excerpt_clean)
        para = " ".join(sentences[:4]) if sentences else excerpt_clean
        para = para.strip()
        if para:
            lines.append(para)
            lines.append("")

    # Obim isporuke (ACF 'included_items' — what's in the box), deterministic
    included = _strip_noise(site_product.get("included_items") or "")
    if included:
        lines.append("**OBIM ISPORUKE:**")
        lines.append(included)
        lines.append("")

    # Specifications table (if 3+ pairs found in content)
    specs = _parse_specs(content)
    if specs:
        lines.append("**KARAKTERISTIKE:**")
        lines.append("| Parametar | Specifikacija |")
        lines.append("|---|---|")
        for label, value in specs:
            value_clean = _strip_noise(value)
            if value_clean:
                lines.append(f"| {label} | {value_clean} |")

    result = "\n".join(lines).strip()
    if max_len is None:
        max_len = get_site_sync_settings()["max_desc_len"]
    if len(result) > max_len:
        result = result[:max_len].rstrip() + "\n..."
    return result


PULL_PAGE_DELAY_SECONDS = 0.25
PULL_PAGE_JITTER_SECONDS = 0.1
PULL_RETRY_BASE_SECONDS = 0.5
PULL_RETRY_MAX_SECONDS = 8.0


def _fetch_store_skus(settings=None):
    """Best-effort id -> SKU map from the public WooCommerce Store API.

    The WP REST product endpoint used for the snapshot does not expose the
    WooCommerce SKU, while the Store API does.  This is deliberately a
    best-effort enrichment: if the Store API is disabled or unreachable the
    snapshot still works and SKU stays empty.
    """
    settings = settings or {}
    base_url = settings.get("base_url")
    if not base_url:
        return {}
    url = base_url.rstrip("/") + "/wp-json/wc/store/products"
    timeout = settings.get("timeout", 15)
    skus = {}
    page = 1
    while True:
        try:
            resp = http_requests.get(
                url,
                params={"per_page": 100, "page": page},
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            return skus
        if not isinstance(data, list):
            return skus
        for item in data:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            sku = str(item.get("sku") or "").strip()
            if sku:
                skus[int(item["id"])] = sku
        headers = getattr(resp, "headers", {}) or {}
        total_pages = int(headers.get("X-WP-TotalPages", "1") or 1)
        if not data or page >= total_pages:
            break
        page += 1
    return skus


def _fetch_store_product_sku(site_id, settings=None):
    """Best-effort fresh SKU lookup for one WooCommerce product."""
    settings = settings or {}
    base_url = settings.get("base_url")
    if not base_url:
        return ""
    try:
        resp = http_requests.get(
            f"{base_url.rstrip('/')}/wp-json/wc/store/products/{site_id}",
            timeout=settings.get("timeout", 15),
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("sku") or "").strip()


def _fetch_all_site_products(settings=None):
    """
    Fetch ALL publish products from the site (paginated).
    Returns list of dicts with normalized fields.
    Raises on network/API error (caller decides to keep old snapshot).
    """
    settings = settings or get_site_sync_settings()
    api_base = settings["api_base"]
    per_page = settings["per_page"]
    timeout = settings["timeout"]
    retries = settings["retries"]

    products = []
    page = 1
    while True:
        resp = None
        for attempt in range(retries + 1):
            try:
                resp = http_requests.get(
                    f"{api_base}/product",
                    params={"per_page": per_page, "page": page,
                            "orderby": "id", "order": "asc", "status": "publish"},
                    timeout=timeout,
                )
                resp.raise_for_status()
                break
            except http_requests.exceptions.RequestException as e:
                if attempt == retries:
                    raise
                sleep_backoff(
                    attempt,
                    base_seconds=PULL_RETRY_BASE_SECONDS,
                    max_seconds=PULL_RETRY_MAX_SECONDS,
                    response=getattr(e, "response", None),
                )
        data = resp.json()
        if not isinstance(data, list):
            raise ValueError("Unexpected API response format.")
        for item in data:
            if item.get("status") != "publish":
                continue
            title = _clean_html(item.get("title", {}).get("rendered") or "")
            if not title:
                continue
            # Brand / category: take first ID from arrays
            brand_ids = item.get("product_brand") or []
            cat_ids = item.get("product_cat") or []
            products.append({
                "id": item.get("id"),
                "name": title,
                "url": item.get("link"),
                "brand_id": brand_ids[0] if brand_ids else None,
                "cat_id": cat_ids[0] if cat_ids else None,
                "featured_media": item.get("featured_media"),
                "modified": item.get("modified"),
                "excerpt": item.get("excerpt", {}).get("rendered") or "",
                "content": item.get("content", {}).get("rendered") or "",
                "included_items": (item.get("acf") or {}).get("included_items") or "",
            })
        total_pages = int(resp.headers.get("X-WP-TotalPages", "1") or 1)
        if page >= total_pages:
            break
        # Be gentle with the shop when the catalogue is large: one small
        # pause between pages (plus jitter) instead of a tight request loop.
        pace(PULL_PAGE_DELAY_SECONDS, PULL_PAGE_JITTER_SECONDS)
        page += 1
    skus = _fetch_store_skus(settings) if products else {}
    for product in products:
        product["sku"] = skus.get(product.get("id"), "")
    return products


def _fetch_brand_and_cat_names(settings=None):
    """Fetch brand names and category names from the site for denormalization."""
    settings = settings or get_site_sync_settings()
    api_base = settings["api_base"]
    timeout = settings["timeout"]

    names = {"brands": {}, "cats": {}}
    try:
        resp = http_requests.get(
            f"{api_base}/product_brand", params={"per_page": 100},
            timeout=timeout,
        )
        resp.raise_for_status()
        for b in resp.json() or []:
            names["brands"][b.get("id")] = _clean_html(b.get("name") or "")
    except Exception:
        pass
    try:
        resp = http_requests.get(
            f"{api_base}/product_cat", params={"per_page": 100},
            timeout=timeout,
        )
        resp.raise_for_status()
        for c in resp.json() or []:
            names["cats"][c.get("id")] = _clean_html(c.get("name") or "")
    except Exception:
        pass
    return names


def _fetch_media_url(media_id, settings=None):
    """Fetch source_url for a media id."""
    if not media_id:
        return None
    settings = settings or get_site_sync_settings()
    try:
        resp = http_requests.get(
            f"{settings['api_base']}/media/{media_id}",
            timeout=settings["timeout"],
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("source_url")
    except Exception:
        return None


@api_v1.route("/sync/settings", methods=["GET"])
@require_api_key
def get_sync_settings():
    """Return the effective Website Sync settings (DB override or default).

    Readable by the same identities that can use product_sync (admin or a
    user with the pricing grant / API key holder).
    """
    conn = get_db()
    try:
        data = get_site_sync_settings(conn)
        data.update(get_woocommerce_public_info(conn))
        data.update(get_wordpress_public_info(conn))
        data["push_schedule"] = get_push_schedule(conn)
    finally:
        conn.close()
    return jsonify({"success": True, "data": data})


@api_v1.route("/sync/settings", methods=["PUT"])
@require_api_key
@require_admin_api
def update_sync_settings():
    """Change Website Sync settings (admin only).

    Partial update: send only the fields you want to change. A field sent as
    null or "" removes its override so the env/config default applies again.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({
            "success": False,
            "error": "No settings provided.",
            "allowed": (
                list(SITE_SYNC_SETTING_KEYS)
                + list(WOO_CREDENTIAL_SETTING_KEYS)
                + list(WP_CREDENTIAL_SETTING_KEYS)
            ),
        }), 400

    errors = {}
    allowed = (
        set(SITE_SYNC_SETTING_KEYS)
        | set(WOO_CREDENTIAL_SETTING_KEYS)
        | set(WP_CREDENTIAL_SETTING_KEYS)
        | {"push_schedule"}
    )
    for name in data:
        if name not in allowed:
            errors[name] = f"Unknown Website Sync setting '{name}'."

    settings_payload = {
        name: value for name, value in data.items()
        if name in SITE_SYNC_SETTING_KEYS
    }
    updates, settings_errors = validate_site_sync_updates(settings_payload)
    errors.update(settings_errors)

    # WooCommerce credentials are a pair. In the API they are either both
    # given (set), or both given blank/null (clear); one alone is an error.
    credential_action = None
    credential_pair = None
    credential_fields = [
        name for name in WOO_CREDENTIAL_SETTING_KEYS if name in data
    ]
    if credential_fields:
        if len(credential_fields) != 2:
            errors["woo_credentials"] = (
                "Provide both woo_consumer_key and woo_consumer_secret, "
                "or both blank to clear the stored credentials."
            )
        else:
            raw_key = data.get("woo_consumer_key")
            raw_secret = data.get("woo_consumer_secret")
            key_text = "" if raw_key is None else str(raw_key).strip()
            secret_text = "" if raw_secret is None else str(raw_secret).strip()
            if not key_text and not secret_text:
                credential_action = "clear"
            elif key_text and secret_text:
                credential_action = "set"
                credential_pair = (key_text, secret_text)
            else:
                errors["woo_credentials"] = (
                    "Provide both woo_consumer_key and woo_consumer_secret, "
                    "or both blank to clear the stored credentials."
                )

    wp_credential_action = None
    wp_credential_pair = None
    wp_credential_fields = [
        name for name in WP_CREDENTIAL_SETTING_KEYS if name in data
    ]
    if wp_credential_fields:
        if len(wp_credential_fields) != 2:
            errors["wp_credentials"] = (
                "Provide both wp_username and wp_app_password, or both blank "
                "to clear the stored credentials."
            )
        else:
            raw_username = data.get("wp_username")
            raw_password = data.get("wp_app_password")
            username = "" if raw_username is None else str(raw_username).strip()
            password = "" if raw_password is None else str(raw_password).strip()
            if not username and not password:
                wp_credential_action = "clear"
            elif username and password:
                wp_credential_action = "set"
                wp_credential_pair = (username, password)
            else:
                errors["wp_credentials"] = (
                    "Provide both wp_username and wp_app_password, or both "
                    "blank to clear the stored credentials."
                )

    schedule_update = None
    if "push_schedule" in data:
        raw_schedule = data.get("push_schedule")
        if not isinstance(raw_schedule, dict):
            errors["push_schedule"] = "Expected an object."
        else:
            schedule_update, schedule_errors = normalize_push_schedule(
                raw_schedule, get_push_schedule())
            for field_name, message in schedule_errors.items():
                errors[f"push_schedule.{field_name}"] = message

    if errors:
        return jsonify({
            "success": False,
            "error": "; ".join(errors.values()),
            "errors": errors,
        }), 400

    conn = get_db()
    try:
        cur = conn.cursor()
        save_site_sync_settings(cur, updates)
        if credential_action == "set":
            save_woocommerce_credentials(cur, *credential_pair)
        elif credential_action == "clear":
            clear_woocommerce_credentials(cur)
        if wp_credential_action == "set":
            save_wordpress_credentials(cur, *wp_credential_pair)
        elif wp_credential_action == "clear":
            clear_wordpress_credentials(cur)
        if schedule_update is not None:
            save_push_schedule(
                cur,
                schedule_update,
                effective_from=_dt.datetime.now(
                    _dt.timezone.utc).isoformat(timespec="seconds"),
            )
        conn.commit()
        settings = get_site_sync_settings(conn)
        settings.update(get_woocommerce_public_info(conn))
        settings.update(get_wordpress_public_info(conn))
        settings["push_schedule"] = get_push_schedule(conn)
    finally:
        conn.close()
    return jsonify({"success": True, "data": settings})


@api_v1.route("/sync/prices/status", methods=["GET"])
@require_api_key
def get_sync_prices_status():
    """Last scheduled price-push run and whether push is configured."""
    conn = get_db()
    try:
        woo = get_woocommerce_public_info(conn)
        state = price_sync.get_price_sync_state(conn)
        schedule = get_push_schedule(conn)
    finally:
        conn.close()
    now = _dt.datetime.now(_dt.timezone.utc)
    next_run = (
        price_sync.next_scheduled_slot(schedule, now)
        if schedule.get("enabled") else None
    )
    return jsonify({
        "success": True,
        "data": {
            "push_schedule": schedule,
            "next_run_at": (
                next_run.isoformat(timespec="seconds") if next_run else None
            ),
            "woo_consumer_key": woo["woo_consumer_key"],
            "woo_consumer_secret_set": woo["woo_consumer_secret_set"],
            "last_run_at": state.get("last_run_at"),
            "last_trigger": state.get("last_trigger"),
            "last_ok_at": state.get("last_ok_at"),
            "last_error": state.get("last_error"),
            "last_summary": state.get("last_summary"),
        },
    })


@api_v1.route("/sync/prices/push", methods=["POST"])
@require_api_key
@require_admin_api
def push_sync_prices():
    """Push linked products' prices to the WooCommerce site (admin only).

    Body (optional): {"force": true}
      * force=false (default): only products changed since the last
        successful push (plus products whose previous attempt failed).
      * force=true: every linked active product with a CRM price, even when
        the last successful push already matches (overwrites manual edits
        made on the site).
    """
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "Expected a JSON object."}), 400
    force = bool(data.get("force", False))
    result = price_sync.push_prices_now(force=force)
    if not result.get("ok"):
        return jsonify({
            "success": False,
            "error": result.get("error") or "Price push failed.",
        }), 400
    return jsonify({"success": True, "data": result})


@api_v1.route("/sync/fetch", methods=["POST"])
@require_api_key
def sync_fetch():
    """
    Manually pull a fresh snapshot of the site products (paginated, publish only).
    Replace-all in site_products inside a transaction.
    Returns {fetched, new, changed, removed_from_site}.
    """
    conn = get_db()
    cur = conn.cursor()

    settings = get_site_sync_settings()
    # Build brand/cat name maps first
    names = _fetch_brand_and_cat_names(settings)
    products = _fetch_all_site_products(settings)

    # NOTE: Bulk image fetching is intentionally skipped.
    # The comparison table shows only text columns (name/brand/category), not images.
    # Images are fetched fresh per-product in /sync/product_info for the "Add to CRM" dialog.
    # Bulk media calls (455 requests) are very slow/throttled and would make fetch unusable.
    for p in products:
        p["image_url"] = None

    fetched_at = _dt.datetime.now().isoformat()

    # Snapshot existing site IDs to compute new/changed/removed
    cur.execute("SELECT id FROM site_products;")
    existing_ids = {row["id"] for row in cur.fetchall()}

    # Build new rows
    new_rows = []
    for p in products:
        new_rows.append((
            p["id"], p["name"], p.get("url"),
            p.get("brand_id"), names["brands"].get(p.get("brand_id")),
            p.get("cat_id"), names["cats"].get(p.get("cat_id")),
            p.get("image_url"), p.get("modified"), fetched_at,
            p.get("included_items"), p.get("sku") or "",
        ))

    # Count new/changed by comparing to existing snapshot
    new_count = 0
    changed_count = 0
    if existing_ids:
        for p in products:
            cur.execute(
                "SELECT name, url, brand_name, cat_name, image_url, modified, "
                "included_items, sku FROM site_products WHERE id = ?;",
                (p["id"],),
            )
            row = cur.fetchone()
            if row is None:
                new_count += 1
            else:
                new_name = names["brands"].get(p.get("brand_id"))
                new_cat = names["cats"].get(p.get("cat_id"))
                if (row["name"] != p["name"] or row["url"] != p.get("url") or
                    row["brand_name"] != new_name or row["cat_name"] != new_cat or
                    row["image_url"] != p.get("image_url") or row["modified"] != p.get("modified") or
                    row["included_items"] != p.get("included_items") or
                    (row["sku"] or "") != (p.get("sku") or "")):
                    changed_count += 1

    # Replace-all in a transaction (only commit when fully built)
    cur.execute("DELETE FROM site_products;")
    cur.executemany(
        """INSERT INTO site_products
        (id, name, url, brand_id, brand_name, cat_id, cat_name, image_url, modified, fetched_at, included_items, sku)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);""",
        new_rows,
    )
    new_ids = {p["id"] for p in products}
    removed_count = len(existing_ids - new_ids)

    # website_url is a cache of the linked snapshot's page. Refresh it only
    # for existing links whose URL actually changed; a vanished snapshot
    # keeps the last known URL until the link is explicitly removed.
    cur.execute("""
        UPDATE products
        SET website_url = (
            SELECT url FROM site_products WHERE id = products.site_product_id
        )
        WHERE site_product_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM site_products WHERE id = products.site_product_id)
          AND COALESCE(website_url, '') <> COALESCE((
              SELECT url FROM site_products WHERE id = products.site_product_id
          ), '');
    """)
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "data": {
            "fetched": len(new_rows),
            "new": new_count,
            "changed": changed_count,
            "removed_from_site": removed_count,
            "fetched_at": fetched_at,
        }
    })


@api_v1.route("/sync/table")
@require_api_key
def sync_table():
    """
    Combined comparison view.
    filter: all | suggested | crm_missing | site_missing (legacy: unlinked)
    q: search by name (both sides)
    Returns {pairs: [...], crm_only: [...], site_only: [...]}.
    pairs = linked pairs + suggested pairs (exact case-insensitive trim name match).
    """
    filter_val = request.args.get("filter", "all")
    q = (request.args.get("q") or "").strip()

    conn = get_db()
    cur = conn.cursor()

    # Search clause applies to both CRM and site names
    like = None
    if q:
        like = f"%{q}%"
        search_params = []
        condition = catalog.name_or_alias_condition("p", q, search_params)
        cur.execute(
            "SELECT id, name, brand, category, status, product_code FROM products p "
            "WHERE merged_into IS NULL AND " + (condition or "0 = 1") +
            " ORDER BY p.name;",
            search_params,
        )
    else:
        cur.execute(
            "SELECT id, name, brand, category, status, product_code FROM products "
            "WHERE merged_into IS NULL ORDER BY name;")
    crm_rows = cur.fetchall()

    if q:
        site_params = [like, like, like]
        site_condition = (
            "(name LIKE ? OR COALESCE(brand_name, '') LIKE ? "
            "OR COALESCE(cat_name, '') LIKE ?"
        )
        if q.isdigit():
            site_condition += " OR id = ?"
            site_params.append(int(q))
        site_condition += ")"
        cur.execute(
            "SELECT id, name, url, brand_name, cat_name, image_url, included_items "
            "FROM site_products WHERE " + site_condition +
            " ORDER BY name;",
            site_params,
        )
    else:
        cur.execute("SELECT id, name, url, brand_name, cat_name, image_url, included_items FROM site_products ORDER BY name;")
    site_rows = cur.fetchall()

    # Build maps
    crm_by_id = {r["id"]: r for r in crm_rows}
    site_by_id = {r["id"]: r for r in site_rows}

    # CRM -> site link map (site_product_id)
    cur.execute(
        "SELECT id, site_product_id FROM products "
        "WHERE site_product_id IS NOT NULL AND merged_into IS NULL;")
    link_rows = cur.fetchall()
    crm_to_site = {}
    for r in link_rows:
        crm_to_site[r["id"]] = r["site_product_id"]

    # Reverse: site -> crm (1:1)
    site_to_crm = {}
    for crm_id, site_id in crm_to_site.items():
        site_to_crm[site_id] = crm_id

    # Persistent "Ignoriši" memory (suggested pairs + whole products the
    # operator does not want to add to the other side).
    ignored_pairs = {
        (row["product_id"], row["site_id"])
        for row in cur.execute(
            "SELECT product_id, site_id FROM site_sync_ignored_pairs;"
        ).fetchall()
    }
    ignored_crm_ids = {
        row["entity_id"] for row in cur.execute(
            "SELECT entity_id FROM site_sync_ignored_products "
            "WHERE side = 'crm';"
        ).fetchall()
    }
    ignored_site_ids = {
        row["entity_id"] for row in cur.execute(
            "SELECT entity_id FROM site_sync_ignored_products "
            "WHERE side = 'site';"
        ).fetchall()
    }

    pairs = []
    crm_only = []
    site_only = []
    ignored_pairs_rows = []
    ignored_crm_only = []
    ignored_site_only = []

    used_crm = set()
    used_site = set()

    # 1. Linked pairs
    for crm_id, site_id in crm_to_site.items():
        crm = crm_by_id.get(crm_id)
        site = site_by_id.get(site_id)
        if crm is None:
            # CRM product deleted - show as site-only with note (link preserved in table via note)
            if site is not None:
                site_only.append({
                    "type": "site_only",
                    "site_id": site["id"], "site_name": site["name"],
                    "site_brand": site["brand_name"], "site_cat": site["cat_name"],
                    "site_url": site["url"], "site_image": site["image_url"],
                    "included_items": site["included_items"] or "",
                    "crm_linked_missing": True,
                })
            used_site.add(site_id)
            continue
        used_crm.add(crm_id)
        if site is not None:
            used_site.add(site_id)
            pairs.append({
                "type": "linked",
                "product_id": crm["id"], "product_code": crm["product_code"],
                "name": crm["name"],
                "brand": crm["brand"], "category": crm["category"],
                "site_id": site["id"], "site_name": site["name"],
                "site_brand": site["brand_name"], "site_cat": site["cat_name"],
                "site_url": site["url"], "site_image": site["image_url"],
                "included_items": site["included_items"] or "",
                "suggested": False,
            })
        else:
            # Linked site product vanished from snapshot -> show in 'fali na sajtu'
            pairs.append({
                "type": "linked_missing_site",
                "product_id": crm["id"], "product_code": crm["product_code"],
                "name": crm["name"],
                "brand": crm["brand"], "category": crm["category"],
                "site_id": site_id, "site_name": None,
                "site_brand": None, "site_cat": None,
                "site_url": None, "site_image": None,
                "included_items": "",
                "suggested": False,
                "note": "Nije u poslednjem snapshot-u (možda je nacrt, "
                        "neobjavljen ili obrisan)",
            })

    # 2. Suggested pairs (aggressive fuzzy matching) between unlinked active
    # CRM products and unlinked site products.  A product can be offered to
    # several candidates at once; suggestions never consume the underlying
    # CRM-only / site-only rows, so an ignored suggestion cannot hide the
    # manual "Dodaj" / "Poveži" actions.
    unlinked_crm_all = [
        crm for crm in crm_rows
        if crm["id"] not in crm_to_site and crm["status"] == PRODUCT_STATUS_ACTIVE
    ]
    unlinked_site_all = [
        site for site in site_rows if site["id"] not in site_to_crm
    ]
    unlinked_crm = [
        crm for crm in unlinked_crm_all if crm["id"] not in ignored_crm_ids
    ]
    unlinked_site = [
        site for site in unlinked_site_all if site["id"] not in ignored_site_ids
    ]
    aliases_by_crm = {}
    for alias_row in cur.execute(
            "SELECT product_id, alias FROM product_aliases;").fetchall():
        aliases_by_crm.setdefault(
            alias_row["product_id"], []).append(alias_row["alias"])
    for suggestion in site_match.build_suggestions(
            unlinked_crm, unlinked_site, aliases_by_crm):
        if (suggestion["crm_id"], suggestion["site_id"]) in ignored_pairs:
            continue
        crm = crm_by_id[suggestion["crm_id"]]
        site = site_by_id[suggestion["site_id"]]
        pairs.append({
            "type": "linked",  # shown as pair (suggestion)
            "product_id": crm["id"], "product_code": crm["product_code"],
            "name": crm["name"],
            "brand": crm["brand"], "category": crm["category"],
            "site_id": site["id"], "site_name": site["name"],
            "site_brand": site["brand_name"], "site_cat": site["cat_name"],
            "site_url": site["url"], "site_image": site["image_url"],
            "included_items": site["included_items"] or "",
            "suggested": True,
            "match_score": suggestion["score"],
            "match_reason": suggestion["reason"],
        })

    # Ignored suggestion pairs are still visible in the dedicated
    # "Ignorisani" filter, where they can be restored.
    for product_id, site_id in sorted(ignored_pairs):
        crm = crm_by_id.get(product_id)
        site = site_by_id.get(site_id)
        if crm is None or site is None:
            continue
        if crm["status"] != PRODUCT_STATUS_ACTIVE:
            continue
        if product_id in crm_to_site or site_id in site_to_crm:
            continue
        ignored_pairs_rows.append({
            "type": "ignored_pair",
            "product_id": crm["id"], "product_code": crm["product_code"],
            "name": crm["name"],
            "brand": crm["brand"], "category": crm["category"],
            "site_id": site["id"], "site_name": site["name"],
            "site_brand": site["brand_name"], "site_cat": site["cat_name"],
            "site_url": site["url"], "site_image": site["image_url"],
            "included_items": site["included_items"] or "",
            "suggested": False,
            "ignored": True,
        })

    # 3. CRM-only (unlinked and usable articles only)
    for crm in unlinked_crm_all:
        if crm["id"] not in used_crm:
            row = {
                "type": "crm_only",
                "product_id": crm["id"], "product_code": crm["product_code"],
                "name": crm["name"],
                "brand": crm["brand"], "category": crm["category"],
                "status": crm["status"],
            }
            if crm["id"] in ignored_crm_ids:
                row["ignored"] = True
                ignored_crm_only.append(row)
            else:
                crm_only.append(row)

    # 4. Site-only (site products without a link, suggestions included)
    for site in unlinked_site_all:
        if site["id"] not in used_site:
            row = {
                "type": "site_only",
                "site_id": site["id"], "site_name": site["name"],
                "site_brand": site["brand_name"], "site_cat": site["cat_name"],
                "site_url": site["url"], "site_image": site["image_url"],
                "included_items": site["included_items"] or "",
                "crm_linked_missing": False,
            }
            if site["id"] in ignored_site_ids:
                row["ignored"] = True
                ignored_site_only.append(row)
            else:
                site_only.append(row)

    # Fetch brand/category dropdown options for the "Add to CRM" dialog
    cur.execute("SELECT name FROM brands ORDER BY name;")
    brand_names = [r["name"] for r in cur.fetchall()]
    cat_names = category_service.list_names(cur)
    cur.execute("SELECT MAX(fetched_at) AS fetched_at FROM site_products;")
    fetched_row = cur.fetchone()
    fetched_at = fetched_row["fetched_at"] if fetched_row else None

    conn.close()

    # Apply filter
    if filter_val == "suggested":
        # Only the suggested pairs; the two "fali" filters already cover
        # CRM-only and site-only rows, so the old "unlinked" view was
        # redundant (and is kept only for backwards compatibility).
        pairs = [p for p in pairs if p.get("suggested")]
        crm_only = []
        site_only = []
    elif filter_val == "unlinked":
        # Show all rows without an active link (suggested pairs + CRM-only + site-only)
        pairs = [p for p in pairs if p.get("suggested")]
        crm_only = crm_only
        site_only = site_only
    elif filter_val == "crm_missing":
        # Only site products missing a CRM counterpart
        pairs = []
        crm_only = []
        site_only = site_only
    elif filter_val == "site_missing":
        # Only CRM products missing a site counterpart (incl. vanished links)
        pairs = [p for p in pairs if p.get("type") == "linked_missing_site"]
        crm_only = crm_only
        site_only = []
    elif filter_val == "all":
        pass
    elif filter_val == "ignored":
        pairs = ignored_pairs_rows
        crm_only = ignored_crm_only
        site_only = ignored_site_only

    return jsonify({
        "success": True,
        "data": {
            "pairs": pairs,
            "crm_only": crm_only,
            "site_only": site_only,
            "fetched_at": fetched_at,
            "brands": brand_names,
            "categories": cat_names,
        }
    })


@api_v1.route("/sync/site_products")
@require_api_key
def sync_site_products():
    """Search unlinked site products for the manual CRM -> site link dialog.

    Already linked site products are excluded by definition: the dialog is
    only for creating a new pair.  Brand/category search is included so the
    operator can narrow a long snapshot by "EAE" or "Geodyna".
    """
    search = (request.args.get("search") or "").strip()
    limit = request.args.get("limit", 50, type=int)
    if limit < 1:
        limit = 50
    if limit > 200:
        limit = 200

    conn = get_db()
    cur = conn.cursor()
    where = [
        "NOT EXISTS (SELECT 1 FROM products p "
        "WHERE p.site_product_id = site_products.id)"
    ]
    params = []
    if search:
        like = f"%{search}%"
        where.append(
            "(name LIKE ? OR COALESCE(brand_name, '') LIKE ? "
            "OR COALESCE(cat_name, '') LIKE ?)")
        params.extend([like, like, like])
    cur.execute(
        "SELECT id, name, url, brand_name, cat_name FROM site_products "
        "WHERE " + " AND ".join(where) +
        " ORDER BY name LIMIT ?;",
        (*params, limit),
    )
    rows = cur.fetchall()
    conn.close()
    return jsonify({
        "success": True,
        "data": [
            {
                "id": row["id"],
                "name": row["name"],
                "url": row["url"],
                "brand_name": row["brand_name"],
                "cat_name": row["cat_name"],
            }
            for row in rows
        ],
    })


def _sync_ignore_target():
    """Resolve an Ignoriši request into (scope, product_id, site_id).

    Both ids -> a suggestion pair; only product_id -> the CRM product is not
    to be added to the site; only site_id -> the site product is not to be
    added to CRM.  Returns (error_response, scope, product_id, site_id).
    """
    data = request.get_json(silent=True) or {}
    raw_product = data.get("product_id")
    raw_site = data.get("site_id")
    try:
        product_id = int(raw_product) if raw_product not in (None, "") else None
        site_id = int(raw_site) if raw_site not in (None, "") else None
    except (TypeError, ValueError):
        return (
            (jsonify({
                "success": False,
                "error": "product_id and site_id must be integers.",
            }), 400),
            None, None, None,
        )
    if product_id is not None and product_id <= 0:
        product_id = None
    if site_id is not None and site_id <= 0:
        site_id = None
    if product_id is None and site_id is None:
        return (
            (jsonify({
                "success": False,
                "error": "product_id and/or site_id is required.",
            }), 400),
            None, None, None,
        )
    scope = "pair" if product_id is not None and site_id is not None else (
        "crm" if product_id is not None else "site")
    return None, scope, product_id, site_id


@api_v1.route("/sync/ignore", methods=["POST"])
@require_api_key
def sync_ignore():
    """Persist an Ignoriši decision for a pair or one whole product side."""
    error, scope, product_id, site_id = _sync_ignore_target()
    if error is not None:
        return error

    conn = get_db()
    cur = conn.cursor()
    if scope == "pair":
        product_row = cur.execute(
            "SELECT id FROM products WHERE id = ?;", (product_id,)).fetchone()
        site_row = cur.execute(
            "SELECT id FROM site_products WHERE id = ?;", (site_id,)).fetchone()
        if product_row is None or site_row is None:
            conn.close()
            return jsonify({
                "success": False,
                "error": "CRM or site product not found.",
            }), 404
        cur.execute(
            "INSERT OR IGNORE INTO site_sync_ignored_pairs "
            "(product_id, site_id, created_at) VALUES (?, ?, ?);",
            (product_id, site_id, _dt.datetime.now().isoformat()))
    elif scope == "crm":
        row = cur.execute(
            "SELECT id FROM products WHERE id = ?;", (product_id,)).fetchone()
        if row is None:
            conn.close()
            return jsonify({
                "success": False, "error": "CRM product not found.",
            }), 404
        cur.execute(
            "INSERT OR IGNORE INTO site_sync_ignored_products "
            "(side, entity_id, created_at) VALUES ('crm', ?, ?);",
            (product_id, _dt.datetime.now().isoformat()))
    else:
        row = cur.execute(
            "SELECT id FROM site_products WHERE id = ?;", (site_id,)).fetchone()
        if row is None:
            conn.close()
            return jsonify({
                "success": False, "error": "Site product not found.",
            }), 404
        cur.execute(
            "INSERT OR IGNORE INTO site_sync_ignored_products "
            "(side, entity_id, created_at) VALUES ('site', ?, ?);",
            (site_id, _dt.datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return jsonify({
        "success": True,
        "data": {
            "scope": scope,
            "product_id": product_id,
            "site_id": site_id,
        },
    })


@api_v1.route("/sync/unignore", methods=["POST"])
@require_api_key
def sync_unignore():
    """Restore an ignored suggestion pair or product to the comparison."""
    error, scope, product_id, site_id = _sync_ignore_target()
    if error is not None:
        return error

    conn = get_db()
    cur = conn.cursor()
    if scope == "pair":
        cur.execute(
            "DELETE FROM site_sync_ignored_pairs "
            "WHERE product_id = ? AND site_id = ?;",
            (product_id, site_id))
    elif scope == "crm":
        cur.execute(
            "DELETE FROM site_sync_ignored_products "
            "WHERE side = 'crm' AND entity_id = ?;",
            (product_id,))
    else:
        cur.execute(
            "DELETE FROM site_sync_ignored_products "
            "WHERE side = 'site' AND entity_id = ?;",
            (site_id,))
    conn.commit()
    conn.close()
    return jsonify({
        "success": True,
        "data": {
            "scope": scope,
            "product_id": product_id,
            "site_id": site_id,
        },
    })


@api_v1.route("/sync/link", methods=["POST"])
@require_api_key
def sync_link():
    """Manually link a CRM product to a site product (1:1, no name check - any pair allowed)."""
    data = request.get_json(silent=True) or {}
    product_id = data.get("product_id")
    site_id = data.get("site_id")
    if not product_id or not site_id:
        return jsonify({"success": False, "error": "product_id and site_id are required."}), 400

    conn = get_db()
    cur = conn.cursor()

    # Verify both exist; only a usable CRM article may get a site link.
    cur.execute(
        "SELECT id, status, merged_into FROM products WHERE id = ?;", (product_id,))
    product_row = cur.fetchone()
    if product_row is None:
        conn.close()
        return jsonify({"success": False, "error": "CRM product not found."}), 404
    if product_row["merged_into"] is not None:
        conn.close()
        return jsonify({"success": False, "error": "Merged-away products cannot be linked to the site."}), 400
    if product_row["status"] != PRODUCT_STATUS_ACTIVE:
        conn.close()
        return jsonify({"success": False, "error": "Only active products can be linked to the site."}), 400
    cur.execute("SELECT id, url FROM site_products WHERE id = ?;", (site_id,))
    site_row = cur.fetchone()
    if site_row is None:
        conn.close()
        return jsonify({"success": False, "error": "Site product not found."}), 404

    # Check 1:1 constraints
    cur.execute("SELECT site_product_id FROM products WHERE site_product_id = ?;", (site_id,))
    if cur.fetchone() is not None:
        conn.close()
        return jsonify({"success": False, "error": "Site product is already linked to another CRM product."}), 400
    cur.execute("SELECT site_product_id FROM products WHERE id = ? AND site_product_id IS NOT NULL;", (product_id,))
    if cur.fetchone() is not None:
        conn.close()
        return jsonify({"success": False, "error": "CRM product is already linked."}), 400

    cur.execute(
        "UPDATE products SET site_product_id = ?, website_url = ? WHERE id = ?;",
        (site_id, site_row["url"], product_id))
    # An explicit link overrides earlier "Ignoriši" decisions for this pair
    # and for the two products themselves.
    cur.execute(
        "DELETE FROM site_sync_ignored_pairs "
        "WHERE product_id = ? AND site_id = ?;",
        (product_id, site_id))
    cur.execute(
        "DELETE FROM site_sync_ignored_products "
        "WHERE (side = 'crm' AND entity_id = ?) "
        "OR (side = 'site' AND entity_id = ?);",
        (product_id, site_id))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "data": {
        "product_id": product_id, "site_id": site_id,
        "website_url": site_row["url"],
    }})


@api_v1.route("/sync/unlink", methods=["POST"])
@require_api_key
def sync_unlink():
    """Break a link between a CRM product and a site product."""
    data = request.get_json(silent=True) or {}
    product_id = data.get("product_id")
    if not product_id:
        return jsonify({"success": False, "error": "product_id is required."}), 400

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "UPDATE products SET site_product_id = NULL, website_url = NULL WHERE id = ?;",
        (product_id,))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "data": {"product_id": product_id}})


@api_v1.route("/sync/product_info")
@require_api_key
def sync_product_info():
    """
    Fetch a single site product (fresh from the WP API) and build its description
    for the 'Add to CRM' dialog. Returns name, description, brand, category,
    image_url, url, and exact-name-match CRM product id (if any).
    """
    site_id = request.args.get("site_id", type=int)
    if not site_id:
        return jsonify({"success": False, "error": "site_id is required."}), 400

    settings = get_site_sync_settings()
    names = _fetch_brand_and_cat_names(settings)
    try:
        resp = http_requests.get(
            f"{settings['api_base']}/product/{site_id}",
            timeout=settings["timeout"],
        )
        resp.raise_for_status()
        item = resp.json()
    except Exception as e:
        return jsonify({"success": False, "error": f"Neuspešno preuzimanje proizvoda sa sajta: {str(e)}"}), 502

    title = _clean_html(item.get("title", {}).get("rendered") or "")
    brand_ids = item.get("product_brand") or []
    cat_ids = item.get("product_cat") or []
    site_product = {
        "id": item.get("id"),
        "name": title,
        "excerpt": item.get("excerpt", {}).get("rendered") or "",
        "content": item.get("content", {}).get("rendered") or "",
        "included_items": (item.get("acf") or {}).get("included_items") or "",
    }
    description = build_product_description(
        site_product, max_len=settings["max_desc_len"])

    image_url = None
    if item.get("featured_media"):
        image_url = _fetch_media_url(item["featured_media"], settings)

    brand_name = names["brands"].get(brand_ids[0]) if brand_ids else None
    cat_name = names["cats"].get(cat_ids[0]) if cat_ids else None

    # Exact-name-match CRM product (case-insensitive, trimmed) for pre-selection
    crm_id = None
    crm_match_brand = ""
    crm_match_category = ""
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT sku FROM site_products WHERE id = ?;", (site_id,))
    sku_row = cur.fetchone()
    product_code = (sku_row["sku"] or "").strip() if sku_row else ""
    cur.execute(
        "SELECT id, brand, category FROM products "
        "WHERE name = ? COLLATE NOCASE AND status = 'aktivan' "
        "AND merged_into IS NULL LIMIT 1;",
        (title.strip(),),
    )
    row = cur.fetchone()
    if row:
        crm_id = row["id"]
        crm_match_brand = row["brand"] or ""
        crm_match_category = row["category"] or ""
    conn.close()
    if not product_code:
        # Snapshot predates the SKU capture or was refreshed before the shop
        # exposed it; ask the Store API for this one product.
        product_code = _fetch_store_product_sku(site_id, settings)

    return jsonify({
        "success": True,
        "data": {
            "site_id": site_id,
            "name": title,
            "description": description,
            "brand": brand_name,
            "category": cat_name,
            "image_url": image_url,
            "url": item.get("link"),
            "included_items": site_product.get("included_items") or "",
            "product_code": product_code,
            "crm_match_id": crm_id,
            "crm_match_brand": crm_match_brand,
            "crm_match_category": crm_match_category,
        }
    })


@api_v1.route("/sync/product_source", methods=["GET"])
@require_api_key
def sync_product_source():
    """Raw site text for the manual description-mapping panel.

    Returns the WordPress short description, long description and ACF
    ``included_items`` as readable plain text.  Nothing is parsed or saved;
    the product form lets the user copy these blocks into the structured
    description fields by hand.
    """
    site_id = request.args.get("site_id", type=int)
    if not site_id:
        return jsonify({"success": False, "error": "site_id is required."}), 400

    settings = get_site_sync_settings()
    try:
        resp = http_requests.get(
            f"{settings['api_base']}/product/{site_id}",
            timeout=settings["timeout"],
        )
        resp.raise_for_status()
        item = resp.json()
    except Exception as exc:
        return jsonify({
            "success": False,
            "error": f"Failed to load site product: {exc}",
        }), 502

    if not isinstance(item, dict):
        return jsonify({
            "success": False,
            "error": "Unexpected site product response.",
        }), 502

    title = _clean_html(item.get("title", {}).get("rendered") or "")
    excerpt = item.get("excerpt", {}).get("rendered") or ""
    content = item.get("content", {}).get("rendered") or ""
    included_items = (item.get("acf") or {}).get("included_items") or ""

    return jsonify({
        "success": True,
        "data": {
            "site_id": site_id,
            "name": title,
            "url": item.get("link"),
            "short_description": _html_to_plain_text(excerpt),
            "description": _html_to_plain_text(content),
            "included_items": _html_to_plain_text(included_items),
        }
    })


@api_v1.route("/sync/add_product", methods=["POST"])
@require_api_key
def sync_add_product():
    """
    Create a CRM product from a site product (manual 'Add to CRM' action).
    Accepts JSON: {site_id, name, description_structured (or legacy
    description), brand, category, image_url}.
    Creates the product and immediately links it to the site product (1:1).
    """
    data = request.get_json(silent=True) or {}
    site_id = data.get("site_id")
    name = (data.get("name") or "").strip()
    description = data.get("description") or ""
    structured_payload = data.get("description_structured")
    structured_provided = (
        "description_structured" in data and structured_payload is not None)
    brand = (data.get("brand") or "").strip()
    category = (data.get("category") or "").strip()
    image_url = (data.get("image_url") or "").strip()
    product_code = (data.get("product_code") or "").strip()

    if not site_id:
        return jsonify({"success": False, "error": "site_id is required."}), 400
    if not name:
        return jsonify({"success": False, "error": "Product name is required."}), 400
    # Brand and category are MANDATORY for products created from the sync
    # dialog (user request 2026-11-06): the modal marks them required and
    # this server check is the real guarantee — an unclassified product can
    # never enter the catalogue through /api/v1/sync/add_product.
    if not brand:
        return jsonify({"success": False, "error": "Brand is required."}), 400
    if not category:
        return jsonify({"success": False, "error": "Category is required."}), 400

    structured = None
    description_data = None
    if structured_provided:
        if not isinstance(structured_payload, dict):
            return jsonify({
                "success": False,
                "error": "description_structured must be a JSON object.",
            }), 400
        structured = description_service.normalize_description_data(
            structured_payload)
        description = description_service.build_description(name, structured)
        description_data = description_service.dump_description_data(structured)

    conn = get_db()
    cur = conn.cursor()

    # Verify site product exists in snapshot
    cur.execute(
        "SELECT id, url, sku FROM site_products WHERE id = ?;", (site_id,))
    site_row = cur.fetchone()
    if site_row is None:
        conn.close()
        return jsonify({"success": False, "error": "Site product not found in snapshot."}), 404
    if not product_code:
        product_code = (site_row["sku"] or "").strip()

    # Check duplicate name (including resolved aliases)
    existing = catalog.find_exact_product(cur, name)
    if existing is not None:
        conn.close()
        return jsonify({"success": False, "error": f"A product with name '{name}' already exists."}), 409

    # Download image if provided (reuse existing photo_url mechanism)
    photo_path = None
    try:
        if image_url:
            stream, orig_filename = download_image_from_url(
            image_url,
            error_content_type="URL does not point to a JPG, PNG or WEBP image.",
            error_request_prefix="Error downloading image from URL: ")
            photo_path = save_product_image(
            stream, orig_filename, name,
            error_ext="Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png, or .webp).",
            error_process_prefix="Error processing image: ")
    except ValueError as e:
        conn.close()
        return jsonify({"success": False, "error": str(e)}), 400

    # Create the CRM product
    cur.execute("""
        INSERT INTO products (name, description, category, brand, photo_path,
                              website_url, product_code, item_type, tracking_regime,
                              description_data)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'proizvod', ?, ?);
    """, (name, description, category, brand, photo_path, site_row["url"],
          product_code or None,
          TRACKING_BY_ITEM_TYPE.get("proizvod", "serialized"), description_data))
    new_id = cur.lastrowid
    category_service.ensure(cur, category)

    # Link immediately (1:1). Check site side not already linked.
    cur.execute("SELECT site_product_id FROM products WHERE site_product_id = ?;", (site_id,))
    if cur.fetchone() is not None:
        conn.rollback()
        conn.close()
        return jsonify({"success": False, "error": "Site product is already linked to another CRM product."}), 400

    cur.execute("UPDATE products SET site_product_id = ? WHERE id = ?;", (site_id, new_id))
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "data": {
            "product_id": new_id,
            "site_id": site_id,
            "name": name,
            # The page's "Add to CRM" button redirects here right away
            # (user request 2026-11-06: save the product and open it in the
            # edit form). Server-side url_for keeps the URL authoritative
            # instead of hard-coding the route in the JS.
            "edit_url": url_for("pricing.edit_product", product_id=new_id),
        }
    })


@api_v1.route("/sync/add_to_site", methods=["POST"])
@require_api_key
def sync_add_to_site():
    """Create a draft WooCommerce product from one CRM product.

    The mapping is intentionally manual and one-time: name, subtitle+intro
    as short description, specifications table + brand about as description,
    scope of delivery as ACF included_items, and the CRM image as featured
    image. Missing sections are omitted.
    """
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Expected a JSON object.",
        }), 400
    product_id = data.get("product_id")
    if not product_id:
        return jsonify({
            "success": False,
            "error": "product_id is required.",
        }), 400
    result = product_push.push_product_to_site(product_id)
    if not result.get("ok"):
        return jsonify({
            "success": False,
            "error": result.get("error") or "Dodavanje na sajt nije uspelo.",
        }), int(result.get("status") or 400)
    return jsonify({
        "success": True,
        "data": {
            "product_id": result["product_id"],
            "site_product_id": result["site_product_id"],
            "site_url": result["site_url"],
            "site_edit_url": result["site_edit_url"],
            "image_uploaded": result["image_uploaded"],
            "warnings": result["warnings"],
        },
    })


# ---------- OpenAPI Spec ----------

@api_v1.route("/openapi.json")
def openapi_spec():
    """Auto-generated OpenAPI 3.0 specification for AI tool discovery."""
    spec = {
        "openapi": "3.0.3",
        "info": {
            "title": "QP-CRM API",
            "description": (
                "AI-friendly API for managing products, categories, brands, "
                "website sync and contacts (Imenik) in QP-CRM. Contacts "
                "endpoints require the contacts module grant (or an admin key). "
                "`website_url` is READ-ONLY: it is copied from the "
                "product's site link established in "
                "/pricing/products/product_sync (autoservisnaoprema.com). "
                "Do not send it on create/update. Use `manufacturer_url` for "
                "the manufacturer's external page. For new products use "
                "`description_structured` (subtitle, intro, specifications, "
                "scope_of_delivery) and `extra_urls`; the server generates the "
                "Markdown `description` and keeps it in sync."),
            "version": "1.0.0",
        },
        "servers": [
            {"url": "http://localhost:5000", "description": "Local pricing server"},
        ],
        "security": [
            {"bearerAuth": []}
        ],
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "hex token (48 characters)",
                }
            },
            "schemas": {
                "ProductSpecification": {
                    "type": "object",
                    "properties": {
                        "parameter": {
                            "type": "string",
                            "description": "Left column: name of the characteristic / parameter.",
                        },
                        "specification": {
                            "type": "string",
                            "description": "Right column: description / value.",
                        },
                    },
                    "required": ["parameter", "specification"],
                },
                "StructuredDescription": {
                    "type": "object",
                    "description": (
                        "Structured source of the product description. The server "
                        "generates `description` from it. Omit empty sections "
                        "instead of sending placeholder rows. Do not include the "
                        "product title or a manufacturer line; the title is "
                        "generated from the product name. `subtitle` is stored "
                        "for API/UI use but is not included in the generated "
                        "description."),
                    "properties": {
                        "subtitle": {
                            "type": "string",
                            "description": "Optional subtitle stored for API/UI use. It is not included in the generated/printed description. Aim for ~60 visible characters; warning above 90.",
                        },
                        "intro": {
                            "type": "string",
                            "description": "Introductory text. Markdown is allowed; aim for ~300 visible characters (warning above 450).",
                        },
                        "specifications": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/ProductSpecification"},
                            "description": "Technical specifications rows. Recommended 8 rows, maximum warning above 12.",
                        },
                        "scope_of_delivery": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Scope of delivery items. Recommended 4 items, maximum warning above 8.",
                        },
                    },
                },
                "DescriptionConversionPreview": {
                    "type": "object",
                    "properties": {
                        "description_structured": {
                            "$ref": "#/components/schemas/StructuredDescription",
                        },
                        "description": {
                            "type": "string",
                            "description": "Generated Markdown for the converted product.",
                        },
                        "recognized": {
                            "type": "boolean",
                            "description": "True when at least one technical-specifications or scope-of-delivery section was recognized.",
                        },
                        "recognized_sections": {
                            "type": "object",
                            "properties": {
                                "specifications": {"type": "boolean"},
                                "scope_of_delivery": {"type": "boolean"},
                            },
                        },
                        "warnings": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                },
                "Product": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "name": {"type": "string"},
                        "description": {"type": "string", "nullable": True},
                        "description_structured": {
                            "nullable": True,
                            "allOf": [
                                {"$ref": "#/components/schemas/StructuredDescription"}
                            ],
                            "description": "Structured source of truth; null when this product still uses a legacy free-text description.",
                        },
                        "category": {"type": "string", "nullable": True},
                        "brand": {"type": "string", "nullable": True},
                        "photo_path": {"type": "string", "nullable": True},
                        "photo_url": {"type": "string", "nullable": True},
                        "website_url": {
                            "type": "string", "nullable": True, "readOnly": True,
                            "description": "Derived from the site link in product_sync: "
                                           "product page on autoservisnaoprema.com.",
                        },
                        "status": {
                            "type": "string",
                            "enum": ["aktivan", "privremen", "neaktivan"],
                        },
                        "manufacturer_url": {
                            "type": "string", "nullable": True,
                            "description": "Manufacturer's external product page.",
                        },
                        "extra_urls": {
                            "type": "array",
                            "items": {"type": "string", "nullable": True},
                            "maxItems": 3,
                            "description": "Up to three optional website-only links (preserve positions; null for empty slots). Never copied into offers.",
                        },
                        "current_price": {"type": "number", "nullable": True},
                        "current_discount_price": {
                            "type": "number", "nullable": True,
                            "description": "Active Akcija sale price for today; null when no action is running.",
                        },
                        "promotion_ends_on": {
                            "type": "string", "nullable": True,
                            "description": "Last day of the active action (YYYY-MM-DD).",
                        },
                    }
                },
                "Category": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string"},
                        "import_percent": {"type": "number"},
                        "margin_percent": {"type": "number"},
                        "domestic_transport": {"type": "number"},
                        "default_extras": {"type": "number"},
                        "warranty_percent": {"type": "number"},
                        "service_percent": {"type": "number"},
                        "instalation": {"type": "number"},
                        "traning": {"type": "number"},
                        "other": {"type": "number"},
                    }
                },
                "PushSchedule": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "frequency": {
                            "type": "string",
                            "enum": ["daily", "every_other_day", "weekly"],
                        },
                        "weekday": {
                            "type": "integer", "minimum": 0, "maximum": 6,
                            "description": "0 = Monday ... 6 = Sunday (used for weekly).",
                        },
                        "anchor_date": {
                            "type": "string", "format": "date",
                            "description": "First day for every_other_day; the job "
                                           "then runs every second day from it.",
                        },
                        "times": {
                            "type": "array", "items": {"type": "string"},
                            "minItems": 1, "maxItems": 2,
                            "description": "One or two HH:MM times per day (Europe/Belgrade).",
                        },
                        "effective_from": {
                            "type": "string", "format": "date-time",
                            "readOnly": True,
                            "description": "Server-set moment the schedule was last saved; "
                                           "older slots are not backfilled.",
                        },
                    }
                },
                "WebsiteSyncSettings": {
                    "type": "object",
                    "properties": {
                        "base_url": {
                            "type": "string",
                            "description": "Base URL of the WordPress shop "
                                           "(the WP REST root is base_url + /wp-json/wp/v2).",
                        },
                        "api_base": {
                            "type": "string", "readOnly": True,
                            "description": "Derived WordPress REST API root.",
                        },
                        "per_page": {"type": "integer", "minimum": 1, "maximum": 100},
                        "timeout": {"type": "integer", "minimum": 1, "maximum": 120},
                        "retries": {"type": "integer", "minimum": 0, "maximum": 10},
                        "max_desc_len": {"type": "integer", "minimum": 100, "maximum": 10000},
                        "push_schedule": {
                            "$ref": "#/components/schemas/PushSchedule",
                        },
                        "woo_consumer_key": {
                            "type": "string",
                            "description": "WooCommerce REST Consumer key (ck_...).",
                        },
                        "woo_consumer_secret_set": {
                            "type": "boolean", "readOnly": True,
                            "description": "True when a Consumer secret is stored "
                                           "(the secret itself is never returned).",
                        },
                    }
                },
                "Contact": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "kind": {
                            "type": "string",
                            "enum": ["company", "person"],
                        },
                        "display_name": {"type": "string"},
                        "first_name": {"type": "string"},
                        "last_name": {"type": "string"},
                        "jmbg": {"type": "string"},
                        "pib": {"type": "string"},
                        "mb": {"type": "string"},
                        "account": {"type": "string"},
                        "billing_address": {"type": "string"},
                        "city": {"type": "string"},
                        "postal_code": {"type": "string"},
                        "country": {"type": "string"},
                        "email": {"type": "string"},
                        "phone": {"type": "string"},
                        "job_title": {"type": "string"},
                        "notes": {"type": "string"},
                        "roles": {
                            "type": "array",
                            "maxItems": 1,
                            "description": "At most one role per contact.",
                            "items": {
                                "type": "string",
                                "enum": [
                                    "client", "supplier", "employee",
                                    "external_collaborator", "partner", "other",
                                ],
                            },
                        },
                        "created_at": {"type": "string", "readOnly": True},
                        "archived": {"type": "boolean", "readOnly": True},
                    },
                },
                "ContactLocation": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "contact_id": {"type": "integer"},
                        "name": {"type": "string"},
                        "address": {"type": "string"},
                        "city": {"type": "string"},
                        "postal_code": {"type": "string"},
                        "country": {"type": "string"},
                        "contact_name": {"type": "string"},
                        "contact_phone": {"type": "string"},
                        "notes": {"type": "string"},
                    },
                },
                "ContactDocument": {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": ["offer", "rent_contract"],
                        },
                        "id": {"type": "integer"},
                        "number": {"type": "string", "nullable": True},
                        "date": {"type": "string", "nullable": True},
                        "client_name": {"type": "string", "nullable": True},
                    },
                },
                "ContactDetail": {
                    "allOf": [
                        {"$ref": "#/components/schemas/Contact"},
                        {
                            "type": "object",
                            "properties": {
                                "locations": {
                                    "type": "array",
                                    "items": {
                                        "$ref": "#/components/schemas/ContactLocation"
                                    },
                                },
                                "documents": {
                                    "type": "array",
                                    "items": {
                                        "$ref": "#/components/schemas/ContactDocument"
                                    },
                                },
                            },
                        },
                    ],
                },
                "ContactFields": {
                    "type": "object",
                    "properties": {
                        "display_name": {"type": "string"},
                        "kind": {
                            "type": "string",
                            "enum": ["company", "person"],
                            "default": "company",
                        },
                        "roles": {
                            "type": "array",
                            "maxItems": 1,
                            "items": {
                                "type": "string",
                                "enum": [
                                    "client", "supplier", "employee",
                                    "external_collaborator", "partner", "other",
                                ],
                            },
                            "description": "At most one role. Omit on update to keep the current role; send [] to clear. More than one role is rejected with 400.",
                        },
                        "first_name": {"type": "string"},
                        "last_name": {"type": "string"},
                        "jmbg": {"type": "string"},
                        "pib": {"type": "string"},
                        "mb": {"type": "string"},
                        "account": {"type": "string"},
                        "billing_address": {"type": "string"},
                        "city": {"type": "string"},
                        "postal_code": {"type": "string"},
                        "country": {"type": "string"},
                        "email": {"type": "string"},
                        "phone": {"type": "string"},
                        "job_title": {"type": "string"},
                        "notes": {"type": "string"},
                    },
                },
                "ContactCreateRequest": {
                    "allOf": [
                        {"$ref": "#/components/schemas/ContactFields"},
                        {"type": "object", "required": ["display_name"]},
                    ],
                },
                "ContactUpdateRequest": {
                    "allOf": [
                        {"$ref": "#/components/schemas/ContactFields"},
                        {"type": "object"},
                    ],
                },
                "ContactLocationFields": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "address": {"type": "string"},
                        "city": {"type": "string"},
                        "postal_code": {"type": "string"},
                        "country": {"type": "string"},
                        "contact_name": {"type": "string"},
                        "contact_phone": {"type": "string"},
                        "notes": {"type": "string"},
                    },
                },
                "ContactLocationCreateRequest": {
                    "allOf": [
                        {"$ref": "#/components/schemas/ContactLocationFields"},
                        {"type": "object", "required": ["name"]},
                    ],
                },
                "ContactLocationUpdateRequest": {
                    "allOf": [
                        {"$ref": "#/components/schemas/ContactLocationFields"},
                        {"type": "object"},
                    ],
                },
                "Error": {
                    "type": "object",
                    "properties": {
                        "success": {"type": "boolean", "enum": [False]},
                        "error": {"type": "string"},
                    }
                },
            },
        },
        "paths": {
            "/api/v1/health": {
                "get": {
                    "summary": "Health check",
                    "operationId": "healthCheck",
                    "security": [],
                    "responses": {
                        "200": {"description": "API is running"},
                    }
                }
            },
            "/api/v1/contacts": {
                "get": {
                    "summary": "List/search contacts (Imenik)",
                    "operationId": "listContacts",
                    "parameters": [
                        {"name": "search", "in": "query",
                         "schema": {"type": "string"}},
                        {"name": "kind", "in": "query",
                         "schema": {"type": "string", "enum": ["company", "person"]}},
                        {"name": "role", "in": "query",
                         "description": "One role, or comma-separated roles; may be repeated. Matches contacts holding ANY listed role.",
                         "schema": {"type": "string"}},
                        {"name": "country", "in": "query",
                         "schema": {"type": "string"}},
                        {"name": "include_archived", "in": "query",
                         "description": "Include archived contacts in addition to active ones.",
                         "schema": {"type": "boolean", "default": False}},
                        {"name": "page", "in": "query",
                         "schema": {"type": "integer", "default": 1}},
                        {"name": "per_page", "in": "query",
                         "schema": {"type": "integer", "default": 25, "maximum": 100}},
                    ],
                    "responses": {
                        "200": {
                            "description": "Paginated contact list",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {
                                                "type": "array",
                                                "items": {"$ref": "#/components/schemas/Contact"},
                                            },
                                            "pagination": {
                                                "type": "object",
                                                "properties": {
                                                    "page": {"type": "integer"},
                                                    "per_page": {"type": "integer"},
                                                    "total": {"type": "integer"},
                                                    "total_pages": {"type": "integer"},
                                                },
                                            },
                                        },
                                    }
                                }
                            },
                        },
                        "400": {"description": "Invalid filter (kind/role)"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                    },
                },
                "post": {
                    "summary": "Create a contact",
                    "operationId": "createContact",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ContactCreateRequest"
                                }
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "Contact created",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {"$ref": "#/components/schemas/ContactDetail"},
                                        },
                                    }
                                }
                            },
                        },
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "409": {"description": "PIB or MB already used by another active contact"},
                    },
                },
            },
            "/api/v1/contacts/{contact_id}": {
                "parameters": [
                    {"name": "contact_id", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                ],
                "get": {
                    "summary": "Get one contact with roles, extra locations and linked documents",
                    "operationId": "getContact",
                    "responses": {
                        "200": {
                            "description": "Contact detail",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {"$ref": "#/components/schemas/ContactDetail"},
                                        },
                                    }
                                }
                            },
                        },
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                    },
                },
                "put": {
                    "summary": "Update a contact (partial; omitted fields stay unchanged)",
                    "operationId": "updateContact",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ContactUpdateRequest"
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Contact updated",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {"$ref": "#/components/schemas/ContactDetail"},
                                        },
                                    }
                                }
                            },
                        },
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                        "409": {"description": "PIB or MB already used by another active contact"},
                    },
                },
                "patch": {
                    "summary": "Update a contact (same partial semantics as PUT)",
                    "operationId": "patchContact",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ContactUpdateRequest"
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Contact updated"},
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                        "409": {"description": "PIB or MB already used by another active contact"},
                    },
                },
            },
            "/api/v1/contacts/{contact_id}/archive": {
                "parameters": [
                    {"name": "contact_id", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                ],
                "post": {
                    "summary": "Archive a contact (no deletion)",
                    "operationId": "archiveContact",
                    "responses": {
                        "200": {
                            "description": "Contact archived",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {"$ref": "#/components/schemas/ContactDetail"},
                                        },
                                    }
                                }
                            },
                        },
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                    },
                },
            },
            "/api/v1/contacts/{contact_id}/unarchive": {
                "parameters": [
                    {"name": "contact_id", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                ],
                "post": {
                    "summary": "Return an archived contact to active status",
                    "operationId": "unarchiveContact",
                    "responses": {
                        "200": {"description": "Contact unarchived"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                    },
                },
            },
            "/api/v1/contacts/{contact_id}/locations": {
                "parameters": [
                    {"name": "contact_id", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                ],
                "get": {
                    "summary": "List extra locations and the main address",
                    "operationId": "listContactLocations",
                    "responses": {
                        "200": {
                            "description": "Main address plus extra locations",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "success": {"type": "boolean"},
                                            "data": {
                                                "type": "object",
                                                "properties": {
                                                    "contact_id": {"type": "integer"},
                                                    "main_address": {
                                                        "type": "object",
                                                        "properties": {
                                                            "address": {"type": "string"},
                                                            "city": {"type": "string"},
                                                            "postal_code": {"type": "string"},
                                                            "country": {"type": "string"},
                                                        },
                                                    },
                                                    "locations": {
                                                        "type": "array",
                                                        "items": {"$ref": "#/components/schemas/ContactLocation"},
                                                    },
                                                },
                                            },
                                        },
                                    }
                                }
                            },
                        },
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                    },
                },
                "post": {
                    "summary": "Add an extra location",
                    "operationId": "createContactLocation",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ContactLocationCreateRequest"
                                }
                            }
                        },
                    },
                    "responses": {
                        "201": {"description": "Location created"},
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Contact not found"},
                    },
                },
            },
            "/api/v1/contacts/{contact_id}/locations/{location_id}": {
                "parameters": [
                    {"name": "contact_id", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                    {"name": "location_id", "in": "path", "required": True,
                     "schema": {"type": "integer"}},
                ],
                "get": {
                    "summary": "Get one extra location",
                    "operationId": "getContactLocation",
                    "responses": {
                        "200": {"description": "Location detail"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Location not found for this contact"},
                    },
                },
                "put": {
                    "summary": "Update an extra location (partial)",
                    "operationId": "updateContactLocation",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ContactLocationUpdateRequest"
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Location updated"},
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Location not found for this contact"},
                    },
                },
                "patch": {
                    "summary": "Update an extra location (same partial semantics as PUT)",
                    "operationId": "patchContactLocation",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ContactLocationUpdateRequest"
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Location updated"},
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Location not found for this contact"},
                    },
                },
                "delete": {
                    "summary": "Delete an extra location (refused if equipment still uses it)",
                    "operationId": "deleteContactLocation",
                    "responses": {
                        "200": {"description": "Location deleted"},
                        "401": {"description": "Missing Authorization header and no session"},
                        "403": {"description": "Invalid key or no contacts module access"},
                        "404": {"description": "Location not found for this contact"},
                        "409": {"description": "Location is referenced by equipment/roba"},
                    },
                },
            },
            "/api/v1/products": {
                "get": {
                    "summary": "List/search products",
                    "operationId": "listProducts",
                    "parameters": [
                        {"name": "search", "in": "query", "schema": {"type": "string"}},
                        {"name": "brand", "in": "query", "schema": {"type": "string"}},
                        {"name": "category", "in": "query", "schema": {"type": "string"}},
                        {"name": "status", "in": "query", "description": "aktivan (default), privremen, neaktivan, or all",
                         "schema": {"type": "string", "default": "aktivan"}},
                        {"name": "unlinked", "in": "query",
                         "description": "Only products without a website link "
                                        "(used by the Product Sync link dialog).",
                         "schema": {"type": "boolean", "default": False}},
                        {"name": "page", "in": "query", "schema": {"type": "integer", "default": 1}},
                        {"name": "per_page", "in": "query", "schema": {"type": "integer", "default": 25}},
                    ],
                    "responses": {
                        "200": {"description": "Paginated product list"},
                    }
                },
                "post": {
                    "summary": "Create a new product",
                    "operationId": "createProduct",
                    "requestBody": {
                        "content": {
                            "multipart/form-data": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "description": {"type": "string"},
                                        "category": {"type": "string"},
                                        "brand": {"type": "string"},
                                        "photo": {"type": "string", "format": "binary"},
                                        "photo_url": {"type": "string", "description": "URL to download photo from"},
                                        "manufacturer_url": {"type": "string", "description": "Manufacturer's external product page."},
                                        "product_code": {"type": "string"},
                                        "item_type": {"type": "string", "enum": ["proizvod", "usluga", "softver", "deo", "dodatna_oprema"]},
                                    },
                                    "required": ["name"],
                                }
                            },
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "description": {
                                            "type": "string",
                                            "description": "Legacy free-text description. Omit when sending description_structured.",
                                        },
                                        "description_structured": {
                                            "$ref": "#/components/schemas/StructuredDescription",
                                            "description": "Preferred for new products. The server generates the Markdown description and stores this object as the source of truth.",
                                        },
                                        "extra_urls": {
                                            "type": "array",
                                            "items": {"type": "string", "nullable": True},
                                            "maxItems": 3,
                                            "description": "Up to three optional website-only links. Not copied into offers.",
                                        },
                                        "category": {"type": "string"},
                                        "brand": {"type": "string"},
                                        "photo_url": {"type": "string"},
                                        "manufacturer_url": {"type": "string", "description": "Manufacturer's external product page."},
                                        "product_code": {"type": "string"},
                                        "item_type": {"type": "string", "enum": ["proizvod", "usluga", "softver", "deo", "dodatna_oprema"]},
                                    },
                                    "required": ["name", "item_type"],
                                }
                            },
                        }
                    },
                    "responses": {
                        "201": {"description": "Product created"},
                        "400": {"description": "Validation error"},
                        "409": {"description": "Duplicate name"},
                    }
                },
            },
            "/api/v1/products/parse-description": {
                "post": {
                    "summary": "Parse a legacy product description",
                    "operationId": "parseProductDescription",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "description": {
                                            "type": "string",
                                            "description": "Legacy free-text description to parse.",
                                        },
                                        "product_name": {
                                            "type": "string",
                                            "description": "Used to strip a matching title line and to build the description preview.",
                                        },
                                    },
                                    "required": ["description"],
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Parsed preview; nothing is saved. "
                                           "See DescriptionConversionPreview in components/schemas.",
                        },
                        "400": {"description": "Validation error"},
                    },
                }
            },
            "/api/v1/products/{product_id}/convert-description": {
                "post": {
                    "summary": "Preview or apply conversion of one legacy description",
                    "operationId": "convertProductDescription",
                    "parameters": [
                        {"name": "product_id", "in": "path", "required": True,
                         "schema": {"type": "integer"}},
                    ],
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "dry_run": {
                                            "type": "boolean",
                                            "default": True,
                                            "description": "True (default) previews the conversion without saving; false saves it.",
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Preview or saved conversion"},
                        "404": {"description": "Not found"},
                        "409": {
                            "description": "Already structured, merged archive row, or no legacy description",
                        },
                    },
                }
            },
            "/api/v1/products/convert-descriptions": {
                "post": {
                    "summary": "Preview or apply conversion for many legacy descriptions",
                    "operationId": "convertProductDescriptions",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "product_ids": {
                                            "type": "array",
                                            "items": {"type": "integer"},
                                            "description": "Optional IDs. Omit to select every non-merged product with a legacy description.",
                                        },
                                        "dry_run": {
                                            "type": "boolean",
                                            "default": True,
                                            "description": "True (default) previews everything without saving; false saves all eligible rows.",
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Batch preview or saved conversion"},
                        "400": {"description": "Validation error"},
                    },
                }
            },
            "/api/v1/products/{product_id}": {
                "get": {
                    "summary": "Get product by ID",
                    "operationId": "getProduct",
                    "parameters": [
                        {"name": "product_id", "in": "path", "required": True, "schema": {"type": "integer"}},
                    ],
                    "responses": {
                        "200": {"description": "Product details"},
                        "404": {"description": "Not found"},
                    }
                },
                "put": {
                    "summary": "Update a product",
                    "operationId": "updateProduct",
                    "parameters": [
                        {"name": "product_id", "in": "path", "required": True, "schema": {"type": "integer"}},
                    ],
                    "requestBody": {
                        "content": {
                            "multipart/form-data": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "description": {"type": "string"},
                                        "category": {"type": "string"},
                                        "brand": {"type": "string"},
                                        "photo": {"type": "string", "format": "binary"},
                                        "photo_url": {"type": "string"},
                                        "manufacturer_url": {"type": "string", "description": "Manufacturer's external product page."},
                                        "product_code": {"type": "string"},
                                        "item_type": {"type": "string", "enum": ["proizvod", "usluga", "softver", "deo", "dodatna_oprema"]},
                                    },
                                }
                            },
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "description": {
                                            "type": "string",
                                            "description": "Legacy free-text description. Sending it switches the product to legacy mode and clears the structured description.",
                                        },
                                        "description_structured": {
                                            "$ref": "#/components/schemas/StructuredDescription",
                                            "description": "Structured description replacement. The server regenerates the Markdown description from it.",
                                        },
                                        "extra_urls": {
                                            "type": "array",
                                            "items": {"type": "string", "nullable": True},
                                            "maxItems": 3,
                                            "description": "Replacement for the three optional website-only links. Sending an empty list clears them.",
                                        },
                                        "category": {"type": "string"},
                                        "brand": {"type": "string"},
                                        "photo_url": {"type": "string"},
                                        "manufacturer_url": {"type": "string", "description": "Manufacturer's external product page."},
                                        "product_code": {"type": "string"},
                                        "item_type": {"type": "string", "enum": ["proizvod", "usluga", "softver", "deo", "dodatna_oprema"]},
                                    },
                                }
                            },
                        }
                    },
                    "responses": {
                        "200": {"description": "Product updated"},
                        "404": {"description": "Not found"},
                        "409": {"description": "Duplicate name or merged-away archive row"},
                    }
                },
                "delete": {
                    "summary": "Delete a product",
                    "operationId": "deleteProduct",
                    "parameters": [
                        {"name": "product_id", "in": "path", "required": True, "schema": {"type": "integer"}},
                    ],
                    "responses": {
                        "200": {"description": "Product deleted"},
                        "404": {"description": "Not found"},
                        "409": {"description": "Product is in use or has a site link"},
                    }
                },
            },
            "/api/v1/categories": {
                "get": {
                    "summary": "List all categories",
                    "operationId": "listCategories",
                    "description": "Categories are a pure product taxonomy; "
                                   "they carry no pricing parameters.",
                    "parameters": [
                        {"name": "search", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"description": "Category list"},
                    }
                },
                "post": {
                    "summary": "Create a category",
                    "operationId": "createOrUpdateCategory",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "category": {"type": "string"},
                                    },
                                    "required": ["category"],
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {"description": "Category created/updated"},
                        "400": {"description": "Validation error"},
                    }
                },
            },
            "/api/v1/categories/{category_name}": {
                "delete": {
                    "summary": "Delete a category",
                    "operationId": "deleteCategory",
                    "parameters": [
                        {"name": "category_name", "in": "path", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"description": "Category deleted"},
                        "404": {"description": "Not found"},
                        "409": {"description": "Category in use"},
                    }
                },
            },
            "/api/v1/brands": {
                "get": {
                    "summary": "List all brands",
                    "operationId": "listBrands",
                    "parameters": [
                        {"name": "search", "in": "query", "schema": {"type": "string"}},
                        {"name": "with_about", "in": "query",
                         "description": "1/true returns [{name, about}] instead of names.",
                         "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"description": "Brand names, or {name, about} objects with with_about=1"},
                    }
                },
                "post": {
                    "summary": "Create a brand",
                    "operationId": "createBrand",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "about": {
                                            "type": "string",
                                            "description": "O proizvođaču text (optional).",
                                        },
                                    },
                                    "required": ["name"],
                                }
                            }
                        }
                    },
                    "responses": {
                        "201": {"description": "Brand created"},
                        "400": {"description": "Validation error"},
                    }
                },
            },
            "/api/v1/brands/{brand_name}": {
                "get": {
                    "summary": "Get brand details",
                    "operationId": "getBrand",
                    "parameters": [
                        {"name": "brand_name", "in": "path", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"description": "Brand with name and about"},
                        "404": {"description": "Not found"},
                    }
                },
                "put": {
                    "summary": "Update a brand's O proizvođaču text",
                    "operationId": "updateBrand",
                    "parameters": [
                        {"name": "brand_name", "in": "path", "required": True, "schema": {"type": "string"}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "about": {
                                            "type": "string",
                                            "description": "O proizvođaču text; empty string clears it.",
                                        },
                                    },
                                    "required": ["about"],
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {"description": "Brand updated"},
                        "400": {"description": "about is required"},
                        "404": {"description": "Not found"},
                    }
                },
                "delete": {
                    "summary": "Delete a brand",
                    "operationId": "deleteBrand",
                    "parameters": [
                        {"name": "brand_name", "in": "path", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"description": "Brand deleted"},
                        "404": {"description": "Not found"},
                        "409": {"description": "Brand in use"},
                    }
                },
            },
            "/api/v1/sync/product_source": {
                "get": {
                    "summary": "Get raw website product text",
                    "operationId": "getSyncProductSource",
                    "description": "Returns the linked WordPress product's "
                                   "short description, long description and "
                                   "ACF included_items as readable plain text "
                                   "for one-time manual mapping in the "
                                   "'Dodaj u CRM' dialog. Nothing is parsed "
                                   "or saved by this endpoint.",
                    "parameters": [
                        {
                            "name": "site_id",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "integer"},
                        },
                    ],
                    "responses": {
                        "200": {"description": "Raw site product text"},
                        "400": {"description": "site_id is required"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Invalid key or no pricing access"},
                        "502": {"description": "Site product could not be loaded"},
                    },
                },
            },
            "/api/v1/sync/site_products": {
                "get": {
                    "summary": "Search unlinked website products",
                    "operationId": "searchSyncSiteProducts",
                    "description": "Search the last website snapshot for "
                                   "products that are not linked to a CRM "
                                   "product. Used by the CRM -> site "
                                   "'Poveži' dialog; already linked site "
                                   "products are always excluded.",
                    "parameters": [
                        {"name": "search", "in": "query",
                         "description": "Name, brand or category substring.",
                         "schema": {"type": "string"}},
                        {"name": "limit", "in": "query",
                         "schema": {"type": "integer", "default": 50}},
                    ],
                    "responses": {
                        "200": {"description": "Unlinked site products"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Invalid key or no pricing access"},
                    },
                },
            },
            "/api/v1/sync/ignore": {
                "post": {
                    "summary": "Ignore a suggested pair or a product side",
                    "operationId": "ignoreSyncSuggestion",
                    "description": "Send product_id + site_id to hide one "
                                   "suggested pair, product_id alone to stop "
                                   "offering that CRM product for the site, "
                                   "or site_id alone to stop offering that "
                                   "site product for CRM. Ignored rows are "
                                   "available under filter=ignored.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "product_id": {"type": "integer"},
                                        "site_id": {"type": "integer"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Ignored"},
                        "400": {"description": "Missing/invalid ids"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Invalid key or no pricing access"},
                        "404": {"description": "Product not found"},
                    },
                },
            },
            "/api/v1/sync/unignore": {
                "post": {
                    "summary": "Restore an ignored pair or product side",
                    "operationId": "unignoreSyncSuggestion",
                    "description": "Same id combination as /sync/ignore; "
                                   "removes the persisted ignore row.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "product_id": {"type": "integer"},
                                        "site_id": {"type": "integer"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Restored"},
                        "400": {"description": "Missing/invalid ids"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Invalid key or no pricing access"},
                    },
                },
            },
            "/api/v1/sync/add_to_site": {
                "post": {
                    "summary": "Create a draft WooCommerce product from CRM",
                    "operationId": "addProductToSite",
                    "description": "One-time manual push: maps the CRM name, "
                                   "subtitle + intro to short_description, "
                                   "specifications table + brand about to the "
                                   "description, scope of delivery to ACF "
                                   "included_items, and uploads the CRM image. "
                                   "The product is created as a draft and then "
                                   "linked in the CRM. Requires WooCommerce "
                                   "Read/Write credentials and a WordPress "
                                   "Application Password for image upload.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["product_id"],
                                    "properties": {
                                        "product_id": {"type": "integer"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Draft product created and linked"},
                        "400": {"description": "Missing product_id or configuration"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Invalid key or no pricing access"},
                        "409": {"description": "Already linked, merged, inactive or duplicate site name"},
                        "502": {"description": "WooCommerce or WordPress request failed"},
                    },
                },
            },
            "/api/v1/sync/settings": {
                "get": {
                    "summary": "Get effective Website Sync settings",
                    "operationId": "getSyncSettings",
                    "description": "Returns the settings used by product_sync: "
                                   "DB overrides when present, otherwise the "
                                   "config/env defaults.",
                    "responses": {
                        "200": {"description": "Effective Website Sync settings"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Invalid key or no pricing access"},
                    }
                },
                "put": {
                    "summary": "Update Website Sync settings (admin only)",
                    "operationId": "updateSyncSettings",
                    "description": "Partial update. Send only fields to change; "
                                   "send null or \"\" to remove an override and "
                                   "use the config/env default again. Changes "
                                   "apply to the next sync request (no restart).",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "base_url": {
                                            "type": "string", "nullable": True,
                                            "description": "http(s) URL, no query/fragment.",
                                        },
                                        "per_page": {
                                            "type": "integer", "nullable": True,
                                            "minimum": 1, "maximum": 100,
                                        },
                                        "timeout": {
                                            "type": "integer", "nullable": True,
                                            "minimum": 1, "maximum": 120,
                                        },
                                        "retries": {
                                            "type": "integer", "nullable": True,
                                            "minimum": 0, "maximum": 10,
                                        },
                                        "max_desc_len": {
                                            "type": "integer", "nullable": True,
                                            "minimum": 100, "maximum": 10000,
                                        },
                                        "push_schedule": {
                                            "type": "object",
                                            "description": "Partial automatic price-push "
                                                           "schedule. Missing fields keep the "
                                                           "current value; the server resets "
                                                           "effective_from to now on every save.",
                                            "properties": {
                                                "enabled": {"type": "boolean"},
                                                "frequency": {
                                                    "type": "string",
                                                    "enum": ["daily", "every_other_day", "weekly"],
                                                },
                                                "weekday": {
                                                    "type": "integer", "minimum": 0, "maximum": 6,
                                                },
                                                "anchor_date": {
                                                    "type": "string", "format": "date",
                                                },
                                                "times": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                    "minItems": 1, "maxItems": 2,
                                                },
                                            },
                                        },
                                        "woo_consumer_key": {
                                            "type": "string", "nullable": True,
                                            "description": "WooCommerce REST Consumer key. "
                                                           "Must be sent together with "
                                                           "woo_consumer_secret; both blank "
                                                           "clears the stored credentials.",
                                        },
                                        "woo_consumer_secret": {
                                            "type": "string", "nullable": True,
                                            "description": "WooCommerce REST Consumer secret "
                                                           "(write-only; never returned).",
                                        },
                                        "wp_username": {
                                            "type": "string", "nullable": True,
                                            "description": "WordPress username for media uploads. "
                                                           "Must be sent together with "
                                                           "wp_app_password; both blank clears "
                                                           "the stored credentials.",
                                        },
                                        "wp_app_password": {
                                            "type": "string", "nullable": True,
                                            "description": "WordPress Application Password "
                                                           "(write-only; never returned).",
                                        },
                                    },
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {"description": "Updated effective settings"},
                        "400": {"description": "Validation error"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Admin API key/session required"},
                    }
                },
            },
            "/api/v1/sync/prices/status": {
                "get": {
                    "summary": "Get the scheduled price-push status",
                    "operationId": "getSyncPricesStatus",
                    "description": "Last scheduled run, its summary/error, the "
                                   "configured push schedule and whether credentials are set.",
                    "responses": {
                        "200": {"description": "Price-push status"},
                        "401": {"description": "Missing authentication"},
                    }
                },
            },
            "/api/v1/sync/prices/push": {
                "post": {
                    "summary": "Push linked product prices to WooCommerce (admin only)",
                    "operationId": "pushSyncPrices",
                    "description": "Sends the latest regular price and the currently "
                                   "active action price to linked active products that "
                                   "have a CRM price. Products without a price are skipped; "
                                   "scheduled future actions are not sent before they start. "
                                   "The scheduled job runs this with force=false; the admin "
                                   "button uses force=true.",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "force": {
                                            "type": "boolean", "default": False,
                                            "description": "true = push every eligible "
                                                           "product; false = only products "
                                                           "changed since the last successful push.",
                                        },
                                    },
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {"description": "Push result (pushed/unchanged/skipped/errors)"},
                        "400": {"description": "Credentials missing or settings invalid"},
                        "401": {"description": "Missing authentication"},
                        "403": {"description": "Admin API key/session required"},
                    }
                },
            },
        },
    }
    return jsonify(spec)
