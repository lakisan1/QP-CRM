"""Price routes: history, new, edit and delete price entries."""

from datetime import date

from flask import flash, redirect, render_template, request, url_for

from ..app import apply_rounding, bp, get_db
from qp_crm.services import price_settings_service
from qp_crm.services import promotion_service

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

    # Load defaults for this product's category (if any)
    defaults = {
        "import_percent": 0.0,
        "margin_percent": 0.0,
        "domestic_transport": 0.0,
        "default_extras": 0.0,
        "warranty_percent": 0.0,
        "service_percent": 0.0,
        "instalation": 0.0,
        "traning": 0.0,
        "other": 0.0,
    }
    if product["category"]:
        cur.execute("""
            SELECT * FROM category_pricing_defaults
            WHERE category = ?;
        """, (product["category"],))
        row = cur.fetchone()
        if row:
            defaults = {
                "import_percent": row["import_percent"],
                "margin_percent": row["margin_percent"],
                "domestic_transport": row["domestic_transport"],
                "default_extras": row["default_extras"],
                "warranty_percent": row["warranty_percent"] or 0,
                "service_percent": row["service_percent"] or 0,
                "instalation": row["instalation"] or 0,
                "traning": row["traning"] or 0,
                "other": row["other"] or 0,
            }

    if request.method == "POST":
        date_str = request.form.get("date") or date.today().isoformat()
        base_price = float(request.form.get("base_price") or 0)
        extras = float(request.form.get("extras") or 0)

        # User inputs percent as e.g. 7 (for 7%), we convert to 0.07
        import_percent_input = float(request.form.get("import_percent") or 0)
        margin_percent_input = float(request.form.get("margin_percent") or 0)
        
        warranty_percent_input = float(request.form.get("warranty_percent") or 0)
        service_percent_input = float(request.form.get("service_percent") or 0)

        import_percent = import_percent_input / 100.0
        margin_percent = margin_percent_input / 100.0
        warranty_percent = warranty_percent_input / 100.0
        service_percent = service_percent_input / 100.0

        domestic_transport = float(request.form.get("domestic_transport") or 0)
        
        # New absolute costs
        instalation = float(request.form.get("instalation") or 0)
        traning = float(request.form.get("traning") or 0)
        other = float(request.form.get("other") or 0)

        final_price = float(request.form.get("final_price") or 0)

        base_total = base_price + extras

        # Cost total uses import + domestic transport + warranty + service + absolute costs
        # Formula: base_total * (1 + import + warranty + service) + domestic + install + training + other
        cost_total = base_total * (1 + import_percent + warranty_percent + service_percent) + domestic_transport + instalation + traning + other

        # Calculated price: cost_total * (1 + margin)
        calculated_price = cost_total * (1 + margin_percent)

        if final_price <= 0:

            final_price = apply_rounding(calculated_price)  # fallback logic with rounding

        profit_final = final_price - cost_total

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
            base_price, extras,
            import_percent, margin_percent,
            warranty_percent, service_percent,
            domestic_transport, instalation, traning, other,
            base_total, cost_total,
            calculated_price, final_price,
            profit_final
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
    # When rendering form, show percents as "x 100"
    return render_template(
        "pricing/price_form.html",
        product=product,
        defaults={
            "import_percent": defaults["import_percent"] * 100,
            "margin_percent": defaults["margin_percent"] * 100,
            "domestic_transport": defaults["domestic_transport"],
            "extras": defaults["default_extras"],
            "warranty_percent": (defaults.get("warranty_percent") or 0) * 100,
            "service_percent": (defaults.get("service_percent") or 0) * 100,
            "instalation": defaults.get("instalation") or 0,
            "traning": defaults.get("traning") or 0,
            "other": defaults.get("other") or 0,
        },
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
        date_str = request.form.get("date") or date.today().isoformat()
        base_price = float(request.form.get("base_price") or 0)
        extras = float(request.form.get("extras") or 0)

        import_percent_input = float(request.form.get("import_percent") or 0)
        margin_percent_input = float(request.form.get("margin_percent") or 0)
        
        warranty_percent_input = float(request.form.get("warranty_percent") or 0)
        service_percent_input = float(request.form.get("service_percent") or 0)

        import_percent = import_percent_input / 100.0
        margin_percent = margin_percent_input / 100.0
        warranty_percent = warranty_percent_input / 100.0
        service_percent = service_percent_input / 100.0

        domestic_transport = float(request.form.get("domestic_transport") or 0)
        
        # New absolute costs
        instalation = float(request.form.get("instalation") or 0)
        traning = float(request.form.get("traning") or 0)
        other = float(request.form.get("other") or 0)
        
        final_price = float(request.form.get("final_price") or 0)

        # Discount inputs
        base_total = base_price + extras

        # Formula: base_total * (1 + import + warranty + service) + domestic + install + training + other
        cost_total = base_total * (1 + import_percent + warranty_percent + service_percent) + domestic_transport + instalation + traning + other

        # Calculated price: cost_total * (1 + margin)
        calculated_price = cost_total * (1 + margin_percent)

        if final_price <= 0:
            final_price = apply_rounding(calculated_price)

        profit_final = final_price - cost_total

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
                base_price, extras,
                import_percent, margin_percent,
                warranty_percent, service_percent,
                domestic_transport,
                instalation, traning, other,
                base_total, cost_total,
                calculated_price, final_price,
                profit_final,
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
            base_price, extras,
            import_percent, margin_percent,
            warranty_percent, service_percent,
            domestic_transport,
            instalation, traning, other,
            base_total, cost_total,
            calculated_price, final_price,
            profit_final,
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

    # GET – load category defaults (not critical for edit, but ok)
    defaults = {
        "import_percent": 0.0,
        "margin_percent": 0.0,
        "domestic_transport": 0.0,
        "default_extras": 0.0,
        "warranty_percent": 0.0,
        "service_percent": 0.0,
        "instalation": 0.0,
        "traning": 0.0,
        "other": 0.0,
    }
    if product["category"]:
        cur.execute("""
            SELECT * FROM category_pricing_defaults
            WHERE category = ?;
        """, (product["category"],))
        row = cur.fetchone()
        if row:
            defaults = {
                "import_percent": row["import_percent"],
                "margin_percent": row["margin_percent"],
                "domestic_transport": row["domestic_transport"],
                "default_extras": row["default_extras"],
                "warranty_percent": row["warranty_percent"] or 0,
                "service_percent": row["service_percent"] or 0,
                "instalation": row["instalation"] or 0,
                "traning": row["traning"] or 0,
                "other": row["other"] or 0,
            }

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
        defaults={
            "import_percent": defaults["import_percent"] * 100,
            "margin_percent": defaults["margin_percent"] * 100,
            "domestic_transport": defaults["domestic_transport"],
            "extras": defaults["default_extras"],
            "warranty_percent": (defaults.get("warranty_percent") or 0) * 100,
            "service_percent": (defaults.get("service_percent") or 0) * 100,
            "instalation": defaults.get("instalation") or 0,
            "traning": defaults.get("traning") or 0,
            "other": defaults.get("other") or 0,
        },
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
