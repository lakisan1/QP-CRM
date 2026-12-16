"""Product form groups (user request 2026-12-15).

The add and edit form put every existing field into three titled, vertically
stacked sections:

    Osnovni podaci      name, brand, category, item type, product ID / code
    Opis proizvoda      description, image upload, image URL
    Linkovi             manufacturer link, website link

No field or route-level behavior is changed; the hidden stock fields stay in
the form (JS still shows them for deo / dodatna_oprema).
"""

import pytest

from conftest import csrf_token_for, login_client

from qp_crm.main import app
from qp_crm.shared.db import get_db


@pytest.fixture(scope="module", autouse=True)
def _initialized_db(temp_db):
    yield


def _assert_grouped_layout(html):
    basic_start = html.index('id="product-basic-info"')
    description_start = html.index('id="product-description-section"')
    links_start = html.index('id="product-links-section"')
    assert basic_start < description_start < links_start

    basic = html[basic_start:description_start]
    description = html[description_start:links_start]
    links = html[links_start:]

    assert ">Osnovni podaci</h2>" in basic
    assert ">Opis proizvoda</h2>" in description
    assert ">Linkovi</h2>" in links

    basic_fields = [
        'name="name"',
        'name="brand"',
        'name="category"',
        'name="item_type"',
        'name="product_code"',
    ]
    positions = [basic.index(field) for field in basic_fields]
    assert positions == sorted(positions)

    description_fields = [
        'name="description"',
        'name="photo_file"',
        'name="photo_url"',
    ]
    positions = [description.index(field) for field in description_fields]
    assert positions == sorted(positions)

    assert "Link proizvođača (spoljni sajt):" in links
    assert "Link ka sajtu (autoservisna oprema):" in links
    assert links.index("Link proizvođača") < links.index("Link ka sajtu")

    # Stock fields are still present and remain JS-toggled, not removed.
    assert 'id="tracking-qty-fields"' in basic
    assert 'name="min_stock"' in basic
    assert 'name="unit_base"' in basic
    assert 'name="pack_size"' in basic

    actions_start = html.index('id="product-form-actions"')
    assert links_start < actions_start
    actions = html[actions_start:]
    assert 'name="action" value="save"' in actions
    assert 'name="action" value="save_add_price"' in actions


def test_add_form_groups_fields_in_requested_order():
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    _assert_grouped_layout(html)


def test_edit_form_uses_the_same_groups():
    client = login_client(app.test_client(), "pricing")
    client.post(
        "/pricing/products/add",
        data={
            "_csrf_token": csrf_token_for(client),
            "name": "Grouped Product Form Row",
            "category": "Alati",
            "brand": "TestBrand",
            "description": "opis",
            "item_type": "proizvod",
            "description_mode": "structured",
            "description_subtitle": "Podnaslov",
            "spec_name": ["Nosivost"],
            "spec_description": ["5.000 kg"],
            "scope_item": ["Mašina"],
        },
        follow_redirects=True,
    )
    conn = get_db()
    try:
        product = conn.execute(
            "SELECT id FROM products WHERE name = ? COLLATE NOCASE;",
            ("Grouped Product Form Row",),
        ).fetchone()
    finally:
        conn.close()
    assert product is not None

    html = client.get(f"/pricing/products/{product['id']}/edit").data.decode()
    _assert_grouped_layout(html)
    assert 'class="btn product-form-history-btn"' in html
