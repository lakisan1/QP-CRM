# 🔄 Updating — QP-CRM (Docker)

An update swaps **only the code** (the image). Your data — users, passwords,
offers, contracts, images — lives in server folders (`app_data/`,
`app_assets/`, `static/img/`) and is **never touched**.

---

## Mode 1 — Manual (one command) ✅ recommended

In the folder containing `docker-compose.yml` and `deploy.sh`:

```bash
git pull          # pulls a newer deploy.sh/compose if they changed (optional)
./deploy.sh
```

`deploy.sh` automatically:
1. takes a **database backup** → `backups/pre-deploy-<date>.db` (if the backup fails, the update is aborted — nothing is touched)
2. records the current version → `backups/last-deployed-tag` (the rollback point)
3. pulls the new image (`docker compose pull`)
4. recreates the container on the new image
5. waits for the healthcheck (~90 s) and reports

If it prints `qp-crm is healthy` — the update succeeded. Done.

### If something goes wrong — rollback

```bash
./rollback.sh
```

Returns to the version that was running before the update (and takes its own
backup before returning). Data stays as it is. Once a fixed version ships,
run `./deploy.sh` again.

> The scripts work without build capacity on the server: the image is pulled
> from `ghcr.io/lakisan1/qp-crm:latest`, not built on the server.

---

## Mode 2 — Fully automatic (Watchtower) 🤖

