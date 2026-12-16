"""One-time CRM -> WooCommerce draft push ("Dodaj na sajt")."""

import io
import os

import pytest
from PIL import Image

from conftest import login_client

from qp_crm.main import app
from qp_crm.pricing import api_v1
from qp_crm.services import product_description_service as description_service
from qp_crm.services import site_product_push_service as service
from qp_crm.shared.config import IMAGE_DIR
from qp_crm.shared.db import get_db
from qp_crm.shared.site_sync_settings import (
    clear_woocommerce_credentials,
    clear_wordpress_credentials,
    save_woocommerce_credentials,
    save_wordpress_credentials,
)
from qp_crm.shared.web import save_product_image


WP_USER = "siteuser"
WP_PASSWORD = "abcd EFGH ijkl MNOP qrst UVWX"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def _cleanup():
    conn = get_db()
    try:
        cur = conn.cursor()
        clear_woocommerce_credentials(cur)
        clear_wordpress_credentials(cur)
        cur.execute("DELETE FROM products WHERE name LIKE 'ZZPUSH%';")
        cur.execute("DELETE FROM site_products WHERE name LIKE 'ZZPUSH%';")
        cur.execute("DELETE FROM brands WHERE name LIKE 'ZZPUSH%';")
        conn.commit()
    finally:
        conn.close()
    for filename in os.listdir(IMAGE_DIR):
        if filename.startswith("zzpush"):
            try:
                os.remove(os.path.join(IMAGE_DIR, filename))
            except OSError:
                pass


@pytest.fixture(autouse=True)
def _clean_push_state():
    _cleanup()
    yield
    _cleanup()


def _set_credentials(*, woo=True, wordpress=True):
    conn = get_db()
    try:
        cur = conn.cursor()
        if woo:
            save_woocommerce_credentials(cur, "ck_test", "cs_test")
        if wordpress:
            save_wordpress_credentials(cur, WP_USER, WP_PASSWORD)
        conn.commit()
    finally:
        conn.close()


def _make_image(name, size=(1000, 1500)):
    filename = "zzpush_" + name.lower().replace(" ", "_") + ".jpg"
    path = os.path.join(IMAGE_DIR, filename)
    Image.new("RGB", size).save(path, format="JPEG")
    return filename


def _make_product(name, *, structured=None, legacy_description="",
                  photo_path=None, brand=None, status="aktivan",
                  product_code=None):
    conn = get_db()
    try:
        cur = conn.cursor()
        if structured is not None:
            description = description_service.build_description(name, structured)
            description_data = description_service.dump_description_data(structured)
        else:
            description = legacy_description
            description_data = None
        if brand is not None:
            cur.execute(
                "INSERT OR REPLACE INTO brands (name, about) VALUES (?, ?);",
                brand,
            )
        cur.execute(
            """
            INSERT INTO products
                (name, description, description_data, brand, category,
                 photo_path, item_type, tracking_regime, status, product_code)
            VALUES (?, ?, ?, ?, ?, ?, 'proizvod', 'serialized', ?, ?);
            """,
            (
                name,
                description,
                description_data,
                brand[0] if brand else None,
                "ZZPUSH Kategorija",
                photo_path,
                status,
                product_code,
            ),
        )
        product_id = cur.lastrowid
        conn.commit()
        return product_id
    finally:
        conn.close()


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = ""

    def json(self):
        return self._payload


class FakeSite:
    def __init__(self, product_payload=None, *, preflight_status=200,
                 media_status=201, product_status=201, patch_status=200):
        self.product_payload = product_payload if product_payload is not None else {
            "id": 777,
            "permalink": "https://autoservisnaoprema.com/katalog/zzpush/",
            "date_modified": "2026-12-16T01:00:00",
            "meta_data": [{
                "key": "included_items",
                "value": "Mašina\nPribor",
            }],
        }
        self.preflight_status = preflight_status
        self.media_status = media_status
        self.product_status = product_status
        self.patch_status = patch_status
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return FakeResponse(self.preflight_status)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/wp/v2/media"):
            return FakeResponse(self.media_status, {
                "id": 55,
                "source_url": "https://autoservisnaoprema.com/wp-content/uploads/zz.jpg",
            })
        if url.endswith("/wc/v3/products"):
            return FakeResponse(self.product_status, self.product_payload)
        return FakeResponse(404)

    def patch(self, url, **kwargs):
        self.calls.append(("PATCH", url, kwargs))
        return FakeResponse(self.patch_status, {
            "id": 777,
            "acf": {"included_items": kwargs.get("json", {}).get(
                "acf", {}).get("included_items", "")},
        })

    def delete(self, url, **kwargs):
        self.calls.append(("DELETE", url, kwargs))
        return FakeResponse(200)


