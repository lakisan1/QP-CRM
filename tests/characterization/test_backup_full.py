"""WAL-safety guards for the full system backup / restore path."""

import io
import os
import sqlite3
import tempfile
import zipfile

from conftest import csrf_token_for
from qp_crm.admin.app import generate_full_backup_zip
from qp_crm.shared.auth import DEFAULT_PASSWORDS
from qp_crm.shared.db import (
    get_db, restore_sqlite_database, validate_sqlite_database,
    wal_safe_snapshot,
)


def _uncheckpointed_db(path):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    conn.execute("CREATE TABLE marker (value TEXT);")
    conn.execute("INSERT INTO marker VALUES ('committed-in-wal');")
    conn.commit()
    return conn


def test_wal_safe_snapshot_includes_committed_wal_frames(tmp_path):
    source = tmp_path / "source.db"
    destination = tmp_path / "snapshot.db"
    live_connection = _uncheckpointed_db(str(source))
    try:
        # The connection is still open and the WAL has not been checkpointed.
        assert os.path.exists(str(source) + "-wal")
        wal_safe_snapshot(str(source), str(destination))
        snapshot = sqlite3.connect(str(destination))
        try:
            assert snapshot.execute(
                "SELECT value FROM marker;").fetchone()[0] == \
                "committed-in-wal"
        finally:
            snapshot.close()
    finally:
        live_connection.close()


def test_restore_through_backup_api_replaces_contents_and_remains_valid(tmp_path):
    source = tmp_path / "source.db"
    target = tmp_path / "target.db"
    src = _uncheckpointed_db(str(source))
    target_conn = sqlite3.connect(str(target))
    target_conn.execute("CREATE TABLE old_table (value TEXT);")
    target_conn.commit()
    target_conn.close()
    try:
        restore_sqlite_database(str(source), str(target))
    finally:
        src.close()

    assert validate_sqlite_database(str(target), required_table="marker") == (
        True, None)
    conn = sqlite3.connect(str(target))
    try:
        assert conn.execute("SELECT value FROM marker;").fetchone()[0] == \
            "committed-in-wal"
    finally:
        conn.close()


def test_full_backup_zip_contains_uncheckpointed_wal_transaction(temp_db):
    key = "zz-audit-wal-backup"
    conn = get_db()
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    conn.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (key, "present"),
    )
    conn.commit()
    try:
        archive = generate_full_backup_zip()
        with zipfile.ZipFile(io.BytesIO(archive.getvalue())) as zf:
            data = zf.read("pricing.db")
        # A temp file is needed for WAL/backup-format validation; use a file.
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            with open(path, "wb") as out:
                out.write(data)
            check = sqlite3.connect(path)
            try:
                assert check.execute(
                    "SELECT value FROM global_settings WHERE key=?;",
                    (key,)).fetchone()[0] == "present"
            finally:
                check.close()
        finally:
            os.unlink(path)
    finally:
        conn.execute("DELETE FROM global_settings WHERE key = ?;", (key,))
        conn.commit()
        conn.close()


def test_restore_full_rejects_invalid_sqlite_without_touching_live_db(
        admin_client, temp_db):
    marker_key = "zz-audit-restore-marker"
    conn = get_db()
    conn.execute(
        "INSERT OR REPLACE INTO global_settings (key, value) VALUES (?, ?);",
        (marker_key, "still-here"),
    )
    conn.commit()
    conn.close()

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pricing.db", "this is not sqlite")
    archive.seek(0)

    token = csrf_token_for(admin_client)
    response = admin_client.post(
        "/admin/restore_full",
        data={
            "_csrf_token": token,
            "current_admin_password": DEFAULT_PASSWORDS["admin"],
            "backup_file": (archive, "broken.zip"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Invalid Backup" in response.get_data(as_text=True)

    conn = get_db()
    try:
        assert conn.execute(
            "SELECT value FROM global_settings WHERE key=?;",
            (marker_key,)).fetchone()[0] == "still-here"
        conn.execute("DELETE FROM global_settings WHERE key = ?;", (marker_key,))
        conn.commit()
    finally:
        conn.close()
