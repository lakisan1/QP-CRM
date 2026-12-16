"""Price push for linked products -> WooCommerce REST API.

User decisions (2026-12-15):
* CRM is the source of truth; a manual push overwrites site values.
* Scheduled (future) actions are NOT sent; only the action active today is
  pushed, and the scheduled job picks it up once it becomes active.
* Linked products without a CRM price are skipped.
* Prices on both sides are net of VAT; no tax conversion is done.
* Admin -> Website Sync has two triggers: an automatic schedule (off, or
  daily / every other day / weekly with one or two times of day) and an
  immediate "Push prices now" button. WooCommerce credentials are entered
  there; instructions are in English.
"""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import csrf_token_for
from qp_crm.main import app
from qp_crm.pricing import api_v1
from qp_crm.services import site_price_sync_service as service
from qp_crm.shared.auth import (
    delete_user_api_key,
    get_db,
    issue_user_api_key,
)
from qp_crm.shared.site_sync_settings import (
    clear_woocommerce_credentials,
    clear_wordpress_credentials,
    get_push_schedule,
    get_site_sync_settings,
    get_woocommerce_credentials,
    get_wordpress_credentials,
    normalize_push_schedule,
    reset_site_sync_settings,
    save_push_schedule,
    save_site_sync_settings,
    save_woocommerce_credentials,
    save_wordpress_credentials,
)
from qp_crm.services import promotion_service


@pytest.fixture(autouse=True)
def _clean_push_state(temp_db):
    def clear():
        conn = get_db()
        cur = conn.cursor()
        reset_site_sync_settings(cur)
        clear_woocommerce_credentials(cur)
        clear_wordpress_credentials(cur)
        cur.execute(
            "DELETE FROM global_settings WHERE key = 'site_sync_push_schedule';")
        cur.execute("DELETE FROM site_price_sync;")
        cur.execute(
            """
            UPDATE site_price_sync_state
               SET last_run_at = NULL, last_trigger = NULL, last_ok_at = NULL,
                   last_error = NULL, last_summary = NULL, lease_until = NULL
             WHERE id = 1;
            """
        )
        conn.commit()
        conn.close()

    clear()
    yield
    clear()


@pytest.fixture
def make_product(temp_db):
    """Create a product (optionally with price/promotion); clean it up after."""
    created = []

    def _make(name, *, regular=None, promotion=None, status="aktivan"):
        conn = get_db()
        try:
            cur = conn.cursor()
            site_id = cur.execute(
                "SELECT COALESCE(MAX(site_product_id), 900000) + 1 "
                "FROM products WHERE site_product_id IS NOT NULL;"
            ).fetchone()[0]
            cur.execute(
                "INSERT INTO products (name, site_product_id, status) "
                "VALUES (?, ?, ?);",
                (name, site_id, status),
            )
            product_id = cur.lastrowid
            if regular is not None:
                cur.execute(
                    "INSERT INTO prices (product_id, date, base_price, final_price) "
                    "VALUES (?, ?, ?, ?);",
                    (product_id, "2026-12-15", regular, regular),
                )
            if promotion is not None:
                sale_price, starts_on, ends_on = promotion
                cur.execute(
                    "INSERT INTO product_promotions "
                    "(product_id, sale_price, starts_on, ends_on) "
                    "VALUES (?, ?, ?, ?);",
                    (product_id, sale_price, starts_on, ends_on),
                )
            conn.commit()
            created.append(product_id)
            return product_id
        finally:
            conn.close()

    yield _make
    conn = get_db()
    try:
        cur = conn.cursor()
        for product_id in created:
            cur.execute("DELETE FROM site_price_sync WHERE product_id = ?;",
                        (product_id,))
            cur.execute("DELETE FROM product_promotions WHERE product_id = ?;",
                        (product_id,))
            cur.execute("DELETE FROM prices WHERE product_id = ?;", (product_id,))
            cur.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


def _configure(base_url="https://shop.example"):
    conn = get_db()
    try:
        cur = conn.cursor()
        save_site_sync_settings(cur, {"base_url": base_url})
        save_woocommerce_credentials(cur, "ck_test", "cs_secret_test")
        conn.commit()
    finally:
        conn.close()


