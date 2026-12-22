"""Push prices for linked products to the WooCommerce site.

Source of truth (user decision 2026-12-15): the CRM. For every linked,
active, non-merged product with a regular price:

* regular_price  <- latest prices.final_price (prices are net of VAT on both
                    sides, so no conversion/tax math is applied);
* sale_price     <- the promotion (Akcija) active TODAY, otherwise "" so an
                    ended/cancelled action is cleared on the site;
* sale dates     <- starts_on / ends_on of that active promotion (the site
                    may also expire it on its own; the scheduler reconciles).

Future (scheduled) promotions are NOT sent before their starts_on; the daily
scheduler pushes them once they become active. Linked products without a CRM
price are skipped. The store is WooCommerce: writes go to
/wp-json/wc/v3/products/{id} with the site-scoped Consumer key/secret
(Basic auth over HTTPS), never to the public Store API.

The background scheduler (gunicorn post_fork / main.py dev entrypoint) checks
the configured schedule: off, or daily / every other day / weekly with one
or two times of day (Europe/Belgrade). It pushes only products whose desired
values differ from the last SUCCESSFUL push stored in site_price_sync; the
manual admin/API push forces all eligible products.
"""

import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests as http_requests

from qp_crm.shared.db import get_db
from qp_crm.shared.http_pacing import (
    TRANSIENT_STATUS_CODES,
    pace,
    sleep_backoff,
)
from qp_crm.shared.schema import PRODUCT_STATUS_ACTIVE
from qp_crm.shared.site_sync_settings import (
    get_push_schedule,
    get_site_sync_settings,
    get_woocommerce_credentials,
)
from qp_crm.services import pricing_service
from qp_crm.services import promotion_service


PUSH_WORKERS = 2
PUSH_REQUEST_DELAY_SECONDS = 0.25
PUSH_REQUEST_JITTER_SECONDS = 0.1
PUSH_RETRY_BASE_SECONDS = 0.5
PUSH_RETRY_MAX_SECONDS = 8.0
SCHEDULER_POLL_SECONDS = 60
SCHEDULER_LEASE_MINUTES = 30
LOCAL_TZ = ZoneInfo("Europe/Belgrade")


def _now_utc():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_price(value):
    return f"{float(value):.2f}"


def _desired_rows(conn):
    """Linked active products and their desired WooCommerce price fields."""
    active = promotion_service.ACTIVE_CONDITION
    rows = conn.execute(
        f"""
        SELECT p.id AS product_id, p.name, p.site_product_id,
               (SELECT pr.final_price FROM prices pr
                 WHERE pr.id = {pricing_service.current_price_id_subquery("p.id")})
               AS regular_price,
               (SELECT pp.sale_price FROM product_promotions pp
                 WHERE pp.product_id = p.id AND {active}
                 ORDER BY pp.id DESC LIMIT 1) AS sale_price,
               (SELECT pp.starts_on FROM product_promotions pp
                 WHERE pp.product_id = p.id AND {active}
                 ORDER BY pp.id DESC LIMIT 1) AS sale_starts_on,
               (SELECT pp.ends_on FROM product_promotions pp
                 WHERE pp.product_id = p.id AND {active}
                 ORDER BY pp.id DESC LIMIT 1) AS sale_ends_on
        FROM products p
        WHERE p.site_product_id IS NOT NULL
          AND p.merged_into IS NULL
          AND p.status = ?
        ORDER BY p.id;
        """,
        (PRODUCT_STATUS_ACTIVE,),
    ).fetchall()

    desired = []
    skipped_no_price = 0
    for row in rows:
        regular = row["regular_price"]
        if regular is None or float(regular) <= 0:
            skipped_no_price += 1
            continue
        sale = row["sale_price"]
        starts_on = row["sale_starts_on"]
        ends_on = row["sale_ends_on"]
        # Defensive: an action at/above the regular price must never become
        # a WooCommerce sale (Woo itself may silently ignore it). Clear it.
        if sale is not None and (float(sale) <= 0 or float(sale) >= float(regular)):
            sale = None
            starts_on = None
            ends_on = None
        desired.append({
            "product_id": row["product_id"],
            "name": row["name"],
            "site_product_id": row["site_product_id"],
            "regular_price": _format_price(regular),
            "sale_price": _format_price(sale) if sale is not None else None,
            "sale_starts_on": starts_on if sale is not None else None,
            "sale_ends_on": ends_on if sale is not None else None,
        })
    return desired, skipped_no_price


