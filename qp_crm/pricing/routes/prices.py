"""Price routes: history, new, edit and delete price entries."""

import math
from datetime import date

from flask import flash, jsonify, redirect, render_template, request, url_for

from ..app import bp, get_db
from qp_crm.services import price_settings_service
from qp_crm.services import pricing_defaults_service
from qp_crm.services import pricing_service
from qp_crm.services import promotion_service
from qp_crm.shared.utils import format_amount


# Every cost input is mandatory.  A blank is NOT zero: the user must type an
# explicit 0 when a cost does not apply.  The four brand-level percentages
# (import/warranty/service/margin) are the only ones the form may prefill for
# a product without history; they are still required if the brand has none.
PRICE_REQUIRED_INPUTS = (
    "base_price",
    "extras",
    "import_percent",
    "margin_percent",
    "warranty_percent",
    "service_percent",
    "domestic_transport",
    "instalation",
    "traning",
    "other",
)

PRICE_PERCENT_INPUTS = (
    "import_percent",
    "margin_percent",
    "warranty_percent",
    "service_percent",
)

PRICE_PERCENT_LIMITS = {
    "import_percent": (0, 100),
    # The margin now prices the base total; guarantee/service and absolute
    # costs are deducted from it. 100 % was the old mark-up-on-cost range and
    # is not enough when those cost percentages are high.
    "margin_percent": (0, 10000),
    "warranty_percent": (0, 100),
    "service_percent": (0, 100),
}

PRICE_FIELD_LABELS = {
    "base_price": "Cena",
    "extras": "Dodaci",
    "import_percent": "Uvoz %",
    "margin_percent": "Zarada %",
    "warranty_percent": "Garancija %",
    "service_percent": "Servis %",
    "domestic_transport": "Domaći transport",
    "instalation": "Montaža",
    "traning": "Obuka",
    "other": "Ostalo",
}


def _parse_price_form(form):
    """Parse and validate the shared price form.

    Returns ``(values, error)``.  Blank required fields are errors (an
    explicit "0" is valid).  Percent fields are validated as 0-100.
    """
    values = {}
    for field in PRICE_REQUIRED_INPUTS:
        raw = (form.get(field) or "").strip().replace(",", ".")
        label = PRICE_FIELD_LABELS[field]
        if raw == "":
            return None, f"Polje „{label}“ je obavezno (unesi i 0 ako nema troška)."
        try:
            value = float(raw)
        except ValueError:
            return None, f"Polje „{label}“ mora biti broj."
        if not math.isfinite(value):
            return None, f"Polje „{label}“ mora biti konačan broj."
        if field in PRICE_PERCENT_INPUTS:
            low, high = PRICE_PERCENT_LIMITS[field]
            if not (low <= value <= high):
                return None, f"Polje „{label}“ mora biti između {low} i {high}."
        values[field] = value

    final_raw = (form.get("final_price") or "").strip().replace(",", ".")
    final_value = None
    if final_raw != "":
        try:
            final_value = float(final_raw)
        except ValueError:
            return None, "Polje „Finalna cena“ mora biti broj."
        if not math.isfinite(final_value):
            return None, "Polje „Finalna cena“ mora biti konačan broj."
    values["final_price"] = final_value
    return values, None


def _percent_display(value):
    """Stored fraction -> the percent shown in the form, or None."""
    return None if value is None else round(float(value) * 100, 2)


def _display_price_prefill(price):
    """Convert a price row to the form's displayed (percent) values."""
    return {
        "base_price": price["base_price"],
        "extras": price["extras"],
        "import_percent": _percent_display(price["import_percent"]),
        "margin_percent": _percent_display(price["margin_percent"]),
        "warranty_percent": _percent_display(price["warranty_percent"]),
        "service_percent": _percent_display(price["service_percent"]),
        "domestic_transport": price["domestic_transport"],
        "instalation": price["instalation"],
        "traning": price["traning"],
        "other": price["other"],
        "final_price": price["final_price"],
    }


