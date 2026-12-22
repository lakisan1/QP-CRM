# Pricing formula — where it lives and how to change it

This document describes the regular (selling) price calculation used by the
Pricing module. There is **one implementation** and every price-writing path
calls it:

**`qp_crm/services/pricing_service.py` → `calculate_price()`**

If the business rules for a selling price change, change that function (plus
the tests described below). Do not copy the formula into routes, templates or
JavaScript again.

## The formula

Inputs are the price form fields. Percent fields are stored as fractions
(`0.20` = 20 %); absolute fields are amounts in the price currency.

```
base_total       = (base_price + extras) × (1 + import%)
cost_total       = base_total × (1 + warranty% + service%)
                   + domestic_transport + instalation + traning + other
calculated_price = base_total × (1 + margin%) + domestic_transport
final_price      = apply_rounding(calculated_price)
profit_final     = final_price − cost_total
```

Important consequences:

- **Import% applies to `base_price + extras`**.
- **Margin% is calculated on `base_total`** (purchase + import + extras).
- **Domestic transport is charged on top of the margin** (added to the
  calculated price). It remains in `cost_total`, so it cancels out of profit
  instead of reducing the margin.
- Warranty%, service% and the other absolute costs (installation, training,
  other) are cost-side deductions from profit. They are not included in the
  margin base.
- A manual `final_price` entered in the form replaces the rounded calculated
  price; it is still compared against `cost_total`.

### Example

`base_price = 1,000`, `extras = 100`, `import = 10%`, `warranty = 5%`,
`service = 3%`, `domestic_transport = 50`, `instalation = 20`,
`traning = 10`, `other = 5`, `margin = 30%`:

```
base_total       = (1000 + 100) × 1.10                = 1,210
cost_total       = 1210 × 1.08 + 50 + 20 + 10 + 5     = 1,391.80
calculated_price = 1210 × 1.30 + 50                   = 1,623
final_price      = rounded 1,623                      = 1,700 (default UP bracket)
profit_final     = 1700 − 1391.80                     = 308.20
```

## Where it is used

| Path | Code |
|---|---|
| New price / edit price / "save as new" | `qp_crm/pricing/routes/prices.py` (`new_price`, `edit_price`) |
| Quick Update and bulk purchase-price update | `qp_crm/pricing/routes/products.py` (`_compute_price_values`) |
| Live preview while typing in the price form | `POST /pricing/price-preview` in `prices.py`, called by `price_form.html` |
| Rounding rule | `qp_crm/services/pricing_service.py` → `apply_rounding()` |

The price form no longer contains its own JavaScript copy of the formula or
its own rounding. It asks the server preview endpoint, so Python and the
browser can never drift apart.

## Below-cost protection

Selling below cost is blocked:

- **New price / edit price / save as new**: the save is rejected with an
  error showing the loss. Increase the margin or enter a higher final price.
- **Quick Update**: the row is skipped and an error is shown.
- **Bulk purchase-price update**: the product is listed under skipped
  products with the reason "would be sold below cost" and is not written.
- **Live preview**: the profit turns red and a warning shows the loss amount.

The check uses the actual effective final price (manual override included)
against `cost_total`.

## Percent limits

Import, warranty and service are limited to 0–100 %. Margin is limited to
0–10,000 % because the new formula could otherwise make a profitable price
impossible when warranty + service percentages are high. The limits are in
`PRICE_PERCENT_LIMITS` in `qp_crm/pricing/routes/prices.py` (server) and the
`margin_percent` input in `price_form.html` (browser).

## Changing the formula

1. Edit `calculate_price()` in `qp_crm/services/pricing_service.py`.
2. If new fields or changed limits are involved, update
   `qp_crm/pricing/routes/prices.py` (form parsing / routes) and
   `price_form.html`.
3. Update this document and the example.
4. Update/add tests in `tests/pricing/test_price_formula.py`.
5. Run at least:

```bash
python -m pytest -q tests/pricing
```

## Existing data

Price rows store the computed columns (`base_total`, `cost_total`,
`calculated_price`, `final_price`, `profit_final`) at the moment they are
saved. Changing the formula does **not** rewrite old price rows or offers;
it applies to new saved prices and to the next Quick/bulk recalculation.
Existing offers keep their frozen `final_price`.

Formula changes that alter the displayed values must also be mentioned in
`FEATURES.md` (and in the release notes under `UPDATE.md` when a release is
prepared).

## Price date and current price

The date in the price form is the price's **effective date** (Europe/Belgrade
business day):

- the current price is the newest row whose date is **today or earlier**;
- a future-dated row is a scheduled price: it appears as scheduled but is
  not used as the current price, offer price or site push price until that
  day. A scheduled action (Akcija) does see it: its "regular at start"
  snapshot and its discount are based on the regular price effective on the
  action's start date, not on today's price;
- a new price must start today or later, and there can be only one price per
  product/date. Adding another price for the same day redirects to the
  existing row so it can be edited instead;
- editing an existing historical row is allowed only while its date is left
  unchanged; moving it to another date follows the same "today or later"
  and one-price-per-day rules.

An action price must be below the regular price on every day of the action
window. A future regular price that would make an open action equal to or
below its regular price is rejected while the action is open, with a message
to edit/stop the action first. A same-day price drop still stops an open
action, as before.

The current-price rule lives in
`qp_crm/services/pricing_service.py::current_price_id_subquery` (SQLite
`local_today()`).
