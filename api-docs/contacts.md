# Contacts (Imenik) API

> Part of [QP-CRM API v1](../API_INSTRUCTIONS.md). Contacts endpoints live on
> the same `/api/v1` base URL and use the same per-user Bearer keys.

Contacts endpoints require the API key holder to have the **contacts** module
grant (or an admin role). The key inherits the user's current UI permissions;
a pricing-only key cannot read or write contacts.

## Object shape

A contact returned by the API has these fields:

```json
{
  "id": 1961,
  "kind": "company",
  "display_name": "Example DOO",
  "first_name": "",
  "last_name": "",
  "jmbg": "",
  "pib": "123456789",
  "mb": "87654321",
  "account": "160-123456-78",
  "billing_address": "Glavna 1",
  "city": "Beograd",
  "postal_code": "11000",
  "country": "Srbija",
  "email": "office@example.com",
  "phone": "060/123-456",
  "job_title": "",
  "notes": "",
  "roles": ["client"],
  "created_at": "2026-12-26T10:00:00+00:00",
  "archived": false
}
```

`GET /api/v1/contacts/{contact_id}` additionally returns:

- `locations` — the contact's **extra** locations (the main address lives on
  the contact fields),
- `documents` — a read-only list of linked offers and rent contracts.

The main address is the contact's `billing_address`, `city`, `postal_code`
and `country`. Extra locations are managed with the nested endpoints below.

## Roles

Valid role keys:

- `client`
- `supplier`
- `employee`
- `external_collaborator`
- `partner`
- `other`

On create, `roles` defaults to `[]`. On update, omit `roles` to keep the
current role, send `[]` (or `null`) to clear it, or send a new array to
replace it. A contact holds **at most one role**; sending more than one role
is rejected with `400` (the field is still an array for compatibility).

## Contact types

Valid `kind` values are `company` and `person`. On create, `kind` defaults to
`company`.

When `kind` is sent on create or update, fields that belong to the other type
are cleared:

- `person` clears `pib`, `mb`, `account`,
- `company` clears `first_name`, `last_name`, `jmbg`.

PIB and MB must be unique among active contacts. A duplicate returns `409`.

`user_id` is not writable through this API.

---

## List/search contacts

```bash
GET /api/v1/contacts
```

Query parameters:

| Parameter | Meaning |
|---|---|
| `search` | Fuzzy search across names, PIB, MB, JMBG, email, phone, city, address, postal code, account and notes. |
| `kind` | `company` or `person`. |
| `role` | One role or comma-separated roles; may be repeated. Matches contacts with **any** listed role. |
| `country` | Exact country value. |
| `include_archived` | `1` / `true` includes archived contacts together with active ones. Default: active only. |
| `page` | 1-based page. Default: `1`. |
| `per_page` | 1–100. Default: `25`. |

Example:

```bash
curl -H "Authorization: Bearer $API_KEY" \
  "http://localhost:5000/api/v1/contacts?search=toyota&kind=company&role=client&per_page=25"
```

Response:

```json
{
  "success": true,
  "data": [
    {
      "id": 5,
      "kind": "company",
      "display_name": "TOYOTA CENTAR DOO",
      "pib": "",
      "mb": "",
      "roles": ["client"],
      "archived": false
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

---

## Get one contact

```bash
GET /api/v1/contacts/{contact_id}
```

Returns the full contact plus `locations` and `documents`:

```json
{
  "success": true,
  "data": {
    "id": 1961,
    "display_name": "Example DOO",
    "roles": ["client"],
    "locations": [
      {
        "id": 42,
        "contact_id": 1961,
        "name": "Magacin",
        "address": "Magacinska 2",
        "city": "Zemun",
        "postal_code": "11080",
        "country": "Srbija",
        "contact_name": "Pera",
        "contact_phone": "060/333",
        "notes": ""
      }
    ],
    "documents": [
      {
        "type": "offer",
        "id": 12,
        "number": "P-2026-012",
        "date": "2026-12-20",
        "client_name": "Example DOO"
      }
    ]
  }
}
```

`documents` is read-only and includes linked offers and rent contracts.

---

## Create a contact

```bash
POST /api/v1/contacts
Content-Type: application/json
```

`display_name` is required. A company example:

```bash
curl -X POST http://localhost:5000/api/v1/contacts \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "display_name": "Example DOO",
    "kind": "company",
    "roles": ["client"],
    "pib": "123456789",
    "mb": "87654321",
    "account": "160-123456-78",
    "billing_address": "Glavna 1",
    "city": "Beograd",
    "postal_code": "11000",
    "country": "Srbija",
    "email": "office@example.com",
    "phone": "060/123-456",
    "notes": ""
  }'
