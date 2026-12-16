"""Push one CRM product to the WooCommerce site as a draft.

The manual "Dodaj na sajt" action maps the CRM structured description to the
shop's WooCommerce product fields:

* ``name``               <- product name
* ``short_description``  <- subtitle + intro
* ``description``        <- technical-specifications table + brand about
* ACF ``included_items`` <- scope of delivery (via Woo meta_data, with a WP
                            REST ACF fallback when an Application Password is
                            configured)
* featured image         <- CRM product image, uploaded through the WordPress
                            Media Library first

The product is created as a **draft** and then linked in the CRM. Missing
sections are omitted. The WooCommerce key can create the product, but the
WordPress Application Password is required to upload the local CRM image.
"""

import html
import os
from datetime import datetime
from urllib.parse import urlparse

import requests as http_requests

from qp_crm.shared.config import IMAGE_DIR
from qp_crm.shared.db import get_db
from qp_crm.shared.schema import PRODUCT_STATUS_ACTIVE
from qp_crm.shared.site_sync_settings import (
    get_site_sync_settings,
    get_woocommerce_credentials,
    get_wordpress_credentials,
)
from qp_crm.shared.web import render_markdown
from qp_crm.services import product_description_service as description_service


def _error(message, status=400):
    return {"ok": False, "error": message, "status": status}


def _woo_products_url(base_url):
    return base_url.rstrip("/") + "/wp-json/wc/v3/products"


def _wp_media_url(base_url):
    return base_url.rstrip("/") + "/wp-json/wp/v2/media"


def _response_error(resp):
    message = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            message = data.get("message") or data.get("error") or ""
    except Exception:
        message = ""
    if not message:
        message = (getattr(resp, "text", "") or "").strip()
    message = message[:300]
    return f"Site returned HTTP {resp.status_code}: {message}".rstrip(": ")


def _preflight_woocommerce(base_url, woocommerce, timeout):
    try:
        resp = http_requests.get(
            _woo_products_url(base_url),
            params={"per_page": 1},
            auth=(
                woocommerce["consumer_key"],
                woocommerce["consumer_secret"],
            ),
            timeout=timeout,
        )
    except Exception as exc:
        return f"Cannot reach WooCommerce API: {exc}"
    if resp.status_code >= 400:
        return _response_error(resp)
    return None


def _upload_image(image_path, product_name, base_url, wordpress, timeout):
    """Upload the local CRM image to the WordPress Media Library."""
    filename = os.path.basename(image_path)
    try:
        with open(image_path, "rb") as handle:
            resp = http_requests.post(
                _wp_media_url(base_url),
                auth=(wordpress["username"], wordpress["app_password"]),
                files={"file": (filename, handle, "image/jpeg")},
                data={"title": product_name},
                timeout=timeout,
            )
    except Exception as exc:
        return None, None, f"Cannot upload product image: {exc}"
    if resp.status_code >= 400:
        return None, None, _response_error(resp)
    try:
        data = resp.json()
    except Exception:
        data = {}
    media_id = data.get("id") if isinstance(data, dict) else None
    if not media_id:
        return None, None, "WordPress media upload did not return an image id."
    source_url = data.get("source_url") if isinstance(data, dict) else None
    return int(media_id), source_url, None


def _delete_media(media_id, base_url, wordpress, timeout):
    """Best-effort cleanup when the WooCommerce product was not created."""
    if not media_id or not wordpress:
        return
    try:
        http_requests.delete(
            f"{_wp_media_url(base_url)}/{media_id}",
            params={"force": "true"},
            auth=(wordpress["username"], wordpress["app_password"]),
            timeout=timeout,
        )
    except Exception:
        pass


def _escape(value):
    return html.escape(str(value or ""), quote=False)


def _short_description(structured):
    parts = []
    if structured["subtitle"]:
        parts.append(
            "<p><strong>" + _escape(structured["subtitle"]) + "</strong></p>")
    if structured["intro"]:
        parts.append(render_markdown(structured["intro"]))
    return "\n".join(parts).strip()


