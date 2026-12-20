"""Categories page: pure taxonomy (no pricing fields), sticky form, CRUD.

2026-12-20: category pricing defaults were retired.  The page keeps the
sticky-form-above-table layout but now only manages category names.
"""

import pytest

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.auth import get_db


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_category_form_is_sticky_above_table_and_has_no_pricing_fields(client):
    html = client.get("/pricing/categories").data.decode()

    assert 'class="category-form-sticky"' in html
    assert 'class="category-form"' in html
    assert 'class="split-layout"' not in html

    form_start = html.index('<form method="post" class="category-form">')
    form_end = html.index("</form>", form_start)
    form_html = html[form_start:form_end]
    for name in ("category", "old_category"):
        assert f'name="{name}"' in form_html

    # The old pricing coefficients are no longer part of the category page.
    for name in (
        "margin_percent", "import_percent", "domestic_transport",
        "instalation", "default_extras", "warranty_percent",
        "service_percent", "traning", "other",
    ):
        assert f'name="{name}"' not in form_html

    form_pos = html.index('id="category_input"')
    table_pos = html.index('id="catTable"')
    assert form_pos < table_pos


def test_legacy_category_defaults_url_redirects_to_categories(client):
    resp = client.get("/pricing/category-defaults")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/pricing/categories")


def test_category_name_is_not_a_link_and_edit_button_is_in_action(client):
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO categories (name) VALUES ('ZZEDITCAT');")
        conn.commit()
    finally:
        conn.close()
    try:
        html = client.get("/pricing/categories").data.decode()
        assert "cat-link" not in html
        assert 'class="btn btn-secondary btn-sm cat-edit-btn"' in html
        assert 'data-category="ZZEDITCAT"' in html
        assert "<td>ZZEDITCAT</td>" in html
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM categories WHERE name = 'ZZEDITCAT';")
            conn.commit()
        finally:
            conn.close()


def test_add_rename_and_delete_category_and_in_use_guard(client):
    old_name = "ZZCAT_OLD"
    new_name = "ZZCAT_NEW"
    product_name = "ZZCAT_PRODUCT"

    def cleanup():
        conn = get_db()
        try:
            conn.execute(
                "DELETE FROM products WHERE name = ?;", (product_name,))
            conn.execute(
                "DELETE FROM categories WHERE name IN (?, ?);",
                (old_name, new_name))
            conn.commit()
        finally:
            conn.close()

    cleanup()
    try:
        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/categories",
            data={"_csrf_token": token, "category": old_name,
                  "old_category": ""},
        )
        assert resp.status_code == 302

        conn = get_db()
        try:
            assert conn.execute(
                "SELECT 1 FROM categories WHERE name = ?;", (old_name,)
            ).fetchone() is not None
            cur = conn.execute(
                "INSERT INTO products (name, brand, category, item_type) "
                "VALUES (?, 'ZZCATBRAND', ?, 'proizvod');",
                (product_name, old_name),
            )
            conn.commit()
        finally:
            conn.close()

        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/categories",
            data={"_csrf_token": token, "category": new_name,
                  "old_category": old_name},
        )
        assert resp.status_code == 302
        conn = get_db()
        try:
            assert conn.execute(
                "SELECT 1 FROM categories WHERE name = ?;", (new_name,)
            ).fetchone() is not None
            product = conn.execute(
                "SELECT category FROM products WHERE name = ?;",
                (product_name,),
            ).fetchone()
            assert product["category"] == new_name
        finally:
            conn.close()

        token = csrf_token_for(client)
        resp = client.post(
            "/pricing/categories/delete",
            data={"_csrf_token": token, "category_to_delete": new_name},
        )
        assert resp.status_code == 302
        conn = get_db()
        try:
            # In use by the product -> must survive.
            assert conn.execute(
                "SELECT 1 FROM categories WHERE name = ?;", (new_name,)
            ).fetchone() is not None
        finally:
            conn.close()
    finally:
        cleanup()


def test_category_name_field_shows_suggestions_and_clearly_enters_edit(client):
    html = client.get("/pricing/categories").data.decode()
    assert 'id="category_input"' in html
    assert "js/name_suggest.js" in html
    assert "attachNameSuggestions(input, categoryNames" in html
    assert "attachNameSuggestions(searchInput" not in html
    # Picking a suggestion triggers the same Edit button handler.
    assert "button.click();" in html
    # The form heading switches to an explicit edit title.
    assert 'id="categoryFormTitle"' in html
    assert "EDIT_CATEGORY_LABEL" in html

    # The old separate search field is gone; Category name filters the table.
    assert 'id="catSearch"' not in html
    assert 'const input = document.getElementById("category_input");' in html
    assert 'addEventListener("input", filterTable)' in html

    # Add mode: green; edit mode: blue "Save Edit".
    assert 'class="btn btn-success" id="saveCatBtn"' in html
    assert "Save Edit" in html
    assert 'saveBtn.classList.add("btn-primary")' in html

    js = client.get("/static/js/name_suggest.js")
    assert js.status_code == 200
    assert "attachNameSuggestions" in js.data.decode()