def _coefficients_from_values(values):
    """The eight stored price coefficients from parsed form values."""
    return {
        "import_percent": values["import_percent"] / 100.0,
        "margin_percent": values["margin_percent"] / 100.0,
        "warranty_percent": values["warranty_percent"] / 100.0,
        "service_percent": values["service_percent"] / 100.0,
        "domestic_transport": values["domestic_transport"],
        "instalation": values["instalation"],
        "traning": values["traning"],
        "other": values["other"],
    }


def _price_values_from_form(values):
    """Run the shared formula for one parsed price form."""
    coefficients = _coefficients_from_values(values)
    result = pricing_service.calculate_price(
        values["base_price"],
        values["extras"],
        coefficients,
        final_price=values["final_price"],
    )
    result.update(coefficients)
    result.update({
        "base_price": values["base_price"],
        "extras": values["extras"],
    })
    return result


def _loss_error(result):
    """User-facing error for a price that would be sold below cost."""
    if not result["has_loss"]:
        return None
    return (
        "Cena je ispod troška: gubitak je "
        f"{format_amount(result['loss_amount'])}. "
        "Povećaj maržu ili finalnu cenu."
    )


def _preview_number(form, field):
    """Tolerant number for the live preview while a field is being typed."""
    raw = (form.get(field) or "").strip().replace(",", ".")
    if raw == "":
        return 0.0
    try:
        value = float(raw)
    except ValueError:
        return 0.0
    return value if math.isfinite(value) else 0.0


@bp.route("/price-preview", methods=["POST"])
def price_preview():
    """Live form preview computed by the SAME service as the saved price."""
    values = {
        field: _preview_number(request.form, field)
        for field in PRICE_REQUIRED_INPUTS
    }
    coefficients = _coefficients_from_values(values)

    final_override = None
    if request.form.get("auto_final") != "1":
        raw_final = (request.form.get("final_price") or "").strip().replace(
            ",", ".")
        if raw_final:
            try:
                parsed = float(raw_final)
            except ValueError:
                parsed = 0.0
            if math.isfinite(parsed) and parsed > 0:
                final_override = parsed

    result = pricing_service.calculate_price(
        values["base_price"],
        values["extras"],
        coefficients,
        final_price=final_override,
    )
    return jsonify({
        "base_total": result["base_total"],
        "cost_total": result["cost_total"],
        "calculated_price": result["calculated_price"],
        "auto_final_price": result["auto_final_price"],
        "final_price": result["final_price"],
        "profit_final": result["profit_final"],
        "has_loss": result["has_loss"],
        "loss_amount": result["loss_amount"],
    })

# ---------- PRICES ----------

@bp.route("/products/<int:product_id>/prices")
def price_history(product_id):
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,))
    product = cur.fetchone()
    if product is None:
        conn.close()
        return "Product not found", 404

    cur.execute("""
        SELECT *
        FROM prices
        WHERE product_id = ?
        ORDER BY date DESC;
    """, (product_id,))
    prices = cur.fetchall()
    current_price = promotion_service.latest_price(conn, product_id)
    stale_settings = price_settings_service.get_settings(conn)
    current_price_is_stale = price_settings_service.is_stale_price(
        current_price["date"] if current_price else None, stale_settings)
    stale_price_days = stale_settings["days"]

    conn.close()
    promotions = promotion_service.promotions_for_product(product_id)
    open_promotion = next(
        (p for p in promotions if p["status"] in ("active", "scheduled")), None)
    return render_template(
        "pricing/price_history.html",
        product=product,
        prices=prices,
        current_price=current_price,
        current_price_is_stale=current_price_is_stale,
        stale_price_enabled=stale_settings["enabled"],
        stale_price_days=stale_price_days,
        promotions=promotions,
        open_promotion=open_promotion,
    )


