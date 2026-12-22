"""Product images are shared with historical offers: never destroy them."""

import io
import os
import uuid

from PIL import Image

from conftest import csrf_token_for, login_client
from qp_crm.main import app
from qp_crm.shared.auth import DEFAULT_PASSWORDS
from qp_crm.shared.db import get_db
from qp_crm.shared.web import save_product_image


def _png_bytes(color="red"):
    stream = io.BytesIO()
    Image.new("RGB", (20, 20), color).save(stream, format="PNG")
    stream.seek(0)
    return stream


def _image_file(directory, filename):
    path = os.path.join(directory, filename)
    with open(path, "wb") as out:
        out.write(_png_bytes().getvalue())
    return path


def _cleanup_image_files(*filenames):
    for filename in filenames:
        try:
            os.unlink(filename)
        except OSError:
            pass


def test_save_product_image_does_not_overwrite_an_existing_file():
    from qp_crm.shared.config import IMAGE_DIR

    name = "ZZIMG Collision " + uuid.uuid4().hex[:8]
    first = save_product_image(
        _png_bytes("red"), "a.png", name,
        error_ext="bad extension", error_process_prefix="bad image: ")
    second = save_product_image(
        _png_bytes("blue"), "b.png", name,
        error_ext="bad extension", error_process_prefix="bad image: ")
    paths = [os.path.join(IMAGE_DIR, first), os.path.join(IMAGE_DIR, second)]
    try:
        assert first != second
        assert all(os.path.exists(path) for path in paths)
    finally:
        _cleanup_image_files(*paths)


def _seed_product_with_offer_image(IMAGE_DIR, tmp_path, suffix):
    """Create a product + offer snapshot pointing at one real image file."""
    filename = f"zzimg-original-{uuid.uuid4().hex[:8]}.jpg"
    _image_file(str(tmp_path), filename)
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products (name, brand, category, photo_path, item_type) "
            "VALUES (?, 'TestBrand', 'TestCat', ?, 'proizvod');",
            (f"ZZIMG {suffix} " + uuid.uuid4().hex[:6], filename),
        )
        product_id = cur.lastrowid
        cur.execute(
            "INSERT INTO offers (offer_number, date, client_name, country, "
            "currency, exchange_rate, vat_percent) "
            "VALUES (?, '2026-12-22', 'ZZIMG Kupac', 'Srbija', 'EUR', 1.0, 20.0);",
            (f"ZZIMG-OFFER-{product_id}",),
        )
        offer_id = cur.lastrowid
        cur.execute(
            "INSERT INTO offer_items (offer_id, product_id, line_order, "
            "item_name, item_photo_path, quantity, unit_price, line_net) "
            "VALUES (?, ?, 1, 'ZZIMG stavka', ?, 1, 10, 10);",
            (offer_id, product_id, filename),
        )
        conn.commit()
        return product_id, offer_id, filename
    finally:
        conn.close()


def _drop_seed(product_id, offer_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM offer_items WHERE offer_id = ?;", (offer_id,))
        conn.execute("DELETE FROM offers WHERE id = ?;", (offer_id,))
        conn.execute("DELETE FROM products WHERE id = ?;", (product_id,))
        conn.commit()
    finally:
        conn.close()


def test_cleanup_images_keeps_files_referenced_by_offer_snapshots(
        admin_client, temp_db, tmp_path, monkeypatch):
    import qp_crm.admin.routes.pdf_templates as pdf_routes

    monkeypatch.setattr(pdf_routes, "IMAGE_DIR", str(tmp_path))
    product_id, offer_id, filename = _seed_product_with_offer_image(
        tmp_path, tmp_path, "keep")
    try:
        resp = admin_client.post(
            "/admin/cleanup_images",
            data={
                "_csrf_token": csrf_token_for(admin_client),
                "current_admin_password": DEFAULT_PASSWORDS["admin"],
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert os.path.exists(os.path.join(str(tmp_path), filename))
    finally:
        _drop_seed(product_id, offer_id)
        _cleanup_image_files(os.path.join(str(tmp_path), filename))


def test_product_rename_keeps_offer_snapshot_image(
        temp_db, tmp_path, monkeypatch):
    import qp_crm.pricing.routes.products as product_routes

    monkeypatch.setattr(product_routes, "IMAGE_DIR", str(tmp_path))
    product_id, offer_id, filename = _seed_product_with_offer_image(
        tmp_path, tmp_path, "rename")
    client = login_client(app.test_client(), "pricing")
    try:
        conn = get_db()
        row = conn.execute(
            "SELECT name FROM products WHERE id = ?;", (product_id,)
        ).fetchone()
        conn.close()
        resp = client.post(
            f"/pricing/products/{product_id}/edit",
            data={
                "_csrf_token": csrf_token_for(client),
                "name": row["name"] + " preimenovan",
                "category": "TestCat",
                "brand": "TestBrand",
                "description": "opis",
                "item_type": "proizvod",
                "confirm_similar": "1",
            },
            follow_redirects=True,
        )
        assert resp.status_code == 200
        assert os.path.exists(os.path.join(str(tmp_path), filename))
        conn = get_db()
        try:
            assert conn.execute(
                "SELECT item_photo_path FROM offer_items WHERE offer_id = ?;",
                (offer_id,)).fetchone()[0] == filename
        finally:
            conn.close()
    finally:
        _drop_seed(product_id, offer_id)
        _cleanup_image_files(os.path.join(str(tmp_path), filename))