def _payload_post(fake):
    posts = [
        call for call in fake.calls
        if call[0] == "POST" and call[1].endswith("/wc/v3/products")
    ]
    assert len(posts) == 1
    return posts[0][2]["json"]


def test_push_maps_description_image_scope_and_links(client, monkeypatch):
    _set_credentials()
    image = _make_image("ZZPUSH Push Product 1")
    product_id = _make_product(
        "ZZPUSH Push Product 1",
        structured={
            "subtitle": "Kratak podnaslov",
            "intro": "Uvod **tekst**.",
            "specs": [{"name": "Nosivost", "description": "5 t"}],
            "scope": ["Mašina", "Pribor"],
        },
        photo_path=image,
        brand=("ZZPUSH Brand", "Opis brenda."),
    )
    fake = FakeSite()
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is True
    assert result["site_product_id"] == 777
    assert result["site_url"] == "https://autoservisnaoprema.com/katalog/zzpush/"
    assert result["site_edit_url"].endswith(
        "/wp-admin/post.php?post=777&action=edit")
    assert result["image_uploaded"] is True

    payload = _payload_post(fake)
    assert payload["name"] == "ZZPUSH Push Product 1"
    assert payload["type"] == "simple"
    assert payload["status"] == "draft"
    assert "Kratak podnaslov" in payload["short_description"]
    assert "<strong>tekst</strong>" in payload["short_description"]
    assert "<table>" in payload["description"]
    assert "Nosivost" in payload["description"]
    assert "5 t" in payload["description"]
    assert "Opis brenda." in payload["description"]
    assert payload["meta_data"] == [{
        "key": "included_items",
        "value": "Mašina\nPribor",
    }]
    assert payload["images"] == [{"id": 55}]
    assert "regular_price" not in payload
    assert "categories" not in payload
    assert "brands" not in payload

    media_posts = [
        call for call in fake.calls
        if call[0] == "POST" and call[1].endswith("/wp/v2/media")
    ]
    assert len(media_posts) == 1
    assert media_posts[0][2]["auth"] == (WP_USER, WP_PASSWORD)
    product_posts = [
        call for call in fake.calls
        if call[0] == "POST" and call[1].endswith("/wc/v3/products")
    ]
    assert product_posts[0][2]["auth"] == ("ck_test", "cs_test")

    conn = get_db()
    row = conn.execute(
        "SELECT site_product_id, website_url FROM products WHERE id = ?;",
        (product_id,),
    ).fetchone()
    snapshot = conn.execute(
        "SELECT name, url, image_url, included_items FROM site_products WHERE id = 777;"
    ).fetchone()
    conn.close()
    assert row["site_product_id"] == 777
    assert row["website_url"] == result["site_url"]
    assert snapshot["name"] == "ZZPUSH Push Product 1"
    assert snapshot["url"] == result["site_url"]
    assert snapshot["included_items"] == "Mašina\nPribor"


def test_push_sends_and_stores_crm_product_code_as_sku(monkeypatch):
    _set_credentials()
    product_id = _make_product(
        "ZZPUSH SKU Product",
        structured={"subtitle": "", "intro": "", "specs": [], "scope": []},
        product_code="ZZPUSH-SKU-42",
    )
    fake = FakeSite(product_payload={
        "id": 779,
        "permalink": "https://autoservisnaoprema.com/katalog/zzpush-sku/",
        "date_modified": "2026-12-16T01:00:00",
        "meta_data": [],
    })
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is True
    payload = _payload_post(fake)
    assert payload["sku"] == "ZZPUSH-SKU-42"

    conn = get_db()
    try:
        snapshot = conn.execute(
            "SELECT sku FROM site_products WHERE id = 779;"
        ).fetchone()
    finally:
        conn.close()
    assert snapshot["sku"] == "ZZPUSH-SKU-42"


def test_push_omits_missing_sections_and_skips_image(monkeypatch):
    _set_credentials(woo=True, wordpress=False)
    product_id = _make_product(
        "ZZPUSH Empty Product",
        structured={"subtitle": "", "intro": "", "specs": [], "scope": []},
    )
    fake = FakeSite(product_payload={
        "id": 778,
        "permalink": "https://autoservisnaoprema.com/katalog/zzpush-empty/",
        "date_modified": "2026-12-16T01:00:00",
        "meta_data": [],
    })
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is True
    assert result["image_uploaded"] is False
    payload = _payload_post(fake)
    assert payload == {
        "name": "ZZPUSH Empty Product",
        "type": "simple",
        "status": "draft",
    }
    assert not any(
        call[0] == "POST" and call[1].endswith("/wp/v2/media")
        for call in fake.calls
    )


