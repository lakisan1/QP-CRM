"""Private sale-action routes (Akcija) for a catalogue product."""

from datetime import date, timedelta

from flask import flash, redirect, render_template, request, url_for

from ..app import bp, get_db
from qp_crm.services import promotion_service


def _load_product(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM products WHERE id = ?;", (product_id,)
        ).fetchone()
    finally:
        conn.close()


def _price(product_id):
    conn = get_db()
    try:
        return promotion_service.latest_price(conn, product_id)
    finally:
        conn.close()


def _price_schedule(product_id):
    conn = get_db()
    try:
        return [dict(row) for row in promotion_service.price_schedule(
            conn, product_id)]
    finally:
        conn.close()


def _price_on_or_before(rows, on_date):
    found = None
    for row in rows:
        if row["date"] <= on_date:
            found = row
        else:
            break
    return found


def _render_form(product, price, promotion=None, error=None):
    # Easy default: start today, suggest a 30-day window.  Both dates stay
    # editable and the value is validated server-side.
    today = promotion_service.business_today()
    default_end = (date.fromisoformat(today) + timedelta(days=30)).isoformat()
    starts_on = (
        promotion["starts_on"] if promotion and promotion["starts_on"] else today
    )
    schedule = _price_schedule(product["id"])
    return render_template(
        "pricing/promotion_form.html",
        product=product,
        price=price,
        promotion=promotion,
        error=error,
        today=today,
        default_end=default_end,
        start_price=_price_on_or_before(schedule, starts_on),
        price_schedule=schedule,
    )


@bp.route("/products/<int:product_id>/promotions/new", methods=["GET", "POST"])
def new_promotion(product_id):
    product = _load_product(product_id)
    if product is None:
        flash("Artikal ne postoji.", "error")
        return redirect(url_for("pricing.list_products"))
    price = _price(product_id)
    if price is None:
        flash("Prvo unesi redovnu cenu artikla.", "error")
        return redirect(url_for("pricing.new_price", product_id=product_id))

    conn = get_db()
    try:
        open_promo = promotion_service.open_promotion(conn, product_id)
    finally:
        conn.close()
    if open_promo is not None:
        flash("Artikal već ima akciju koja traje ili je zakazana.", "error")
        return redirect(url_for("pricing.price_history", product_id=product_id))

    if request.method == "POST":
        ok, result = promotion_service.save_promotion(
            product_id,
            request.form.get("sale_price"),
            request.form.get("starts_on"),
            request.form.get("ends_on"),
            name=request.form.get("name"),
        )
        if ok:
            flash("Akcija je sačuvana.", "success")
            return redirect(url_for("pricing.price_history", product_id=product_id))
        flash(result, "error")
        promotion = {
            "name": request.form.get("name"),
            "sale_price": request.form.get("sale_price"),
            "starts_on": request.form.get("starts_on"),
            "ends_on": request.form.get("ends_on"),
        }
        return _render_form(product, price, promotion=promotion, error=result)

    return _render_form(product, price)


@bp.route("/products/<int:product_id>/promotions/<int:promotion_id>/edit",
           methods=["GET", "POST"])
def edit_promotion(product_id, promotion_id):
    product = _load_product(product_id)
    if product is None:
        flash("Artikal ne postoji.", "error")
        return redirect(url_for("pricing.list_products"))
    price = _price(product_id)
    if price is None:
        flash("Artikal nema redovnu cenu.", "error")
        return redirect(url_for("pricing.price_history", product_id=product_id))

    conn = get_db()
    try:
        promotion = conn.execute(
            "SELECT * FROM product_promotions WHERE id = ? AND product_id = ?;",
            (promotion_id, product_id)
        ).fetchone()
    finally:
        conn.close()
    if promotion is None:
        flash("Akcija ne postoji.", "error")
        return redirect(url_for("pricing.price_history", product_id=product_id))
    if (promotion["superseded_by"] is not None or promotion["canceled_at"] is not None
            or promotion_service.promotion_status(promotion) == "expired"):
        flash("Ova akcija je zatvorena i ne može da se menja.", "error")
        return redirect(url_for("pricing.price_history", product_id=product_id))

    if request.method == "POST":
        ok, result = promotion_service.save_promotion(
            product_id,
            request.form.get("sale_price"),
            request.form.get("starts_on"),
            request.form.get("ends_on"),
            name=request.form.get("name"),
            editing_id=promotion_id,
        )
        if ok:
            flash("Akcija je izmenjena; prethodna verzija je ostala u istoriji.",
                  "success")
            return redirect(url_for("pricing.price_history", product_id=product_id))
        flash(result, "error")
        changed = dict(promotion)
        changed.update({
            "name": request.form.get("name"),
            "sale_price": request.form.get("sale_price"),
            "starts_on": request.form.get("starts_on"),
            "ends_on": request.form.get("ends_on"),
        })
        return _render_form(product, price, promotion=changed, error=result)

    return _render_form(product, price, promotion=promotion)


@bp.route("/products/<int:product_id>/promotions/<int:promotion_id>/cancel",
           methods=["POST"])
def cancel_promotion(product_id, promotion_id):
    conn = get_db()
    try:
        owned = conn.execute(
            "SELECT 1 FROM product_promotions WHERE id = ? AND product_id = ?;",
            (promotion_id, product_id)
        ).fetchone()
    finally:
        conn.close()
    if owned is None:
        flash("Akcija ne postoji za ovaj artikal.", "error")
        return redirect(url_for("pricing.price_history", product_id=product_id))
    ok, message = promotion_service.cancel_promotion(promotion_id)
    flash(message, "success" if ok else "error")
    return redirect(url_for("pricing.price_history", product_id=product_id))