def _specs_table_html(specs):
    if not specs:
        return ""
    rows = []
    for row in specs:
        rows.append(
            "<tr><td>" + _escape(row["name"]) + "</td>"
            "<td>" + _escape(row["description"]) + "</td></tr>"
        )
    return (
        "<table><thead><tr>"
        "<th>Parametar</th><th>Specifikacija</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )


def _long_description(structured, brand_about):
    parts = []
    specs_html = _specs_table_html(structured["specs"])
    if specs_html:
        parts.append(specs_html)
    if brand_about:
        parts.append(render_markdown(brand_about))
    return "\n".join(parts).strip()


def _scope_text(structured):
    return "\n".join(structured["scope"])


def _product_payload(name, structured, brand_about, media_id,
                     product_code=None):
    payload = {
        "name": name,
        "type": "simple",
        "status": "draft",
    }
    if product_code:
        payload["sku"] = product_code
    short_description = _short_description(structured)
    if short_description:
        payload["short_description"] = short_description
    long_description = _long_description(structured, brand_about)
    if long_description:
        payload["description"] = long_description
    scope_text = _scope_text(structured)
    if scope_text:
        payload["meta_data"] = [{
            "key": "included_items",
            "value": scope_text,
        }]
    if media_id:
        payload["images"] = [{"id": media_id}]
    return payload


def _site_edit_url(base_url, site_product_id):
    return (
        base_url.rstrip("/")
        + f"/wp-admin/post.php?post={site_product_id}&action=edit"
    )


def _meta_has_included_items(response_data, scope_text):
    for item in (response_data.get("meta_data") or []):
        if not isinstance(item, dict):
            continue
        if item.get("key") == "included_items" and str(
                item.get("value") or "") == scope_text:
            return True
    return False


def _patch_acf_included_items(wp_api_base, site_product_id, scope_text,
                              wordpress, timeout):
    """Fallback for sites/themes where Woo meta_data does not persist ACF."""
    try:
        resp = http_requests.patch(
            f"{wp_api_base}/product/{site_product_id}",
            auth=(wordpress["username"], wordpress["app_password"]),
            json={"acf": {"included_items": scope_text}},
            timeout=timeout,
        )
    except Exception as exc:
        return f"Obim isporuke nije upisan (ACF): {exc}"
    if resp.status_code >= 400:
        return f"Obim isporuke nije upisan (ACF): {_response_error(resp)}"
    return None


def _load_product(product_id):
    conn = get_db()
    try:
        product = conn.execute(
            """
            SELECT p.*, b.about AS brand_about
            FROM products p
            LEFT JOIN brands b ON b.name = p.brand COLLATE NOCASE
            WHERE p.id = ?;
            """,
            (product_id,),
        ).fetchone()
        duplicate_site = None
        if product is not None and not product["site_product_id"]:
            duplicate_site = conn.execute(
                "SELECT id FROM site_products "
                "WHERE name = ? COLLATE NOCASE LIMIT 1;",
                (product["name"],),
            ).fetchone()
        return product, duplicate_site
    finally:
        conn.close()


def _link_product(product_id, site_product_id, site_url, product_name,
                  scope_text, image_url, modified, sku=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE products SET site_product_id = ?, website_url = ? WHERE id = ?;",
            (site_product_id, site_url, product_id),
        )
        cur.execute(
            """
            INSERT OR REPLACE INTO site_products
                (id, name, url, brand_id, brand_name, cat_id, cat_name,
                 image_url, modified, fetched_at, included_items, sku)
            VALUES (?, ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?, ?);
            """,
            (
                site_product_id,
                product_name,
                site_url,
                image_url,
                modified,
                datetime.now().isoformat(),
                scope_text,
                sku,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def push_product_to_site(product_id):
    """Create a draft WooCommerce product from one CRM product.

    Returns a result dict.  On success it contains the new site id, the
    public permalink and the WordPress admin edit link.
    """
    try:
        product_id = int(product_id)
    except (TypeError, ValueError):
        return _error("product_id is required.")

    product, duplicate_site = _load_product(product_id)
    if product is None:
        return _error("Proizvod nije pronađen.", 404)
    if product["merged_into"]:
        return _error("Proizvod je spojen; ne može da se dodaje na sajt.", 409)
    if product["status"] != PRODUCT_STATUS_ACTIVE:
        return _error("Samo aktivni proizvodi mogu da se dodaju na sajt.", 409)
    if product["site_product_id"]:
        return _error("Proizvod je već povezan sa sajtom.", 409)
    if duplicate_site is not None:
        return _error(
            "Proizvod sa istim imenom već postoji u poslednjem snapshot-u "
            "sajta. Poveži ga umesto dodavanja.",
            409,
        )

    settings = get_site_sync_settings()
    if urlparse(settings["base_url"]).scheme != "https":
        return _error(
            "Dodavanje na sajt zahteva https:// base URL (kredencijali moraju "
            "da putuju preko HTTPS-a)."
        )
    woocommerce = get_woocommerce_credentials()
    wordpress = get_wordpress_credentials()
    if woocommerce.get("error"):
        return _error(woocommerce["error"])
    if not woocommerce.get("consumer_key") or not woocommerce.get("consumer_secret"):
        return _error(
            "WooCommerce Consumer key/secret nisu podešeni u Admin → Website Sync."
        )

    structured = description_service.parse_stored_description_data(
        product["description_data"])
    legacy_parsed = False
    if structured is None:
        structured = description_service.parse_legacy_description(
            product["description"] or "", product["name"])
        legacy_parsed = True

    base_url = settings["base_url"]
    timeout = settings["timeout"]
    warnings = []
    if legacy_parsed:
        warnings.append(
            "Proizvod je u legacy režimu; opis je konvertovan za slanje. "
            "Preporučeno je da ga sačuvaš kao strukturirani opis."
        )

    preflight_error = _preflight_woocommerce(
        base_url, woocommerce, timeout)
    if preflight_error:
        return _error(preflight_error, 502)

    media_id = None
    media_url = None
    image_path = None
    if product["photo_path"]:
        image_path = os.path.join(IMAGE_DIR, product["photo_path"])
        if not os.path.isfile(image_path):
            warnings.append(
                "Slika proizvoda nije pronađena na disku; preskočena je.")
            image_path = None

    if image_path:
        if wordpress.get("error"):
            return _error(wordpress["error"])
        if not wordpress.get("username") or not wordpress.get("app_password"):
            return _error(
                "WordPress Application Password nije podešen u Admin → Website "
                "Sync; slika ne može da se uploaduje na sajt."
            )
        media_id, media_url, upload_error = _upload_image(
            image_path, product["name"], base_url, wordpress, timeout)
        if upload_error:
            return _error(upload_error, 502)

    payload = _product_payload(
        product["name"], structured, product["brand_about"], media_id,
        product_code=product["product_code"])

    try:
        resp = http_requests.post(
            _woo_products_url(base_url),
            json=payload,
            auth=(
                woocommerce["consumer_key"],
                woocommerce["consumer_secret"],
            ),
            timeout=timeout,
        )
    except Exception as exc:
        _delete_media(media_id, base_url, wordpress, timeout)
        return _error(f"Cannot reach WooCommerce API: {exc}", 502)
    if resp.status_code >= 400:
        _delete_media(media_id, base_url, wordpress, timeout)
        return _error(_response_error(resp), 502)
    try:
        created = resp.json()
    except Exception:
        created = {}
    site_product_id = (
        created.get("id") if isinstance(created, dict) else None)
    if not site_product_id:
        _delete_media(media_id, base_url, wordpress, timeout)
        return _error("WooCommerce did not return the new product id.", 502)
    site_product_id = int(site_product_id)
    site_url = (created.get("permalink") or "").strip() if isinstance(
        created, dict) else ""
    if not site_url:
        site_url = _site_edit_url(base_url, site_product_id)
    modified = None
    if isinstance(created, dict):
        modified = created.get("date_modified_gmt") or created.get(
            "date_modified")

    scope_text = _scope_text(structured)
    if scope_text:
        if not _meta_has_included_items(created, scope_text):
            if (wordpress.get("username")
                    and wordpress.get("app_password")
                    and not wordpress.get("error")):
                acf_error = _patch_acf_included_items(
                    settings["api_base"],
                    site_product_id,
                    scope_text,
                    wordpress,
                    timeout,
                )
                if acf_error:
                    warnings.append(acf_error)
            else:
                warnings.append(
                    "Obim isporuke nije potvrđen na sajtu (potrebno je "
                    "WordPress Application Password za ACF)."
                )

    _link_product(
        product_id,
        site_product_id,
        site_url,
        product["name"],
        scope_text,
        media_url,
        modified,
        sku=product["product_code"],
    )

    return {
        "ok": True,
        "product_id": product_id,
        "site_product_id": site_product_id,
        "site_url": site_url,
        "site_edit_url": _site_edit_url(base_url, site_product_id),
        "image_uploaded": bool(media_id),
        "warnings": warnings,
    }