def _load_sync_state(conn):
    rows = conn.execute("SELECT * FROM site_price_sync;").fetchall()
    return {row["product_id"]: row for row in rows}


def _matches_last_success(state, item):
    """True when the stored last success already equals the desired values."""
    if state is None or not state["last_success_at"] or state["last_error"]:
        return False
    return (
        state["site_product_id"] == item["site_product_id"]
        and (state["regular_price"] or None) == item["regular_price"]
        and (state["sale_price"] or None) == item["sale_price"]
        and (state["sale_starts_on"] or None) == item["sale_starts_on"]
        and (state["sale_ends_on"] or None) == item["sale_ends_on"]
    )


def _woo_products_url(base_url):
    return base_url.rstrip("/") + "/wp-json/wc/v3/products"


def _preflight_credentials(base_url, creds, timeout, retries):
    """One authenticated GET before a batch: fail fast on bad credentials."""
    for attempt in range(retries + 1):
        try:
            resp = http_requests.get(
                _woo_products_url(base_url),
                params={"per_page": 1},
                auth=(creds["consumer_key"], creds["consumer_secret"]),
                timeout=timeout,
            )
        except Exception as exc:  # network/DNS/timeout
            if attempt == retries:
                return f"Cannot reach the WooCommerce API: {exc}"
            sleep_backoff(
                attempt,
                base_seconds=PUSH_RETRY_BASE_SECONDS,
                max_seconds=PUSH_RETRY_MAX_SECONDS,
            )
            continue
        if (resp.status_code in TRANSIENT_STATUS_CODES
                and attempt < retries):
            sleep_backoff(
                attempt,
                base_seconds=PUSH_RETRY_BASE_SECONDS,
                max_seconds=PUSH_RETRY_MAX_SECONDS,
                response=resp,
            )
            continue
        if resp.status_code >= 400:
            return _response_error(resp)
        return None
    return "Cannot reach the WooCommerce API."


def _response_error(resp):
    message = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            message = data.get("message") or data.get("error") or ""
    except Exception:
        message = ""
    if not message:
        message = (getattr(resp, "text", "") or "").strip()
    message = message[:300]
    return f"Site returned HTTP {resp.status_code}: {message}".rstrip(": ")


def _send_price_update(base_url, creds, item, timeout, retries):
    """PUT one product's price fields. Returns (ok, error_message)."""
    url = f"{_woo_products_url(base_url)}/{item['site_product_id']}"
    payload = {
        "regular_price": item["regular_price"],
        "sale_price": item["sale_price"] or "",
        "date_on_sale_from": item["sale_starts_on"] or None,
        "date_on_sale_to": item["sale_ends_on"] or None,
    }
    for attempt in range(retries + 1):
        pace(PUSH_REQUEST_DELAY_SECONDS, PUSH_REQUEST_JITTER_SECONDS)
        try:
            resp = http_requests.put(
                url,
                json=payload,
                auth=(creds["consumer_key"], creds["consumer_secret"]),
                timeout=timeout,
            )
        except Exception as exc:
            if attempt == retries:
                return False, f"Network error: {exc}"
            sleep_backoff(
                attempt,
                base_seconds=PUSH_RETRY_BASE_SECONDS,
                max_seconds=PUSH_RETRY_MAX_SECONDS,
            )
            continue
        if (resp.status_code in TRANSIENT_STATUS_CODES
                and attempt < retries):
            sleep_backoff(
                attempt,
                base_seconds=PUSH_RETRY_BASE_SECONDS,
                max_seconds=PUSH_RETRY_MAX_SECONDS,
                response=resp,
            )
            continue
        if resp.status_code >= 400:
            return False, _response_error(resp)
        return True, None
    return False, "Price update failed."


def _failure(message, force):
    return {
        "ok": False,
        "error": message,
        "force": bool(force),
        "eligible": 0,
        "pushed": 0,
        "unchanged": 0,
        "skipped": 0,
        "errors": [],
        "ran_at": _iso(_now_utc()),
    }


