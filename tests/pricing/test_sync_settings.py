"""Admin -> Website Sync + /api/v1/sync/settings.

The site-sync parameters that used to be hard-coded / env-only are now
runtime settings stored in global_settings. Pin:

* the admin tab renders and is admin-only;
* the admin form saves and resets overrides;
* the API exposes GET/PUT with validation, with writes restricted to admins;
* the sync worker actually consumes the saved values (URL, per_page, timeout).
"""

import pytest

from conftest import csrf_token_for
from qp_crm.main import app
from qp_crm.shared.auth import (
    delete_user_api_key,
    get_db,
    issue_user_api_key,
)
from qp_crm.shared.site_sync_settings import (
    SITE_SYNC_DEFAULTS,
    SITE_SYNC_SETTING_KEYS,
    clear_woocommerce_credentials,
    get_site_sync_settings,
    reset_site_sync_settings,
)


@pytest.fixture(autouse=True)
def _clear_sync_settings(temp_db):
    def clear():
        conn = get_db()
        cur = conn.cursor()
        reset_site_sync_settings(cur)
        clear_woocommerce_credentials(cur)
        conn.commit()
        conn.close()

    clear()
    yield
    clear()


def _user_id(username):
    conn = get_db()
    row = conn.execute("SELECT id FROM users WHERE username = ?;", (username,)).fetchone()
    conn.close()
    return row["id"]


@pytest.fixture
def admin_key():
    raw, key_id = issue_user_api_key(_user_id("admin"), "test website sync settings")
    yield raw
    delete_user_api_key(key_id)


@pytest.fixture
def staff_key():
    raw, key_id = issue_user_api_key(_user_id("offer"), "test website sync staff")
    yield raw
    delete_user_api_key(key_id)


def _bearer_get(path, key):
    return app.test_client().get(path, headers={"Authorization": f"Bearer {key}"})


def _bearer_put(path, key, payload):
    return app.test_client().put(
        path,
        headers={"Authorization": f"Bearer {key}"},
        json=payload,
    )


def _save_form(client, **overrides):
    data = {
        "base_url": "https://sync-test.example",
        "per_page": "50",
        "timeout": "30",
        "retries": "3",
        "max_desc_len": "750",
    }
    data.update(overrides)
    data["_csrf_token"] = csrf_token_for(client)
    return client.post("/admin/website_sync/save", data=data)


# --------------------------------------------------------------- admin UI

def test_admin_website_sync_tab_and_nav(admin_client):
    page = admin_client.get("/admin/website_sync")
    assert page.status_code == 200
    html = page.data.decode()
    assert "Website Sync" in html
    assert 'action="/admin/website_sync/save"' in html
    assert SITE_SYNC_DEFAULTS["base_url"] in html
    # the shared admin nav carries the tab on every admin page
    dashboard = admin_client.get("/admin/").data.decode()
    assert "/admin/website_sync" in dashboard


def test_admin_website_sync_is_admin_only(offer_client):
    assert offer_client.get("/admin/website_sync").status_code == 403


def test_admin_form_saves_overrides_and_reset_restores_defaults(admin_client):
    resp = _save_form(admin_client)
    assert resp.status_code == 302

    settings = get_site_sync_settings()
    assert settings["base_url"] == "https://sync-test.example"
    assert settings["api_base"] == "https://sync-test.example/wp-json/wp/v2"
    assert settings["per_page"] == 50
    assert settings["timeout"] == 30
    assert settings["retries"] == 3
    assert settings["max_desc_len"] == 750

    # the value is persisted (not just an in-request override)
    conn = get_db()
    row = conn.execute(
        "SELECT value FROM global_settings WHERE key = ?;",
        (SITE_SYNC_SETTING_KEYS["per_page"],),
    ).fetchone()
    conn.close()
    assert row["value"] == "50"

    token = csrf_token_for(admin_client)
    resp = admin_client.post(
        "/admin/website_sync/reset", data={"_csrf_token": token})
    assert resp.status_code == 302
    assert get_site_sync_settings()["per_page"] == SITE_SYNC_DEFAULTS["per_page"]
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM global_settings WHERE key LIKE 'site_sync_%';"
    ).fetchone()[0]
    conn.close()
    assert count == 0


def test_admin_form_rejects_invalid_values(admin_client):
    resp = _save_form(admin_client, per_page="1000")
    assert resp.status_code == 302
    assert get_site_sync_settings()["per_page"] == SITE_SYNC_DEFAULTS["per_page"]


def test_admin_form_requires_csrf(admin_client):
    resp = admin_client.post("/admin/website_sync/save", data={
        "base_url": "https://sync-test.example",
        "per_page": "50",
        "timeout": "30",
        "retries": "3",
        "max_desc_len": "750",
    })
    assert resp.status_code == 400


# ------------------------------------------------------------------- API

def test_api_get_settings(admin_key):
    resp = _bearer_get("/api/v1/sync/settings", admin_key)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["base_url"] == SITE_SYNC_DEFAULTS["base_url"]
    assert data["api_base"] == SITE_SYNC_DEFAULTS["base_url"].rstrip("/") + "/wp-json/wp/v2"
    assert data["per_page"] == SITE_SYNC_DEFAULTS["per_page"]


def test_api_requires_auth_for_settings():
    assert app.test_client().get("/api/v1/sync/settings").status_code == 401


