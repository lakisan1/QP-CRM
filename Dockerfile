# QP-CRM — production image (Phase 0, P0-T3).
#
# One image serves the whole multi-app stack: gunicorn runs qp_crm/wsgi.py
# (qp_crm.wsgi:application), whose DispatcherMiddleware merges pricing / offer /
# rent / admin / sale / settings on port 5000.
FROM python:3.12-slim

# WeasyPrint renders the offer/rent PDFs — these are the same system libs
# run_apps.sh installs on bare metal (the PKGS list), plus tzdata so
# TZ=Europe/Belgrade actually resolves. This also fixes machines where
# bare-metal boot failed on the missing libpango.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz-subset0 \
        libgdk-pixbuf-2.0-0 \
        libcairo2 \
        shared-mime-info \
        fonts-dejavu-core \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV TZ=Europe/Belgrade \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Build-time git commit — CI passes it (build-args in ci.yml), the Admin ->
# About page shows it as the exact build the image contains. Empty default
# keeps local `docker compose build` honest (About shows "dev build").
ARG QP_BUILD_COMMIT=""
ENV QP_BUILD_COMMIT=${QP_BUILD_COMMIT}

WORKDIR /app

# Dependencies first: this layer only rebuilds when requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Test-only dependencies (pytest), Phase 1 P1-T1. Separate file + layer so
# production requirements.txt stays untouched and this layer never
# invalidates the one above. The suite runs via:
#   docker compose run --rm app pytest
COPY dev-requirements.txt .
RUN pip install --no-cache-dir -r dev-requirements.txt

# Application code. Build-context junk (venv, .git, PDFs, scratch scripts,
# app_data, .env, ...) is kept out by .dockerignore. Markdown comes from
# requirements.txt (pinned 3.10.2) since the Phase-2 stage-6 devendor.
# CACHE-BUST (2026-09-27): two CI runs failed with pytest exit 2 in seconds
# while the identical local container build passed 513/513 — the gha
# cache-from restore served a stale COPY layer. The arg changes this
# layer's key on every CI run after a suspicious failure.
ARG CACHE_BUST=2026-09-27-r1
COPY . .

# COPY preserves the source file modes, and some files may carry mode 600
# (created by tooling) — the non-root app user then cannot read them and
# gunicorn fails with 'Permission denied: /app/qp_crm/wsgi.py'. Grant read +
# directory traversal to everyone; writes go to the bind-mounted dirs only.
RUN chmod -R a+rX /app

# Non-root runtime user with uid/gid 1000: matches the host user that owns
# the bind mounts in docker-compose.yml (./app_data, ./app_assets,
# ./static/img), so the container can read/write them without root.
# Only the mutable data dirs are chowned — code stays root-owned read-only.
# /app/backups (BACKUP_DIR): the Admin -> Backup tab writes quick backups and
# reads restore-point snapshots here — appuser must own it, or every quick
# backup/restore (and the test suite exercising them) hits
# 'Permission denied: /app/backups'. In compose deployments the ./backups
# bind mount (deploy.sh snapshots) overlays this directory.
RUN groupadd -g 1000 appuser && useradd -m -u 1000 -g appuser appuser \
    && mkdir -p /app/app_data/product_images /app/app_assets /app/static/img /app/backups \
    && chown -R appuser:appuser /app/app_data /app/app_assets /app/static/img /app/backups

USER appuser

EXPOSE 5000

# --preload: qp_crm/wsgi.py's DB init sequence then runs exactly once in the master
# process instead of racing between workers on a fresh volume (the init is
# idempotent, but ALTER TABLE migrations + SQLite would rather not race).
# Debugger/reloader stay OFF — production server (audit C1).
CMD ["gunicorn", "--config", "gunicorn.conf.py", "--workers", "2", "--threads", "4", "--preload", "--bind", "0.0.0.0:5000", "qp_crm.wsgi:application"]
