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
names.

**Response:**
```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "name": "Cordless Drill XR",
      "description": "20V MAX cordless drill",
      "category": "Tools",
      "brand": "DeWalt",
      "website_url": "https://example.com/products/cordless-drill-xr",
      "manufacturer_url": "https://dewalt.com/products/drill-xr",
      "product_code": "DW-XR-2233",
      "item_type": "proizvod",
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

**Using JSON (no photo or photo from URL):**
```bash
curl -X POST http://localhost:5000/api/v1/products \
  -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "New Product",
    "description": "Product description",
    "category": "Tools",
    "brand": "DeWalt",
    "manufacturer_url": "https://dewalt.com/drill",
    "product_code": "DW-12345",
    "item_type": "proizvod",
    "photo_url": "https://example.com/image.jpg"
  }'
```

**Using multipart (photo file upload):**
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

```bash
curl -X PUT http://localhost:5000/api/v1/products/1 \
  -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Updated Name", "category": "New Category"}'
```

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
```

**Response:**
```json
{
  "success": true,
  "data": ["DeWalt", "Makita", "Bosch"]
}
```

#### Create Brand

```bash
POST /api/v1/brands
Content-Type: application/json

{"name": "NewBrand"}
```

Duplicate names are silently ignored (returns 201 with the name).

#### Delete Brand

```bash
DELETE /api/v1/brands/NewBrand
```

Returns `409 Conflict` if any products use this brand.

---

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