"""Warehouse route groups (P5; P5-ROBA device table).

`devices` owns the module root (`/warehouse/` = the device table, the Excel
replacement); `equipment` is the single device page; `intake` is the physical
in/out screen; `shortfalls` are the donor-part debts. The old registry list,
the ledger pages and the stock page were deleted on user request
(2026-12-10) -- the table + Arhiva covers them.
"""
from . import devices, equipment, intake, shortfalls, quick_products, stock_v2  # noqa: F401
