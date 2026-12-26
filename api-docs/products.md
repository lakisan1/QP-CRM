# Products API

> Part of [QP-CRM API v1](../API_INSTRUCTIONS.md). Use this file for product,
> structured-description and product-delete operations.

## List/Search Products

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

## Get Single Product

```bash
GET /api/v1/products/1
```

**Response:** Same as above, single object in `data`.

## Get Product Photo

```bash
GET /api/v1/products/1/photo
```

Returns the image file directly (JPEG).

## Create Product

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

## Structured description fields (recommended for AI/MCP product entry)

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

`product_code` is an optional free-text external ID / catalogue code (vendor sku, kataloški broj) on the product. It is shown in the offer product picker label, but never copied into offer items or PDFs. On update, absent = keep current, empty string = clear.

`item_type` is REQUIRED on create: one of `proizvod`, `usluga`, `softver`,
`deo`, `dodatna_oprema`. On update, absent = keep current; present must be
one of those values.

**Response:** `409 Conflict` if a product with the same name already exists.

## Update Product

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

## Convert legacy descriptions (AI/MCP)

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

## Delete Product

```bash
DELETE /api/v1/products/1
```

Deletes the product, all associated prices, and the photo file.

---
