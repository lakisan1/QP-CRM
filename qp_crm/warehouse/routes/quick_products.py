"""Warehouse quick-entry for a temporary catalogue item (2026-12-15).

A warehouse operator does not need the pricing grant to record a physical
arrival. If the item is not in the catalogue, this small form creates a
minimal 'privremen' product and sends the operator back with it preselected.
The actual resolution (merge/activate/deactivate) lives in the pricing queue.
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import flash, redirect, render_template, request, url_for

from ..app import bp
from qp_crm.services import product_catalog_service as catalog
from qp_crm.shared.db import get_db
from qp_crm.shared.schema import (
    PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP, TRACKING_BY_ITEM_TYPE,
)


QUICK_ITEM_TYPE_LABELS = {
    "proizvod": "Proizvod",
    "deo": "Deo",
    "dodatna_oprema": "Dodatna oprema",
}


def _quick_item_types():
    items = []
    for value in catalog.TRACKABLE_ITEM_TYPES:
        tracking = TRACKING_BY_ITEM_TYPE.get(value)
        suffix = "SN" if tracking == "serialized" else "količina"
        items.append((value, f"{QUICK_ITEM_TYPE_LABELS.get(value, value)} ({suffix})"))
    return items


def _safe_return_to():
    candidate = request.values.get("return_to") or ""
    if candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return ""


def _with_product(return_to, product_id):
    if not return_to:
        return url_for("warehouse.manager")
    parts = urlsplit(return_to)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k != "product_id"]
    query.append(("product_id", str(product_id)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query), parts.fragment))


def _quick_context(data=None, similar=None, error=None, needs_confirm=False):
    product = data or {
        "name": request.values.get("name", ""),
        "item_type": request.values.get("item_type", ""),
        "brand": request.values.get("brand", ""),
        "category": request.values.get("category", ""),
        "product_code": request.values.get("product_code", ""),
    }
    return {
        "product": product,
        "item_types": _quick_item_types(),
        "similar": similar or [],
        "needs_confirm": needs_confirm,
        "error": error,
        "return_to": _safe_return_to(),
    }


@bp.route("/products/quick", methods=["GET", "POST"])
def quick_product():
    # The quick form is intentionally available to the warehouse grant only;
    # no pricing permission is needed to create a temporary row.
    if request.method == "GET":
        return render_template("warehouse/quick_product.html", **_quick_context())

    name = (request.form.get("name") or "").strip()
    item_type = request.form.get("item_type") or ""
    product_code = (request.form.get("product_code") or "").strip() or None
    confirm_similar = request.form.get("confirm_similar") == "1"
    if not item_type:
        return render_template(
            "warehouse/quick_product.html",
            **_quick_context(error="Vrsta stavke je obavezna."),
        )
    if item_type not in catalog.TRACKABLE_ITEM_TYPES:
        return render_template(
            "warehouse/quick_product.html",
            **_quick_context(error="Vrsta stavke nije podržana u magacinu."),
        )

    # Surface similar candidates before creating (unless the operator already
    # confirmed). create_temporary re-checks to keep the service race-safe.
    if name and item_type in catalog.TRACKABLE_ITEM_TYPES:
        conn = get_db()
        try:
            cur = conn.cursor()
            existing = catalog.find_exact_product(cur, name)
            if existing is not None:
                if existing["status"] in (PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP):
                    flash(
                        f"Artikal „{existing['name']}“ već postoji i izabran je.",
                        "info",
                    )
                    return redirect(_with_product(_safe_return_to(), existing["id"]))
                flash(
                    f"Artikal „{existing['name']}“ već postoji, ali je "
                    f"{existing['status']} i ne može da se koristi za novi unos.",
                    "error",
                )
                return render_template(
                    "warehouse/quick_product.html",
                    **_quick_context(error="Izaberi drugi naziv ili ispravi postojeći artikal."),
                )
            if not confirm_similar:
                similar = catalog.find_similar_products(
                    name, None, None, product_code,
                    statuses=(PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP),
                    cur=cur, limit=5,
                )
                if similar:
                    return render_template(
                        "warehouse/quick_product.html",
                        **_quick_context(similar=similar, needs_confirm=True),
                    )
        finally:
            conn.close()

    ok, result = catalog.create_temporary(
        name, item_type, product_code=product_code,
        confirm_similar=confirm_similar,
    )
    if not ok:
        if isinstance(result, dict) and result.get("needs_confirm"):
            return render_template(
                "warehouse/quick_product.html",
                **_quick_context(similar=result.get("similar"), needs_confirm=True),
            )
        return render_template(
            "warehouse/quick_product.html",
            **_quick_context(error=result if isinstance(result, str) else
                            result.get("message", "Artikal nije sačuvan.")),
        )
    if result.get("existing"):
        if result["status"] not in (PRODUCT_STATUS_ACTIVE, PRODUCT_STATUS_TEMP):
            return render_template(
                "warehouse/quick_product.html",
                **_quick_context(error="Postojeći artikal nije aktivan ni privremen."),
            )
        flash(f"Artikal „{result['name']}“ već postoji i izabran je.", "info")
    else:
        flash("Privremeni artikal je sačuvan i izabran.", "success")
    return redirect(_with_product(_safe_return_to(), result["product_id"]))