def test_push_parses_legacy_description_with_warning(monkeypatch):
    _set_credentials()
    product_id = _make_product(
        "ZZPUSH Legacy Product",
        legacy_description=(
            "**ZZPUSH Legacy Product**\n\n"
            "Uvod legacy.\n\n"
            "**TEHNIČKE SPECIFIKACIJE:**\n\n"
            "| Parametar | Specifikacija |\n"
            "|---|---|\n"
            "| Nosivost | 5 t |\n\n"
            "**OBIM ISPORUKE:**\n\n"
            "* Mašina\n* Pribor"
        ),
    )
    fake = FakeSite()
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is True
    assert any("legacy" in warning.lower() for warning in result["warnings"])
    payload = _payload_post(fake)
    assert "Uvod legacy." in payload["short_description"]
    assert "Nosivost" in payload["description"]
    assert payload["meta_data"][0]["value"] == "Mašina\nPribor"


def test_acf_fallback_when_woo_meta_is_not_persisted(monkeypatch):
    _set_credentials()
    product_id = _make_product(
        "ZZPUSH ACF Fallback",
        structured={
            "subtitle": "",
            "intro": "",
            "specs": [],
            "scope": ["Mašina", "Pribor"],
        },
    )
    fake = FakeSite(product_payload={
        "id": 779,
        "permalink": "https://autoservisnaoprema.com/katalog/zzpush-acf/",
        "date_modified": "2026-12-16T01:00:00",
        "meta_data": [],
    })
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is True
    patches = [call for call in fake.calls if call[0] == "PATCH"]
    assert len(patches) == 1
    assert patches[0][1].endswith("/wp-json/wp/v2/product/779")
    assert patches[0][2]["json"] == {
        "acf": {"included_items": "Mašina\nPribor"}
    }
    assert patches[0][2]["auth"] == (WP_USER, WP_PASSWORD)


def test_push_requires_image_credentials_and_does_not_create_product(monkeypatch):
    _set_credentials(woo=True, wordpress=False)
    image = _make_image("ZZPUSH No WP Creds")
    product_id = _make_product(
        "ZZPUSH No WP Creds",
        structured={"subtitle": "", "intro": "Opis.", "specs": [], "scope": []},
        photo_path=image,
    )
    fake = FakeSite()
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is False
    assert "Application Password" in result["error"]
    assert not any(
        call[0] == "POST" and call[1].endswith("/wc/v3/products")
        for call in fake.calls
    )


def test_push_requires_woocommerce_credentials(monkeypatch):
    _set_credentials(woo=False, wordpress=False)
    product_id = _make_product(
        "ZZPUSH No Woo Creds",
        structured={"subtitle": "", "intro": "", "specs": [], "scope": []},
    )
    fake = FakeSite()
    monkeypatch.setattr(service, "http_requests", fake)

    result = service.push_product_to_site(product_id)
    assert result["ok"] is False
    assert "WooCommerce" in result["error"]
    assert fake.calls == []


def test_crm_image_limit_matches_site_size():
    source = Image.new("RGB", (2000, 3000), (200, 200, 200))
    buffer = io.BytesIO()
    source.save(buffer, format="PNG")
    buffer.seek(0)
    filename = save_product_image(
        buffer,
        "zzpush.png",
        "ZZPUSH Image Limit",
        error_ext="bad extension",
        error_process_prefix="bad image: ",
    )
    with Image.open(os.path.join(IMAGE_DIR, filename)) as saved:
        assert saved.size == (1000, 1500)


def test_product_sync_has_add_to_site_button_and_endpoint(client, monkeypatch):
    html = client.get("/pricing/products/product_sync").data.decode()
    assert "Dodaj na sajt" in html
    assert "data-add-to-site=" in html
    assert "/api/v1/sync/add_to_site" in html

    called = {}

    def fake_push(product_id):
        called["product_id"] = product_id
        return {
            "ok": True,
            "product_id": product_id,
            "site_product_id": 900,
            "site_url": "https://autoservisnaoprema.com/?p=900",
            "site_edit_url": "https://example.com/wp-admin/post.php?post=900&action=edit",
            "image_uploaded": False,
            "warnings": [],
        }

    monkeypatch.setattr(
        api_v1.product_push, "push_product_to_site", fake_push)
    resp = client.post(
        "/api/v1/sync/add_to_site", json={"product_id": 123})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert called == {"product_id": 123}
    assert data["site_product_id"] == 900
    assert data["site_edit_url"].endswith("post=900&action=edit")
