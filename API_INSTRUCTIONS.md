# QP-CRM API v1 — AI Agent Instructions

This document describes how to interact with the QP-CRM REST API for managing products, categories, and brands.

## Base URL

```
http://<server-ip>:5000/api/v1
```

## Authentication

All endpoints (except `/health`) require an API key passed as a Bearer token:

```
Authorization: Bearer <api_key>
```

One kind of key is accepted:

1. **Per-user API keys.** Issued in **Admin Panel → API Keys** by an
   admin, bound to a user account. Every API request is logged in the API audit
   log **with that username**, and revoking a user's key (or deactivating the
   user) cuts access immediately. The raw key is shown **exactly once** at
   issue time — store it in your integration immediately; it cannot be
   re-displayed (only a `abcdef123456…` prefix is kept for identification).

The former legacy global key was **removed** (2026-09-16): it no longer
authenticates anything, and integrations still sending it receive 403 —
issue a per-user key instead.

A key whose holding user has been deactivated is rejected (403) even though the
key record itself still exists.

### Getting a per-user key

1. Log in as an **admin** and open **Admin → API Keys** (the *API Keys* link in
   the Admin Panel header).
2. Pick the user the key will act as (only active users are listed) and an
   optional label, then click **Issue** and confirm with your own admin
   password.
3. Copy the key from the success message **immediately** — it is shown exactly
   once; only its SHA-256 hash and a 12-character prefix (`abcdef123456…`) are
   stored, so it can never be re-displayed.
4. Send it in the `Authorization` header on every request:

   ```
   Authorization: Bearer <api_key>
   ```

   No CSRF token is needed: the API authenticates by this Bearer header, not by
   a session cookie.
5. Revoke or re-enable a key any time from the same page. Every authenticated
   call is written to the API audit log attributed to the key's user, and
   revoking the key (or deactivating its user) cuts access immediately.

---

## Endpoints

### Health Check (no auth)

```bash
GET /api/v1/health
```

**Response:**
```json
{"success": true, "message": "API v1 is running", "version": "1.0.0"}
```

---

### Products

#### List/Search Products

```bash
GET /api/v1/products?search=drill&brand=DeWalt&category=Tools&status=aktivan&page=1&per_page=25
```

All query parameters are optional. `status` defaults to `aktivan`; use a
concrete value (`privremen`, `neaktivan`) or `all` for a management view.
Merged-away source rows are never returned. Search also matches saved alias
names. Pass `unlinked=1` (or `exclude_linked=1`) to return only products
without a website link — the Product Sync link dialog uses this so it never
offers an already-paired product.

**Response:**
```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "name": "Cordless Drill XR",
      "description": "20V MAX cordless drill",
      "description_structured": null,
      "category": "Tools",
      "brand": "DeWalt",
      "website_url": "https://example.com/products/cordless-drill-xr",
      "manufacturer_url": "https://dewalt.com/products/drill-xr",
      "product_code": "DW-XR-2233",
      "item_type": "proizvod",
      "extra_urls": [null, null, null],
      "status": "aktivan",
      "photo_path": "cordless_drill_xr.jpg",
      "photo_url": "/api/v1/products/1/photo",
      "current_price": 249.99,
      "current_discount_price": 199.99,
      "promotion_ends_on": "2026-12-31"
    }
  ],
  "pagination": {
    "page": 1,
    "per_page": 25,
    "total": 1,
    "total_pages": 1
  }
}
```

#### Get Single Product

```bash
GET /api/v1/products/1
```

**Response:** Same as above, single object in `data`.

#### Get Product Photo

```bash
GET /api/v1/products/1/photo
```

Returns the image file directly (JPEG).

#### Create Product

**Using JSON (recommended; structured description):**
```bash
curl -X POST http://localhost:5000/api/v1/products \
  -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "New Product",
    "category": "Tools",
    "brand": "DeWalt",
    "manufacturer_url": "https://dewalt.com/drill",
    "product_code": "DW-12345",
    "item_type": "proizvod",
    "photo_url": "https://example.com/image.jpg",
    "description_structured": {
      "subtitle": "Compact cordless drill",
      "intro": "Short introduction explaining what the product is and what it is used for.",
      "specifications": [
        {"parameter": "Voltage", "specification": "20 V"},
        {"parameter": "Max. torque", "specification": "65 Nm"}
      ],
      "scope_of_delivery": ["Drill", "Battery", "Charger"]
    },
    "extra_urls": [
      "https://example.com/video-1",
      "https://example.com/gallery-2"
    ]
  }'
```

**Using multipart (photo file upload; legacy raw `description`):**
```bash
curl -X POST http://localhost:5000/api/v1/products \
  -H "Authorization: Bearer <key>" \
  -F "name=New Product" \
  -F "description=Description" \
  -F "category=Tools" \
  -F "brand=DeWalt" \
  -F "item_type=proizvod" \
  -F "photo=@/path/to/image.jpg"
```

