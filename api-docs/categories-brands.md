# Categories and brands API

> Part of [QP-CRM API v1](../API_INSTRUCTIONS.md). Use this file for
> categories and brands.

## Categories

### List Categories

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
      "category": "Tools"
    }
  ]
}
```

**Note:** Categories are now a pure product taxonomy used for classification,
filtering and search. Pricing defaults (import %, warranty %, service %,
margin %) live on the brand and are configured in the Pricing UI (Brands
page). Legacy pricing fields in a category payload are ignored.

### Create/Update Category

```bash
POST /api/v1/categories
Content-Type: application/json

{
  "category": "Tools"
}
```

Only `category` is required. If a category with that name already exists, the
call is a no-op.

### Delete Category

```bash
DELETE /api/v1/categories/Tools
```

Returns `409 Conflict` if any products use this category.

---

## Brands

### List Brands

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

### Get Brand

```bash
GET /api/v1/brands/Bosch
```

Returns `{"success": true, "data": {"name": "Bosch", "about": "..."}}`.
`about` is the brand's **O proizvođaču** text (empty string when unset).

### Create Brand

```bash
POST /api/v1/brands
Content-Type: application/json

{"name": "NewBrand", "about": "O proizvođaču tekst..."}
```

Duplicate names are silently ignored (returns 201 with the name).
The optional `about` field is stored as the brand's **O proizvođaču** text.

### Update Brand

```bash
PUT /api/v1/brands/Bosch
Content-Type: application/json

{"about": "Novi tekst o proizvođaču..."}
```

Updates the **O proizvođaču** text on an existing brand. Send an empty string
to clear it. The field is currently informational / for future device
creation from CRM; it is not included in offers or PDFs.

### Delete Brand

```bash
DELETE /api/v1/brands/NewBrand
```

Returns `409 Conflict` if any products use this brand.

---
