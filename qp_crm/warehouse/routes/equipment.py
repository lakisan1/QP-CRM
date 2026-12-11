"""Device page route (P5-ROBA).

Only the DETAIL page lives here. The equipment registry LIST and the legacy
"Nova mašina" form were deleted on user request (2026-12-10): the device
table plus the "Arhiva" filter (delivered/scrapped) replaces the list, and
`devices/new` is the only way a device is created. No redirects are kept --
the module is not in production yet, so old URLs simply disappear.

`warehouse_service.register_equipment` / `transition_equipment` stay: the
unified Ulaz/Izlaz flow uses them internally.
"""
from flask import flash, redirect, render_template, request, url_for

from ..app import bp
from qp_crm.services import device_service, warehouse_service as wh
from qp_crm.shared.schema import EQUIPMENT_STATUS_LABELS, PAYMENT_STATUSES


@bp.route("/equipment/<int:equipment_id>")
def equipment_detail(equipment_id):
    equipment = device_service.get_device(equipment_id)
    if equipment is None:
        flash("Oprema ne postoji.", "error")
        return redirect(url_for("warehouse.index"))
    # Actions open ONE at a time (?action=...) and the secondary panels live
    # in tabs (?tab=...) -- the page used to stack six forms at once.
    action = request.args.get("action") or ""
    tab = request.args.get("tab") or "pregled"
    # Locations: the warehouse pick list and the current customer's sites.
    customer_locations = (
        device_service.contact_location_choices(equipment["customer_contact_id"])
        if equipment["customer_contact_id"] else [])
    return render_template(
        "warehouse/equipment_detail.html",
        equipment=equipment,
        movements=device_service.device_history(equipment_id),
        shortfalls=wh.list_shortfalls(equipment_id=equipment_id),
        open_shortfalls=wh.open_shortfall_count(equipment_id),
        status_labels=EQUIPMENT_STATUS_LABELS,
        payment_values=PAYMENT_STATUSES,
        warehouses=device_service.warehouse_choices(),
        customer_locations=customer_locations,
        action=action,
        tab=tab,
    )
