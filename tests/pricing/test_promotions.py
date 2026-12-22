"""Date-bounded Akcija (private sale action) tests.

The action is an overlay on the regular price, not another price-history row.
It is visible in the catalogue/sale/API only while today's local date is in
[starts_on, ends_on], and editing creates a new version.
"""

from datetime import date, timedelta

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import promotion_service
from qp_crm.shared.db import get_db

PREFIX = "ZZPROMO"


def _connect():
    return get_db()


def _today():
    return promotion_service.business_today()


def _days(n):
    return (date.fromisoformat(_today()) + timedelta(days=n)).isoformat()


def _product_with_price(suffix, final_price=100.0, cost=70.0):
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO products (name, brand, category, item_type, "
            "tracking_regime) VALUES (?, 'TestBrand', 'TestCat', 'deo', 'qty');",
            (f"{PREFIX} {suffix}",),
        )
        pid = conn.execute(
            "SELECT id FROM products WHERE name = ?;", (f"{PREFIX} {suffix}",)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price, cost_total, "
            "final_price) VALUES (?, ?, ?, ?, ?);",
            (pid, _days(-1), final_price, cost, final_price),
        )
        conn.commit()
        return pid
    finally:
        conn.close()


def _add_price(product_id, date_str, final_price, cost=None):
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO prices (product_id, date, base_price, cost_total, "
            "final_price) VALUES (?, ?, ?, ?, ?);",
            (product_id, date_str, final_price,
             cost if cost is not None else final_price, final_price),
        )
        conn.commit()
    finally:
        conn.close()


def _price_form(date_str, final_price):
    return {
        "date": date_str,
        "base_price": str(final_price),
        "extras": "0",
        "import_percent": "0",
        "margin_percent": "0",
        "warranty_percent": "0",
        "service_percent": "0",
        "domestic_transport": "0",
        "instalation": "0",
        "traning": "0",
        "other": "0",
        "final_price": str(final_price),
    }


def _open_action(pid):
    conn = _connect()
    try:
        return conn.execute(
            "SELECT * FROM product_promotions WHERE product_id = ? "
            "AND canceled_at IS NULL AND superseded_by IS NULL "
            "ORDER BY id DESC LIMIT 1;", (pid,)
        ).fetchone()
    finally:
        conn.close()


def _all_actions(pid):
    conn = _connect()
    try:
        return conn.execute(
            "SELECT * FROM product_promotions WHERE product_id = ? ORDER BY id;",
            (pid,),
        ).fetchall()
    finally:
        conn.close()


@pytest.fixture()
def client():
    return login_client(app.test_client(), "pricing")


def _create(client, pid, sale=80.0, starts=None, ends=None):
    return client.post(
        f"/pricing/products/{pid}/promotions/new",
        data={
            "_csrf_token": csrf_token_for(client),
            "name": "Test akcija",
            "sale_price": str(sale),
            "starts_on": starts or _today(),
            "ends_on": ends or _days(10),
        },
    )


def test_create_action_shows_in_catalogue_sale_and_api(client):
    pid = _product_with_price("catalogue", final_price=100.0, cost=70.0)
    resp = _create(client, pid, sale=80.0)
    assert resp.status_code == 302

    row = _open_action(pid)
    assert row["sale_price"] == pytest.approx(80.0)
    assert row["discount_percent"] == pytest.approx(0.20)
    assert row["regular_price"] == pytest.approx(100.0)
    assert row["profit_discount"] == pytest.approx(10.0)

    history = client.get(f"/pricing/products/{pid}/prices").data.decode()
    assert "Istorija akcija" in history
    assert "Aktivna" in history
    assert "Akcija" in history

    html = client.get(
        "/pricing/products?search=" + f"{PREFIX}+catalogue".replace(" ", "+")
    ).data.decode()
    assert "Akcija" in html
    assert _days(10) in html
    assert f"{PREFIX} catalogue" in html

    api = client.get("/api/v1/products?search=ZZPROMO%20catalogue").get_json()
    assert api["data"][0]["current_discount_price"] == pytest.approx(80.0)
    assert api["data"][0]["promotion_ends_on"] == _days(10)

    sale = client.get("/sale/pricelist?search=ZZPROMO%20catalogue").data.decode()
    assert _days(10) in sale
    assert "Akcijska cena" in sale