Want updates to happen **by themselves**, with nobody running anything?
[Watchtower](https://containrrr.dev/watchtower/) is a small helper container
that periodically checks whether a newer image exists and, if so, does
exactly what `deploy.sh` does (pull + recreate).

### Setup (once)

Create a file `docker-compose.override.yml` **next to** the main
`docker-compose.yml` (the repo ships an example: `watchtower-compose.example.yml`)
with this content:

```yaml
services:
  watchtower:
    image: containrrr/watchtower
    container_name: watchtower
    restart: unless-stopped
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      # (optional) Docker login for a PRIVATE image — NOT needed for a public one:
      # - ~/.docker/config.json:/config.json:ro
    environment:
      # checks every day at 04:00; `@hourly`, `@daily`, `@weekly` also work
      - WATCHTOWER_SCHEDULE=0 0 4 * * *
      # remove the old image after an update (keeps the disk clean)
      - WATCHTOWER_CLEANUP=true
      # restart ONLY labeled containers (never touches the rest of the machine):
      - WATCHTOWER_LABEL_ENABLE=true
    labels:
      # Watchtower watches ONLY containers carrying this label:
      - com.centurylinklabs.watchtower.enable=true
```

> ⚠️ Note: `WATCHTOWER_LABEL_ENABLE=true` means Watchtower updates ONLY
> containers that carry the `com.centurylinklabs.watchtower.enable=true`
> label. The repository example (`watchtower-compose.example.yml`) already
> includes that label on the `app` service — if you write the override by
> hand, add it too:
>
> ```yaml
> services:
>   app:
>     labels:
>       - com.centurylinklabs.watchtower.enable=true
> ```

Start it:

```bash
docker compose up -d
```

From then on: every new image on `ghcr.io/lakisan1/qp-crm:latest` (which CI
pushes only after all tests pass) is automatically pulled and applied at 04:00.

### Why manual mode is still the "safer" one

Automation is convenient, but:
- updates arrive **without you choosing the moment** (work hours vs. night)
- rollback still exists (`./rollback.sh`), but you have to notice the problem yourself

Recommendation: **manual** on the production instance (`./deploy.sh` whenever
you hear about a new version), **automatic** on a test/team instance.

---

## First run after this update (v1.9.0)

No manual database migration is required. Magacin v2 creates its new stock
tables automatically on first start (`stock_units`, `stock_balances`,
`stock_obligations`, `stock_orders`, `stock_ledger`). Legacy equipment tables
stay untouched and are not imported automatically; on the main database they
were empty before this release.

### Magacin v2

- New three-tab warehouse: **Menadžer**, **Magacioner**, **Servis**. Everyone
  with access to Magacin sees all tabs; role-gating per tab is intentionally
  not enabled.
- **Menadžer**: product card list with SQL pagination, fuzzy product search
  (name, alias, code, ID, brand, category), cascading brand/category filters,
  item-type filters, **Treba poručiti** and **Naručeno**. Temporary products
  are opened from a button to the existing pricing queue instead of a local
  filter.
- **Isporučeno neplaćeno**: devices and quantity products in one table, with
  delivery date, newest-first ordering, payment-status chips
  (Neplaćeno / Pozajmica / Kapara) and PDF print. The list is SQL-paginated.
- **Magacioner**: grouped home screen; one **Stanje** table with type,
  product, S/N, location, quantity, owed and on-hand columns; fuzzy product
  search, deterministic normalized S/N search, brand/category/location
  filters, live spinner and SQL pagination. No 5000-row cap.
- **Isporuka / premeštanje**: quantity sources show only locations that
  actually hold stock and the quantity is capped to the selected location.
  Serial selects load the first 200 options immediately and search the server
  for the rest, so larger serial sets are reachable.
- **Povrat od kupca**: customer first, then product; quantity return is capped
  to the quantity the customer holds; serial return chooses Service or
  Permanent. Quantity returns are allocated automatically across the
  customer's oldest obligations and each allocation is recorded on the
  ledger. A return larger than a single obligation is therefore safe.
- **Servis**: only devices currently at our service, with entry date/time,
  PDF print, pagination, and confirmation before returning a device to the
  customer. Devices enter service through **Povrat od kupca**.
- **Brzi unos artikla**: temporary-product form with no brand/category,
  required item type (N/A or Proizvod/Deo/Dodatna oprema with SN/quantity
  hint), optional catalogue code with a note that it is not a serial number,
  live fuzzy suggestions while typing name or code, duplicate name/code
  blocking, and confirmation before save.
- **Print**: new warehouse PDF forms for stock, manager list, unpaid list,
  service and product card. PDFs are generated on demand and are not stored;
  every form shows the generation date/time and uses A4 landscape.
- **Pozajmica** is a new payment status (purple, treated as unpaid).
- **Imenik**: the Magacin card is read-only; return actions are performed in
  Magacin. **Uvezi postojeći** is available from the home, return, delivery
  and transfer screens; new stock/import screens link to the yellow temporary
  article action at the bottom.
- Fuzzy search also covers contacts. S/N matching remains deterministic
  (separator/case normalization only, no edit-distance) by design.

### Pagination across the CRM

- Product lists, manager product list, unpaid deliveries, stock, service,
  contacts, linked documents, offers, rent contracts, pricing, sale, quick
  update, TEMP queue and audit log apply `LIMIT/OFFSET` in SQL.
- Contact typo-fallback results now respect the requested page.
- Temporary 500-row caps on product/contact detail cards were removed;
  service and stock lists are paginated instead of truncated.

---

## First run after this update (v1.8.3)

No manual database migration is required. The new offer-owner column is
additive; existing offers stay valid.

### Offers

- New **Zaduženi za ponudu** field in the offer form, between Musterija and
  the offer information. It is a searchable directory picker limited to
  active people with the **Zaposleni** or **Spoljni saradnik** role;
  recently used people are listed first.
- The field is mandatory by default (templates are exempt). **Admin → Offer
  Settings** has a checkbox to turn it off, plus a **Ponude bez zaduženog**
  section for bulk-assigning old offers.
- Existing offers without an owner show **Nije dodeljeno** in the offer list
  and offer view; they can still be viewed and printed, and must be assigned
  before any further save (or from the admin bulk screen).
- The responsible person is shown in the offer list and offer view; it is
  internal and is not printed on the customer PDF.
- In the directory, a person's **Povezani dokumenti** now includes offers
  where they are responsible (role column: Klijent / Zaduženi), with the
  offer date. The document list is paginated for every contact, including
  customers.
- Merging or deleting contacts keeps the owner links safe; a contact that is
  still responsible for an offer cannot be deleted.

### Contacts (Imenik)

- A contact now holds **at most one role** (single-select searchable dropdown). The
  API rejects more than one role with `400`. Existing multi-role rows stay as
  they are until edited and saved.
- Role labels are consistent in the form, list, filters and badges
  (Klijent, Dobavljač, Zaposleni, Spoljni saradnik, Partner, Ostalo).
- The offer customer picker lists only contacts with the **Klijent** role;
  the offer owner picker lists only **Zaposleni** and **Spoljni saradnik**.
- **Povezani dokumenti** is paginated using the global items-per-page setting.

### Pricing

- The new-price form shows **Šifra proizvoda** under the page title (larger
  font) so the product code is visible while entering prices.

### API

- Contacts API docs and OpenAPI now document the single-role rule; sending
  more than one role returns `400`.

---

## First run after this update (v1.8.2)

No manual database migration is required.

### Contacts (Imenik)

- Duplicates moved into a separate **Duplikati** tab with asynchronous scanning
  and a loading indicator. The scanner was optimized from roughly 10.5 seconds
  to about 0.1 seconds on the current 2000+ contact base.
- Ignoring a pair no longer triggers a recompute; it is handled in place and
  the pair moves to the **Ignorisani** filter. Saved ignores can be undone
  individually.
- New **Spoji / uporedi…** merge screen: choose which contact remains, choose
  conflicting field values, choose the main address, and optionally save the
  other address as an extra location. The address checkbox is off by default.
  The richer contact (more complete data, PIB/MB bonus) is the default primary
  contact; **⇄ Zameni uloge** still allows manual override.
- Offers, rent contracts, roles, extra locations and goods/equipment links are
  re-linked to the surviving contact. Linked offers and contracts keep their
  frozen client snapshots.
- A contact can be hard-deleted from its detail page only when it has no
  linked offers, rent contracts, rent clients, equipment, stock movements or
  equipment-referenced locations. Confirmation requires typing `delete`, and
  the check is enforced server-side.
- Contact detail copy was shortened, and the locations table plus **Dodaj
  lokaciju** now share one card.

### Contacts API v1

The public `/api/v1` API now exposes contacts:

- `GET`/`POST /api/v1/contacts`
- `GET`/`PUT`/`PATCH /api/v1/contacts/{id}`
- `POST /api/v1/contacts/{id}/archive` and `/unarchive`
- `GET`/`POST /api/v1/contacts/{id}/locations`
- `GET`/`PUT`/`PATCH`/`DELETE /api/v1/contacts/{id}/locations/{location_id}`

API keys inherit module grants: contacts endpoints require the `contacts`
grant, products/categories/brands/sync require `pricing`, and admins bypass
module grants. There is no hard-delete API endpoint. OpenAPI now documents all
contacts routes and schemas.

### API documentation

- `API_INSTRUCTIONS.md` is now a concise index for humans and AI agents.
- Detailed docs are split into `api-docs/contacts.md`,
  `api-docs/products.md`, `api-docs/categories-brands.md`,
  `api-docs/website-sync.md` and `api-docs/errors-workflows.md`.
- `README_API.md` is now an API landing page pointing to the index and focused
  docs.

---

## First run after this update (v1.8.1)

No manual database migration is required.

### Products and search

- Product search now ignores spaces as well as case, diacritics and
  punctuation, so `test 12` finds `test1209` and `EE E25` finds `EE-E25`.
- Product code labels are now **Šifra** / **Šifra proizvoda** (product list,
  edit form, price history, Sale and pickers); the internal database id is no
  longer shown as an ID.
- On the Products list, next to **Zastarela cena**, there is a new **TEMP**
  filter with a live count. The count is orange while there are active TEMP
  products and neutral at zero. A product leaves the filter after it gets a
  real brand/category or is archived.
- Selected brand/category filters now appear as removable chips on Products,
  Quick Update and Sale, matching the offer form.
- Required field labels are red only while empty; once filled they turn
  neutral, as on the price form.

### Contacts (Imenik)

- The Imenik search now refreshes the list and result count after at least
  three characters are typed, without pressing Enter or the search button.

### Offers

- The customer location picker is visible under the customer picker when the
  selected customer has two or more locations. It also loads and preselected
  on existing offers, and a location change updates the address snapshot
  before auto-save.
- **Novi proizvod (TEMP)** now really adds the created/reused product to the
  current offer, using the quantity, price and discount from the add-item
  form.
- The printed offer summary hides the global discount row when the discount
  is 0%. The active custom PDF template on this installation was updated too.
  If another installation uses an old custom template, apply the same
  `{% if offer.discount_percent and offer.discount_percent > 0 %}` condition
  around its summary discount row.

---

## First run after this update (v1.8.0)

No manual database migration is required.

### Read this before deploying on the public server

This release activates the stronger login protection and expires the PWA
cache. The public instance must run behind the HTTPS reverse proxy with:

```env
QP_HTTPS_ONLY=1
QP_PUBLIC_DOMAIN=crm.example.com
QP_APP_BIND=127.0.0.1   # when nginx is on the same host
```

and nginx must send `X-Forwarded-Proto` and `X-Forwarded-For`. Without the
proxy headers the application sees the nginx address as every visitor's IP.
The login throttle is 5 failed attempts per account (warning after the 3rd)
and 20 failed attempts per source IP, each blocking for 15 minutes; a wrong
proxy setup would therefore make all users share that counter.

After the update verify:

- login response `Set-Cookie` contains `Secure`;
- login response contains `Strict-Transport-Security`;
- `/robots.txt` returns 200;
- `/offer/api/nbs_eur_rate` redirects to login instead of returning 200;
- `/api/v1/products` without a key still returns 401.

### Pricing and actions

- The price date is now the **effective date**: current price is the newest
  row dated today or earlier; future rows are shown as **Zakazana**. New
  prices must start today or later and there is one price per product/date.
- Price validation rejects negative amounts and invalid numeric input in
  both the price form and Quick/bulk update.
- A scheduled Akcija uses the regular price effective on its start date;
  its discount, cost and profit are based on that date. It must remain below
  every regular price in its window, and future regular prices that would
  break an open action are rejected until the action is changed or stopped.
- The promotion form preview follows the selected start date; price history
  shows a small **Zakazana** badge on future rows.

### Security and access

- Login audit/lockout with warning on the 3rd failure and a 15-minute block
  after 5 failures per account; IP-wide limit is 20 failures/15 min.
- New security headers on all responses, `/robots.txt`, noindex on the login
  surface, and the public NBS exchange-rate endpoint now requires login.
- API Bearer keys now require the `pricing` module grant; admin still
  bypasses module checks.
- Raw HTML in Markdown fields is escaped before rendering.
- Sensitive admin actions re-check the currently logged-in admin's password.

### Backups, images, offers and contacts

- Full backup/restore and factory reset use WAL-safe SQLite snapshots;
  restore validates the archive and takes a pre-restore snapshot.
- Deploy records an immutable SHA/digest rollback reference; rollback pulls
  the exact recorded reference.
- New product image filenames never overwrite an existing file; delete,
  rename and cleanup keep images referenced by historical offers.
- Offer payment presets are restored on edit, new contacts return to the
  selected offer, free-text items are accepted, and auto-save no longer
  drops edits made while a request is in flight.
- Contact editing preserves the existing kind when the field is omitted.
- PWA cache bumped to `v3`.

If you are updating from v1.6.1 or earlier, the v1.7.0 notes below also
apply.

---

## First run after this update (v1.7.0)

No manual database migration is required.

### Pricing calculation and price form

- Every price-writing path now uses the same calculation: import % applies to
  purchase price + extras, margin is calculated on the base total, domestic
  transport is charged on top of the margin, and selling below total cost is
  blocked in the price form, Quick Update and bulk updates.
- The price form is reorganized into numbered sections with a live server
  preview, clearer totals, required-field pills and a loss warning. The full
  formula and change checklist live in `PRICING_FORMULA.md`.

### Product list

- Columns are reordered to **Image → Product → Current price → Action →
  Category → Brand → Actions**, so the current price and active/scheduled
  action sit next to the product.
- Clicking the product image, product name, current price or Akcija opens the
  product's price and action history. The name and Akcija cells are fully
  clickable, while Website/Manufacturer links remain clickable inside them.
- Hover underlines are removed from product-list links.

### Akcija (promotion) form

- The form is split into **Trenutna cena**, **Uslovi akcije** and
  **Akcijska cena** sections.
- It now shows the current regular price, total cost and **current profit**
  before the action, then calculates the live action discount, profit and
  margin with localized amounts and a short explanation of both formulas.

### Offers

- The Artikli add panel is back in a sticky left column beside the items
  table; the totals sit below it in the same sticky column.
- Move and Delete are merged into one compact **Akcije** column, freeing
  horizontal space for the product description.
- Long offer-item descriptions are clamped to three lines with an ellipsis.
  A blue down chevron marks expandable descriptions; clicking the row's
  description or chevron opens the full text.

---

## First run after this update (v1.6.1)

No manual database migration is required.

### Installed web-app icon (PWA)

- The installed app icons (192 and 512 px) are now rendered live from the
  current **app logo** (or a customized **App Favicon**) instead of being a
  static snapshot. Admin → Branding changes therefore also change the
  installed app icon.
- This fixes the case where the manifest icons answered 404 on a server whose
  `static/img` bind mount did not contain the icon files, which left the
  installed web app without its logo.
- The service-worker cache version was bumped (`v2`); the icons themselves are
  served network-only so they never stay stale after a logo change.

---

## First run after this update (v1.6.0)

No manual database migration is required.

### More flexible product / device search

- Product and device lookup now normalizes **case, diacritics and
  punctuation** on both sides. For example, a product named `EE-E25` is found
  by typing `ee25`, `EE-25`, `EEE25` or the full `EE-E25`.
- The same normalized search is used on **Pricing → Products**, **Quick
  Update**, **Sale / Pricelist**, the **offer product pickers** and the
  product API (as well as the Warehouse device search/pickers).

---

## First run after this update (v1.5.5)

No manual database migration is required.

### Product list tags

- On **Pricing → Products** and **Sale / Pricelist**, all product tags
  (status, item type and qty/serialized tracking) are now shown in their own
  row below the product name and above the ID / website / manufacturer line.

### Brand / category filter choices

- On **Pricing → Products**, the cascading brand/category choices now ignore
  inactive products while **Prikaži neaktivne** is off. A brand/category
  combination cannot appear in the filters when its only products are
  inactive (which previously made the cascade look wrong for some brands and
  categories).

---

## First run after this update (v1.5.4)

No manual database migration is required.

### Cascading brand / category filters

- On **Pricing → Products**, **Quick Update**, **Sale / Pricelist**, the
  **offer product filter** and the **Warehouse device table**, choosing a
  brand limits the category list to categories that exist for that brand.
- Choosing a category limits the brand list to brands that contain that
  category.
- If a brand + category combination has no products, the category is reset
  automatically so the UI never shows an impossible filter state.

---

## First run after this update (v1.5.3)

No manual database migration is required.

### Pricing UI

- Editing a brand now prefills **all** current values — import %, warranty %,
  service % and margin % — together with the brand name and description,
  instead of leaving the numeric fields empty.
- Removed the explanatory text below the brand suggestions panel and on the
  Categories page.

---

## First run after this update (v1.5.2)

No manual database migration is required. On first boot the app runs its
idempotent schema migrations: it creates the `categories` taxonomy (copying
category names from products and from the retired
`category_pricing_defaults` table) and adds the four brand pricing-default
columns. The old `category_pricing_defaults` table stays untouched for
rollback compatibility and is no longer read.

### Pricing defaults and bulk update

- **Brands now store pricing defaults**: import %, warranty %, service % and
  margin %. They are edited on the Brands page and can be filled from
  reviewable suggestions derived from each brand's latest product prices.
- **New price prefill**: the first price for a product prefills those four
  values from its brand; later prices keep prefilling from the product's own
  previous price. All remaining cost fields start empty and must be entered
  explicitly (an explicit `0` is accepted).
- **Quick / bulk update**: besides the purchase-price percentage, selected
  brand parameters can be applied to every product matching the current
  brand / category / search filter, with a preview before confirming.
- **Categories are a pure taxonomy**: they are used only for classification,
  filtering and search; pricing defaults live on brands and in each product's
  price history.

### Brands and Categories pages

- The **Brand name** / **Category name** field is now live search: typing
  filters the table below and shows autocomplete suggestions; selecting a
  suggestion opens that brand/category for editing. The old separate search
  box was removed.
- Edit mode shows a clear `Edit brand: …` / `Izmeni kategoriju: …` title and
  a blue **Save Edit** button. Add mode keeps the green
  **Save brand** / **Save category** button.

### Offers

- The offer product pickers (offer edit form and offer-list "Artikal" filter)
  now show the product's **code** (`product_code`) after the name instead of
  the internal id. The code is still never copied into offer items or PDFs.

### Contacts / Imenik

- Creating a contact starts with the **Pravno lice / Fizičko lice** choice;
  only then does the three-column form appear (Osnovni podaci / Lični podaci
  ili Firma / Kontakt podaci).
- Roles are a multi-select dropdown with **Client** preselected by default.
- The **Dodaj lokaciju** form is now a separate card below the locations
  table; the header contains only the Imenik tab (new contact is the
  **+ Novi kontakt** button on the list page).

### Sale pricelist

- The search/filter UI now matches `/pricing/products`: a **Filteri** popover
  for brand/category, live search with result count, multi-select item-type
  chips, the **Zastarela cena** chip and a reset action at the bottom. The
  unused sort dropdown was removed.

---

## First run after this update (v1.5.1)

No manual database migration is required. On first boot the app creates one
small table, `offer_number_counters`, used by automatic offer numbering.
Automatic numbering is off by default and existing offers are never renamed.

### Offer naming

- **Admin → Offer Settings → Offer Naming** now has **Enable Automatic Offer
  Numbering** (off by default). **Allow Duplicate Offer Numbers** moved into
  this card too.
- New offers get a unique number in the format `PO-YYMMNNNN` (for example
  `PO-26010001`). `YYMM` is taken from the offer date when the number is
  assigned; the 4-digit sequence resets every calendar year. The number is
  frozen after assignment and deleted numbers are not reused.
- Turning automatic numbering on forces duplicate offer numbers off; the two
  options are mutually exclusive. Toggling the option does not reset the
  yearly counter — turning it back on continues from the saved counter.
  The form shows a warning and asks for confirmation before saving a toggle.
- Existing offers keep their current (including free-form) names. In
  automatic mode the offer form shows the number as a locked AUTO value
  instead of an editable field.

### Admin / offer form

- The admin main tab is now **General**; offer-specific settings live under
  **Admin → Offer Settings** (Offer Defaults, Offer Naming, Email
  Configuration, Text Presets). Admin header labels are now Audit, Warehouse
  and Rent Templates.
- Company Branding stacks PDF Footer Image and App Favicon below the navbar
  logo.
- The offer date is under the offer number. **Sačuvaj kao šablon** moved to
  the fixed footer with the print actions. **Kreiraj ponudu** is
  left-aligned; in the customer card **Izmeni** sits above the customer info
  and **+ Dodaj novu musteriju** is a smaller blue button below the picker
  with a confirmation prompt.
- The unused **Offer → Uporedi ponude** (Compare Offers) tool was removed;
  `/offer/compare` returns 404. It stored no data.

---

## First run after this update (v1.5.0)

No manual database migration is required. On first boot the app adds the
`site_products.sku` column (WooCommerce SKU snapshot) and creates the small
tables used by persistent **Ignoriši** decisions on the Product Sync page.

### Product Sync

- WooCommerce **SKU** is mapped to the CRM **šifra** (`product_code`) in both
  directions: SKU is captured from the site (snapshot + Store API fallback)
  when adding a product to CRM, and the CRM code is sent as SKU when creating
  a product on the site.
- The comparison table shows only the CRM **šifra** under the CRM name; the
  internal IDs and site ID are no longer displayed there.
- Suggestions, **Ignoriši**, bidirectional **Poveži** and the **Ignorisani**
  filter are available as before.

### Sale pricelist

- The `/sale/pricelist` table mirrors `/pricing/products` without the edit
  actions: the product name opens its description, the current price shows
  its date, and website/manufacturer links are shown when present.

### Price settings / stale prices

- **Admin → Price settings** (`/admin/price_settings`) replaces the old
  rounding-rules page title; `/admin/rounding_rules` remains a working alias.
- New **Zastarele cene** setting: on/off plus days (`1–999`, default `180`).
  A price is stale when its current price date is at least that many days
  old.
- **Zastarela cena** filter is available on `/pricing/products`,
  `/sale/pricelist` and `/pricing/products/quick_update`.
- Stale prices show red pills around the price date and value; the price
  history page shows a warning for a stale current price.
- The offer form shows a small internal **„Zastarela cena“** hint in the
  product picker; nothing is added to offer PDFs.

---

## First run after this update (v1.4.1)

No manual migration is required. The Product Sync comparison table now shows
the CRM product **ID** and **šifra** (`product_code`) under the CRM name, and
the website product **Sajt ID** under the site name, making manual pairing
easier.

---

## First run after this update (v1.4.0)

No manual database migration is required. On first boot the app creates two
small tables for persistent **Ignoriši** decisions on the Product Sync page
(`site_sync_ignored_pairs`, `site_sync_ignored_products`).

### Product Sync

- Pair suggestions are now fuzzy/aggressive (diacritics, punctuation, model
  variants, article codes in names, aliases and `product_code`), and one
  product can be offered several candidates.
- **Ignoriši** hides a suggested pair, or a whole CRM-only / site-only
  product from future offers. Ignored items are under the **Ignorisani**
  filter and can be restored there.
- **Poveži** works in both directions (site -> CRM and CRM -> site).
- Link dialogs only offer products that are not already linked.
- Main table search also matches CRM aliases/`product_code`/numeric id and
  site brand/category/id.

### Product list

- The **Trenutna cena** column now shows the date of the current price row
  (`od DD.MM.YYYY` / configured date format). Editing the price date updates
  the shown date.

---

## First run after this update (v1.3.0)

No manual database migration is required. On first boot the app runs its
idempotent schema migrations for the new structured product-description
fields, product lifecycle, and Website Sync tables. `deploy.sh` still takes
its pre-deploy backup first; the first boot may simply take a few seconds
longer.

### Optional Website Sync setup

No extra encryption key is required: WooCommerce/WordPress credentials are
encrypted with a key derived from the existing app secrets (`QP_SECRET_KEY`
if set, otherwise `ADMIN_SECRET_KEY`). An optional `QP_CRED_KEY` can be set
for a dedicated key; if it is changed later, the stored site credentials must
be entered again. If the fallback app secret changes, the same applies.

If `QP_SECRET_KEY` was not set before this update, the merged app now uses
`ADMIN_SECRET_KEY` as its session-signing fallback instead of the development
default, so existing browser sessions are logged out once.

1. Open **Admin → Website Sync** and enter:
   - the WooCommerce **Consumer key + secret** with **Read/Write**
     permissions (used for price push and product creation);
   - for **Dodaj na sajt** with images, a WordPress username and
     **Application Password** (WordPress user profile → Application
     Passwords). The WooCommerce key alone cannot upload local image files.
2. The automatic price-push schedule is **off** by default. Configure it if
   wanted; no cron job is needed.

### Product descriptions and images

- Existing products keep their legacy free-text descriptions; converting
  them is optional (product edit form, or the API conversion endpoints).
- Newly uploaded CRM product images are capped at **1000×1500** (the shop's
  current large-image size). Existing images are not changed or upscaled.
- Image uploads to the shop and the `Dodaj na sajt` action are one-time
  manual actions; linked product descriptions are not refreshed
  automatically later.

### Bare-metal installs

Install the new `cryptography` dependency (`pip install -r requirements.txt`)
and restart. The scheduler starts from `qp_crm.main`; manual gunicorn setups
should use `--config gunicorn.conf.py`.

---

## What an update does NOT do

- **Does not touch data** — the database, passwords, offers, images are on disk, outside the image
- **Does not change `.env`** — your secret keys stay as they are
- **Does not delete old versions** — `rollback.sh` can always go back
  (clean up old images manually: `docker image prune -f`)

## Common situations

| Situation | Fix |
|---|---|
| `deploy.sh` prints *backup FAILED* | Nothing was touched — check disk space (`df -h`), then run it again |
| Update stuck (container unhealthy) | `./rollback.sh` — returns the previous version |
| `git pull` error (local changes) | It warns and continues — only the image pull matters |
| I need a specific version | `./rollback.sh sha-<commit>` (every build gets such a tag) |

## Updating through the admin panel (a button in the UI)?

There is deliberately **no** update button in the admin panel. A container
cannot safely replace itself (a container restarting itself kills the very
process performing the update — the update would be left half-done). Server
scripts are the reliable way: `./deploy.sh` (or Watchtower for full automation).