def push_prices(force=False):
    """Push linked products' prices to the WooCommerce site.

    force=False (scheduled run): only products whose desired regular/sale
    values differ from the last successful push (or whose last attempt
    failed) are sent.
    force=True (manual "Push prices now" button): every eligible product is
    sent, so a manual edit on the site is overwritten too.
    """
    settings = get_site_sync_settings()
    creds = get_woocommerce_credentials()
    if creds.get("error"):
        return _failure(creds["error"], force)
    if not creds.get("consumer_key") or not creds.get("consumer_secret"):
        return _failure(
            "WooCommerce Consumer key and Consumer secret are not configured.",
            force,
        )
    if urlparse(settings["base_url"]).scheme != "https":
        return _failure(
            "Price push requires an https:// site base URL (credentials must "
            "not travel over plain HTTP).",
            force,
        )

    conn = get_db()
    try:
        desired, skipped_no_price = _desired_rows(conn)
        states = _load_sync_state(conn)
    finally:
        conn.close()

    to_push = []
    unchanged = 0
    for item in desired:
        if not force and _matches_last_success(states.get(item["product_id"]), item):
            unchanged += 1
        else:
            to_push.append(item)

    errors = []
    pushed_items = []
    if to_push:
        timeout = settings["timeout"]
        retries = settings["retries"]
        preflight_error = _preflight_credentials(
            settings["base_url"], creds, timeout, retries)
        if preflight_error:
            return {
                "ok": False,
                "error": preflight_error,
                "force": bool(force),
                "eligible": len(desired),
                "pushed": 0,
                "unchanged": unchanged,
                "skipped": skipped_no_price,
                "errors": [],
                "ran_at": _iso(_now_utc()),
            }

        with ThreadPoolExecutor(max_workers=PUSH_WORKERS) as pool:
            futures = {
                pool.submit(
                    _send_price_update,
                    settings["base_url"], creds, item, timeout, retries,
                ): item
                for item in to_push
            }
            for future in as_completed(futures):
                item = futures[future]
                try:
                    ok, error = future.result()
                except Exception as exc:  # defensive: a worker must not crash the run
                    ok, error = False, str(exc)
                if ok:
                    pushed_items.append(item)
                else:
                    errors.append({
                        "product_id": item["product_id"],
                        "name": item["name"],
                        "site_product_id": item["site_product_id"],
                        "error": error,
                    })

    now = _iso(_now_utc())
    conn = get_db()
    try:
        cur = conn.cursor()
        for item in pushed_items:
            cur.execute(
                """
                INSERT INTO site_price_sync (
                    product_id, site_product_id, regular_price, sale_price,
                    sale_starts_on, sale_ends_on,
                    last_success_at, last_attempt_at, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                ON CONFLICT(product_id) DO UPDATE SET
                    site_product_id = excluded.site_product_id,
                    regular_price = excluded.regular_price,
                    sale_price = excluded.sale_price,
                    sale_starts_on = excluded.sale_starts_on,
                    sale_ends_on = excluded.sale_ends_on,
                    last_success_at = excluded.last_success_at,
                    last_attempt_at = excluded.last_attempt_at,
                    last_error = NULL;
                """,
                (
                    item["product_id"], item["site_product_id"],
                    item["regular_price"], item["sale_price"],
                    item["sale_starts_on"], item["sale_ends_on"],
                    now, now,
                ),
            )
        for err in errors:
            cur.execute(
                """
                INSERT INTO site_price_sync (
                    product_id, site_product_id, last_attempt_at, last_error
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    last_attempt_at = excluded.last_attempt_at,
                    last_error = excluded.last_error;
                """,
                (
                    err["product_id"], err["site_product_id"],
                    now, err["error"],
                ),
            )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "error": None,
        "force": bool(force),
        "eligible": len(desired),
        "pushed": len(pushed_items),
        "unchanged": unchanged,
        "skipped": skipped_no_price,
        "errors": errors,
        "ran_at": now,
    }


