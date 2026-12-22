"""Offer form: the compact "Artikli" add panel lives in the left column
beside the items table (user request 2026-12-22), while keeping the compact
form (search/qty/price/add), the "Više" extras and the Filters popover."""
from pathlib import Path

from conftest import login_client

from qp_crm.main import app
from qp_crm.shared.config import STATIC_DIR
from qp_crm.shared.db import get_db


def _make_offer():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("""INSERT INTO offers (offer_number, date, client_name,
                       country, currency, exchange_rate, vat_percent)
                       VALUES ('BAR-1', '2026-12-13', 'Bar Kupac', 'Srbija',
                               'EUR', 1.0, 20.0)""")
        offer_id = cur.lastrowid
        cur.execute("""INSERT INTO offer_items (offer_id, item_name,
                       item_description, quantity, unit_price, line_net, line_order)
                       VALUES (?, 'Stavka', 'Opis', 1.0, 100.0, 100.0, 1)""",
                    (offer_id,))
        conn.commit()
        return offer_id
    finally:
        conn.close()


def test_items_bar_is_above_a_full_width_table():
    client = login_client(app.test_client(), "admin")
    offer_id = _make_offer()
    html = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)

    assert 'class="card offer-add-bar"' in html
    assert 'class="offer-items-layout"' in html
    assert 'class="offer-items-main"' in html
    assert 'class="offer-add-main"' in html
    assert 'id="product_select"' in html
    assert 'name="quantity"' in html and 'name="unit_price"' in html
    assert 'id="add-item-form"' in html
    # the extra fields stay in the form, collapsed under "Više"
    assert 'class="offer-add-extra"' in html
    assert 'name="item_name"' in html and 'id="item_description"' in html
    # brand/category live inside the Filters popover
    assert 'class="filter-popover"' in html
    assert 'name="brand"' in html and 'name="category"' in html
    # the Filters control sits above the product picker, not in the corner
    assert 'class="offer-add-filter-row"' in html
    assert html.index("offer-add-filter-row") < html.index('id="product_select"')
    # order: add panel + totals (left column) -> table card (right column)
    assert html.index("offer-items-layout") < html.index("offer-add-bar")
    assert html.index("offer-items-sidebar") < html.index("offer-add-bar")
    assert html.index("offer-add-bar") < html.index("offer-totals")
    assert html.index("offer-totals") < html.index("offer-items-main")
    assert html.index("offer-items-main") < html.index(
        "offer-items-table-section")
    assert html.index("offer-add-bar") < html.index("offer-items-table-section")
    # reorder: drag handle + up/down arrows (one position per click)
    assert 'class="move-btn move-up"' in html
    assert 'class="move-btn move-down"' in html
    # move controls and Delete share one compact actions column
    assert 'class="item-actions-head">Akcije</th>' in html
    assert 'class="item-row-actions"' in html
    assert 'class="item-delete-form"' in html
    # the old left panel is gone
    assert "offer-items-form" not in html


def test_item_description_is_clamped_and_expandable():
    client = login_client(app.test_client(), "admin")
    offer_id = _make_offer()
    conn = get_db()
    try:
        conn.execute(
            "UPDATE offer_items SET item_description = ? WHERE offer_id = ?;",
            ("Tehnički podaci " * 80, offer_id),
        )
        conn.commit()
    finally:
        conn.close()

    html = client.get(f"/offer/offers/{offer_id}/edit").get_data(as_text=True)
    assert 'class="item-description is-clamped"' in html
    assert 'class="item-description-toggle"' in html
    assert 'aria-expanded="false"' in html
    assert "Kliknite da prikažete ceo opis" in html
    # Click / keyboard handler that toggles the expanded class is present.
    assert "toggleDescription" in html


def test_items_layout_css_pins_the_add_panel_beside_the_table():
    css = Path(STATIC_DIR, "css", "main.css").read_text()
    assert ".offer-items-layout {" in css
    # 450px add panel + table column; collapses to one column under 1200px.
    assert "grid-template-columns: 450px minmax(0, 1fr);" in css
    # the totals card must not add its padding on top of the sidebar width
    assert "#offer-totals-wrap .offer-totals {" in css
    assert "box-sizing: border-box;" in css
    # the panel and totals stick together while the table scrolls next to it
    assert ".offer-items-sidebar {\n        position: sticky;" in css
    assert ".offer-items-layout .offer-add-bar {" in css
    assert "overflow-y: auto;" in css
    assert ".offer-items-sidebar > #offer-totals-wrap {" in css
    assert ".item-row-actions {" in css
    # descriptions clamp to three lines with the ellipsis, then expand
    assert ".item-description.is-clamped {" in css
    assert "-webkit-line-clamp: 3;" in css
    assert ".item-description.is-expanded {" in css
    # the blue down arrow marks an expandable description
    assert ".item-description-toggle {" in css
    assert "border-right: 2px solid currentColor;" in css


def test_active_filters_render_chips():
    client = login_client(app.test_client(), "admin")
    offer_id = _make_offer()
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, brand, category, item_type) "
            "VALUES ('ZZBAR Filter Product', 'Hofmann', 'Geodyna', 'proizvod');")
        product_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    try:
        html = client.get(
            f"/offer/offers/{offer_id}/edit?brand=Hofmann&category=Geodyna"
        ).get_data(as_text=True)
        assert "filter-chip" in html
        assert "Brend: Hofmann" in html
        assert "Kategorija: Geodyna" in html
    finally:
        conn = get_db()
        try:
            conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
            conn.commit()
        finally:
            conn.close()
