# Errors, workflows and agent notes

> Part of [QP-CRM API v1](../API_INSTRUCTIONS.md).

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
| 403 | Invalid API key, or the key holder lacks the required module grant |
| 404 | Resource not found |
| 409 | Conflict (duplicate name/registry number, resource in use) |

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

### Create a category
```bash
curl -X POST http://localhost:5000/api/v1/categories \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"category": "Machines"}'
```

---

## Notes for AI Agents

1. **Search is fuzzy**: The `search` parameter on products uses SQL `LIKE '%term%'`, so partial matches work.
2. **Pagination**: Default is 25 items per page, max 500. Use `page` and `per_page` to iterate through large datasets.
3. **Photo upload**: For file uploads, use `multipart/form-data` with field name `photo`. For URL downloads, pass `photo_url` in JSON.
4. **Category/brand names in delete**: URL-encode special characters. The API auto-decodes them.
5. **Duplicate handling**: Product names are case-insensitive unique. Attempting to create a duplicate returns 409.
6. **Pricing defaults**: Category endpoints no longer store percentages. Brand
   defaults (import/warranty/service/margin) are managed in the Brands page of
   the Pricing UI; product price history remains the source for the remaining
   price fields.