def _try_acquire_push_lease():
    """Short DB lease shared by manual and scheduled pushes.

    Returns (claimed, lease_until). A failed claim means another push (manual
    or scheduled) is running in this or another gunicorn worker.
    """
    now = _now_utc()
    lease_until = _iso(now + timedelta(minutes=SCHEDULER_LEASE_MINUTES))
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO site_price_sync_state (id) VALUES (1);")
        cur = conn.execute(
            """
            UPDATE site_price_sync_state
               SET lease_until = ?
             WHERE id = 1
               AND (lease_until IS NULL OR lease_until <= ?);
            """,
            (lease_until, _iso(now)),
        )
        conn.commit()
        return cur.rowcount == 1, lease_until
    finally:
        conn.close()


def _release_push_lease(lease_until):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE site_price_sync_state SET lease_until = NULL "
            "WHERE id = 1 AND lease_until = ?;",
            (lease_until,),
        )
        conn.commit()
    finally:
        conn.close()


def push_prices_now(force=True):
    """Manual push (admin button / API): same pacing, but with a shared lock.

    The scheduled run already holds the lease via run_due_price_sync(); this
    wrapper makes a manual click from one worker wait-free but prevents it
    from overlapping a scheduled run or another manual click. It returns
    ok=False with a friendly message when another push is in progress.
    """
    claimed, lease_until = _try_acquire_push_lease()
    if not claimed:
        return _failure(
            "Another price push is already running. Try again shortly.",
            force,
        )
    try:
        return push_prices(force=force)
    finally:
        _release_push_lease(lease_until)


# ---------------------------------------------------------------------------
# Scheduled run (daily / every other day / weekly, one or two times a day)
# ---------------------------------------------------------------------------

def get_price_sync_state(conn=None):
    """The singleton scheduler state row as a plain dict."""
    own_connection = conn is None
    if own_connection:
        conn = get_db()
    try:
        row = conn.execute(
            "SELECT * FROM site_price_sync_state WHERE id = 1;"
        ).fetchone()
    finally:
        if own_connection:
            conn.close()
    return dict(row) if row is not None else {}


def _schedule_clock_times(schedule):
    """Return the schedule times as (hour, minute), sorted ascending."""
    result = []
    for raw in schedule.get("times") or []:
        try:
            hour, minute = str(raw).split(":")[:2]
            result.append((int(hour), int(minute)))
        except (TypeError, ValueError):
            continue
    return sorted(result)


def _schedule_day_matches(schedule, day):
    """True when `day` (a local date) belongs to the selected recurrence."""
    frequency = schedule.get("frequency", "daily")
    if frequency == "daily":
        return True
    if frequency == "weekly":
        return day.weekday() == int(schedule.get("weekday", 0))
    if frequency == "every_other_day":
        try:
            anchor = date.fromisoformat(str(schedule.get("anchor_date")))
        except (TypeError, ValueError):
            return False
        delta = (day - anchor).days
        return delta >= 0 and delta % 2 == 0
    return False


def latest_scheduled_slot(schedule, now):
    """Most recent scheduled slot at or before `now` (UTC datetime or None)."""
    times = _schedule_clock_times(schedule)
    if not times:
        return None
    local_now = now.astimezone(LOCAL_TZ)
    today = local_now.date()
    for offset in range(0, 15):   # weekly needs at most 7 days; 14 is safe
        day = today - timedelta(days=offset)
        if not _schedule_day_matches(schedule, day):
            continue
        for hour, minute in reversed(times):
            slot = datetime(
                day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ)
            if slot <= local_now:
                return slot.astimezone(timezone.utc)
    return None


def next_scheduled_slot(schedule, now):
    """Next scheduled slot strictly after `now` (UTC datetime or None)."""
    times = _schedule_clock_times(schedule)
    if not times:
        return None
    local_now = now.astimezone(LOCAL_TZ)
    today = local_now.date()
    for offset in range(0, 367):
        day = today + timedelta(days=offset)
        if not _schedule_day_matches(schedule, day):
            continue
        for hour, minute in times:
            slot = datetime(
                day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ)
            if slot > local_now:
                return slot.astimezone(timezone.utc)
    return None


