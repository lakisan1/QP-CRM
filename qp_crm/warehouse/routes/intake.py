"""Unified intake/outtake route (P5-UI rework, user request 2026-09-27).

One screen for the whole truck: pick direction, pick product, and the
form adapts — serialized products get one serial-number input per unit
(with the known-serial indicator: 'already in the system at X'), qty
products get a plain amount. 'Zabeleži i dodaj još' re-posts the form
keeping direction/reason/contact so a delivery of five lines is five
quick submissions.
"""
from flask import flash, redirect, render_template, request, session, url_for

from ..app import bp
from qp_crm.services import warehouse_service as wh
from qp_crm.shared.schema import MOVEMENT_REASON_VALUES, MOVEMENT_REASON_LABELS

# Intake reasons a warehouse operator can meaningfully choose on the
# unified form (the closed set filtered to in-flow ones).
INTAKE_REASONS = ("purchase_in", "return", "service_in")
# Out-flow is the user's four-word vocabulary (2026-09-27): the operator
# does NOT know why stock leaves — commercial nuance (free issue vs loan
# vs demo) is the sender's business. Mapping to ledger reasons:
#   Prodaja  → sale   (custodian: customer, status delivered)
#   Revers   → return (custodian: customer, status delivered)
#   Servis   → loan   (custodian: customer/service, status loaned)
#   Rashod   → scrap  (write-off, terminal)
OUTTAKE_REASONS = ("sale", "return", "loan", "scrap")
# UI labels for the operator's four-word outtake vocabulary (the ledger
# keeps the granular MOVEMENT_REASON_LABELS; the form shows these).
OUTTAKE_REASON_LABELS = {
    "sale":   "Prodaja",
    "return": "Revers",
    "loan":   "Servis",
    "scrap":  "Rashod",
}


def _untracked_product(product_id):
    """The product row when it must NOT enter the warehouse (2026-12-11:
    item type drives tracking; usluga/softver are untracked)."""
    if not product_id:
        return None
    row = wh.get_product(product_id)
    if row is not None and row["tracking_regime"] == "untracked":
        return row
    return None


def _status_blocked_product(product_id, direction):
    """Lifecycle gate for a new intake/outtake POST.

    A merged row is never usable. The out-flow must remain able to handle
    stock that is already on hand, including an inactive article; the
    in-flow must not create new stock for an inactive one.
    """
    if not product_id:
        return None
    row = wh.get_product(product_id)
    if row is None:
        return None
    if row["merged_into"] is not None:
        return row, "spojen u drugi artikal"
    if direction == "in" and row["status"] == "neaktivan":
        return row, "neaktivan artikal se ne prima u novu zalihu"
    return None


