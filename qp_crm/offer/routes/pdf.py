"""Offer PDF rendering route (filesystem templates + DB templates via
services.pdf_service sandbox)."""
import io
import os
from pathlib import Path

from flask import render_template, request, send_file, url_for
from weasyprint import HTML, CSS

from qp_crm.shared.utils import format_amount, format_date
from qp_crm.services import product_description_service as description_service

from ..app import bp, BASE_DIR, APP_ASSETS_DIR, IMAGE_DIR, get_country_list, get_date_format, get_db



import io
from flask import send_file, request

from pathlib import Path

@bp.route("/offers/<int:offer_id>/pdf")
def offer_pdf(offer_id):
    conn = get_db()
    cur = conn.cursor()

    # Load offer
    cur.execute("SELECT * FROM offers WHERE id = ?", (offer_id,))
    offer = cur.fetchone()
    if not offer:
        conn.close()
        return "Offer not found", 404

    # Load items
    cur.execute("""
        SELECT *
        FROM offer_items
        WHERE offer_id = ?
        ORDER BY line_order, id
    """, (offer_id,))
    items = cur.fetchall()

    # ---- Build file:// URIs for product images ----
    items_for_pdf = []
    for row in items:
        d = dict(row)
        photo_name = d.get("item_photo_path")
        if photo_name:
            full_path = os.path.join(IMAGE_DIR, photo_name)
            if os.path.isfile(full_path):
                d["item_photo_uri"] = Path(full_path).as_uri()
            else:
                d["item_photo_uri"] = None
        else:
            d["item_photo_uri"] = None
        d["item_description"] = description_service.strip_duplicate_title(
            d.get("item_description") or "", d.get("item_name") or "")
        items_for_pdf.append(d)

    # ---- Template Selection ----
    preview_tpl_id = request.args.get("preview_template_id")
    active_tpl_id = 0
    
    if preview_tpl_id:
        active_tpl_id = int(preview_tpl_id)
    else:
        # Get active template from global_settings
        cur.execute("SELECT value FROM global_settings WHERE key = 'active_pdf_template_id';")
        row = cur.fetchone()
        active_tpl_id = int(row["value"]) if row else 0

    custom_tpl = None
    if active_tpl_id > 0:
        cur.execute("SELECT * FROM pdf_templates WHERE id = ?;", (active_tpl_id,))
        custom_tpl = cur.fetchone()

    cur.execute("SELECT value FROM global_settings WHERE key = 'language';")
    row = cur.fetchone()
    current_language = row["value"] if row else "en"

    conn.close()

    # ---- Logo URI ----
    logo_path = os.path.join(APP_ASSETS_DIR, "logo_company.jpg")
    logo_uri = Path(logo_path).as_uri()

    # ---- Footer Image URI ----
    rig_path = os.path.join(APP_ASSETS_DIR, "pdf_footer_image.png")
    rig_uri = Path(rig_path).as_uri()

    ctx = {
        "offer": offer,
        "items": items_for_pdf,
        "pdf_mode": True,
        "logo_uri": logo_uri,
        "rig_uri": rig_uri,
        "format_amount": globals().get('format_amount'), # Make sure these are available
        "format_date": globals().get('format_date'),
        "countries": get_country_list(),
        "current_language": current_language
    }
    # Actually these are already in app.jinja_env.globals if registered
    # but for render_template_string we might need to be explicit or it uses the current app context.

    # Fix for System Default template (render_template_string needs these explicitly if not global)
    ctx["current_date_format"] = get_date_format()
    # Dummy translation function if not present
    ctx["_"] = lambda x: x
    ctx["gettext"] = lambda x: x

    if custom_tpl:
        # Render parts from DB -- sandboxed Jinja (audit C4): DB-stored
        # templates only reach the explicit context plus the pinned globals
        # (url_for, _, gettext, format_amount, format_date) and the app's
        # filters; request/session/config internals are off limits. Output
        # for the seeded System Default template is byte-identical to the
        # previous render_template_string call.
        from flask import current_app

        from qp_crm.services.pdf_service import render_db_template_parts

        header_html, body_html, footer_html = render_db_template_parts(
            custom_tpl["header_html"], custom_tpl["body_html"], custom_tpl["footer_html"],
            ctx,
            app_filters=current_app.jinja_env.filters,
            url_for_func=url_for,
        )
        custom_css = custom_tpl["css"]
        
        # We still use a basic wrapper to position header/footer running elements
        html_string = f"""
        <!doctype html>
        <html>
        <head><meta charset="utf-8"></head>
        <body>
            <div class="pdf-footer">{footer_html}</div>
            <div class="pdf-header">{header_html}</div>
            <div class="page-content">{body_html}</div>
        </body>
        </html>
        """
        pdf_bytes = HTML(string=html_string).write_pdf(
            stylesheets=[CSS(string=custom_css)]
        )
    else:
        # Fallback to filesystem
        html_string = render_template(
            "offer/pdf_offer.html",
            **ctx
        )
        pdf_css_path = os.path.join(BASE_DIR, "static", "css", "pdf.css")
        pdf_bytes = HTML(string=html_string).write_pdf(
            stylesheets=[CSS(filename=pdf_css_path)]
        )

    num = offer["offer_number"] or offer["id"]
    filename = f"{num}.pdf"

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename
    )


