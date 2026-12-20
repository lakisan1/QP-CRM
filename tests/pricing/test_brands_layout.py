"""Brands page layout: add/edit form above the table, sticky."""

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.auth import get_db


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_brand_form_is_above_table_and_sticky(client):
    html = client.get("/pricing/brands").data.decode()

    assert 'class="brand-form-sticky"' in html
    assert 'class="brand-form-inline"' in html
    assert 'class="split-layout"' not in html

    form_pos = html.index('id="brand_name"')
    table_pos = html.index('id="brandTable"')
    assert form_pos < table_pos


def test_brand_form_stacks_name_then_pricing_then_about(client):
    html = client.get("/pricing/brands").data.decode()
    form_start = html.index('<form method="post" class="brand-form-inline">')
    form_end = html.index("</form>", form_start)
    form = html[form_start:form_end]
    order = [
        'id="brand_name"',
        'id="brand_import_percent"',
        'id="brand_warranty_percent"',
        'id="brand_service_percent"',
        'id="brand_margin_percent"',
        'id="brand_about"',
    ]
    positions = [form.index(field) for field in order]
    assert positions == sorted(positions)
    assert "Ova četiri procenta" not in html


def test_brand_name_is_not_a_link_and_edit_button_is_in_action(client):
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO brands (name, about) "
            "VALUES ('ZZEDITBRAND', 'Opis za edit');")
        conn.commit()
    finally:
        conn.close()
    try:
        html = client.get("/pricing/brands").data.decode()
        assert "brand-link" not in html
        assert 'class="btn btn-secondary btn-sm brand-edit-btn"' in html
        assert 'data-name="ZZEDITBRAND"' in html
        assert 'data-about="Opis za edit"' in html
        assert "<td>ZZEDITBRAND</td>" in html
        assert "O proizvođaču" in html
        assert 'name="about"' in html
        assert 'id="brand_about"' in html
        assert "Opis za edit" in html
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM brands WHERE name = 'ZZEDITBRAND';")
            conn.commit()
        finally:
            conn.close()


def test_brand_about_is_saved_via_admin_and_exposed_via_api(client):
    name = "ZZABOUTBRAND"
    api_name = "ZZABOUTAPI"
    try:
        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/brands",
            data={
                "_csrf_token": token,
                "name": name,
                "old_name": "",
                "about": "Prvi opis proizvođača",
            },
        )
        assert resp.status_code == 200
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT about FROM brands WHERE name = ?;", (name,)).fetchone()
        finally:
            conn.close()
        assert row["about"] == "Prvi opis proizvođača"

        resp = client.get(f"/api/v1/brands/{name}")
        assert resp.status_code == 200
        assert resp.get_json()["data"] == {
            "name": name, "about": "Prvi opis proizvođača"}

        resp = client.get("/api/v1/brands?with_about=1")
        assert resp.status_code == 200
        items = {item["name"]: item["about"] for item in resp.get_json()["data"]}
        assert items[name] == "Prvi opis proizvođača"

        resp = client.put(
            f"/api/v1/brands/{name}",
            json={"about": "Drugi opis"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["data"]["about"] == "Drugi opis"
        html = client.get("/pricing/brands").data.decode()
        assert 'data-about="Drugi opis"' in html

        resp = client.put(f"/api/v1/brands/{name}", json={"about": ""})
        assert resp.status_code == 200
        assert resp.get_json()["data"]["about"] == ""

        resp = client.post(
            "/api/v1/brands",
            json={"name": api_name, "about": "API opis"},
        )
        assert resp.status_code == 201
        resp = client.get(f"/api/v1/brands/{api_name}")
        assert resp.get_json()["data"]["about"] == "API opis"
    finally:
        conn = get_db()
        try:
            conn.execute(
                "DELETE FROM brands WHERE name IN (?, ?);", (name, api_name))
            conn.commit()
        finally:
            conn.close()


def test_openapi_exposes_brand_about():
    spec = app.test_client().get("/api/v1/openapi.json").get_json()
    create = spec["paths"]["/api/v1/brands"]["post"]["requestBody"]["content"][
        "application/json"]["schema"]["properties"]
    assert "about" in create
    detail = spec["paths"]["/api/v1/brands/{brand_name}"]
    assert "get" in detail and "put" in detail
    update = detail["put"]["requestBody"]["content"]["application/json"][
        "schema"]["properties"]
    assert "about" in update


def test_brand_name_field_shows_suggestions_and_clearly_enters_edit(client):
    html = client.get("/pricing/brands").data.decode()
    assert 'id="brand_name"' in html
    assert "js/name_suggest.js" in html
    assert "attachNameSuggestions(nameInput, brandNames" in html
    assert "attachNameSuggestions(searchInput" not in html
    # Picking a suggestion triggers the same Edit button handler.
    assert "button.click();" in html
    # The form heading switches from Add to Edit in edit mode.
    assert 'id="brandFormTitle"' in html
    assert "Edit brand: " in html

    # The old separate search field is gone; Brand name filters the table.
    assert 'id="brandSearch"' not in html
    assert 'input = document.getElementById("brand_name");' in html
    assert 'addEventListener("input", filterBrands)' in html

    # Add mode: green "Save brand"; edit mode: blue "Save Edit".
    assert 'class="btn btn-success" id="saveBrandBtn"' in html
    assert "Save Edit" in html
    assert 'saveBtn.classList.add("btn-primary")' in html

    js = client.get("/static/js/name_suggest.js")
    assert js.status_code == 200
    assert "attachNameSuggestions" in js.data.decode()


def test_brand_edit_button_carries_all_current_values(client):
    name = "ZZEDITVALUES"
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO brands "
            "(name, about, import_percent, warranty_percent, service_percent, margin_percent) "
            "VALUES (?, 'Trenutni opis', 0.2, 0.05, 0.1, 0.45);",
            (name,),
        )
        conn.commit()
    finally:
        conn.close()
    try:
        html = client.get("/pricing/brands").data.decode()
        assert f'data-name="{name}"' in html
        assert 'data-import-percent="20.0"' in html
        assert 'data-warranty-percent="5.0"' in html
        assert 'data-service-percent="10.0"' in html
        assert 'data-margin-percent="45.0"' in html
        # The handler must read the captured button dataset (not `this`
        # inside the nested forEach), otherwise the fields stay empty.
        assert "const data = this.dataset;" in html
        assert 'data[field.replace("_percent", "") + "Percent"]' in html
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM brands WHERE name = ?;", (name,))
            conn.commit()
        finally:
            conn.close()