@bp.route("/intake", methods=("GET", "POST"))
def intake():
    # P5-ROBA: the product picker is an AJAX search (see the template) --
    # rendering the whole catalog into the page does not survive ~10k rows.
    if request.method == "POST":
        direction = request.form.get("direction", "in")
        product_id = request.form.get("product_id", type=int)
        reason = request.form.get("reason")
        contact_id = request.form.get("contact_id", type=int) or None
        note = request.form.get("note")
        again = request.form.get("again") == "1"

        if direction not in ("in", "out"):
            flash("Smer mora biti 'ulaz' ili 'izlaz'.", "error")
        elif product_id is None:
            flash("Izaberi proizvod iz kataloga.", "error")
        elif (blocked := _untracked_product(product_id)) is not None:
            flash(f"„{blocked['name']}“ se ne prati u magacinu "
                  "(usluga/softver).", "error")
        elif (blocked := _status_blocked_product(product_id, direction)) is not None:
            row, why = blocked
            flash(f"„{row['name']}“: {why}.", "error")
        else:
            # Kontakt se beleži SAMO kod izlaza (komu se izdaje); kod ulaza
            # UI ne pokazuje dobavljača — ako se pošalje, ignoriše se.
            contact_id = contact_id if direction == "out" else None
            if direction == "in":
                serials = request.form.getlist("serial_numbers")
                ok, result = wh.intake_inbound(
                    product_id, serial_numbers=serials,
                    qty=request.form.get("qty"), reason=reason,
                    contact_id=contact_id, note=note,
                    moved_by=session.get("user_id"))
            else:
                ok, result = wh.outtake(
                    product_id, serial_numbers=request.form.getlist("serial_numbers"),
                    qty=request.form.get("qty"), reason=reason,
                    contact_id=contact_id, note=note,
                    moved_by=session.get("user_id"))
            if ok:
                if direction == "in" and isinstance(result, dict):
                    parts = []
                    if result.get("registered"):
                        parts.append(f"registrovano {result['registered']} mašina")
                    if result.get("returned"):
                        parts.append(f"vraćeno {result['returned']} (već u sistemu)")
                    if result.get("movement_id"):
                        parts.append(f"količina +{request.form.get('qty')}")
                    flash(f"{result['product_name']}: " + ", ".join(parts) + ".",
                          "success")
                else:
                    flash("Kretanje je zabeleženo.", "success")
                if again:
                    # Re-render the form keeping WHO/WHY (same truck), but
                    # fresh product/serials. Contact is only carried for
                    # outtake (it's not asked on intake).
                    return redirect(url_for("warehouse.intake", again="1",
                                            direction=direction,
                                            reason=reason or "",
                                            contact=contact_id or ""))
                return redirect(url_for("warehouse.index"))
            flash(result, "error")

    # A quantity row in the device table links here with ?product_id=... so
    # the operator does not re-pick the product (user request 2026-12-10).
    preselected_product = None
    preset_id = request.args.get("product_id", type=int)
    if preset_id:
        row = wh.get_product(preset_id)
        if row is not None:
            regime = ("qty" if row["tracking_regime"] == "untracked"
                      else row["tracking_regime"])
            preselected_product = {"id": row["id"], "name": row["name"],
                                   "effective_regime": regime}

    # "Zabeleži i dodaj još": carried over via query args so the operator
    # keeps direction/reason/contact without re-picking them.
    keep_direction = request.args.get("direction") or "in"
    keep_reason = request.args.get("reason") or ""
    keep_contact = request.args.get("contact", type=int)
    return render_template(
        "warehouse/intake.html",
        reasons_in=INTAKE_REASONS,
        reasons_out=OUTTAKE_REASONS,
        reason_labels=MOVEMENT_REASON_LABELS,
        outtake_reason_labels=OUTTAKE_REASON_LABELS,
        contacts=wh.contact_choices(),
        selected_direction=keep_direction,
        selected_reason=keep_reason,
        selected_contact=keep_contact,
        preselected_product=preselected_product,
    )


@bp.route("/api/serial-lookup")
def serial_lookup():
    """Known-serial indicator for the intake form (user request 5.1).

    Returns whether this serial is already registered (optionally scoped
    to one product) and where the machine is now — the form turns the
    input orange and explains 'return it vs register as new'. JSON only;
    same module grant as every warehouse page.
    """
    from flask import jsonify

    serial = (request.args.get("serial") or "").strip()
    product_id = request.args.get("product_id", type=int)
    if not serial:
        return jsonify({"found": False})
    row = wh.find_equipment_by_serial(serial, product_id=product_id)
    if row is None:
        return jsonify({"found": False})
    from qp_crm.shared.schema import EQUIPMENT_STATUS_LABELS
    custodian = (row["custodian_name"] or row["custodian_type"]) \
        if row["custodian_type"] == "customer" else \
        {"warehouse": "u magacinu", "scrap": "rashodovana"}.get(
            row["custodian_type"], row["custodian_type"])
    where = f"{custodian} ({EQUIPMENT_STATUS_LABELS.get(row['status'], row['status'])})"
    return jsonify({
        "found": True,
        "serial": row["serial_number"],
        "equipment_id": row["id"],
        "product_name": row["product_name"],
        "where": where,
        "since": row["since_date"],
    })
