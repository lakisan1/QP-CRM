"""Pricing calculation services (Phase 2 stage 4).

apply_rounding moved verbatim from pricing/app.py (including its inline
import math); pricing/app.py imports it back so route call sites and the
existing test imports keep working.
"""

from qp_crm.shared.db import get_db


from decimal import Decimal, ROUND_HALF_UP


PRICE_COEFFICIENT_FIELDS = (
    "import_percent",
    "warranty_percent",
    "service_percent",
    "margin_percent",
    "domestic_transport",
    "instalation",
    "traning",
    "other",
)

# Small tolerance so float artefacts on an exactly break-even price do not
# block a save.
LOSS_EPSILON = 1e-9


def current_price_id_subquery(product_id_expr="p.id"):
    """SQL subquery for the price effective on the current business day.

    A price row's date is its *effective* date. Future-dated rows are
    scheduled prices: they must not become "current" early, and a backdated
    row must not override a newer effective price. The business day is
    Europe/Belgrade via the SQLite ``local_today()`` helper.
    """
    return (
        "(SELECT id FROM prices "
        f"WHERE product_id = {product_id_expr} "
        "AND date <= local_today() "
        "ORDER BY date DESC, id DESC LIMIT 1)"
    )


def calculate_price(base_price, extras, coefficients, final_price=None,
                    rounding_fn=None):
    """The single price-calculation formula used by the whole application.

    Import is charged on the purchase price plus extras and becomes part of
    the base total. The margin is calculated on that base total; domestic
    transport is added to the selling price on top of that margin (it is
    also a cost, so it cancels out of profit), while warranty, service and
    the other absolute costs are cost-side deductions from profit.
    ``final_price`` is the optional manual override (<= 0 / None means
    "use the rounded calculated price").  Change the formula HERE, then
    update PRICING_FORMULA.md and tests/pricing/test_price_formula.py.
    """
    import_percent = float(coefficients.get("import_percent") or 0.0)
    warranty_percent = float(coefficients.get("warranty_percent") or 0.0)
    service_percent = float(coefficients.get("service_percent") or 0.0)
    margin_percent = float(coefficients.get("margin_percent") or 0.0)
    domestic_transport = float(coefficients.get("domestic_transport") or 0.0)
    instalation = float(coefficients.get("instalation") or 0.0)
    traning = float(coefficients.get("traning") or 0.0)
    other = float(coefficients.get("other") or 0.0)
    base_price = float(base_price or 0.0)
    extras = float(extras or 0.0)

    base_total = (base_price + extras) * (1 + import_percent)
    cost_total = (
        base_total * (1 + warranty_percent + service_percent)
        + domestic_transport + instalation + traning + other
    )
    calculated_price = base_total * (1 + margin_percent) + domestic_transport

    if rounding_fn is None:
        rounding_fn = apply_rounding
    auto_final_price = rounding_fn(calculated_price)

    if final_price is None or final_price <= 0:
        final_price = auto_final_price
    profit_final = final_price - cost_total

    return {
        "base_total": base_total,
        "cost_total": cost_total,
        "calculated_price": calculated_price,
        "auto_final_price": auto_final_price,
        "final_price": final_price,
        "profit_final": profit_final,
        "has_loss": profit_final < -LOSS_EPSILON,
        "loss_amount": max(0.0, cost_total - final_price),
    }


def apply_rounding(val, target='price'):
    """Apply the price_rounding_rules bracket for `target` to `val`.

    BUG-fix semantics (phase-2 bug-fix stage, card "pricing rounding
    semantics: banker's NEAREST + val<=0 clamp to 0 + bracket-boundary
    jump") -- two deliberate changes, one decision to keep:

    * NEAREST now rounds half AWAY FROM ZERO (Decimal ROUND_HALF_UP),
      matching Excel's ROUND and the rent calculator's money path --
      Python round()'s banker's rounding made 0.5 -> 0 while rent went
      0.5 -> 1, so the two money paths disagreed.
    * val <= 0 returns val UNCHANGED (sign preserved); it used to clamp
      to 0, silently zeroing a negative price/discount.
    * Bracket selection is UNCHANGED by decision: smallest limit_val >=
      val selects the bracket, so 1000.01 uses the 100-step bracket.
      Bracket tables are explicit admin config; changing selection would
      alter every seeded price. Revisit only with a product decision.
    """
    if val <= 0:
        return val
    if val <= 0:
        return 0
    
    conn = get_db()
    cur = conn.cursor()
    # Find the matching rule: smallest limit >= val
    cur.execute("""
        SELECT step_val, method 
        FROM price_rounding_rules 
        WHERE target = ? AND limit_val >= ? 
        ORDER BY limit_val ASC 
        LIMIT 1;
    """, (target, val))
    rule = cur.fetchone()
    
    if not rule:
        # Fallback to the largest limit rule for this target
        cur.execute("""
            SELECT step_val, method 
            FROM price_rounding_rules 
            WHERE target = ? 
            ORDER BY limit_val DESC 
            LIMIT 1;
        """, (target,))
        rule = cur.fetchone()
    
    conn.close()
    
    if not rule:
        return val # No rules defined
        
    step = rule["step_val"]
    method = rule["method"]
    
    import math
    if method == 'UP':
        return math.ceil(val / step) * step
    elif method == 'DOWN':
        return math.floor(val / step) * step
    elif method == 'NEAREST':
        quotient = (Decimal(str(val)) / Decimal(str(step))).quantize(
            Decimal('1'), rounding=ROUND_HALF_UP)
        return float(quotient * Decimal(str(step)))
    else:
        return math.ceil(val / step) * step