def _save_schedule(fields, effective_from="2026-12-01T00:00:00+00:00"):
    conn = get_db()
    try:
        existing = get_push_schedule(conn)
        schedule, errors = normalize_push_schedule(fields, existing)
        assert not errors, errors
        save_push_schedule(
            conn.cursor(), schedule, effective_from=effective_from)
        conn.commit()
    finally:
        conn.close()


def _today_and_end(days=5):
    today = promotion_service.business_today()
    end = (datetime.fromisoformat(today) + timedelta(days=days)).date().isoformat()
    return today, end


class FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _fake_requests(monkeypatch, *, put_status=200, preflight_status=200):
    calls = {"get": [], "put": []}
    # The real code pauses between requests / on retries; unit tests should
    # not wait for that.
    monkeypatch.setattr(service.time, "sleep", lambda _seconds: None)

    def fake_get(url, **kwargs):
        calls["get"].append((url, kwargs))
        return FakeResp(preflight_status, payload={"id": 1} if preflight_status == 200 else
                        {"message": "bad credentials"})

    def fake_put(url, **kwargs):
        calls["put"].append((url, kwargs))
        return FakeResp(
            put_status,
            payload={"id": 1} if put_status < 400 else {"message": "update failed"},
        )

    monkeypatch.setattr(service.http_requests, "get", fake_get)
    monkeypatch.setattr(service.http_requests, "put", fake_put)
    return calls


@pytest.fixture
def admin_key():
    conn = get_db()
    user_id = conn.execute(
        "SELECT id FROM users WHERE username='admin';").fetchone()["id"]
    conn.close()
    raw, key_id = issue_user_api_key(user_id, "test price push")
    yield raw
    delete_user_api_key(key_id)


@pytest.fixture
def staff_key():
    conn = get_db()
    user_id = conn.execute(
        "SELECT id FROM users WHERE username='offer';").fetchone()["id"]
    conn.close()
    raw, key_id = issue_user_api_key(user_id, "test price push staff")
    yield raw
    delete_user_api_key(key_id)


def _bearer(client, path, key):
    return client.get(path, headers={"Authorization": f"Bearer {key}"})


# --------------------------------------------------------------- data model

def test_desired_rows_active_action_only_and_skip_rules(make_product):
    today, end = _today_and_end()
    future_start = (datetime.fromisoformat(today) + timedelta(days=2)).date().isoformat()
    future_end = (datetime.fromisoformat(today) + timedelta(days=10)).date().isoformat()

    regular_only = make_product("ZZPUSH regular only", regular=1000)
    active = make_product(
        "ZZPUSH active action", regular=1500, promotion=(1190, today, end))
    scheduled = make_product(
        "ZZPUSH scheduled", regular=500, promotion=(450, future_start, future_end))
    no_price = make_product("ZZPUSH no price")
    inactive = make_product("ZZPUSH inactive", regular=100, status="privremen")

    conn = get_db()
    try:
        desired, _ = service._desired_rows(conn)
    finally:
        conn.close()
    by_id = {item["product_id"]: item for item in desired}

    assert by_id[regular_only]["regular_price"] == "1000.00"
    assert by_id[regular_only]["sale_price"] is None
    assert by_id[regular_only]["sale_starts_on"] is None

    assert by_id[active]["regular_price"] == "1500.00"
    assert by_id[active]["sale_price"] == "1190.00"
    assert by_id[active]["sale_starts_on"] == today
    assert by_id[active]["sale_ends_on"] == end

    assert by_id[scheduled]["sale_price"] is None   # not active yet
    assert by_id[scheduled]["sale_starts_on"] is None

    assert no_price not in by_id
    assert inactive not in by_id


# ------------------------------------------------------------------- pushing