`name` and `item_type` are required. Returns `201 Created`.

#### Structured description fields (recommended for AI/MCP product entry)

For every new product, send `description_structured` instead of the raw
`description` string. The server stores it as the source of truth and
generates the Markdown `description` used by offers, search and the website.

| Field | Type | Meaning |
|---|---|---|
| `subtitle` | string, optional | Stored in structured data/API but **not** included in the generated or printed description (the offer already shows the product name). Aim for about 60 visible characters; warning above 90. |
| `intro` | string, optional | Introductory text. Markdown is allowed. Aim for about 300 visible characters; warning above 450. |
| `specifications` | array of `{parameter, specification}`, optional | Technical specification rows. First value is the parameter/name, second is the specification/value. Recommended 8 rows; warning above 12. Around 35 visible characters per cell is the print target. |
| `scope_of_delivery` | array of strings, optional | Items in the box. Recommended 4 items; warning above 8. Around 70 visible characters per item is the print target. |
| `extra_urls` | array of up to 3 URL strings, optional | Website-only links (videos, galleries, etc.). They are stored on the product and are **never** copied into offers. Use `null` or omit unused positions. |

Rules for AI/MCP tools:

- Do **not** send the product title, a `PROIZVOĐAČ:` line, section headings
  (`TEHNIČKE SPECIFIKACIJE`, `OBIM ISPORUKE`) or Markdown tables. The server
  generates all of those from `name`, `intro`, `specifications` and
  `scope_of_delivery`. `subtitle` is kept as separate structured/API data and
  is not printed.
- Put bullet characteristics into `specifications` rows — one row per
  characteristic, first field = name, second field = description.
- Put links in `extra_urls`, never inside `intro`. Extra URLs are not part of
  the generated description and do not appear in offers.
- Empty sections are omitted automatically. All entered rows are kept; there
  is no minimum row count.
- The limits above are quality/print warnings, not API errors. The API does
  not reject a longer description, but keep the values within the targets when
  writing.
- JSON only for structured fields: use `Content-Type: application/json`.
  Multipart requests still accept only the legacy raw `description` field.
- Do not send both `description` and `description_structured`. If both are
  sent, `description_structured` wins.

The create response contains:

- `description` — generated Markdown (the value consumed by offers/website),
- `description_structured` — the normalized structured object,
- `extra_urls` — the three stored website-only link slots.

MCP tools and other AI clients can discover the same schema in
`GET /api/v1/openapi.json` under
`components.schemas.StructuredDescription` and the product create/update
request bodies, together with the description-conversion endpoints.

For backward compatibility, sending only `description` still stores a legacy
free-text description. On update, sending a raw `description` switches a
structured product back to legacy mode and clears its structured data.

`website_url` is READ-ONLY: it is copied automatically from the site link
established in `/pricing/products/product_sync` (autoservisnaoprema.com) and
is not accepted on create/update. `manufacturer_url` remains an optional
manual link. Both appear only on product pages (pricing list, sale product
view) — they are never copied into offer items or offer PDFs.

`current_discount_price` is the active private-sale action (Akcija) price for
today; it is null when no action is running. Actions are date-bounded and
managed from the product's price page, not through the price-history write
endpoints. `promotion_ends_on` is the last day of the active action.

`product_code` is an optional free-text external ID / catalogue code (vendor sku, kataloški broj) on the product, same visibility rule: product pages only, never in offers. On update, absent = keep current, empty string = clear.

`item_type` is REQUIRED on create: one of `proizvod`, `usluga`, `softver`,
`deo`, `dodatna_oprema`. On update, absent = keep current; present must be
one of those values.

**Response:** `409 Conflict` if a product with the same name already exists.

#### Update Product

```bash
PUT /api/v1/products/1
```

Same fields as create. Send only the fields you want to update. All fields are optional — omitted fields keep their current values.

Structured-description updates replace the whole `description_structured`
object when it is present. To change only one part, first `GET` the product,
edit the object you got back, then `PUT` the complete object. Omitting
`description_structured` keeps the current structured description. Sending a
raw `description` string switches the product back to legacy mode.

```bash
curl -X PUT http://localhost:5000/api/v1/products/1 \
  -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Updated Name", "category": "New Category"}'
```

Example of a structured-description + extra-links update:

```bash
curl -X PUT http://localhost:5000/api/v1/products/1 \
  -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{
    "description_structured": {
      "subtitle": "Compact cordless drill",
      "intro": "Updated introductory text.",
      "specifications": [
        {"parameter": "Voltage", "specification": "20 V"},
        {"parameter": "Max. torque", "specification": "70 Nm"}
      ],
      "scope_of_delivery": ["Drill", "Battery", "Charger"]
    },
    "extra_urls": [
      "https://example.com/video-1",
      "https://example.com/gallery-2"
    ]
  }'
```

`extra_urls` follows the same replace-all rule when present. Send an empty
array to clear all three links. When absent (or `null`), existing links are
kept.

#### Convert legacy descriptions (AI/MCP)

The conversion used by the product form's **„Konvertuj u strukturirani opis“**
button is exposed through three API endpoints. All of them are JSON-only.
`dry_run` defaults to `true` everywhere — preview first, save explicitly with
`{"dry_run": false}`.

**1. Parse arbitrary legacy text without touching a product**

```bash
POST /api/v1/products/parse-description
Content-Type: application/json

{
  "description": "**Mašina X**\nPROIZVODJAC: ...\n\nUvod...",
  "product_name": "Mašina X"
}
```

Returns `description_structured`, generated `description`, `recognized`,
`recognized_sections` (specifications / scope_of_delivery) and `warnings`.
Nothing is written to the database. `product_name` is optional; when supplied,
it is used to strip a matching title line and generate the preview.

**2. Preview or apply conversion of one product**

```bash
POST /api/v1/products/1/convert-description
Content-Type: application/json

{}
```

This uses the stored `products.description` and returns
`original_description`, `description`, `description_structured`, `recognized`
and `warnings`. With `{"dry_run": false}` it saves the converted description
and returns `"saved": true`. A product that already has
`description_structured` (or has no legacy description) returns `409`.

**3. Preview or apply conversion for many products**

```bash
POST /api/v1/products/convert-descriptions
Content-Type: application/json

{
  "product_ids": [1, 2, 3],
  "dry_run": true
}
```

Omit `product_ids` to select every non-merged product that still has a legacy
description. `dry_run` defaults to `true`. With `dry_run: false` all eligible
rows are saved in one request. Already structured, merged, missing and empty
products are skipped and reported in `data.results`; the summary returns
`processed`, `saved`, `skipped`. Batch results include the generated
description and `description_structured` but not the full old description —
use the single-product endpoint when you need the original text returned.

Recommended AI/MCP flow:

1. `GET /api/v1/products?status=all` and select products whose
   `description_structured` is `null`.
2. Call the batch endpoint with `dry_run: true`, or call the single-product
   endpoint for detailed comparison.
3. Review `recognized`, `warnings` and `description_structured`.
4. Apply with `dry_run: false` — or call
   `PUT /api/v1/products/<id>` with the reviewed `description_structured`.

The parser is conservative: the old title line and `PROIZVOĐAČ:` line are
dropped, feature bullets and Markdown tables become specifications, the
`OBIM ISPORUKE` / `U KOMPLETU DOLAZI` bullets become scope items, and
everything else goes into `intro`. If no specifications or scope section is
recognized, the entire old text is placed in `intro` and a warning is
returned; nothing is discarded from the database until you apply the
conversion.

#### Delete Product

```bash
DELETE /api/v1/products/1
```

Deletes the product, all associated prices, and the photo file.

---

### Categories

#### List Categories

```bash
GET /api/v1/categories
GET /api/v1/categories?search=tool
```

**Response:**
```json
{
  "success": true,
  "data": [
    {
      "category": "Tools",
      "import_percent": 0.07,
      "margin_percent": 0.40,
      "domestic_transport": 50.0,
      "default_extras": 0.0,
      "warranty_percent": 0.0,
      "service_percent": 0.0,
      "instalation": 0.0,
      "traning": 0.0,
      "other": 0.0
    }
  ]
}
```

**Note:** Percentage values are stored as fractions (0.07 = 7%). When creating/updating, you can pass either `7` or `0.07` — values > 1.0 are automatically divided by 100.

#### Create/Update Category

```bash
POST /api/v1/categories
Content-Type: application/json

{
  "category": "Tools",
  "import_percent": 7,
  "margin_percent": 40,
  "domestic_transport": 50,
  "default_extras": 0,
  "warranty_percent": 2,
  "service_percent": 5,
  "instalation": 100,
  "traning": 0,
  "other": 0
}
```

Only `category` is required. All other fields default to `0`. If a category with that name already exists, it is updated (upsert behavior).

#### Delete Category

```bash
DELETE /api/v1/categories/Tools
```

Returns `409 Conflict` if any products use this category.

---

### Brands

#### List Brands

```bash
GET /api/v1/brands
GET /api/v1/brands?search=dew
GET /api/v1/brands?with_about=1
```

**Response:**
```json
{
  "success": true,
  "data": ["DeWalt", "Makita", "Bosch"]
}
```