@bp.route("/products/<int:product_id>/prices/new", methods=["GET", "POST"])
def new_price(product_id):
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,))
    product = cur.fetchone()
    if product is None:
        conn.close()
        return "Product not found", 404

    if request.method == "POST":
        values, error = _parse_price_form(request.form)
        if error:
            conn.close()
            flash(error, "error")
            return redirect(url_for(
                "pricing.new_price", product_id=product_id))

        date_str = request.form.get("date") or date.today().isoformat()
        price_values = _price_values_from_form(values)
        loss_error = _loss_error(price_values)
        if loss_error:
            conn.close()
            flash(loss_error, "error")
            return redirect(url_for(
                "pricing.new_price", product_id=product_id))

        cur.execute("""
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
        """, (
            product_id, date_str,
            price_values["base_price"], price_values["extras"],
            price_values["import_percent"], price_values["margin_percent"],
            price_values["warranty_percent"],
            price_values["service_percent"],
            price_values["domestic_transport"],
            price_values["instalation"], price_values["traning"],
            price_values["other"],
            price_values["base_total"], price_values["cost_total"],
            price_values["calculated_price"], price_values["final_price"],
            price_values["profit_final"]
        ))

        ended_promotions = promotion_service.end_invalid_open_promotions(cur, product_id)
        conn.commit()
        if ended_promotions:
            flash(
                "Nova redovna cena je niža ili jednaka akcijskoj; "
                "akcija je prekinuta i ostala u istoriji.", "info",
            )
        conn.close()
        return redirect(url_for("pricing.list_products"))

    latest_price = pricing_defaults_service.get_latest_price(conn, product_id)
    brand_defaults = pricing_defaults_service.get_brand_defaults(
        conn, product["brand"])
    brand_defaults_display = {
        field: _percent_display(brand_defaults[field])
        for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
    }

    defaults = {
        "base_price": None,
        "extras": None,
        "import_percent": None,
        "margin_percent": None,
        "warranty_percent": None,
        "service_percent": None,
        "domestic_transport": None,
        "instalation": None,
        "traning": None,
        "other": None,
        "final_price": None,
    }
    source = "none"
    source_date = None
    brand_default_hint = []
    if latest_price is not None:
        defaults = _display_price_prefill(latest_price)
        source = "last_price"
        source_date = latest_price["date"]
        for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS:
            brand_value = brand_defaults[field]
            if brand_value is None:
                continue
            old_value = latest_price[field]
            if (old_value is None
                    or abs(float(old_value) - float(brand_value)) > 1e-9):
                brand_default_hint.append({
                    "field": field,
                    "label": pricing_defaults_service.BRAND_DEFAULT_LABELS[field],
                    "brand_pct": brand_defaults_display[field],
                    "old_pct": _percent_display(old_value),
                })
    else:
        for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS:
            if brand_defaults[field] is not None:
                defaults[field] = brand_defaults_display[field]
        if any(
            brand_defaults[field] is not None
            for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
        ):
            source = "brand"

    # Load rounding rules for JS
    cur.execute("SELECT * FROM price_rounding_rules ORDER BY target, limit_val ASC;")
    rules_rows = cur.fetchall()
    rules_json = {'price': [], 'discount': []}
    for r in rules_rows:
        rules_json.setdefault(r['target'], []).append(
            {'limit': r['limit_val'], 'step': r['step_val'], 'method': r['method']})

    conn.close()
    return render_template(
        "pricing/price_form.html",
        product=product,
        defaults=defaults,
        source=source,
        source_date=source_date,
        brand_default_hint=brand_default_hint,
        brand_default_values=brand_defaults_display,
        today=date.today().isoformat(),
        price=None,
        rounding_rules=rules_json
    )