def test_push_tracks_changes_and_force_sends_all(monkeypatch, make_product):
    _configure()
    p1 = make_product("ZZPUSH state 1")
    p2 = make_product("ZZPUSH state 2")
    today, end = _today_and_end()
    desired = [
        {
            "product_id": p1, "name": "one", "site_product_id": 810001,
            "regular_price": "1500.00", "sale_price": "1190.00",
            "sale_starts_on": today, "sale_ends_on": end,
        },
        {
            "product_id": p2, "name": "two", "site_product_id": 810002,
            "regular_price": "500.00", "sale_price": None,
            "sale_starts_on": None, "sale_ends_on": None,
        },
    ]
    current = {"items": desired}
    monkeypatch.setattr(
        service, "_desired_rows", lambda conn: (current["items"], 3))
    calls = _fake_requests(monkeypatch)

    result = service.push_prices(force=False)
    assert result["ok"] is True
    assert result["pushed"] == 2
    assert result["skipped"] == 3
    assert result["unchanged"] == 0
    assert len(calls["get"]) == 1
    assert len(calls["put"]) == 2

    payloads = {
        call[0].rsplit("/", 1)[-1]: call[1]["json"]
        for call in calls["put"]
    }
    assert payloads["810001"] == {
        "regular_price": "1500.00",
        "sale_price": "1190.00",
        "date_on_sale_from": today,
        "date_on_sale_to": end,
    }
    assert payloads["810002"] == {
        "regular_price": "500.00",
        "sale_price": "",
        "date_on_sale_from": None,
        "date_on_sale_to": None,
    }
    # Basic auth carries the configured credentials
    assert calls["put"][0][1]["auth"] == ("ck_test", "cs_secret_test")

    # no changes -> no network calls at all
    calls["get"].clear()
    calls["put"].clear()
    result = service.push_prices(force=False)
    assert result["pushed"] == 0
    assert result["unchanged"] == 2
    assert calls["get"] == [] and calls["put"] == []

    # a changed regular price -> only that product is sent
    current["items"] = [dict(desired[0], regular_price="1600.00"), desired[1]]
    result = service.push_prices(force=False)
    assert result["pushed"] == 1
    assert len(calls["put"]) == 1
    assert calls["put"][0][1]["json"]["regular_price"] == "1600.00"

    # force sends every eligible product, even unchanged ones
    calls["put"].clear()
    result = service.push_prices(force=True)
    assert result["pushed"] == 2
    assert len(calls["put"]) == 2

    # the stored last-success state is visible and has no error
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM site_price_sync WHERE product_id = ?;", (p1,)).fetchone()
    conn.close()
    assert row["regular_price"] == "1600.00"
    assert row["last_error"] is None


def test_push_records_failure_without_losing_last_success(
        monkeypatch, make_product):
    _configure()
    p1 = make_product("ZZPUSH failure")
    item = {
        "product_id": p1, "name": "one", "site_product_id": 810010,
        "regular_price": "100.00", "sale_price": None,
        "sale_starts_on": None, "sale_ends_on": None,
    }
    monkeypatch.setattr(service, "_desired_rows", lambda conn: ([item], 0))
    _fake_requests(monkeypatch, put_status=200)
    assert service.push_prices(force=False)["pushed"] == 1

    # next desired differs, site update fails -> old success remains
    item2 = dict(item, regular_price="120.00")
    monkeypatch.setattr(service, "_desired_rows", lambda conn: ([item2], 0))
    _fake_requests(monkeypatch, put_status=500)
    result = service.push_prices(force=False)
    assert result["pushed"] == 0
    assert len(result["errors"]) == 1

    conn = get_db()
    row = conn.execute(
        "SELECT * FROM site_price_sync WHERE product_id = ?;", (p1,)).fetchone()
    conn.close()
    assert row["regular_price"] == "100.00"
    assert "HTTP 500" in row["last_error"]

    # the failed desired value is retried on the next run
    _fake_requests(monkeypatch, put_status=200)
    result = service.push_prices(force=False)
    assert result["pushed"] == 1
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM site_price_sync WHERE product_id = ?;", (p1,)).fetchone()
    conn.close()
    assert row["regular_price"] == "120.00"
    assert row["last_error"] is None


def test_push_requires_https_and_credentials(monkeypatch, make_product):
    p1 = make_product("ZZPUSH config")
    item = {
        "product_id": p1, "name": "one", "site_product_id": 810020,
        "regular_price": "100.00", "sale_price": None,
        "sale_starts_on": None, "sale_ends_on": None,
    }
    monkeypatch.setattr(service, "_desired_rows", lambda conn: ([item], 0))
    calls = _fake_requests(monkeypatch)

    result = service.push_prices(force=False)   # no credentials yet
    assert result["ok"] is False
    assert "not configured" in result["error"]
    assert calls["get"] == [] and calls["put"] == []

    _configure(base_url="http://shop.example")
    result = service.push_prices(force=False)
    assert result["ok"] is False
    assert "https://" in result["error"]
    assert calls["put"] == []
    assert get_site_sync_settings()["base_url"] == "http://shop.example"


