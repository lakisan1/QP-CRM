# Website sync API

> Part of [QP-CRM API v1](../API_INSTRUCTIONS.md). Use this file for website
> sync settings, product matching and WooCommerce price push.

## Website Sync Settings

The product sync (`/pricing/products/product_sync`) pulls products from a
WordPress shop's public REST API. Its connection parameters can be changed
from **Admin → Website Sync** or through this API (the same values, one
validator). Overrides are stored in `global_settings` and take effect on the
next sync request — no restart.

### Get effective settings

```bash
GET /api/v1/sync/settings
```

Response:

```json
{
  "success": true,
  "data": {
    "base_url": "https://autoservisnaoprema.com",
    "api_base": "https://autoservisnaoprema.com/wp-json/wp/v2",
    "per_page": 100,
    "timeout": 15,
    "retries": 2,
    "max_desc_len": 1000,
    "push_schedule": {
      "enabled": false,
      "frequency": "daily",
      "weekday": 0,
      "anchor_date": "2026-12-15",
      "times": ["12:00"],
      "effective_from": null
    },
    "woo_consumer_key": "",
    "woo_consumer_secret_set": false,
    "wp_username": "",
    "wp_app_password_set": false
  }
}
```

`api_base` is derived (read-only): `base_url + "/wp-json/wp/v2"`.
`woo_consumer_secret_set` and `wp_app_password_set` are booleans; neither
secret is ever returned by any endpoint.

### Update settings (admin only)

```bash
curl -X PUT http://localhost:5000/api/v1/sync/settings \
  -H "Authorization: Bearer <admin_key>" \
  -H "Content-Type: application/json" \
  -d '{"base_url": "https://autoservisnaoprema.com", "per_page": 50, "timeout": 30}'
```

* Partial update: send only the fields you want to change.
* Send `null` or `""` for a field to remove its override and fall back to the
  env/config default.
* Bounds: `per_page` 1–100, `timeout` 1–120 s, `retries` 0–10,
  `max_desc_len` 100–10000. `base_url` must be a valid `http://` or
  `https://` address without query string or fragment.
* `push_schedule`: automatic price-push schedule, off unless `enabled` is
  true. `frequency` is `daily`, `every_other_day` or `weekly`; `weekday`
  (0 = Monday … 6 = Sunday) is used for weekly; `anchor_date` is the first
  day for `every_other_day`; `times` is one or two `HH:MM` times of day in
  Europe/Belgrade. Partial objects are merged with the current schedule and
  the server resets `effective_from` to now on save (older slots are never
  backfilled). Omit `push_schedule` to leave it unchanged.
* `woo_consumer_key` + `woo_consumer_secret`: WooCommerce REST credentials.
  Send both to set them; send both as `null`/`""` to clear them. Sending only
  one is a `400`. The secret is encrypted at rest with the app secret and is
  write-only.
* `wp_username` + `wp_app_password`: WordPress user and Application Password
  used for `/wp-json/wp/v2/media` image uploads when adding a CRM product to
  the site. Send both to set them; send both as `null`/`""` to clear. The
  password is encrypted at rest and write-only.
* Requires an admin account: an admin **API key** (recommended for MCP/
  automation) or an admin web session. A staff key gets `403 Admin role
  required.` Even reads require the usual Bearer key or a pricing session.
* Every change is audited (key holder / admin username).

Use this endpoint from an MCP server by exposing `GET` and `PUT` on the same
API base; no separate endpoint is needed.

### Search unlinked website products

The CRM → site **Poveži** dialog searches the last website snapshot:

```bash
GET /api/v1/sync/site_products?search=EAE&limit=50
```

Only site products that are **not** linked to a CRM product are returned
(`id`, `name`, `url`, `brand_name`, `cat_name`). Already linked products are
always excluded, so this endpoint cannot propose a second link for the same
site product.

### Ignore suggestions or whole products

The **Ignoriši** action on `/pricing/products/product_sync` persistently
hides rows the operator does not want to see again. Send:

```bash
POST /api/v1/sync/ignore
Content-Type: application/json

{"product_id": 12, "site_id": 340}   # one suggested pair
{"product_id": 12}                   # CRM product: do not offer it for the site
{"site_id": 340}                     # site product: do not offer it for CRM
```

The same body sent to `POST /api/v1/sync/unignore` restores it. Ignored
items are listed in the sync comparison API with `filter=ignored`. An
explicit successful link (`POST /api/v1/sync/link`) clears any ignore
decision for that pair and those two products.

### Read raw website text for manual description mapping

The **Dodaj u CRM** dialog on `/pricing/products/product_sync` uses this
read-only endpoint. It returns the WordPress short description, long
description and ACF `included_items` as plain text (HTML stripped) so a human
can copy pieces into the structured description fields:

