"""Warehouse routes: the v2 Magacin tabs + the temporary-article helper.

The old device-table/intake/equipment routes were retired with the
warehouse-v2 switch; their legacy schema/service tests still live under
tests/warehouse until the final schema cleanup.
"""
from . import quick_products, stock_v2  # noqa: F401