def test_push_preflight_bad_credentials_fails_fast(monkeypatch, make_product):
    _configure()
    p1 = make_product("ZZPUSH preflight")
    item = {
        "product_id": p1, "name": "one", "site_product_id": 810030,
        "regular_price": "100.00", "sale_price": None,
        "sale_starts_on": None, "sale_ends_on": None,
    }
    monkeypatch.setattr(service, "_desired_rows", lambda conn: ([item], 0))
    calls = _fake_requests(monkeypatch, preflight_status=401)
    result = service.push_prices(force=False)
    assert result["ok"] is False
    assert "401" in result["error"]
    assert calls["put"] == []


def test_push_retries_transient_error(monkeypatch, make_product):
    _configure()
    p1 = make_product("ZZPUSH retry")
    item = {
        "product_id": p1, "name": "one", "site_product_id": 810040,
        "regular_price": "100.00", "sale_price": None,
        "sale_starts_on": None, "sale_ends_on": None,
    }
    monkeypatch.setattr(service, "_desired_rows", lambda conn: ([item], 0))
    sleep_calls = []
    monkeypatch.setattr(
        service.time, "sleep", lambda seconds: sleep_calls.append(seconds))
    put_calls = []

    def fake_get(url, **kwargs):
        return FakeResp(200, payload={"id": 1})

    def fake_put(url, **kwargs):
        put_calls.append(1)
        if len(put_calls) == 1:
            return FakeResp(503, payload={"message": "busy"})
        return FakeResp(200, payload={"id": 1})

    monkeypatch.setattr(service.http_requests, "get", fake_get)
    monkeypatch.setattr(service.http_requests, "put", fake_put)
    result = service.push_prices(force=False)
    assert result["pushed"] == 1
    assert len(put_calls) == 2
    assert any(seconds >= 0.5 for seconds in sleep_calls)


def test_manual_push_shares_the_scheduler_lease(monkeypatch):
    _configure()
    conn = get_db()
    try:
        conn.execute(
            "UPDATE site_price_sync_state SET lease_until = ? WHERE id = 1;",
            ("2999-01-01T00:00:00+00:00",),
        )
        conn.commit()
    finally:
        conn.close()

    called = []
    monkeypatch.setattr(
        service, "push_prices",
        lambda force=False: called.append(force) or {
            "ok": True, "error": None, "force": force, "eligible": 0,
            "pushed": 0, "unchanged": 0, "skipped": 0, "errors": [],
            "ran_at": "2026-12-15T00:00:00+00:00",
        },
    )
    result = service.push_prices_now(force=True)
    assert result["ok"] is False
    assert "already running" in result["error"]
    assert called == []

    conn = get_db()
    try:
        conn.execute(
            "UPDATE site_price_sync_state SET lease_until = NULL WHERE id = 1;")
        conn.commit()
    finally:
        conn.close()
    result = service.push_prices_now(force=True)
    assert result["ok"] is True
    assert called == [True]
    assert service.get_price_sync_state()["lease_until"] is None