```bash
GET /api/v1/sync/product_source?site_id=123
```

Response:

```json
{
  "success": true,
  "data": {
    "site_id": 123,
    "name": "GEODYNA 7340 S",
    "url": "https://autoservisnaoprema.com/proizvod/geodyna-7340-s/",
    "short_description": "Kratak opis sa sajta.",
    "description": "Duži opis sa sajta kao običan tekst.",
    "included_items": "Mašina\nPribor"
  }
}
```

Nothing is parsed or saved. It requires the usual pricing session/API key;
site failures return `502`. This is a one-time import helper; linked products
are not updated from the site later.

### Add a CRM product to the site (one-time draft)

`POST /api/v1/sync/add_to_site` creates one WooCommerce product from a CRM
product and links it in the CRM.

```bash
curl -X POST http://localhost:5000/api/v1/sync/add_to_site \
  -H "Authorization: Bearer <pricing_key>" \
  -H "Content-Type: application/json" \
  -d '{"product_id": 123}'
```

Mapping:

* `name` ← CRM product name;
* `short_description` ← subtitle + intro;
* `description` ← specifications table + brand `about` (if present);
* ACF `included_items` ← scope of delivery (Woo `meta_data`, with a WP REST
  ACF fallback);
* featured image ← CRM product image (uploaded to the WordPress Media Library).

Missing sections are omitted. The new site product is created as a **draft**
and the CRM product is linked to it. Live tests require the shop to be
configured with:

* WooCommerce Consumer key/secret with **Read/Write** permissions;
* a WordPress Application Password for a user allowed to upload media.

Response:

```json
{
  "success": true,
  "data": {
    "product_id": 123,
    "site_product_id": 900,
    "site_url": "https://autoservisnaoprema.com/?p=900",
    "site_edit_url": "https://autoservisnaoprema.com/wp-admin/post.php?post=900&action=edit",
    "image_uploaded": true,
    "warnings": []
  }
}
```

Errors are `400` (missing/configuration), `404`, `409` (already linked,
merged, inactive or duplicate site name) or `502` (site request failed).

## WooCommerce Price Push (linked products)

CRM prices are pushed to linked WooCommerce products:

* `regular_price` ← latest `prices.final_price` (net of VAT; prices on both
  sides are net, so there is no tax/currency conversion);
* `sale_price` ← the action (`product_promotions`) active today, otherwise
  cleared (`""`); `date_on_sale_from` / `date_on_sale_to` come from the
  active action's `starts_on` / `ends_on`;
* future (scheduled) actions are NOT sent before they start; the scheduled
  job sends them once they are active;
* linked products without a CRM price are skipped;
* CRM is the source of truth: the manual push overwrites site prices.

The shop URL must use `https://`. Credentials come from
**WooCommerce → Settings → Advanced → REST API → Add key** (Read/Write) and
are entered in **Admin → Website Sync** or through `PUT /api/v1/sync/settings`.

### Push now (admin only)

```bash
curl -X POST http://localhost:5000/api/v1/sync/prices/push \
  -H "Authorization: Bearer <admin_key>" \
  -H "Content-Type: application/json" \
  -d '{"force": true}'
```

`force` defaults to `false`: only products whose desired values changed
since the last successful push (plus previously failed ones) are sent.
`force: true` sends every eligible linked product (this is what the admin
**Push prices now** button does).

Response:

```json
{
  "success": true,
  "data": {
    "ok": true,
    "eligible": 14,
    "pushed": 14,
    "unchanged": 0,
    "skipped": 106,
    "errors": [],
    "force": true,
    "ran_at": "2026-12-15T12:00:00+00:00"
  }
}
```

`errors` is a list of `{product_id, name, site_product_id, error}` entries.
Invalid/missing credentials, HTTP (non-HTTPS) base URL or a failed
preflight get `400` with `success: false`.

Outbound requests are paced so the shop is not hit in bursts: paginated pull
requests pause between pages, push updates run at most two at a time with a
short pause between requests, and transient errors (`429`/`5xx`/timeouts) are
retried with exponential backoff, jitter and `Retry-After` support. Manual
and scheduled pushes share a DB lease, so a push cannot overlap another one.
The `retries` setting is used for both pull pages and push attempts.

### Scheduled push status (read)

```bash
GET /api/v1/sync/prices/status
```

Returns `push_schedule`, `next_run_at`, credential metadata, and the last
scheduled run (`last_run_at`, `last_trigger`, `last_ok_at`, `last_error`,
`last_summary`). The background job runs in the app process (gunicorn
worker), starts when the schedule is On, and only pushes products whose
desired values differ from the last successful push. If the schedule is
Off, the manual button/endpoint still works.
