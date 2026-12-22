"""Regular-price formula, server-side preview and below-cost protection.

The formula lives in qp_crm/services/pricing_service.py::calculate_price.
These tests pin the business rules:

    base_total       = (base_price + extras) * (1 + import%)
    cost_total       = base_total * (1 + warranty% + service%)
                       + domestic_transport + instalation + traning + other
    calculated_price = base_total * (1 + margin%) + domestic_transport
    final_price      = rounded calculated_price (unless manually overridden)
    profit_final     = final_price - cost_total

Import is on the purchase price plus extras; margin is on the base total;
domestic transport is charged on top of the margin; the remaining cost
percentages/amounts are paid out of the margin.
"""

from datetime import date

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.services import price_settings_service
from qp_crm.services import pricing_service
from qp_crm.shared.db import get_db


PREFIX = "ZZPRICINGFORMULA"


@pytest.fixture(scope="module", autouse=True)
def _db(temp_db):
    yield


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def _coefficients(**overrides):
    values = {
        "import_percent": 0.10,
        "warranty_percent": 0.05,
        "service_percent": 0.03,
        "margin_percent": 0.30,
        "domestic_transport": 50.0,
        "instalation": 20.0,
        "traning": 10.0,
        "other": 5.0,
    }
    values.update(overrides)
    return values


def _add_product(suffix, brand=PREFIX, category=PREFIX, price=None):
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES (?, ?, ?, 'proizvod');",
            (f"{PREFIX} {suffix}", brand, category),
        )
        product_id = cur.lastrowid
        if price is not None:
            row = {
                "base_price": 1000.0,
                "extras": 0.0,
                "import_percent": 0.0,
                "margin_percent": 0.4,
                "warranty_percent": 0.0,
                "service_percent": 0.0,
                "domestic_transport": 0.0,
                "instalation": 0.0,
                "traning": 0.0,
                "other": 0.0,
            }
            row.update(price)
            conn.execute(
                "INSERT INTO prices (product_id, date, base_price, extras, "
                "import_percent, margin_percent, warranty_percent, "
                "service_percent, domestic_transport, instalation, traning, "
                "other) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                (
                    product_id, date.today().isoformat(),
                    row["base_price"], row["extras"],
                    row["import_percent"], row["margin_percent"],
                    row["warranty_percent"], row["service_percent"],
                    row["domestic_transport"], row["instalation"],
                    row["traning"], row["other"],
                ),
            )
        conn.commit()
        return product_id
    finally:
        conn.close()


def _drop_product(product_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM prices WHERE product_id = ?;", (product_id,))
        conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


def _price_count(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM prices WHERE product_id = ?;",
            (product_id,),
        ).fetchone()["n"]
    finally:
        conn.close()


def _latest_price(product_id):
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM prices WHERE product_id = ? "
            "ORDER BY date DESC, id DESC LIMIT 1;",
            (product_id,),
        ).fetchone()
    finally:
        conn.close()


def _new_price_form(**overrides):
    data = {
        "date": price_settings_service.business_today().isoformat(),
        "base_price": "1000",
        "extras": "100",
        "import_percent": "10",
        "margin_percent": "30",
        "warranty_percent": "5",
        "service_percent": "3",
        "domestic_transport": "50",
        "instalation": "20",
        "traning": "10",
        "other": "5",
        "final_price": "",
    }
    data.update(overrides)
    return data


def test_formula_uses_import_on_base_plus_extras_and_margin_on_base_total():
    result = pricing_service.calculate_price(
        1000.0, 100.0, _coefficients(), rounding_fn=lambda value: value)

    assert result["base_total"] == pytest.approx(1210.0)
    assert result["cost_total"] == pytest.approx(1391.8)
    assert result["calculated_price"] == pytest.approx(1623.0)
    assert result["final_price"] == pytest.approx(1623.0)
    assert result["profit_final"] == pytest.approx(231.2)
    assert result["has_loss"] is False


def test_import_is_charged_on_extras_too():
    with_extras = pricing_service.calculate_price(
        1000.0, 100.0, _coefficients(), rounding_fn=lambda value: value)
    without_extras = pricing_service.calculate_price(
        1000.0, 0.0, _coefficients(), rounding_fn=lambda value: value)

    assert with_extras["base_total"] == pytest.approx(1210.0)
    assert without_extras["base_total"] == pytest.approx(1100.0)


def test_manual_final_price_overrides_rounding_and_changes_profit():
    result = pricing_service.calculate_price(
        1000.0, 100.0, _coefficients(), final_price=1500.0,
        rounding_fn=lambda value: 9999.0)

    assert result["auto_final_price"] == pytest.approx(9999.0)
    assert result["final_price"] == pytest.approx(1500.0)
    assert result["profit_final"] == pytest.approx(108.2)


def test_rounding_function_receives_the_calculated_price():
    seen = []

    def fake_rounding(value):
        seen.append(value)
        return 1600.0

    result = pricing_service.calculate_price(
        1000.0, 100.0, _coefficients(), rounding_fn=fake_rounding)

    assert seen == [1623.0]
    assert result["final_price"] == pytest.approx(1600.0)
    assert result["profit_final"] == pytest.approx(208.2)


