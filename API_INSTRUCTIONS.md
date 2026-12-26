# QP-CRM API v1 — AI Agent Index

This is the entry point for AI agents and integrations. Endpoint details are
split by domain so you can load only the section you need. The OpenAPI spec is
the machine-readable counterpart.

## Base URL

```
http://<server-ip>:5000/api/v1
```

Local development: `http://localhost:5000/api/v1`.

## Authentication

All endpoints except `/health` require a per-user API key as a Bearer token:

```
Authorization: Bearer <api_key>
```

Per-user keys are issued in **Admin → API Keys**. Each key acts as its holder:

- every request is attributed in the API audit log,
- revoking the key or deactivating the holder cuts access immediately,
- the raw key is shown exactly once (only its hash and a 12-character prefix
  are stored).

The legacy global API key was removed and no longer authenticates anything.

### Module access

A key inherits the holder's module permissions:

| API area | Required module grant |
|---|---|
| Products, categories, brands, website sync | `pricing` |
| Contacts (Imenik) | `contacts` |

Admins bypass module grants. A staff key without the relevant grant receives
`403`.

### Getting a key

1. Log in as an admin and open **Admin → API Keys**.
2. Choose the active user the key acts as, add an optional label, and confirm
   with your admin password.
3. Copy the key immediately. Send it on every request as
   `Authorization: Bearer <api_key>`.
4. No CSRF token is needed for `/api/v1`: it authenticates by Bearer header,
   not by a session cookie. Logged-in browser sessions with the required
   module grant may also call the API for same-origin UI feeds.

## Documentation map

| File | Read this when you need |
|---|---|
| [`api-docs/contacts.md`](api-docs/contacts.md) | Reading/creating/updating contacts, archiving, and managing extra locations (Imenik). |
| [`api-docs/products.md`](api-docs/products.md) | Product CRUD, structured descriptions, description conversion, product deletion. |
| [`api-docs/categories-brands.md`](api-docs/categories-brands.md) | Category and brand CRUD. |
| [`api-docs/website-sync.md`](api-docs/website-sync.md) | Website sync settings, product matching, ignore/link flows, WooCommerce price push. |
| [`api-docs/errors-workflows.md`](api-docs/errors-workflows.md) | Error format, status codes, common curl workflows, agent notes. |

For a new integration, start with the domain file you need, then use
`GET /api/v1/openapi.json` for exact schemas and tool/function-calling
metadata. Do not load every domain file unless the task crosses domains.

## Endpoint map

### Health and discovery

| Method | Path | Notes |
|---|---|---|
| `GET` | `/api/v1/health` | Public health check. |
| `GET` | `/api/v1/openapi.json` | OpenAPI 3.0 spec (public). |

### Contacts (Imenik) — requires `contacts` grant

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/contacts` | List/search contacts with filters and pagination. |
| `POST` | `/api/v1/contacts` | Create a contact. |
| `GET` | `/api/v1/contacts/{contact_id}` | Get contact with roles, extra locations and linked documents. |
| `PUT`, `PATCH` | `/api/v1/contacts/{contact_id}` | Partial update. |
| `POST` | `/api/v1/contacts/{contact_id}/archive` | Archive a contact. |
| `POST` | `/api/v1/contacts/{contact_id}/unarchive` | Return an archived contact to active status. |
| `GET`, `POST` | `/api/v1/contacts/{contact_id}/locations` | List or add extra locations. |
| `GET`, `PUT`, `PATCH`, `DELETE` | `/api/v1/contacts/{contact_id}/locations/{location_id}` | Read, update or delete one extra location. |

See [`api-docs/contacts.md`](api-docs/contacts.md) for field rules, examples and
the distinction between the main address and extra locations.

### Products — requires `pricing` grant

| Method | Path | Purpose |
|---|---|---|
| `GET`, `POST` | `/api/v1/products` | List/search or create products. |
| `GET` | `/api/v1/products/{product_id}` | Get one product. |
| `PUT` | `/api/v1/products/{product_id}` | Update a product. |
| `DELETE` | `/api/v1/products/{product_id}` | Delete a product with prices and photo. |
| `GET` | `/api/v1/products/{product_id}/photo` | Get the product photo file. |
| `POST` | `/api/v1/products/parse-description` | Parse a legacy description for preview. |
| `POST` | `/api/v1/products/convert-description` | Convert one product description. |
| `POST` | `/api/v1/products/convert-descriptions` | Batch-convert descriptions. |

### Categories and brands — requires `pricing` grant

- Categories: `GET`/`POST /api/v1/categories`, `DELETE /api/v1/categories/{name}`.
- Brands: `GET`/`POST /api/v1/brands`,
  `GET`/`PUT`/`DELETE /api/v1/brands/{name}`.

### Website sync — requires `pricing` grant

- Settings: `GET`/`PUT /api/v1/sync/settings`.
- Price push: `GET /api/v1/sync/prices/status`,
  `POST /api/v1/sync/prices/push`.
- Site feeds and matching: `/api/v1/sync/fetch`, `/sync/table`,
  `/sync/site_products`, `/sync/product_info`, `/sync/product_source`.
- Link/ignore actions: `/sync/link`, `/sync/unlink`, `/sync/ignore`,
  `/sync/unignore`, `/sync/add_product`, `/sync/add_to_site`.

## Quick checks

```bash
# Health (no auth)
curl http://localhost:5000/api/v1/health

# Contacts (contacts-granted key)
curl -H "Authorization: Bearer $API_KEY" \
  "http://localhost:5000/api/v1/contacts?search=toyota&per_page=25"

# Products (pricing-granted key)
curl -H "Authorization: Bearer $API_KEY" \
  "http://localhost:5000/api/v1/products?search=drill&per_page=25"
```

## Conventions

- JSON responses use `{"success": true, "data": ...}`.
- Errors use `{"success": false, "error": "..."}`.
- List endpoints use `page` and `per_page` and return a `pagination` object.
- `/api/v1` is authenticated by Bearer key (or a same-origin session with the
  required module grant), not by CSRF tokens.
- Writes to contacts and products can create audit-log rows attributed to the
  key holder.
- Product endpoints accept JSON and, where documented in
  [`api-docs/products.md`](api-docs/products.md), multipart form data.
  Contacts and location endpoints accept JSON objects.

For status codes, error examples and common curl flows, see
[`api-docs/errors-workflows.md`](api-docs/errors-workflows.md).
