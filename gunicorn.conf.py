"""Gunicorn configuration for QP-CRM.

The price-push scheduler is a daemon thread. With --preload the app is
imported in the master before workers fork, so a thread started at import
time would not survive the fork. post_fork starts one scheduler per worker;
SQLite leases in site_price_sync_state make sure only one worker executes a
given scheduled push.
"""


def post_fork(server, worker):
    from qp_crm.services.site_price_sync_service import start_site_price_scheduler

    start_site_price_scheduler()