@bp.route("/offers/<int:offer_id>/pdf-cenovnik")
def offer_pdf_cenovnik(offer_id):
    """The STANDARD offer print with ONLY the totals box removed.

    Duplicate of the regular PDF form (user request 2026-12-13): header,
    customer block, items table with photos, payment/delivery/validity terms,
    note and the validity statement all stay exactly as in the standard
    print; only the bottom block (summary, terms, notes, footer date and
    validity statement) is gone. The PDF is titled "CENOVNIK".
    (offer_body_inner_cenovnik.html)
    """
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM offers WHERE id = ?", (offer_id,))
    offer = cur.fetchone()
    if not offer:
        conn.close()
        return "Offer not found", 404
    cur.execute("""SELECT * FROM offer_items WHERE offer_id = ?
                   ORDER BY line_order, id""", (offer_id,))
    items_for_pdf = []
    for row in cur.fetchall():
        d = dict(row)
        photo_name = d.get("item_photo_path")
        if photo_name:
            full_path = os.path.join(IMAGE_DIR, photo_name)
            d["item_photo_uri"] = (Path(full_path).as_uri()
                                   if os.path.isfile(full_path) else None)
        else:
            d["item_photo_uri"] = None
        d["item_description"] = description_service.strip_duplicate_title(
            d.get("item_description") or "", d.get("item_name") or "")
        items_for_pdf.append(d)
    cur.execute("SELECT value FROM global_settings WHERE key = 'language';")
    row = cur.fetchone()
    current_language = row["value"] if row else "en"

    # Same active DB template as the regular Print PDF, so the header/footer
    # carry the REAL company details (PIB, MB, VAT, web, e-mail, address...)
    # instead of the filesystem placeholders. Only the body differs: it is
    # the no-totals duplicate.
    cur.execute("SELECT value FROM global_settings "
                "WHERE key = 'active_pdf_template_id';")
    row = cur.fetchone()
    active_tpl_id = int(row["value"]) if row and row["value"] else 0
    custom_tpl = None
    if active_tpl_id > 0:
        cur.execute("SELECT * FROM pdf_templates WHERE id = ?;",
                    (active_tpl_id,))
        custom_tpl = cur.fetchone()
    conn.close()

    logo_path = os.path.join(APP_ASSETS_DIR, "logo_company.jpg")
    logo_uri = Path(logo_path).as_uri()
    rig_path = os.path.join(APP_ASSETS_DIR, "pdf_footer_image.png")
    rig_uri = Path(rig_path).as_uri()

    ctx = {
        "offer": offer,
        "items": items_for_pdf,
        "pdf_mode": True,
        "logo_uri": logo_uri,
        "rig_uri": rig_uri,
        "current_language": current_language,
        "current_date_format": get_date_format(),
        "format_amount": format_amount,
        "format_date": format_date,
    }

    if custom_tpl:
        from flask import current_app
        from qp_crm.services.pdf_service import render_db_template_parts

        # Render our body first (filesystem Jinja), then wrap it with the
        # template's own header/footer so branding matches the normal print.
        body_rendered = render_template(
            "offer/offer_body_inner_cenovnik.html", **ctx)
        header_html, _body, footer_html = render_db_template_parts(
            custom_tpl["header_html"], body_rendered, custom_tpl["footer_html"],
            ctx,
            app_filters=current_app.jinja_env.filters,
            url_for_func=url_for,
        )
        html_string = f"""
        <!doctype html>
        <html>
        <head><meta charset="utf-8"></head>
        <body>
            <div class="pdf-footer">{footer_html}</div>
            <div class="pdf-header">{header_html}</div>
            <div class="page-content">{body_rendered}</div>
        </body>
        </html>
        """
        pdf_bytes = HTML(string=html_string).write_pdf(
            stylesheets=[CSS(string=custom_tpl["css"])]
        )
    else:
        html_string = render_template("offer/pdf_offer_cenovnik.html", **ctx)
        pdf_css_path = os.path.join(BASE_DIR, "static", "css", "pdf.css")
        pdf_bytes = HTML(string=html_string).write_pdf(
            stylesheets=[CSS(filename=pdf_css_path)]
        )

    num = offer["offer_number"] or offer["id"]
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"{num}-cenovnik.pdf",
    )