def test_pull_pages_are_paced(monkeypatch):
    sleep_calls = []
    monkeypatch.setattr(
        service.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    class PullResp:
        def __init__(self, page):
            self.headers = {"X-WP-TotalPages": "2"}
            self._page = page

        def raise_for_status(self):
            return None

        def json(self):
            return [{
                "id": self._page, "status": "publish",
                "title": {"rendered": f"Product {self._page}"},
                "product_brand": [], "product_cat": [],
                "featured_media": 0, "modified": "2026-12-15T00:00:00",
                "excerpt": {"rendered": ""}, "content": {"rendered": ""},
                "acf": {},
            }]

    pages = []

    def fake_get(url, **kwargs):
        page = kwargs["params"]["page"]
        pages.append(page)
        return PullResp(page)

    monkeypatch.setattr(api_v1.http_requests, "get", fake_get)
    products = api_v1._fetch_all_site_products({
        "api_base": "https://shop.example/wp-json/wp/v2",
        "per_page": 100, "timeout": 5, "retries": 0,
    })
    assert [p["id"] for p in products] == [1, 2]
    assert pages == [1, 2]
    assert any(seconds >= 0.25 for seconds in sleep_calls)


# --------------------------------------------------------------- scheduler

def test_schedule_slots_daily_every_other_day_weekly():
    tuesday_noon = datetime(2026, 12, 15, 12, 0, tzinfo=service.LOCAL_TZ)
    daily = {
        "enabled": True, "frequency": "daily", "weekday": 0,
        "anchor_date": "2026-12-15", "times": ["18:00", "12:00"],
        "effective_from": "2026-12-01T00:00:00+00:00",
    }
    latest = service.latest_scheduled_slot(daily, tuesday_noon)
    assert latest.astimezone(service.LOCAL_TZ) == tuesday_noon
    nxt = service.next_scheduled_slot(daily, tuesday_noon)
    assert nxt.astimezone(service.LOCAL_TZ).strftime("%Y-%m-%d %H:%M") == \
        "2026-12-15 18:00"

    every_other = dict(
        daily, frequency="every_other_day", anchor_date="2026-12-15",
        times=["12:00"])
    wednesday = datetime(2026, 12, 16, 13, 0, tzinfo=service.LOCAL_TZ)
    latest = service.latest_scheduled_slot(every_other, wednesday)
    assert latest.astimezone(service.LOCAL_TZ).strftime("%Y-%m-%d %H:%M") == \
        "2026-12-15 12:00"
    nxt = service.next_scheduled_slot(every_other, wednesday)
    assert nxt.astimezone(service.LOCAL_TZ).strftime("%Y-%m-%d %H:%M") == \
        "2026-12-17 12:00"

    weekly = dict(daily, frequency="weekly", weekday=1, times=["12:00"])
    latest = service.latest_scheduled_slot(weekly, wednesday)
    assert latest.astimezone(service.LOCAL_TZ).strftime("%Y-%m-%d %H:%M") == \
        "2026-12-15 12:00"
    nxt = service.next_scheduled_slot(weekly, wednesday)
    assert nxt.astimezone(service.LOCAL_TZ).strftime("%Y-%m-%d %H:%M") == \
        "2026-12-22 12:00"


def test_scheduler_due_slots_off_and_lease(monkeypatch):
    _configure()
    _save_schedule(
        {"enabled": True, "frequency": "daily", "times": ["12:00", "18:00"]},
        effective_from="2026-12-15T09:00:00+00:00",
    )
    calls = []

    def fake_push(force):
        calls.append(force)
        return {
            "ok": True, "error": None, "force": force, "eligible": 1,
            "pushed": 0, "unchanged": 1, "skipped": 0, "errors": [],
            "ran_at": "2026-12-15T00:00:00+00:00",
        }

    monkeypatch.setattr(service, "push_prices", fake_push)
    t0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)  # 11:00 local
    # the schedule was saved at 10:00 local; yesterday's slot is not backfilled
    assert service.run_due_price_sync(now=t0) is None
    assert calls == []

    at_noon = t0 + timedelta(hours=1)   # 12:00 local, first slot
    first = service.run_due_price_sync(now=at_noon)
    assert first is not None
    assert calls == [False]
    # the same slot is not repeated a minute later
    assert service.run_due_price_sync(
        now=at_noon + timedelta(minutes=1)) is None
    assert calls == [False]

    # 18:00 local (17:00 UTC) is the second slot of the day
    at_evening = t0 + timedelta(hours=7)
    assert service.run_due_price_sync(now=at_evening) is not None
    assert calls == [False, False]
    assert service.run_due_price_sync(
        now=at_evening + timedelta(minutes=5)) is None

    state = service.get_price_sync_state()
    assert state["last_run_at"] == at_evening.isoformat(timespec="seconds")
    assert state["last_ok_at"] is not None
    assert state["lease_until"] is None
    assert state["last_summary"].startswith("pushed 0")

    # switching the schedule off stops scheduled runs
    _save_schedule(
        {"enabled": False},
        effective_from="2026-12-15T18:00:00+00:00",
    )
    assert service.run_due_price_sync(now=t0 + timedelta(days=1)) is None