def test_one_open_action_is_enforced(client):
    pid = _product_with_price("single", final_price=100.0)
    assert _create(client, pid, sale=80.0).status_code == 302
    assert _create(client, pid, sale=70.0).status_code == 302
    assert len(_all_actions(pid)) == 1


def test_edit_creates_new_version_and_keeps_history(client):
    pid = _product_with_price("versioned", final_price=100.0)
    _create(client, pid, sale=80.0)
    old = _open_action(pid)
    resp = client.post(
        f"/pricing/products/{pid}/promotions/{old['id']}/edit",
        data={
            "_csrf_token": csrf_token_for(client),
            "name": "Test akcija",
            "sale_price": "75",
            "starts_on": _today(),
            "ends_on": _days(8),
        },
    )
    assert resp.status_code == 302
    rows = _all_actions(pid)
    assert len(rows) == 2
    old_now = rows[0]
    new_now = rows[1]
    assert old_now["superseded_by"] == new_now["id"]
    assert new_now["sale_price"] == pytest.approx(75.0)
    assert new_now["discount_percent"] == pytest.approx(0.25)

    history = client.get(f"/pricing/products/{pid}/prices").data.decode()
    assert "Zamenjena" in history
    assert "Aktivna" in history


def test_scheduled_action_is_not_current_yet(client):
    pid = _product_with_price("scheduled", final_price=100.0)
    starts = _days(1)
    ends = _days(5)
    assert _create(client, pid, sale=80.0, starts=starts, ends=ends).status_code == 302
    history = client.get(f"/pricing/products/{pid}/prices").data.decode()
    assert "Zakazana" in history
    list_html = client.get(
        "/pricing/products?search=ZZPROMO+scheduled").data.decode()
    assert "Zakazana" in list_html
    assert "Sa akcijom" in list_html

    api = client.get("/api/v1/products?search=ZZPROMO%20scheduled").get_json()
    assert api["data"][0]["current_discount_price"] is None


def test_scheduled_action_uses_regular_price_at_its_start(client):
    pid = _product_with_price("start-price", final_price=100.0, cost=70.0)
    _add_price(pid, _days(2), final_price=120.0, cost=80.0)

    resp = _create(client, pid, sale=110.0, starts=_days(3), ends=_days(10))
    assert resp.status_code == 302

    row = _open_action(pid)
    assert row["regular_price"] == pytest.approx(120.0)
    assert row["cost_total"] == pytest.approx(80.0)
    assert row["profit_discount"] == pytest.approx(30.0)
    assert row["discount_percent"] == pytest.approx(1 - 110.0 / 120.0)

    form = client.get(
        f"/pricing/products/{pid}/promotions/{row['id']}/edit"
    ).data.decode()
    assert "120,00" in form


def test_scheduled_action_rejects_future_price_below_sale(client):
    pid = _product_with_price("future-low", final_price=150.0, cost=100.0)
    _add_price(pid, _days(2), final_price=100.0, cost=70.0)

    resp = _create(client, pid, sale=110.0, starts=_days(3), ends=_days(10))
    assert resp.status_code == 200
    assert "redovne cene" in resp.data.decode()
    assert _open_action(pid) is None


def test_scheduled_action_rejects_later_price_below_sale_inside_window(client):
    pid = _product_with_price("window-low", final_price=150.0, cost=100.0)
    _add_price(pid, _days(5), final_price=100.0, cost=70.0)

    resp = _create(client, pid, sale=110.0, starts=_days(2), ends=_days(10))
    assert resp.status_code == 200
    assert "Na dan" in resp.data.decode()
    assert _open_action(pid) is None


def test_future_price_below_scheduled_action_is_blocked(client):
    pid = _product_with_price("guard", final_price=100.0, cost=70.0)
    assert _create(
        client, pid, sale=80.0, starts=_days(3), ends=_days(10)
    ).status_code == 302
    old = _open_action(pid)

    data = _price_form(_days(2), 70)
    data["_csrf_token"] = csrf_token_for(client)
    resp = client.post(
        f"/pricing/products/{pid}/prices/new",
        data=data,
        follow_redirects=True,
    )
    assert "Cena nije sačuvana" in resp.data.decode()
    row = _open_action(pid)
    assert row["id"] == old["id"]
    assert row["canceled_at"] is None

    conn = _connect()
    try:
        assert conn.execute(
            "SELECT 1 FROM prices WHERE product_id = ? AND date = ? "
            "AND final_price = 70;", (pid, _days(2))
        ).fetchone() is None
    finally:
        conn.close()


