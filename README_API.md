# QP-CRM REST API (v1)

The API is exposed under `/api/v1` and authenticated with per-user Bearer API
keys issued in **Admin → API Keys**.

## Start here

- **[API index / AI agent instructions](API_INSTRUCTIONS.md)** — base URL,
  authentication, module grants, endpoint map and links to detailed docs.
- **Detailed endpoint files** for focused context:
  - [Contacts / Imenik](api-docs/contacts.md)
  - [Products](api-docs/products.md)
  - [Categories and brands](api-docs/categories-brands.md)
  - [Website sync and WooCommerce price push](api-docs/website-sync.md)
  - [Errors, workflows and agent notes](api-docs/errors-workflows.md)
- **OpenAPI 3.0 spec (runtime):**
  `http://<server-ip>:5000/api/v1/openapi.json`

## Minimum example

```bash
curl -H "Authorization: Bearer $API_KEY" \
  "http://192.168.1.34:5000/api/v1/contacts?search=toyota&per_page=25"
```

Different endpoint groups require different module grants:

- products, categories, brands and website sync require the **pricing** grant;
- contacts require the **contacts** grant;
- admins bypass module grants.

See the [API index](API_INSTRUCTIONS.md) for the full endpoint map and
[contacts docs](api-docs/contacts.md) for create/update/archive/location
examples.
