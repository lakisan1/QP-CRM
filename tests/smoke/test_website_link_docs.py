"""Website-link clarity (user request 2026-12-11).

The product form's "website_url" is the product page on OUR shop
(autoservisnaoprema.com) -- the site synchronized through
/pricing/products/product_sync -- not the manufacturer's external page.
The in-app API documentation (OpenAPI) must say so for the AI/API consumers.
"""
from conftest import login_client

from qp_crm.main import app


def test_form_points_website_link_to_our_shop():
    client = login_client(app.test_client(), "pricing")
    html = client.get("/pricing/products/add").data.decode()
    assert "Link ka sajtu (autoservisna oprema)" in html
    assert "ne unosi ručno" not in html
    # the manufacturer field is explicitly the external one
    assert "Link proizvođača (spoljni sajt)" in html


def test_openapi_explains_our_shop():
    client = app.test_client()
    spec = client.get("/api/v1/openapi.json").get_json()
    info = spec["info"]["description"]
    assert "autoservisnaoprema.com" in info
    assert "product_sync" in info
    props = spec["components"]["schemas"]["Product"]["properties"]
    assert "autoservisnaoprema.com" in props["website_url"]["description"]
    # website_url is derived from product_sync and is no longer a writable
    # create/update field.
    create = (spec["paths"]["/api/v1/products"]["post"]["requestBody"]
              ["content"]["multipart/form-data"]["schema"]["properties"])
    update = (spec["paths"]["/api/v1/products/{product_id}"]["put"]
              ["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"])
    assert "website_url" not in create
    assert "website_url" not in update
