"""Temporary-product queue, status actions and merge review (2026-12-15).

All routes live under the existing pricing blueprint (require_module
'pricing').  Merging still calls product_alias_service.merge_products; this
module only adds the queue, the preview and the controlled status actions.
"""

from flask import flash, redirect, render_template, request, url_for

from ..app import bp, get_db
from qp_crm.services import product_alias_service as aliases
from qp_crm.services import product_catalog_service as catalog
from qp_crm.shared.schema import (
    PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_INACTIVE,
)


def _safe_next(default_endpoint, **values):
    candidate = request.form.get("next") or request.args.get("next") or ""
    if candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return url_for(default_endpoint, **values)


def _load_product(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM products WHERE id = ?;", (product_id,)
        ).fetchone()
    finally:
        conn.close()


def _product_targets(current_id, query=""):
    rows = catalog.active_products_for_pick(query, limit=200)
    return [row for row in rows if row["id"] != current_id]


@bp.route("/products/temporary")
def temporary_products():
    page = request.args.get("page", 1, type=int) or 1
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'default_items_per_page';"
        ).fetchone()
        per_page = int(row["value"]) if row else 25
    finally:
        conn.close()
    data = catalog.queue_page(page=page, per_page=per_page)
    return render_template("pricing/temporary_queue.html", **data)


@bp.route("/products/<int:product_id>/status", methods=["GET", "POST"])
def product_status(product_id):
    product = _load_product(product_id)
    if product is None:
        flash("Artikal ne postoji.", "error")
        return redirect(url_for("pricing.list_products"))
    if product["merged_into"] is not None:
        flash(f"Artikal je spojen u #{product['merged_into']}.", "info")
        return redirect(url_for("pricing.edit_product", product_id=product["merged_into"]))

    if request.method == "POST":
        new_status = request.form.get("status") or ""
        ok, message = catalog.change_status(
            product_id, new_status,
            note=request.form.get("note"),
            replaced_by=request.form.get("replaced_by") or None,
            set_replaced_by=True,
        )
        flash(message, "success" if ok else "error")
        return redirect(_safe_next(
            "pricing.product_status", product_id=product_id))

    return render_template(
        "pricing/product_status.html",
        product=product,
    )


@bp.route("/products/<int:product_id>/activate", methods=["POST"])
def activate_product(product_id):
    ok, message = catalog.change_status(product_id, PRODUCT_STATUS_ACTIVE)
    flash(message, "success" if ok else "error")
    if not ok:
        return redirect(url_for("pricing.edit_product", product_id=product_id))
    return redirect(_safe_next("pricing.temporary_products"))


@bp.route("/products/<int:product_id>/deactivate", methods=["POST"])
def deactivate_product(product_id):
    ok, message = catalog.change_status(
        product_id, PRODUCT_STATUS_INACTIVE,
        note=request.form.get("note"),
        replaced_by=request.form.get("replaced_by") or None,
        set_replaced_by="replaced_by" in request.form,
    )
    flash(message, "success" if ok else "error")
    return redirect(_safe_next("pricing.temporary_products"))


@bp.route("/products/<int:product_id>/suggestions/<int:candidate_id>/dismiss", methods=["POST"])
def dismiss_suggestion(product_id, candidate_id):
    ok, message = catalog.dismiss_suggestion(product_id, candidate_id)
    flash(message, "success" if ok else "error")
    return redirect(_safe_next("pricing.temporary_products"))


@bp.route("/products/<int:product_id>/merge", methods=["GET", "POST"])
def merge_product(product_id):
    source = _load_product(product_id)
    if source is None:
        flash("Artikal ne postoji.", "error")
        return redirect(url_for("pricing.temporary_products"))
    if source["merged_into"] is not None:
        flash(f"Artikal je već spojen u #{source['merged_into']}.", "info")
        return redirect(url_for("pricing.temporary_products"))

    if request.method == "POST":
        target_id = request.form.get("target_id", type=int)
        if not target_id:
            flash("Izaberi ciljni artikal.", "error")
            return redirect(url_for("pricing.merge_product", product_id=product_id))
        ok, result = aliases.merge_products(product_id, target_id)
        if ok:
            flash(result["message"], "success")
            return redirect(_safe_next("pricing.temporary_products"))
        flash(result, "error")
        return redirect(url_for("pricing.merge_product", product_id=product_id,
                                target_id=target_id))

    target_id = request.args.get("target_id", type=int)
    preview = None
    preview_error = None
    if target_id:
        ok, result = aliases.merge_preview(product_id, target_id)
        if ok:
            preview = result
        else:
            preview_error = result
    query = (request.args.get("q") or "").strip()
    return render_template(
        "pricing/product_merge.html",
        source=source,
        preview=preview,
        preview_error=preview_error,
        target_id=target_id,
        query=query,
        targets=_product_targets(product_id, query) if not target_id else [],
        suggestions=catalog.find_suggestions(product_id) if not target_id else [],
    )
