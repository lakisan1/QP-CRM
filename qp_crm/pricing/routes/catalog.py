"""Catalog routes: categories (pure taxonomy) and brands.

2026-12-20: category pricing defaults were retired.  Categories now only
classify/filter products; the four supplier-level pricing defaults live on
the brand and the remaining price fields come from each product's history.
"""

import math
import sqlite3

from flask import flash, redirect, render_template, request, url_for

from ..app import bp, get_db
from qp_crm.services import pricing_defaults_service


def _optional_percent_fraction(raw_value, max_percent=100):
    """Form percent (20 or 20,5) -> stored fraction, or None when blank."""
    text = (raw_value or "").strip().replace(",", ".")
    if not text:
        return None, None
    try:
        value = float(text)
    except ValueError:
        return None, "mora biti broj"
    if not math.isfinite(value) or value < 0 or value > max_percent:
        return None, f"mora biti između 0 i {max_percent:g}"
    return value / 100.0, None


# ---------- CATEGORIES ----------

@bp.route("/categories", methods=["GET", "POST"])
def categories():
    conn = get_db()
    cur = conn.cursor()

    if request.method == "POST":
        category = (request.form.get("category") or "").strip()
        old_category = (request.form.get("old_category") or "").strip()

        if category:
            if old_category and old_category != category:
                exists = cur.execute(
                    "SELECT 1 FROM categories WHERE name = ?;", (category,)
                ).fetchone()
                if exists:
                    conn.close()
                    flash(f"Kategorija „{category}“ već postoji.", "error")
                    return redirect(url_for("pricing.categories"))
                try:
                    cur.execute(
                        "UPDATE categories SET name = ? WHERE name = ?;",
                        (category, old_category),
                    )
                    if cur.rowcount == 0:
                        cur.execute(
                            "INSERT OR IGNORE INTO categories (name) VALUES (?);",
                            (category,),
                        )
                    cur.execute(
                        "UPDATE products SET category = ? WHERE category = ?;",
                        (category, old_category),
                    )
                    conn.commit()
                    flash(
                        f"Kategorija „{old_category}“ je preimenovana u „{category}“.",
                        "success",
                    )
                except sqlite3.IntegrityError:
                    conn.rollback()
                    flash(f"Kategorija „{category}“ već postoji.", "error")
            else:
                cur.execute(
                    "INSERT OR IGNORE INTO categories (name) VALUES (?);",
                    (category,),
                )
                conn.commit()

        conn.close()
        return redirect(url_for("pricing.categories"))

    # Legacy/API-created products may carry a category that was never
    # explicitly inserted into the taxonomy; keep the manager in sync.
    cur.execute("""
        INSERT OR IGNORE INTO categories (name)
        SELECT DISTINCT category FROM products
        WHERE category IS NOT NULL AND category != '';
    """)
    conn.commit()

    cur.execute("""
        SELECT c.name,
               (SELECT COUNT(*) FROM products p WHERE p.category = c.name)
                   AS product_count
        FROM categories c
        ORDER BY c.name;
    """)
    rows = cur.fetchall()
    conn.close()
    return render_template("pricing/categories.html", categories=rows)


@bp.route("/categories/delete", methods=["POST"])
def delete_category():
    cat_to_delete = (request.form.get("category_to_delete") or "").strip()
    if not cat_to_delete:
        return redirect(url_for("pricing.categories"))

    conn = get_db()
    cur = conn.cursor()
    in_use = cur.execute(
        "SELECT id FROM products WHERE category = ? LIMIT 1;", (cat_to_delete,)
    ).fetchone()
    if in_use:
        conn.close()
        flash(
            f"Kategorija „{cat_to_delete}“ se ne može obrisati jer je koristi "
            "bar jedan proizvod.",
            "error",
        )
        return redirect(url_for("pricing.categories"))

    cur.execute("DELETE FROM categories WHERE name = ?;", (cat_to_delete,))
    conn.commit()
    conn.close()
    return redirect(url_for("pricing.categories"))


@bp.route("/category-defaults")
def category_defaults():
    """Backwards-compatible URL for the retired category pricing defaults."""
    return redirect(url_for("pricing.categories"))


# ---------- BRANDS ----------