def test_api_put_partial_update_and_reset(admin_key):
    resp = _bearer_put("/api/v1/sync/settings", admin_key, {
        "base_url": "https://api-sync.example",
        "per_page": 25,
        "timeout": 40,
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["base_url"] == "https://api-sync.example"
    assert data["per_page"] == 25
    assert data["timeout"] == 40
    # untouched fields keep their defaults
    assert data["retries"] == SITE_SYNC_DEFAULTS["retries"]
    assert data["max_desc_len"] == SITE_SYNC_DEFAULTS["max_desc_len"]

    # null removes only that override
    resp = _bearer_put("/api/v1/sync/settings", admin_key, {"per_page": None})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["per_page"] == SITE_SYNC_DEFAULTS["per_page"]
    assert data["base_url"] == "https://api-sync.example"


def test_api_put_validates_before_writing(admin_key):
    resp = _bearer_put("/api/v1/sync/settings", admin_key, {
        "base_url": "https://api-sync.example",
        "per_page": 0,
    })
    assert resp.status_code == 400
    errors = resp.get_json()["errors"]
    assert "per_page" in errors
    # all-or-nothing: the valid base_url was NOT persisted
    assert get_site_sync_settings()["base_url"] == SITE_SYNC_DEFAULTS["base_url"]

    resp = _bearer_put("/api/v1/sync/settings", admin_key, {"no_such": 1})
    assert resp.status_code == 400
    assert "no_such" in resp.get_json()["errors"]

    resp = _bearer_put("/api/v1/sync/settings", admin_key, {
        "base_url": "javascript:alert(1)"})
    assert resp.status_code == 400

    resp = _bearer_put("/api/v1/sync/settings", admin_key, {})
    assert resp.status_code == 400


def test_api_put_requires_admin(staff_key):
    resp = _bearer_put("/api/v1/sync/settings", staff_key, {"per_page": 10})
    assert resp.status_code == 403
    assert "Admin role required." in resp.get_json()["error"]
    # reading is still allowed for the same pricing-granted key
    assert _bearer_get("/api/v1/sync/settings", staff_key).status_code == 200


# ------------------------------------------------------- sync consumes it

class _FakeResponse:
    def __init__(self, payload, headers=None):
        self._payload = payload
        self.headers = headers or {}

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_sync_fetch_uses_saved_settings(admin_key, monkeypatch):
    resp = _bearer_put("/api/v1/sync/settings", admin_key, {
        "base_url": "https://runtime-sync.example/",
        "per_page": 7,
        "timeout": 9,
        "retries": 1,
    })
    assert resp.status_code == 200

    import qp_crm.pricing.api_v1 as api_v1

    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _FakeResponse(
            [{
                "id": 1,
                "status": "publish",
                "title": {"rendered": "Test product"},
                "link": "https://runtime-sync.example/p/1",
                "product_brand": [],
                "product_cat": [],
                "featured_media": 0,
                "modified": "2026-01-01T00:00:00",
                "excerpt": {"rendered": "Excerpt"},
                "content": {"rendered": "Content"},
                "acf": {},
            }],
            {"X-WP-TotalPages": "1"},
        )

    monkeypatch.setattr(api_v1.http_requests, "get", fake_get)
    products = api_v1._fetch_all_site_products()
    assert [p["name"] for p in products] == ["Test product"]

    url, kwargs = calls[0]
    assert url == "https://runtime-sync.example/wp-json/wp/v2/product"
    assert kwargs["params"]["per_page"] == 7
    assert kwargs["timeout"] == 9


def test_sync_fetch_enriches_products_with_woocommerce_store_sku(monkeypatch):
    import qp_crm.pricing.api_v1 as api_v1

    def fake_get(url, **kwargs):
        if "/wp-json/wc/store/products" in url:
            return _FakeResponse(
                [{"id": 1, "sku": "ZZ-SKU-1"}, {"id": 2, "sku": ""}],
                {"X-WP-TotalPages": "1"},
            )
        return _FakeResponse(
            [
                {
                    "id": product_id,
                    "status": "publish",
                    "title": {"rendered": f"Product {product_id}"},
                    "product_brand": [],
                    "product_cat": [],
                    "featured_media": 0,
                    "modified": "2026-01-01T00:00:00",
                    "excerpt": {"rendered": ""},
                    "content": {"rendered": ""},
                    "acf": {},
                }
                for product_id in (1, 2)
            ],
            {"X-WP-TotalPages": "1"},
        )

    monkeypatch.setattr(api_v1.http_requests, "get", fake_get)
    products = api_v1._fetch_all_site_products({
        "base_url": "https://shop.example",
        "api_base": "https://shop.example/wp-json/wp/v2",
        "per_page": 100,
        "timeout": 5,
        "retries": 0,
    })
    assert {p["id"]: p["sku"] for p in products} == {1: "ZZ-SKU-1", 2: ""}


def test_build_description_uses_saved_max_len(admin_key):
    resp = _bearer_put("/api/v1/sync/settings", admin_key, {"max_desc_len": 100})
    assert resp.status_code == 200

    import qp_crm.pricing.api_v1 as api_v1

    description = api_v1.build_product_description({
        "name": "Dugačak proizvod",
        "excerpt": "Rečenica koja je veoma dugačka i nosi mnogo znakova. " * 4,
        "content": "",
        "included_items": "",
    })
    # 100 chars + the "...\n" truncation suffix
    assert len(description) <= 104
    assert description.endswith("...")


def test_credential_encryption_falls_back_to_admin_secret(monkeypatch):
    import qp_crm.shared.site_sync_settings as settings

    monkeypatch.delenv("QP_CRED_KEY", raising=False)
    monkeypatch.delenv("QP_SECRET_KEY", raising=False)
    monkeypatch.setenv("ADMIN_SECRET_KEY", "admin-secret-for-test")
    token = settings.encrypt_woocommerce_secret("secret-value")
    assert token.startswith("enc:v1:")
    assert settings.decrypt_woocommerce_secret(token) == "secret-value"

    monkeypatch.setenv("ADMIN_SECRET_KEY", "another-admin-secret")
    assert settings.decrypt_woocommerce_secret(token) is None
