# Magacin — Faza 1: šema i servisni sloj

Datum: 2026-12-30
Status: implementirano na grani `magacin-v2` (backend); UI nije diran.
Izvor pravila: `planning/MAGACIN-UI-UX.md`.

## Pristup

Stari `equipment` / `stock_movements` / `reservations` / `equipment_shortfalls`
model ostaje netaknut dok novi UI ne bude spreman za preuzimanje. Novi model
živi u zasebnim tabelama, pa stare stranice i stari testovi rade i dalje.

Glavna baza nema magacinske podatke; dev test podaci se brišu i prave novi.
Nema migracije starih magacinskih redova.

## Tabele

### `stock_obligations` — zaduženja (proizvod, ne S/N)

- `product_id`, `qty`, `delivered_qty`, `returned_qty`
- `customer_contact_id`, `payment_status` (`unpaid` / `loan` / `deposit` / `paid`; `loan` = Pozajmica, dodato 31.12.2026)
- `state` (`open` / `ordered`), `ordered_at`
- `note`, `created_at`, `created_by`
- nema veze sa konkretnom turom; `open qty = qty - delivered_qty - returned_qty`

### `stock_orders` — porudžbine / ture

- `product_id`, `qty`, `received_qty`
- `ordered_at`, `expected_at`, `note`, `created_at`, `created_by`, `cancelled_at`
- dve ture istog proizvoda = dva reda
- delimičan prijem = `received_qty` raste; `u dolasku = qty - received_qty`

### `stock_units` — serijska fizička roba

- `product_id`, `serial_number`, `serial_norm` (UNIQUE)
- `status`: `in_stock` / `delivered` / `loaned` / `test_demo` / `in_service` / `scrapped`
- `location_kind` (`warehouse` / `employee` / `customer`), `location_id`
- `contact_location_id` (lokacija kupca), `owner_contact_id`
- `obligation_id` (veza na zaduženje kada je isporučen)
- `created_at`, `created_by`, `arrived_at`, `delivered_at`, `scrapped_at`, `note`

### `stock_balances` — količinska roba po lokaciji

- PK `(product_id, location_kind, location_id)`, `qty`
- samo interne lokacije: magacin/vozilo (`warehouse`) i zaposleni/spoljni
  saradnik (`employee`); roba kod kupca nije naše stanje.

### `stock_ledger` — kretanja

- `product_id`, `unit_id` ili `qty`
- `from_kind`/`from_id`, `to_kind`/`to_id` (NULL = spolja / rashod)
- `reason`: initial, purchase_in, transfer, sale, loan, test_demo, return,
  permanent_return, service_in, service_out, scrap, stocktake_adjustment
- `obligation_id`, `order_id`, `note`, `moved_at`, `moved_by`

### `warehouses.kind`

Dodato `kind` (`warehouse` / `vehicle`). Seed `Kombi` je vozilo; zaposleni i
spoljni saradnici se čitaju iz `contacts` + `contact_roles`
(`employee` / `external_collaborator`) — nisu redovi u `warehouses`.

## Servis: `qp_crm/services/stock_service.py`

- `normalize_serial`, `find_unit_by_serial`
- `list_internal_locations`
- `create_unit`, `transfer_unit`, `scrap_unit`
- `add_quantity_stock`, `transfer_quantity`, `quantity_balance`
- `create_obligation`, `mark_obligation_ordered`, `set_obligation_payment`
- `create_order`, `receive_order`
- `deliver_unit`, `deliver_quantity`
- `issue_unit_to_customer` (loaned/test_demo), `return_unit_to_service`,
  `return_service_unit_to_customer`
- `permanent_return_unit`, `permanent_return_quantity`
- `product_summary` (`stock`, `obligations`, `incoming`, `shortage`, `free`),
  `list_units`, `list_orders`, `list_obligations`, `unit_history`,
  `product_history`

Pravila:

- S/N je obavezan kod ulaza; normalizacija briše separatore i case, ali ne
  cifre; jedan drugačiji broj = drugi uređaj; `serial_norm` je globalno
  jedinstven.
- Stanje ne sme u minus. Manjak se vidi kao `shortage`.
- Nema brisanja; ispravke su nova kretanja/stanja.
- Kupac/plaćanje su na zaduženju; S/N se vezuje za zaduženje tek na isporuci.
- Servis čuva vlasnika (kupca); trajni povrat skida vlasnika i vraća robu na
  naše stanje. Finansije/refund se ne vode ovde.
- Zaposleni/spoljni saradnik može biti lokacija; roba tu ostaje naše stanje.
- Zaduženje je na nivou proizvoda i nema vezu sa konkretnom turom.

## Ne radi još u Fazi 1

- Novi UI / tabovi.
- Pregled „isporučeno-neplaćeno“ i arhiva (podaci postoje, upiti za UI kasnije).
- Popis, uvoz starih uređaja, Imenik stock tab, spajanje kontakata.
- Brisanje starog modela i starih ruta.

## Verifikacija

- `venv/bin/python -m pytest tests/warehouse_v2 -q` → 12 passed
- `venv/bin/python -m pytest tests/ -q` → 990 passed, 3 skipped