@bp.route("/brands", methods=["GET", "POST"])
def brands():
    conn = get_db()
    cur = conn.cursor()

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        old_name = (request.form.get("old_name") or "").strip()
        about = (request.form.get("about") or "").strip()

        # Only touch the pricing defaults when the form actually carries
        # those fields.  This keeps older callers that post only name/about
        # from silently wiping stored defaults.
        pricing_present = any(
            field in request.form
            for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
        )
        pricing_values = {}
        pricing_error = None
        if pricing_present:
            for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS:
                value, err = _optional_percent_fraction(
                    request.form.get(field),
                    max_percent=pricing_defaults_service
                    .BRAND_DEFAULT_MAX_PERCENT[field])
                if err:
                    pricing_error = (
                        f"{pricing_defaults_service.BRAND_DEFAULT_LABELS[field]}: "
                        f"{err}."
                    )
                    break
                pricing_values[field] = value

        if pricing_error:
            conn.close()
            return redirect(url_for("pricing.brands", error=pricing_error))

        if name:
            if old_name and old_name != name:
                try:
                    assignments = "name = ?, about = ?"
                    params = [name, about]
                    if pricing_present:
                        assignments += (
                            ", import_percent = ?, warranty_percent = ?, "
                            "service_percent = ?, margin_percent = ?"
                        )
                        params.extend(
                            pricing_values[field]
                            for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
                        )
                    params.append(old_name)
                    cur.execute(
                        f"UPDATE brands SET {assignments} WHERE name = ?;",
                        params,
                    )
                    cur.execute(
                        "UPDATE products SET brand = ? WHERE brand = ?;",
                        (name, old_name),
                    )
                    conn.commit()
                except sqlite3.IntegrityError:
                    conn.rollback()
                    conn.close()
                    return redirect(url_for(
                        "pricing.brands",
                        error=f"Brend „{name}“ već postoji.",
                    ))
            else:
                if pricing_present:
                    cur.execute("""
                        INSERT INTO brands (
                            name, about, import_percent, warranty_percent,
                            service_percent, margin_percent
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(name) DO UPDATE SET
                            about = excluded.about,
                            import_percent = excluded.import_percent,
                            warranty_percent = excluded.warranty_percent,
                            service_percent = excluded.service_percent,
                            margin_percent = excluded.margin_percent;
                    """, (
                        name, about,
                        pricing_values["import_percent"],
                        pricing_values["warranty_percent"],
                        pricing_values["service_percent"],
                        pricing_values["margin_percent"],
                    ))
                else:
                    cur.execute("""
                        INSERT INTO brands (name, about)
                        VALUES (?, ?)
                        ON CONFLICT(name) DO UPDATE SET about = excluded.about;
                    """, (name, about))
                conn.commit()

    suggestions = pricing_defaults_service.brand_default_suggestions(conn)
    cur.execute("""
        SELECT name, about, import_percent, warranty_percent,
               service_percent, margin_percent
        FROM brands
        ORDER BY name;
    """)
    rows = [dict(r) for r in cur.fetchall()]

    suggestion_rows = []
    for brand_row in rows:
        missing = [
            field for field in pricing_defaults_service.BRAND_DEFAULT_FIELDS
            if brand_row[field] is None
        ]
        if not missing:
            continue
        brand_suggestions = suggestions.get(brand_row["name"], {})
        fields = []
        for field in missing:
            suggestion = brand_suggestions.get(field)
            if not suggestion:
                continue
            fields.append({
                "field": field,
                "label": pricing_defaults_service.BRAND_DEFAULT_LABELS[field],
                "suggestion": suggestion,
            })
        if fields:
            suggestion_rows.append({
                "name": brand_row["name"],
                "fields": fields,
            })

    conn.close()
    return render_template(
        "pricing/brands.html",
        brands=rows,
        suggestion_rows=suggestion_rows,
        error=request.args.get("error"),
    )


@bp.route("/brands/apply-suggestions", methods=["POST"])
def apply_brand_suggestions():
    brand_name = (request.form.get("brand_name") or "").strip()
    if not brand_name:
        return redirect(url_for("pricing.brands"))

    conn = get_db()
    try:
        applied = pricing_defaults_service.apply_brand_suggestions(
            conn, brand_name)
        conn.commit()
    finally:
        conn.close()

    if applied:
        parts = [
            f"{pricing_defaults_service.BRAND_DEFAULT_LABELS[field]} "
            f"{value * 100:g}%"
            for field, value in applied.items()
        ]
        flash(
            f"Podrazumevane vrednosti za brend „{brand_name}“ su dopunjene "
            f"iz istorije: {', '.join(parts)}.",
            "success",
        )
    else:
        flash(
            "Nema nedvosmislenih predloga za popunjavanje; prazna polja "
            "unesi ručno.",
            "info",
        )
    return redirect(url_for("pricing.brands"))


@bp.route("/brands/delete", methods=["POST"])
def delete_brand():
    brand_to_delete = request.form.get("brand_to_delete")
    if not brand_to_delete:
        return redirect(url_for("pricing.brands"))

    conn = get_db()
    cur = conn.cursor()

    # Check if used
    cur.execute("SELECT id FROM products WHERE brand = ? LIMIT 1;", (brand_to_delete,))
    in_use = cur.fetchone()

    if in_use:
        conn.close()
        return redirect(url_for("pricing.brands", error=f"Cannot delete brand '{brand_to_delete}' because it is used by one or more products."))

    cur.execute("DELETE FROM brands WHERE name = ?;", (brand_to_delete,))
    conn.commit()
    conn.close()

    return redirect(url_for("pricing.brands"))