```

A person example:

```bash
curl -X POST http://localhost:5000/api/v1/contacts \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "display_name": "Petar Petrović",
    "kind": "person",
    "roles": ["external_collaborator"],
    "first_name": "Petar",
    "last_name": "Petrović",
    "jmbg": "0101990123456",
    "job_title": "Serviser"
  }'
```

Returns `201 Created` with the full contact detail.

---

## Update a contact

```bash
PUT or PATCH /api/v1/contacts/{contact_id}
Content-Type: application/json
```

Both `PUT` and `PATCH` are **partial**: omitted fields stay unchanged. Send
`null` to clear a text field.

```bash
curl -X PATCH http://localhost:5000/api/v1/contacts/1961 \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "phone": "060/999-000",
    "email": "new@example.com",
    "roles": ["supplier"],
    "notes": null
  }'
```

Details:

- Omit `roles` to keep the current role.
- Send `roles: []` (or `null`) to clear roles.
- At most one role is allowed; more than one is rejected with `400`.
- Sending `kind` clears fields that belong to the other type.
- Blank `display_name` is rejected.
- Invalid kind or role values are rejected with `400`.
- PIB/MB conflicts with another active contact return `409`.

---

## Archive and unarchive

```bash
POST /api/v1/contacts/{contact_id}/archive
POST /api/v1/contacts/{contact_id}/unarchive
```

Archive is the normal way to retire a contact. No request body is required.
The endpoints return the updated contact.

There is **no hard-delete endpoint in the API**. The UI's guarded delete flow
is intentionally not exposed here.

---

## Extra locations

The contact's main address is stored on the contact and can be changed with
the contact update endpoint. The endpoints below manage only **extra**
locations.

### List locations

```bash
GET /api/v1/contacts/{contact_id}/locations
```

Response:

```json
{
  "success": true,
  "data": {
    "contact_id": 1961,
    "main_address": {
      "address": "Glavna 1",
      "city": "Beograd",
      "postal_code": "11000",
      "country": "Srbija"
    },
    "locations": [
      {
        "id": 42,
        "contact_id": 1961,
        "name": "Magacin",
        "address": "Magacinska 2"
      }
    ]
  }
}
```

### Get one location

```bash
GET /api/v1/contacts/{contact_id}/locations/{location_id}
```

### Add a location

```bash
curl -X POST http://localhost:5000/api/v1/contacts/1961/locations \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Magacin",
    "address": "Magacinska 2",
    "city": "Zemun",
    "postal_code": "11080",
    "country": "Srbija",
    "contact_name": "Pera",
    "contact_phone": "060/333",
    "notes": ""
  }'
```

`name` is required. Returns `201 Created`.

### Update a location

```bash
PUT or PATCH /api/v1/contacts/{contact_id}/locations/{location_id}
```

Partial update; omitted fields stay unchanged. `name` remains required after
merging with the stored values.

### Delete a location

```bash
DELETE /api/v1/contacts/{contact_id}/locations/{location_id}
```

Deletion returns `409` if any equipment/roba still references the location.

---

## Error responses

Standard API error shape:

```json
{
  "success": false,
  "error": "Human-readable explanation"
}
```

Common statuses:

| Status | Meaning |
|---|---|
| 200 | Success |
| 201 | Contact or location created |
| 400 | Invalid JSON, invalid kind/role, missing display_name/name, invalid field value |
| 401 | Missing Authorization header and no session |
| 403 | Invalid API key or key holder has no contacts module access |
| 404 | Contact or location not found |
| 409 | Duplicate PIB/MB, or deleting a location that equipment uses |

---

## Notes for AI agents

- Use `GET /api/v1/openapi.json` for the machine-readable schema.
- Prefer `search` + pagination instead of downloading all 2000+ contacts.
- Provide exactly one role when a contact must appear in a role-filtered
  picker (e.g. `employee` for the offer owner picker).
- On updates, prefer `PATCH` or partial `PUT`; do not rewrite unchanged fields.
- Never send `user_id` expecting a write; it is managed in the Admin UI.
- Use `archive` instead of trying to delete. There is no delete endpoint.
- When changing `kind`, remember the other-type fields are cleared.
- Extra locations are separate from the main address. Do not try to delete
  the main address through `/locations`; update the contact instead.