@bp.route("/products/<int:product_id>/prices/<int:price_id>/edit", methods=["GET", "POST"])
def edit_price(product_id, price_id):
    conn = get_db()
    cur = conn.cursor()

    # Load product
    cur.execute("SELECT * FROM products WHERE id = ?;", (product_id,))
    product = cur.fetchone()
    if product is None:
        conn.close()
        return "Product not found", 404

    # Load existing price row
    cur.execute("SELECT * FROM prices WHERE id = ?;", (price_id,))
    price = cur.fetchone()
    if price is None or price["product_id"] != product_id:
        conn.close()
        return "Price entry not found", 404

    if request.method == "POST":
        action = request.form.get("action") or "save"
        values, error = _parse_price_form(request.form)
        if error:
            conn.close()
            flash(error, "error")
            return redirect(url_for(
                "pricing.edit_price",
                product_id=product_id, price_id=price_id,
            ))

        date_str = request.form.get("date") or date.today().isoformat()
        price_values = _price_values_from_form(values)
        loss_error = _loss_error(price_values)
        if loss_error:
            conn.close()
            flash(loss_error, "error")
            return redirect(url_for(
                "pricing.edit_price",
                product_id=product_id, price_id=price_id,
            ))

        if action == "save_as_new":
            # Copy the submitted form values into a NEW price row; the row
            # opened for editing stays untouched.
            cur.execute("""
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
            """, (
                product_id, date_str,
                price_values["base_price"], price_values["extras"],
                price_values["import_percent"],
                price_values["margin_percent"],
                price_values["warranty_percent"],
                price_values["service_percent"],
                price_values["domestic_transport"],
                price_values["instalation"], price_values["traning"],
                price_values["other"],
                price_values["base_total"], price_values["cost_total"],
                price_values["calculated_price"], price_values["final_price"],
                price_values["profit_final"],
            ))
            ended_promotions = promotion_service.end_invalid_open_promotions(
                cur, product_id)
            conn.commit()
            if ended_promotions:
                flash(
                    "Nova redovna cena je niža ili jednaka akcijskoj; "
                    "akcija je prekinuta i ostala u istoriji.", "info",
                )
            flash("Nova cena je dodata; stara je ostala u istoriji.", "success")
            conn.close()
            return redirect(url_for("pricing.price_history", product_id=product_id))

        cur.execute("""
            UPDATE prices
            SET date = ?,
                base_price = ?, extras = ?,
                import_percent = ?, margin_percent = ?,
                warranty_percent = ?, service_percent = ?,
                domestic_transport = ?,
                instalation = ?, traning = ?, other = ?,
                base_total = ?, cost_total = ?,
                calculated_price = ?, final_price = ?,
                profit_final = ?,
                discount_percent = NULL, discount_price = NULL,
                profit_discount = NULL
            WHERE id = ?;
        """, (
            date_str,
            price_values["base_price"], price_values["extras"],
            price_values["import_percent"], price_values["margin_percent"],
            price_values["warranty_percent"],
            price_values["service_percent"],
            price_values["domestic_transport"],
            price_values["instalation"], price_values["traning"],
            price_values["other"],
            price_values["base_total"], price_values["cost_total"],
            price_values["calculated_price"], price_values["final_price"],
            price_values["profit_final"],
            price_id
        ))
        ended_promotions = promotion_service.end_invalid_open_promotions(cur, product_id)
        conn.commit()
        if ended_promotions:
            flash(
                "Nova redovna cena je niža ili jednaka akcijskoj; "
                "akcija je prekinuta i ostala u istoriji.", "info",
            )
        conn.close()
        return redirect(url_for("pricing.list_products"))

    # Load rounding rules for JS
    cur.execute("SELECT * FROM price_rounding_rules ORDER BY target, limit_val ASC;")
    rules_rows = cur.fetchall()
    rules_json = {'price': [], 'discount': []}
    for r in rules_rows:
        rules_json.setdefault(r['target'], []).append(
            {'limit': r['limit_val'], 'step': r['step_val'], 'method': r['method']})

    conn.close()
    return render_template(
        "pricing/price_form.html",
        product=product,
        defaults={},
        today=price["date"],
        price=price,
        rounding_rules=rules_json
    )

@bp.route("/products/<int:product_id>/prices/<int:price_id>/delete", methods=["POST"])
def delete_price(product_id, price_id):
    conn = get_db()
    cur = conn.cursor()

    # Make sure the price row exists and belongs to this product
    cur.execute(
        "SELECT id FROM prices WHERE id = ? AND product_id = ?;",
        (price_id, product_id),
    )
    row = cur.fetchone()
    if row is None:
        conn.close()
        return "Price entry not found", 404

    cur.execute("DELETE FROM prices WHERE id = ?;", (price_id,))
    promotion_service.end_invalid_open_promotions(cur, product_id)
    conn.commit()
    conn.close()

    return redirect(url_for("pricing.price_history", product_id=product_id))