def test_future_price_above_scheduled_action_refreshes_snapshot(client):
    pid = _product_with_price("snapshot", final_price=100.0, cost=70.0)
    assert _create(
        client, pid, sale=80.0, starts=_days(3), ends=_days(10)
    ).status_code == 302
    assert _open_action(pid)["regular_price"] == pytest.approx(100.0)

    data = _price_form(_days(2), 120)
    data["_csrf_token"] = csrf_token_for(client)
    resp = client.post(
        f"/pricing/products/{pid}/prices/new",
        data=data,
    )
    assert resp.status_code == 302

    row = _open_action(pid)
    assert row["regular_price"] == pytest.approx(120.0)
    assert row["cost_total"] == pytest.approx(120.0)
    assert row["profit_discount"] == pytest.approx(-40.0)


def test_future_price_deletion_below_scheduled_action_is_blocked(client):
    pid = _product_with_price("delete-guard", final_price=100.0, cost=70.0)
    _add_price(pid, _days(2), final_price=120.0, cost=80.0)
    assert _create(
        client, pid, sale=110.0, starts=_days(3), ends=_days(10)
    ).status_code == 302

    conn = _connect()
    try:
        price_id = conn.execute(
            "SELECT id FROM prices WHERE product_id = ? AND date = ?;",
            (pid, _days(2)),
        ).fetchone()[0]
    finally:
        conn.close()

    resp = client.post(
        f"/pricing/products/{pid}/prices/{price_id}/delete",
        data={"_csrf_token": csrf_token_for(client)},
        follow_redirects=True,
    )
    assert "Cena nije obrisana" in resp.data.decode()
    assert _open_action(pid)["canceled_at"] is None

    conn = _connect()
    try:
        assert conn.execute(
            "SELECT 1 FROM prices WHERE id = ?;", (price_id,)
        ).fetchone() is not None
    finally:
        conn.close()


def test_current_price_drop_does_not_cancel_scheduled_action_when_start_price_is_higher(client):
    pid = _product_with_price("current-drop", final_price=100.0, cost=70.0)
    _add_price(pid, _days(2), final_price=90.0, cost=70.0)
    assert _create(
        client, pid, sale=80.0, starts=_days(3), ends=_days(10)
    ).status_code == 302

    data = _price_form(_today(), 70)
    data["_csrf_token"] = csrf_token_for(client)
    resp = client.post(
        f"/pricing/products/{pid}/prices/new", data=data)
    assert resp.status_code == 302

    row = _open_action(pid)
    assert row["canceled_at"] is None
    assert row["regular_price"] == pytest.approx(90.0)


def test_scheduled_snapshot_refreshes_from_current_price_schedule_on_view(client):
    pid = _product_with_price("refresh-view", final_price=100.0, cost=70.0)
    assert _create(
        client, pid, sale=80.0, starts=_days(3), ends=_days(10)
    ).status_code == 302
    assert _open_action(pid)["regular_price"] == pytest.approx(100.0)

    # Simulate a legacy row / direct schedule change before the action starts.
    _add_price(pid, _days(2), final_price=120.0, cost=80.0)
    client.get(f"/pricing/products/{pid}/prices")

    row = _open_action(pid)
    assert row["regular_price"] == pytest.approx(120.0)
    assert row["cost_total"] == pytest.approx(80.0)
    assert row["profit_discount"] == pytest.approx(0.0)


def test_lower_new_regular_price_stops_action_but_keeps_history(client):
    pid = _product_with_price("autocancel", final_price=100.0, cost=70.0)
    _create(client, pid, sale=80.0)
    old = _open_action(pid)
    resp = client.post(
        f"/pricing/products/{pid}/prices/new",
        data={
            "_csrf_token": csrf_token_for(client),
            "date": _today(),
            "base_price": "70",
            "extras": "0",
            "import_percent": "0",
            "margin_percent": "0",
            "warranty_percent": "0",
            "service_percent": "0",
            "domestic_transport": "0",
            "instalation": "0",
            "traning": "0",
            "other": "0",
            "final_price": "70",
        },
    )
    assert resp.status_code == 302
    stopped = _all_actions(pid)[0]
    assert stopped["id"] == old["id"]
    assert stopped["canceled_at"] is not None
    assert "nova redovna cena" in (stopped["cancel_note"] or "").lower()
    history = client.get(f"/pricing/products/{pid}/prices").data.decode()
    assert "Prekinuta" in history


