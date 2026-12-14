"""Products list: Brand/Category collapsed into a menu above the search."""

import pytest

from conftest import login_client
from qp_crm.main import app


@pytest.fixture(scope="module")
def client():
    return login_client(app.test_client(), "pricing")


def test_brand_and_category_are_in_a_menu_above_search(client):
    html = client.get("/pricing/products").data.decode()

    menu_pos = html.index('class="product-filter-menu-row"')
    search_pos = html.index('name="search"')
    itemtype_pos = html.index('class="itemtype-row"')
    reset_pos = html.index('class="products-reset-row"')

    # Filter menu above search; reset action below the item-type chips.
    assert menu_pos < search_pos < itemtype_pos < reset_pos

    details_start = html.index('<details class="filter-popover">')
    details_end = html.index("</details>", details_start)
    menu_html = html[details_start:details_end]
    assert 'name="brand"' in menu_html
    assert 'name="category"' in menu_html
    assert 'onchange="this.form.submit()"' in menu_html
    assert "Filteri" in menu_html

    # Brand/Category are no longer inline controls in the search row.
    filter_row_start = html.index('<div class="filter-row"', menu_pos)
    filter_row_html = html[filter_row_start:itemtype_pos]
    assert 'name="brand"' not in filter_row_html
    assert 'name="category"' not in filter_row_html


def test_quick_update_brand_and_category_are_in_menu_above_search(client):
    html = client.get("/pricing/products/quick_update").data.decode()

    menu_pos = html.index('class="product-filter-menu-row"')
    search_pos = html.index('name="search"')
    assert menu_pos < search_pos

    details_start = html.index('<details class="filter-popover">')
    details_end = html.index("</details>", details_start)
    menu_html = html[details_start:details_end]
    assert 'name="brand"' in menu_html
    assert 'name="category"' in menu_html
    assert 'onchange="this.form.submit()"' in menu_html
    assert "Filteri" in menu_html

    # The search-row form must not carry the old inline Brand/Category selects.
    search_row_start = html.index('<div class="filter-row"', menu_pos)
    search_row_end = html.index("</form>", search_row_start)
    row_html = html[search_row_start:search_row_end]
    assert '<select name="brand"' not in row_html
    assert '<select name="category"' not in row_html