def test_below_cost_is_flagged_with_the_loss_amount():
    result = pricing_service.calculate_price(
        1000.0, 0.0,
        _coefficients(
            import_percent=0.0, warranty_percent=0.10,
            service_percent=0.10, margin_percent=0.15,
            domestic_transport=100.0, instalation=0.0,
            traning=0.0, other=0.0),
        rounding_fn=lambda value: value,
    )

    assert result["cost_total"] == pytest.approx(1300.0)
    assert result["final_price"] == pytest.approx(1250.0)
    assert result["profit_final"] == pytest.approx(-50.0)
    assert result["has_loss"] is True
    assert result["loss_amount"] == pytest.approx(50.0)


def test_domestic_transport_is_charged_without_reducing_profit():
    result = pricing_service.calculate_price(
        1000.0, 0.0, {
            "import_percent": 0.0,
            "warranty_percent": 0.0,
            "service_percent": 0.0,
            "margin_percent": 0.0,
            "domestic_transport": 100.0,
            "instalation": 0.0,
            "traning": 0.0,
            "other": 0.0,
        },
        rounding_fn=lambda value: value,
    )

    assert result["cost_total"] == pytest.approx(1100.0)
    assert result["calculated_price"] == pytest.approx(1100.0)
    assert result["final_price"] == pytest.approx(1100.0)
    assert result["profit_final"] == pytest.approx(0.0)
    assert result["has_loss"] is False


def test_zero_or_negative_manual_final_falls_back_to_calculated():
    for value in (None, 0.0, -1.0):
        result = pricing_service.calculate_price(
            1000.0, 0.0, _coefficients(), final_price=value,
            rounding_fn=lambda calc: calc)
        assert result["final_price"] == pytest.approx(
            result["calculated_price"])


def test_new_price_route_stores_the_new_formula(client):
    product_id = _add_product("route")
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={"_csrf_token": csrf_token_for(client),
                  **_new_price_form()},
        )
        assert resp.status_code == 302
        row = _latest_price(product_id)
        assert row is not None
        assert row["base_total"] == pytest.approx(1210.0)
        assert row["cost_total"] == pytest.approx(1391.8)
        assert row["calculated_price"] == pytest.approx(1623.0)
        assert row["final_price"] == pytest.approx(1700.0)
        assert row["profit_final"] == pytest.approx(308.2)
    finally:
        _drop_product(product_id)


def test_new_price_route_blocks_selling_below_cost(client):
    product_id = _add_product("lossblock")
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={
                "_csrf_token": csrf_token_for(client),
                **_new_price_form(
                    import_percent="0", margin_percent="0",
                    warranty_percent="20", service_percent="20",
                    domestic_transport="0", instalation="0",
                    traning="0", other="0",
                ),
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert "ispod troška" in resp.data.decode()
        assert _price_count(product_id) == 0
    finally:
        _drop_product(product_id)


@pytest.mark.parametrize("field,label", [
    ("base_price", "Cena"),
    ("extras", "Dodaci"),
    ("domestic_transport", "Domaći transport"),
    ("other", "Ostalo"),
])
def test_new_price_rejects_negative_amounts(client, field, label):
    product_id = _add_product(f"negative-{field}")
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={
                "_csrf_token": csrf_token_for(client),
                **_new_price_form(**{field: "-1"}),
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert f"Polje „{label}“ ne sme biti negativno." in resp.data.decode()
        assert _price_count(product_id) == 0
    finally:
        _drop_product(product_id)


def test_new_price_auto_mode_ignores_a_stale_prefilled_final_price(client):
    """A cost change switches the form to automatic mode synchronously.

    The old final_price may still be visible if the debounced preview has
    not answered yet; the save must nevertheless recompute it.
    """
    product_id = _add_product("automode")
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={
                "_csrf_token": csrf_token_for(client),
                **_new_price_form(
                    final_price="9999", final_price_mode="auto"),
            },
        )
        assert resp.status_code == 302
        row = _latest_price(product_id)
        assert row["final_price"] == pytest.approx(1700.0)
        assert row["profit_final"] == pytest.approx(308.2)
    finally:
        _drop_product(product_id)


def test_quick_update_rejects_negative_and_non_finite_amounts(client):
    product_id = _add_product(
        "quickinvalid", price={"base_price": 1000.0, "margin_percent": 0.4})
    try:
        for payload in (
            {"base_price": "-1", "extras": "0"},
            {"base_price": "1000", "extras": "-5"},
            {"base_price": "nan", "extras": "0"},
            {"base_price": "1000", "extras": "inf"},
        ):
            resp = client.post(
                f"/pricing/products/{product_id}/quick_update_save",
                data={"_csrf_token": csrf_token_for(client), **payload},
                follow_redirects=True,
            )
            assert resp.status_code == 200
            assert "ne sme biti negativno" in resp.data.decode() or \
                "konačan broj" in resp.data.decode()
        assert _price_count(product_id) == 1
    finally:
        _drop_product(product_id)


def test_margin_above_100_percent_is_accepted(client):
    product_id = _add_product("highmargin")
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/prices/new",
            data={
                "_csrf_token": csrf_token_for(client),
                **_new_price_form(
                    import_percent="0", extras="0",
                    warranty_percent="80", service_percent="80",
                    margin_percent="170", domestic_transport="0",
                    instalation="0", traning="0", other="0",
                ),
            },
        )
        assert resp.status_code == 302
        row = _latest_price(product_id)
        assert row is not None
        assert row["margin_percent"] == pytest.approx(1.70)
        assert row["profit_final"] == pytest.approx(100.0)
    finally:
        _drop_product(product_id)