`with_about=1` returns objects instead of names:

```json
{
  "success": true,
  "data": [
    {"name": "Bosch", "about": "O proizvođaču tekst..."}
  ]
}
```

#### Get Brand

```bash
GET /api/v1/brands/Bosch
```

Returns `{"success": true, "data": {"name": "Bosch", "about": "..."}}`.
`about` is the brand's **O proizvođaču** text (empty string when unset).

#### Create Brand

```bash
POST /api/v1/brands
Content-Type: application/json

{"name": "NewBrand", "about": "O proizvođaču tekst..."}
```

Duplicate names are silently ignored (returns 201 with the name).
The optional `about` field is stored as the brand's **O proizvođaču** text.

#### Update Brand

```bash
PUT /api/v1/brands/Bosch
Content-Type: application/json

{"about": "Novi tekst o proizvođaču..."}
```

Updates the **O proizvođaču** text on an existing brand. Send an empty string
to clear it. The field is currently informational / for future device
creation from CRM; it is not included in offers or PDFs.

#### Delete Brand

```bash
DELETE /api/v1/brands/NewBrand
```

Returns `409 Conflict` if any products use this brand.

---

### Website Sync Settings

The product sync (`/pricing/products/product_sync`) pulls products from a
WordPress shop's public REST API. Its connection parameters can be changed
from **Admin → Website Sync** or through this API (the same values, one
validator). Overrides are stored in `global_settings` and take effect on the
next sync request — no restart.

#### Get effective settings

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

#### Update settings (admin only)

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

#### Search unlinked website products

The CRM → site **Poveži** dialog searches the last website snapshot:

```bash
GET /api/v1/sync/site_products?search=EAE&limit=50
```

Only site products that are **not** linked to a CRM product are returned
(`id`, `name`, `url`, `brand_name`, `cat_name`). Already linked products are
always excluded, so this endpoint cannot propose a second link for the same
site product.

#### Ignore suggestions or whole products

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

#### Read raw website text for manual description mapping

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

#### Add a CRM product to the site (one-time draft)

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

### WooCommerce Price Push (linked products)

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

#### Push now (admin only)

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

#### Scheduled push status (read)

```bash
GET /api/v1/sync/prices/status
```

Returns `push_schedule`, `next_run_at`, credential metadata, and the last
scheduled run (`last_run_at`, `last_trigger`, `last_ok_at`, `last_error`,
`last_summary`). The background job runs in the app process (gunicorn
worker), starts when the schedule is On, and only pushes products whose
desired values differ from the last successful push. If the schedule is
Off, the manual button/endpoint still works.

### OpenAPI Spec

```bash
GET /api/v1/openapi.json
```

Returns an OpenAPI 3.0 specification that AI tools can use for function-calling/discovery.

---

## Error Responses

All errors follow this format:

```json
{
  "success": false,
  "error": "Human-readable error message"
}
```

| HTTP Status | Meaning |
|-------------|---------|
| 200 | Success |
| 201 | Created |
| 400 | Validation error (missing fields, invalid data) |
| 401 | Missing or malformed Authorization header |
| 403 | Invalid API key |
| 404 | Resource not found |
| 409 | Conflict (duplicate name, resource in use) |

---

## Common Workflows

### Create a product with photo from URL
```bash
curl -X POST http://localhost:5000/api/v1/products \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "Hammer Drill", "category": "Tools", "brand": "Bosch", "photo_url": "https://example.com/drill.jpg"}'
```

### Search + update a product
```bash
# Find it
curl -H "Authorization: Bearer $API_KEY" "http://localhost:5000/api/v1/products?search=Hammer"

# Update it
curl -X PUT http://localhost:5000/api/v1/products/5 \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"description": "Updated description", "category": "Power Tools"}'
```

### Create a category with defaults
```bash
curl -X POST http://localhost:5000/api/v1/categories \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"category": "Machines", "import_percent": 5, "margin_percent": 35, "domestic_transport": 100}'
```

---

## Notes for AI Agents

1. **Search is fuzzy**: The `search` parameter on products uses SQL `LIKE '%term%'`, so partial matches work.
2. **Pagination**: Default is 25 items per page, max 500. Use `page` and `per_page` to iterate through large datasets.
3. **Photo upload**: For file uploads, use `multipart/form-data` with field name `photo`. For URL downloads, pass `photo_url` in JSON.
4. **Category/brand names in delete**: URL-encode special characters. The API auto-decodes them.
5. **Duplicate handling**: Product names are case-insensitive unique. Attempting to create a duplicate returns 409.
6. **Percentage values**: When creating categories, pass percentages as you'd naturally write them (e.g., `7` for 7%). The API handles conversion. When reading, values are returned as fractions (e.g., `0.07`).
