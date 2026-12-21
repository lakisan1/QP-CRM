"""Offer form: horizontal "Artikli" bar above a full-width items table
(user request 2026-12-13). The add form is compact (search/qty/price/add),
extra fields live under "Više", and brand/category moved into a Filters
popover with active-filter chips."""
from conftest import login_client

from qp_crm.main import app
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
    # order: add bar -> table card -> totals
    assert html.index("offer-add-bar") < html.index("offer-items-table-section")
    assert html.index("offer-items-table-section") < html.index("offer-totals")
    # reorder: drag handle + up/down arrows (one position per click)
    assert 'class="move-btn move-up"' in html
    assert 'class="move-btn move-down"' in html
    # the old left panel is gone
    assert "offer-items-form" not in html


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