def test_preview_endpoint_returns_the_same_formula(client):
    data = {
        "_csrf_token": csrf_token_for(client),
        **_new_price_form(final_price=""),
        "auto_final": "1",
    }
    resp = client.post("/pricing/price-preview", data=data)
    assert resp.status_code == 200
    preview = resp.get_json()
    assert preview["base_total"] == pytest.approx(1210.0)
    assert preview["cost_total"] == pytest.approx(1391.8)
    assert preview["calculated_price"] == pytest.approx(1623.0)
    assert preview["auto_final_price"] == pytest.approx(1700.0)
    assert preview["final_price"] == pytest.approx(1700.0)
    assert preview["profit_final"] == pytest.approx(308.2)
    assert preview["has_loss"] is False

    data["auto_final"] = "0"
    data["final_price"] = "1500"
    resp = client.post("/pricing/price-preview", data=data)
    preview = resp.get_json()
    assert preview["final_price"] == pytest.approx(1500.0)
    assert preview["profit_final"] == pytest.approx(108.2)


def test_preview_endpoint_reports_a_loss(client):
    data = {
        "_csrf_token": csrf_token_for(client),
        **_new_price_form(
            import_percent="0", extras="0", margin_percent="0",
            warranty_percent="20", service_percent="20",
            domestic_transport="0", instalation="0",
            traning="0", other="0", final_price=""),
        "auto_final": "1",
    }
    resp = client.post("/pricing/price-preview", data=data)
    preview = resp.get_json()
    assert preview["has_loss"] is True
    assert preview["loss_amount"] == pytest.approx(1400.0 - 1000.0)


def test_price_form_uses_server_preview_and_shows_loss_warning(client):
    product_id = _add_product("form")
    try:
        html = client.get(
            f"/pricing/products/{product_id}/prices/new").data.decode()
        assert "price-loss-warning" in html
        assert "PRICE_PREVIEW_URL" in html
        assert 'max="10000"' in html
        assert "1. Nabavna cena" in html
        assert "2. Troškovi" in html
        assert "3. Prodajna cena" in html
        assert "price-save-bar" in html
        assert "final_price_state" in html
        assert "summary_final_price" not in html
        # Required stars come from the shared field-titles script only.
        assert "price-required" not in html
        assert "syncPriceRequiredStates" in html
        # The old JS copy of the formula / rounding must be gone.
        assert "baseTotal * (1 + importPercent" not in html
        assert "applyRounding" not in html
    finally:
        _drop_product(product_id)


def test_quick_update_uses_the_new_formula(client):
    product_id = _add_product("quick", price={"margin_percent": 0.5})
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/quick_update_save",
            data={
                "_csrf_token": csrf_token_for(client),
                "base_price": "1000",
                "extras": "0",
            },
        )
        assert resp.status_code == 302
        row = _latest_price(product_id)
        assert row["final_price"] == pytest.approx(1500.0)
        assert row["profit_final"] == pytest.approx(500.0)
        assert _price_count(product_id) == 2
    finally:
        _drop_product(product_id)


def test_quick_update_skips_a_loss(client):
    product_id = _add_product(
        "quickloss",
        price={"margin_percent": 0.0, "warranty_percent": 0.2,
               "service_percent": 0.2},
    )
    try:
        resp = client.post(
            f"/pricing/products/{product_id}/quick_update_save",
            data={
                "_csrf_token": csrf_token_for(client),
                "base_price": "1000",
                "extras": "0",
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert "ispod troška" in resp.data.decode()
        assert _price_count(product_id) == 1
    finally:
        _drop_product(product_id)


def test_bulk_update_skips_a_loss_and_preview_reports_it(client):
    brand = f"{PREFIX} LOSSBRAND"
    product_id = _add_product(
        "bulkloss", brand=brand,
        price={"margin_percent": 0.0, "warranty_percent": 1.0,
               "service_percent": 1.0},
    )
    try:
        preview = client.get(
            "/pricing/products/quick_update_bulk",
            query_string={"brand": brand, "percent": "10"},
        )
        assert preview.status_code == 200
        html = preview.data.decode()
        assert f"{PREFIX} bulkloss" in html
        assert "below cost" in html
        assert _price_count(product_id) == 1

        resp = client.post(
            "/pricing/products/quick_update_bulk_apply",
            data={
                "_csrf_token": csrf_token_for(client),
                "brand": brand,
                "percent": "10",
            },
        )
        assert resp.status_code == 302
        assert "bulk_skipped=1" in resp.headers["Location"]
        assert _price_count(product_id) == 1
    finally:
        _drop_product(product_id)