def test_higher_new_regular_price_keeps_action(client):
    pid = _product_with_price("keep", final_price=100.0, cost=70.0)
    _create(client, pid, sale=80.0)
    client.post(
        f"/pricing/products/{pid}/prices/new",
        data={
            "_csrf_token": csrf_token_for(client),
            "date": _today(),
            "base_price": "120",
            "extras": "0",
            "import_percent": "0",
            "margin_percent": "0",
            "warranty_percent": "0",
            "service_percent": "0",
            "domestic_transport": "0",
            "instalation": "0",
            "traning": "0",
            "other": "0",
            "final_price": "120",
        },
    )
    row = _open_action(pid)
    assert row is not None
    assert row["canceled_at"] is None
    assert row["sale_price"] == pytest.approx(80.0)

    history = promotion_service.promotions_for_product(pid)
    active = next(p for p in history if p["status"] == "active")
    # snapshot stays as entered; live profit follows the new cost
    assert active["profit_discount"] == pytest.approx(10.0)
    assert active["live_profit"] == pytest.approx(-40.0)


def test_price_form_has_no_old_discount_inputs(client):
    pid = _product_with_price("old-form", final_price=100.0)
    html = client.get(f"/pricing/products/{pid}/prices/new").data.decode()
    assert 'name="discount_percent"' not in html
    assert 'name="discount_price"' not in html
    assert "Discounted Price" not in html


def test_promotion_form_explains_start_price_and_profit(client):
    pid = _product_with_price("form-copy", final_price=100.0, cost=70.0)
    html = client.get(
        f"/pricing/products/{pid}/promotions/new").data.decode()

    assert 'class="promotion-figures"' in html
    assert "1. Cena na početku akcije" in html
    assert "Redovna cena" in html
    assert "Zarada" in html
    assert "30,00" in html
    assert "redovna cena − trošak" in html
    assert "2. Uslovi akcije" in html
    assert "3. Akcijska cena" in html
    assert "Zarada po akcijskoj ceni" in html
    assert "Marža po akcijskoj ceni" in html
    assert (
        "Zarada = akcijska cena − trošak · "
        "Marža = zarada ÷ akcijska cena"
    ) in html
    assert "formatPromotionAmount" in html


def test_app_has_promotions_table_and_no_legacy_price_discounts():
    conn = _connect()
    try:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='product_promotions';"
        ).fetchone() is not None
        # Boot migration clears legacy price discount fields.
        assert conn.execute(
            "SELECT COUNT(*) FROM prices WHERE discount_price IS NOT NULL "
            "OR discount_percent IS NOT NULL OR profit_discount IS NOT NULL;"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_with_action_filter_keeps_only_products_that_have_an_action(client):
    with_action = _product_with_price("filter with", final_price=100.0)
    without_action = _product_with_price("filter without", final_price=100.0)
    assert _create(
        client, with_action, sale=80.0, starts=_days(1), ends=_days(5)
    ).status_code == 302

    html = client.get(
        "/pricing/products?search=ZZPROMO+filter&with_action=1").data.decode()
    assert f"{PREFIX} filter with" in html
    assert f"{PREFIX} filter without" not in html
    # checkbox is the first choice inside the "Ostalo" row
    assert html.index('name="with_action"') < html.index('name="no_cost"')
    assert html.index('name="with_action"') < html.index('name="show_inactive"')
    # the unfiltered list still contains both
    all_html = client.get(
        "/pricing/products?search=ZZPROMO+filter&with_action_filter=1").data.decode()
    assert f"{PREFIX} filter with" in all_html
    assert f"{PREFIX} filter without" in all_html


def test_promotion_rejects_non_finite_sale_price():
    """A float('nan') would bypass <=0 / >=regular and hit a NOT NULL 500."""
    pid = _product_with_price("nan")
    ok, message = promotion_service.save_promotion(
        pid, "nan", _days(0), _days(5), name="NaN")
    assert ok is False
    assert "konačan broj" in message