def _schedule_is_due(schedule, last_run_at, now):
    if not schedule or not schedule.get("enabled"):
        return False
    latest = latest_scheduled_slot(schedule, now)
    if latest is None:
        return False
    effective = _parse_iso(schedule.get("effective_from"))
    if effective is not None and latest <= effective:
        return False
    if last_run_at is not None and latest <= last_run_at:
        return False
    return True


def _claim_due_run(conn, schedule, now):
    """Atomically claim a due scheduled run (lease prevents double runs).

    last_run_at is written only after the run finishes, so a crashed run is
    retried once the lease expires. The schedule check happens inside the
    write transaction, so two gunicorn workers cannot both claim one slot.
    """
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            "INSERT OR IGNORE INTO site_price_sync_state (id) VALUES (1);")
        row = conn.execute(
            "SELECT last_run_at, lease_until FROM site_price_sync_state "
            "WHERE id = 1;"
        ).fetchone()
        lease = _parse_iso(row["lease_until"]) if row else None
        last_run = _parse_iso(row["last_run_at"]) if row else None
        if lease is not None and lease > now:
            conn.rollback()
            return False
        if not _schedule_is_due(schedule, last_run, now):
            conn.rollback()
            return False
        lease_until = _iso(now + timedelta(minutes=SCHEDULER_LEASE_MINUTES))
        conn.execute(
            "UPDATE site_price_sync_state SET lease_until = ?, "
            "last_trigger = 'schedule' WHERE id = 1;",
            (lease_until,),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def _finish_scheduled_run(now, result):
    now_iso = _iso(now)
    result_errors = result.get("errors") or []
    error = result.get("error")
    if not error and result_errors:
        first = result_errors[0]
        error = (
            f"{len(result_errors)} product(s) failed; first: "
            f"{first.get('name') or first.get('product_id')}: "
            f"{first.get('error')}"
        )
    summary = (
        f"pushed {result.get('pushed', 0)}, "
        f"unchanged {result.get('unchanged', 0)}, "
        f"skipped {result.get('skipped', 0)}, "
        f"errors {len(result_errors)}"
    )
    conn = get_db()
    try:
        cur = conn.cursor()
        if error:
            cur.execute(
                """
                UPDATE site_price_sync_state
                   SET last_run_at = ?, last_trigger = 'schedule',
                       last_error = ?, last_summary = ?, lease_until = NULL
                 WHERE id = 1;
                """,
                (now_iso, error[:1000], summary),
            )
        else:
            cur.execute(
                """
                UPDATE site_price_sync_state
                   SET last_run_at = ?, last_trigger = 'schedule',
                       last_ok_at = ?, last_error = NULL, last_summary = ?,
                       lease_until = NULL
                 WHERE id = 1;
                """,
                (now_iso, now_iso, summary),
            )
        conn.commit()
    finally:
        conn.close()


def run_due_price_sync(now=None):
    """Run one scheduled price sync if the schedule says a slot is due.

    Returns the push result when a run happened, else None. Called by the
    background thread every minute; `now` is injectable for tests.
    """
    now = now or _now_utc()
    conn = get_db()
    try:
        schedule = get_push_schedule(conn)
        if not schedule.get("enabled"):
            return None
        creds = get_woocommerce_credentials(conn)
        if creds.get("error"):
            return None
        if not creds.get("consumer_key") or not creds.get("consumer_secret"):
            return None
        if not _claim_due_run(conn, schedule, now):
            return None
    finally:
        conn.close()

    try:
        result = push_prices(force=False)
    except Exception as exc:  # never leave the lease held / thread dead
        traceback.print_exc()
        result = _failure(str(exc), force=False)
    _finish_scheduled_run(now, result)
    return result


_scheduler_started = False
_scheduler_start_lock = threading.Lock()


def start_site_price_scheduler():
    """Start the daemon scheduler thread once per worker process."""
    global _scheduler_started
    with _scheduler_start_lock:
        if _scheduler_started:
            return
        _scheduler_started = True

    def _loop():
        while True:
            try:
                run_due_price_sync()
            except Exception:
                traceback.print_exc()
            time.sleep(SCHEDULER_POLL_SECONDS)

    thread = threading.Thread(
        target=_loop, name="site-price-scheduler", daemon=True)
    thread.start()