def test_scheduler_requires_enabled_schedule_and_credentials(monkeypatch):
    calls = []
    monkeypatch.setattr(
        service, "push_prices",
        lambda force: calls.append(force) or {"ok": True, "errors": []},
    )
    # default schedule is off
    assert service.run_due_price_sync(
        now=datetime(2026, 12, 15, tzinfo=timezone.utc)) is None
    # enabled schedule but credentials are missing
    _save_schedule(
        {"enabled": True, "frequency": "daily", "times": ["12:00"]},
        effective_from="2026-12-01T00:00:00+00:00",
    )
    assert service.run_due_price_sync(
        now=datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)) is None
    assert calls == []


# ----------------------------------------------------------------- admin UI

def test_admin_page_has_english_key_instructions_schedule_and_button(admin_client):
    html = admin_client.get("/admin/website_sync").data.decode()
    assert "Where to find the WooCommerce REST API key" in html
    assert "WooCommerce &rarr; Settings &rarr; Advanced &rarr; REST API" in html
    assert "Permissions" in html and "Read/Write" in html
    assert "Consumer key" in html
    assert "Consumer secret" in html
    assert 'name="woo_consumer_key"' in html
    assert 'name="woo_consumer_secret"' in html
    assert "WordPress media upload" in html
    assert "Application Passwords" in html
    assert 'name="wp_username"' in html
    assert 'name="wp_app_password"' in html
    assert 'name="push_enabled"' in html
    assert 'name="push_frequency"' in html
    assert 'name="push_weekday"' in html
    assert 'name="push_anchor_date"' in html
    assert 'name="push_time_1"' in html
    assert 'name="push_time_2"' in html
    # 24-hour text inputs: no native AM/PM time picker
    assert 'type="time"' not in html
    assert 'placeholder="HH:MM (24h)"' in html
    assert 'pattern="([01][0-9]|2[0-3]):[0-5][0-9]"' in html
    assert "Daily" in html and "Every other day" in html and "Weekly" in html
    assert "Save schedule" in html
    assert "Next scheduled run" in html
    assert "Off" in html
    assert "Push prices now" in html
    assert "btn btn-primary" in html


def test_admin_saves_encrypted_credentials_masked(admin_client):
    token = csrf_token_for(admin_client)
    resp = admin_client.post(
        "/admin/website_sync/woocommerce/save",
        data={
            "_csrf_token": token,
            "woo_consumer_key": "ck_admin_test",
            "woo_consumer_secret": "cs_admin_secret_value",
        },
    )
    assert resp.status_code == 302
    conn = get_db()
    row = conn.execute(
        "SELECT value FROM global_settings WHERE key='site_sync_woo_consumer_secret';"
    ).fetchone()
    conn.close()
    assert row["value"].startswith("enc:v1:")
    assert "cs_admin_secret_value" not in row["value"]

    html = admin_client.get("/admin/website_sync").data.decode()
    assert "ck_admin_test" in html
    assert "cs_admin_secret_value" not in html
    creds = get_woocommerce_credentials()
    assert creds["consumer_secret"] == "cs_admin_secret_value"

    # leaving the secret blank keeps the stored one when the key is unchanged
    token = csrf_token_for(admin_client)
    admin_client.post(
        "/admin/website_sync/woocommerce/save",
        data={
            "_csrf_token": token,
            "woo_consumer_key": "ck_admin_test",
            "woo_consumer_secret": "",
        },
    )
    assert get_woocommerce_credentials()["consumer_secret"] == "cs_admin_secret_value"


