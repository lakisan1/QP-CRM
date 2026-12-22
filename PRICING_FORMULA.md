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
base_total       = base_price + extras + (base_price × import%)
cost_total       = base_total × (1 + warranty% + service%)
                   + domestic_transport + instalation + traning + other
calculated_price = base_total × (1 + margin%) + domestic_transport
final_price      = apply_rounding(calculated_price)
profit_final     = final_price − cost_total
```

Important consequences:

- **Import% applies only to `base_price`**, not to `extras`.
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
base_total       = 1000 + 100 + 100                   = 1,200
cost_total       = 1200 × 1.08 + 50 + 20 + 10 + 5     = 1,381
calculated_price = 1200 × 1.30 + 50                   = 1,610
final_price      = rounded 1,610                      = 1,700 (default UP bracket)
profit_final     = 1700 − 1381                        = 319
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