def test_admin_saves_wordpress_app_password_encrypted_and_masked(admin_client):
    token = csrf_token_for(admin_client)
    resp = admin_client.post(
        "/admin/website_sync/wordpress/save",
        data={
            "_csrf_token": token,
            "wp_username": "siteuser",
            "wp_app_password": "abcd EFGH ijkl MNOP qrst UVWX",
        },
    )
    assert resp.status_code == 302
    conn = get_db()
    row = conn.execute(
        "SELECT value FROM global_settings "
        "WHERE key='site_sync_wp_app_password';"
    ).fetchone()
    conn.close()
    assert row["value"].startswith("enc:v1:")
    assert "abcd EFGH" not in row["value"]

    html = admin_client.get("/admin/website_sync").data.decode()
    assert "siteuser" in html
    assert "abcd EFGH" not in html
    assert get_wordpress_credentials()["app_password"] == (
        "abcd EFGH ijkl MNOP qrst UVWX")

    # leaving the password blank keeps it when the username is unchanged
    token = csrf_token_for(admin_client)
    admin_client.post(
        "/admin/website_sync/wordpress/save",
        data={
            "_csrf_token": token,
            "wp_username": "siteuser",
            "wp_app_password": "",
        },
    )
    assert get_wordpress_credentials()["app_password"] == (
        "abcd EFGH ijkl MNOP qrst UVWX")


def test_admin_clear_wordpress_credentials(admin_client):
    conn = get_db()
    try:
        save_wordpress_credentials(conn.cursor(), "siteuser", "app-password")
        conn.commit()
    finally:
        conn.close()
    token = csrf_token_for(admin_client)
    resp = admin_client.post(
        "/admin/website_sync/wordpress/clear",
        data={"_csrf_token": token},
    )
    assert resp.status_code == 302
    assert get_wordpress_credentials()["username"] is None


def test_admin_schedule_save_validation_and_off(admin_client):
    def post(**overrides):
        data = {
            "_csrf_token": csrf_token_for(admin_client),
            "push_enabled": "1",
            "push_frequency": "daily",
            "push_weekday": "0",
            "push_anchor_date": "2026-12-15",
            "push_time_1": "12:00",
            "push_time_2": "18:00",
        }
        data.update(overrides)
        return admin_client.post(
            "/admin/website_sync/schedule/save", data=data)

    assert post().status_code == 302
    schedule = get_push_schedule()
    assert schedule["enabled"] is True
    assert schedule["frequency"] == "daily"
    assert schedule["times"] == ["12:00", "18:00"]
    assert schedule["effective_from"] is not None

    # duplicate times are rejected and leave the saved schedule unchanged
    assert post(push_time_2="12:00").status_code == 302
    assert get_push_schedule()["times"] == ["12:00", "18:00"]

    # weekly with a single time
    assert post(
        push_frequency="weekly", push_weekday="2", push_time_2="",
    ).status_code == 302
    schedule = get_push_schedule()
    assert schedule["frequency"] == "weekly"
    assert schedule["weekday"] == 2
    assert schedule["times"] == ["12:00"]

    # every other day keeps its anchor date
    assert post(
        push_frequency="every_other_day",
        push_anchor_date="2026-12-20",
        push_time_2="18:00",
    ).status_code == 302
    schedule = get_push_schedule()
    assert schedule["frequency"] == "every_other_day"
    assert schedule["anchor_date"] == "2026-12-20"
    assert schedule["times"] == ["12:00", "18:00"]

    # off keeps the chosen fields for the next enable
    assert post(push_enabled="0").status_code == 302
    schedule = get_push_schedule()
    assert schedule["enabled"] is False
    assert schedule["times"] == ["12:00", "18:00"]


def test_admin_clear_credentials(admin_client):
    conn = get_db()
    try:
        save_woocommerce_credentials(conn.cursor(), "ck_x", "cs_x")
        conn.commit()
    finally:
        conn.close()
    token = csrf_token_for(admin_client)
    resp = admin_client.post(
        "/admin/website_sync/woocommerce/clear",
        data={"_csrf_token": token},
    )
    assert resp.status_code == 302
    assert get_woocommerce_credentials()["consumer_key"] is None


def test_admin_push_button_uses_force(admin_client, monkeypatch):
    import qp_crm.admin.routes.website_sync as admin_sync

    seen = {}

    def fake_push(force=False):
        seen["force"] = force
        return {
            "ok": True, "error": None, "force": force, "eligible": 1,
            "pushed": 1, "unchanged": 0, "skipped": 0, "errors": [],
            "ran_at": "2026-12-15T00:00:00+00:00",
        }

    monkeypatch.setattr(admin_sync, "run_price_push_now", fake_push)
    token = csrf_token_for(admin_client)
    resp = admin_client.post(
        "/admin/website_sync/push_prices",
        data={"_csrf_token": token},
    )
    assert resp.status_code == 302
    assert seen == {"force": True}


# --------------------------------------------------------------------- API

def _put(client, path, key, payload):
    return client.put(
        path,
        headers={"Authorization": f"Bearer {key}"},
        json=payload,
    )


def test_api_settings_credentials_are_write_only(admin_key):
    client = app.test_client()
    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "push_schedule": {
            "enabled": True,
            "frequency": "daily",
            "times": ["18:00", "12:00"],
        },
        "woo_consumer_key": "ck_api_test",
        "woo_consumer_secret": "cs_api_secret",
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["push_schedule"]["enabled"] is True
    assert data["push_schedule"]["frequency"] == "daily"
    assert data["push_schedule"]["times"] == ["12:00", "18:00"]
    assert data["push_schedule"]["effective_from"] is not None
    assert data["woo_consumer_key"] == "ck_api_test"
    assert data["woo_consumer_secret_set"] is True
    assert "woo_consumer_secret" not in data

    resp = _bearer(client, "/api/v1/sync/settings", admin_key)
    assert resp.status_code == 200
    assert "cs_api_secret" not in resp.get_data(as_text=True)
    assert resp.get_json()["data"]["woo_consumer_secret_set"] is True

    # partial credential pair is rejected, nothing changes
    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "woo_consumer_key": "",
        "woo_consumer_secret": "still-here",
    })
    assert resp.status_code == 400
    assert get_woocommerce_credentials()["consumer_key"] == "ck_api_test"

    # both blank clears the stored pair
    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "woo_consumer_key": None,
        "woo_consumer_secret": None,
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["woo_consumer_key"] == ""
    assert data["woo_consumer_secret_set"] is False

    # invalid schedule
    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "push_schedule": {"frequency": "hourly"},
    })
    assert resp.status_code == 400
    assert "push_schedule.frequency" in resp.get_json()["errors"]


def test_api_settings_wordpress_credentials_are_write_only(admin_key):
    client = app.test_client()
    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "wp_username": "siteuser",
        "wp_app_password": "abcd EFGH ijkl MNOP qrst UVWX",
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["wp_username"] == "siteuser"
    assert data["wp_app_password_set"] is True
    assert "wp_app_password" not in data

    resp = _bearer(client, "/api/v1/sync/settings", admin_key)
    assert resp.status_code == 200
    assert "abcd EFGH" not in resp.get_data(as_text=True)
    assert resp.get_json()["data"]["wp_app_password_set"] is True

    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "wp_username": "siteuser",
        "wp_app_password": "",
    })
    assert resp.status_code == 400
    assert get_wordpress_credentials()["username"] == "siteuser"

    resp = _put(client, "/api/v1/sync/settings", admin_key, {
        "wp_username": None,
        "wp_app_password": None,
    })
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["wp_username"] == ""
    assert data["wp_app_password_set"] is False


def test_api_push_and_status_endpoints(admin_key, staff_key, monkeypatch):
    client = app.test_client()
    seen = {}

    def fake_push(force=False):
        seen["force"] = force
        return {
            "ok": True, "error": None, "force": force, "eligible": 2,
            "pushed": 1, "unchanged": 1, "skipped": 0, "errors": [],
            "ran_at": "2026-12-15T00:00:00+00:00",
        }

    monkeypatch.setattr(service, "push_prices_now", fake_push)
    resp = client.post(
        "/api/v1/sync/prices/push",
        headers={"Authorization": f"Bearer {admin_key}"},
        json={"force": True},
    )
    assert resp.status_code == 200
    assert resp.get_json()["data"]["pushed"] == 1
    assert seen == {"force": True}

    resp = client.post(
        "/api/v1/sync/prices/push",
        headers={"Authorization": f"Bearer {staff_key}"},
        json={},
    )
    assert resp.status_code == 403

    resp = _bearer(client, "/api/v1/sync/prices/status", admin_key)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    for field in ("push_schedule", "next_run_at", "last_run_at", "last_ok_at",
                  "last_error", "last_summary", "woo_consumer_secret_set"):
        assert field in data
