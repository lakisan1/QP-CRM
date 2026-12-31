"""Single-source QP-CRM database schema (Phase 2 stage 3).

Every CREATE TABLE/INDEX lives here. The per-module init_db functions
(pricing/app.py, offer/app.py, admin/app.py, rent/app.py) are thin wrappers
that execute these functions against their own connection, preserving the
boot sequence pricing_init_db -> pricing_migrate_schema -> offer_init_db ->
admin_init_db -> rent_init_db.

Canonical union of the historical duplicates:

* ``offers``/``offer_items`` were created in pricing/app.py with a subset of
  the columns offer/app.py needed and then ALTERed into shape by
  offer.init_db. The canonical definitions below are the offer supersets
  (country, is_template, client_pib, client_mb, discount_percent live in the
  CREATE instead of being appended by ALTER on a fresh database). All code
  addresses columns BY NAME, so the mid-table vs appended position is
  irrelevant; pricing's stale subset CREATEs are deleted.

* The idempotent ALTER migrations are kept verbatim (legacy databases may
  lack any of these columns; on fresh ones they are no-ops). The pricing
  step-3 trio and the site_products.included_items ALTER were duplicated
  between init_db and migrate_schema -- one copy each now.

* New UNIQUE constraint (the only data-safe one): products.name
  case-insensitive. Creation is guarded -- if legacy data carries duplicate
  names the boot still succeeds and only a warning is printed. NO other
  UNIQUE constraints were added: offers.offer_number, prices(product_id,
  date), price_rounding_rules.min/max and rent_contracts.contract_number
  all legally carry duplicates today (duplicate-offer copies, price
  history, bracket boundaries, imported contracts).

P5 (2026-09-25): warehouse module tables (equipment, stock_movements,
reservations, equipment_shortfalls) + products tracking-regime columns.
Blueprint §3 adapted to the no-deals reality (user answers 2026-09-25):
no deal links, custodian counterparty = contacts directory, fleet/POs
deferred, rent_equipment orphan dropped on migrate.

P5-T6 (alias map): product_aliases -- alternate product names resolving to
the surviving product id, so a merge never has to delete the merged-away
row (see create_product_aliases). Created from create_pricing_tables.
"""

import sqlite3


# ---------------------------------------------------------------------------
# pricing module tables
# ---------------------------------------------------------------------------

def create_pricing_tables(cur):
    """products, categories, brands, global_settings (+seed),
    site_products, prices. Verbatim from pricing/app.py init_db."""

    # Products table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            description_data TEXT,   -- structured description JSON (2026-12-15)
            category TEXT,
            brand TEXT,
            photo_path TEXT,
            website_url TEXT,        -- optional link to the product's web page
            manufacturer_url TEXT,   -- optional link to the manufacturer's page
            extra_url_1 TEXT,        -- optional website-only links (2026-12-15)
            extra_url_2 TEXT,
            extra_url_3 TEXT,
            product_code TEXT,       -- optional external ID / catalogue code (shown in offer picker labels; never in offer items)
            item_type TEXT NOT NULL DEFAULT 'proizvod',  -- ITEM_TYPES: proizvod|usluga|
                                     -- softver|deo|dodatna_oprema
            tracking_regime TEXT NOT NULL DEFAULT 'untracked',
                                     -- 'untracked' | 'qty' | 'serialized' (P5, blueprint §3;
                                     -- untracked = catalog-only, no stock ledger)
            min_stock REAL,          -- qty-regime reorder point (optional)
            unit_base TEXT,          -- practical unit ('kom', 'litar', 'metar', ...)
            pack_size REAL,          -- units per pack (optional)
            -- Artikal lifecycle (2026-12-15). 'aktivan' | 'privremen' |
            -- 'neaktivan'; merged_into is the technical archive marker for
            -- a row that was merged into another product. It is deliberately
            -- NOT a status: the target stays active and the source row is
            -- hidden from pickers/search by the marker. No created_* columns:
            -- who/when comes from the audit trigger.
            status TEXT NOT NULL DEFAULT 'aktivan',
            merged_into INTEGER,     -- target products.id; NULL = not merged
            deactivated_at TEXT,     -- last deactivation (UTC ISO)
            deactivation_note TEXT,  -- short reason for the last deactivation
            replaced_by INTEGER      -- successor product id (not a merge)
        );
    """)

    # Categories (pure taxonomy, 2026-12-20).  The old
    # category_pricing_defaults table mixed "what the product is" with
    # pricing coefficients; pricing defaults now live on the brand and in
    # each product's price history.  The legacy table is intentionally not
    # created for fresh databases (legacy DBs keep it as an inert leftover
    # and migrate_pricing copies its category names into categories).
    create_categories_table(cur)

    # Brands table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS brands (
            name TEXT PRIMARY KEY,
            about TEXT,                    -- "O proizvođaču" (future device/site data)
            -- Brand-level pricing defaults (2026-12-20), stored as
            -- fractions (0.20 = 20%).  NULL means "not set": the price
            -- form requires the user to enter a value instead of silently
            -- falling back to zero.
            import_percent REAL,
            warranty_percent REAL,
            service_percent REAL,
            margin_percent REAL
        );
    """)

    # Global Settings table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS global_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
    """)
    # Set default date format if not exists
    cur.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES ('date_format', 'YYYY-MM-DD');")

    # Website sync snapshot table (Sajt <-> CRM product sync, manual only)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS site_products (
            id           INTEGER PRIMARY KEY,   -- WP product ID
            name         TEXT NOT NULL,
            url          TEXT,
            brand_id     INTEGER,               -- WP brand ID
            brand_name   TEXT,                  -- denormalized for display speed
            cat_id       INTEGER,               -- WP category ID (first category)
            cat_name     TEXT,
            image_url    TEXT,
            modified     TEXT,
            fetched_at   TEXT,
            included_items TEXT,               -- ACF 'Obim isporuke' (what's in the box)
            sku          TEXT                  -- WooCommerce SKU (maps to products.product_code)
        );
    """)

    # Prices table (base definition)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            date TEXT NOT NULL,

            base_price REAL NOT NULL,       -- CENA
            extras REAL DEFAULT 0,          -- dodaci
            import_percent REAL,            -- tro.uvoz (0.07 = 7%)
            margin_percent REAL,            -- marža (0.40 = 40%)
            domestic_transport REAL,        -- Dom. tr.

            warranty_percent REAL,
            service_percent REAL,
            instalation REAL,
            traning REAL,
            other REAL,

            base_total REAL,                -- base_price + extras
            cost_total REAL,                -- total cost
            calculated_price REAL,          -- theoretical price
            final_price REAL,               -- your nice rounded price
            profit_final REAL,              -- final_price - cost_total

            discount_percent REAL,          -- 0.10 for 10% discount
            discount_price REAL,            -- final_price after discount
            profit_discount REAL,           -- discount_price - cost_total

            FOREIGN KEY (product_id) REFERENCES products(id)
        );
    """)

    # P5-T6: the product alias map is a satellite of products (references
    # products.id), so it is created with the table it hangs off. Wiring it
    # HERE means every existing entry point -- pricing_init_db (main.py,
    # wsgi.py) and tests/conftest.py's temp_db -- gets it with no extra
    # call site to remember.
    create_product_aliases(cur)
    create_product_suggestion_dismissals(cur)
    create_product_promotions(cur)
    create_site_price_sync_tables(cur)
    create_site_sync_dismissals(cur)


def create_categories_table(cur):
    """Pure product taxonomy (2026-12-20).

    Categories are names only: they classify/search/group products and no
    longer carry pricing coefficients.  Pricing defaults live on brands
    (import/warranty/service/margin) and in each product's price history
    (base price, extras, transport, installation, training, other).
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            name TEXT PRIMARY KEY
        );
    """)


def migrate_categories(cur):
    """Populate the categories taxonomy from product rows and the retired
    category_pricing_defaults table (if a legacy DB still has it).

    Idempotent: INSERT OR IGNORE makes repeated boots a no-op.  The old
    table is left in place untouched so a rollback to the previous version
    still has its data; no current code reads it.
    """
    create_categories_table(cur)
    cur.execute("""
        INSERT OR IGNORE INTO categories (name)
        SELECT DISTINCT category
        FROM products
        WHERE category IS NOT NULL AND category != '';
    """)
    has_legacy = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' "
        "AND name = 'category_pricing_defaults';"
    ).fetchone()
    if has_legacy:
        cur.execute("""
            INSERT OR IGNORE INTO categories (name)
            SELECT DISTINCT category
            FROM category_pricing_defaults
            WHERE category IS NOT NULL AND category != '';
        """)


# ---------------------------------------------------------------------------
# product alias map (P5-T6 -- rename & merge safety)
# ---------------------------------------------------------------------------

def create_product_aliases(cur):
    """product_aliases: old/alternate product NAME -> surviving product id.

    WHY (P5 blueprint amendment 6, archive-only rule): the catalogue carries
    real duplicate/prefix names (31 prefix pairs in the live DB, e.g.
    'BODYGUARD 1.2' vs 'BODYGUARD 1.2 Spoljasnja verzija'). Renames are
    already safe -- everything references products by id and documents keep
    their own line snapshots -- but a MERGE turns two rows into one concept,
    and deletes are forbidden. The alias map expresses the merge instead:
    the merged-away row stays exactly where it is (its id keeps resolving
    for anything left un-repointed), while its former name resolves to the
    canonical target at read time.

    alias is UNIQUE because this is a brand-new table with no legacy rows:
    one alternate name can never mean two products. Names are stored
    ALREADY canonicalized (see services/product_alias_service.normalize) so
    lookups are a plain equality test, and an alias is always a NAME, never
    another alias -- no chains are representable (product_id points at a
    products row, not at another alias).

    product_id is an enforced FK (PRAGMA foreign_keys = ON everywhere), so
    a service-layer existence check turns an insert for a missing product
    into a clean refusal instead of an IntegrityError at commit time.
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS product_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alias TEXT NOT NULL UNIQUE,          -- old/alternate name, canonicalized
            product_id INTEGER NOT NULL REFERENCES products(id),
            created_at TEXT
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_product_aliases_product ON product_aliases(product_id);")


def create_product_suggestion_dismissals(cur):
    """Pairs a temporary product's "nije isto" decision remembers.

    The queue is intentionally conservative: a rejected suggestion must not
    come back on the next page load, but it must not create an alias or merge
    either. This tiny append-only table is that memory. The product rows stay
    archive-only; deleting an unused product removes its internal suggestion
    pairs in the same transaction.
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS product_suggestion_dismissals (
            product_id INTEGER NOT NULL REFERENCES products(id),
            candidate_id INTEGER NOT NULL REFERENCES products(id),
            created_at TEXT,
            PRIMARY KEY (product_id, candidate_id)
        );
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_product_dismissals_candidate "
        "ON product_suggestion_dismissals(candidate_id);"
    )


def create_product_promotions(cur):
    """Private sale actions (akcije) -- independent of price history.

    One product may have at most one open (scheduled or current) action;
    the service enforces it.  Each edit creates a new version and leaves the
    old row in history (``superseded_by``).  The snapshot columns keep the
    regular price, cost, discount and profit at the moment the action was
    entered; live calculations use the current regular price.
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS product_promotions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            name TEXT,
            sale_price REAL NOT NULL,
            discount_percent REAL,
            regular_price REAL,
            cost_total REAL,
            profit_discount REAL,
            starts_on TEXT NOT NULL,       -- YYYY-MM-DD, inclusive
            ends_on TEXT NOT NULL,         -- YYYY-MM-DD, inclusive
            canceled_at TEXT,              -- UTC ISO; manual or auto stop
            cancel_note TEXT,
            superseded_by INTEGER,         -- next version id (edit history)
            superseded_at TEXT
        );
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_product_promotions_product "
        "ON product_promotions(product_id, starts_on, ends_on);"
    )


def create_site_price_sync_tables(cur):
    """Outbound price push to the linked WooCommerce shop.

    site_price_sync keeps, per CRM product, the last successfully pushed
    regular/sale pair (the scheduler compares desired == stored to skip
    unchanged products) plus the last attempt/error.

    site_price_sync_state is the singleton scheduler row: last completed
    scheduled run, its summary/error and a lease that prevents two gunicorn
    workers from running the same scheduled push concurrently.
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS site_price_sync (
            product_id        INTEGER PRIMARY KEY REFERENCES products(id),
            site_product_id   INTEGER,
            regular_price     TEXT,
            sale_price        TEXT,
            sale_starts_on    TEXT,
            sale_ends_on      TEXT,
            last_success_at   TEXT,
            last_attempt_at   TEXT,
            last_error        TEXT
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS site_price_sync_state (
            id              INTEGER PRIMARY KEY CHECK (id = 1),
            last_run_at     TEXT,
            last_trigger    TEXT,
            last_ok_at      TEXT,
            last_error      TEXT,
            last_summary    TEXT,
            lease_until     TEXT
        );
    """)
    cur.execute("INSERT OR IGNORE INTO site_price_sync_state (id) VALUES (1);")


def create_site_sync_dismissals(cur):
    """Persistent "Ignoriši" memory for the Website Sync comparison page.

    Two scopes:
      * a suggested pair (CRM product + site product) that the operator does
        not want to see proposed again;
      * a whole CRM-only product ("neću na sajt") or site-only product
        ("neću u CRM") that should stop being offered for adding/linking.

    The pair table is keyed by both ids because the same product can still
    have other candidate pairs.  The product table uses a side discriminator
    so one table covers both directions without nullable primary-key parts.
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS site_sync_ignored_pairs (
            product_id INTEGER NOT NULL,
            site_id INTEGER NOT NULL,
            created_at TEXT,
            PRIMARY KEY (product_id, site_id)
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS site_sync_ignored_products (
            side TEXT NOT NULL CHECK (side IN ('crm', 'site')),
            entity_id INTEGER NOT NULL,
            created_at TEXT,
            PRIMARY KEY (side, entity_id)
        );
    """)


# ---------------------------------------------------------------------------
# offers / offer_items (canonical definitions -- see module docstring)
# ---------------------------------------------------------------------------

def create_offer_tables(cur):
    """offers + offer_items (canonical supersets) and their indexes.

    Compared with pricing's stale subset CREATE: country/is_template/
    napomena and the special/third discount columns are in the CREATE, and
    client_pib/client_mb (which existed ONLY as offer ALTERs) are folded in
    after client_phone. offer_items carries discount_percent in the CREATE.
    """

    # Offers table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            offer_number TEXT,
            date TEXT,
            client_name TEXT,
            client_address TEXT,
            client_email TEXT,
            client_phone TEXT,
            client_pib TEXT,
            client_mb TEXT,
            country TEXT,

            currency TEXT,
            exchange_rate REAL,

            discount_percent REAL,
            vat_percent REAL,

            total_net REAL,
            total_discount REAL,
            total_net_after_discount REAL,
            special_discount_percent REAL DEFAULT 0.0,
            total_special_discount REAL DEFAULT 0.0,
            total_net_after_special_discount REAL DEFAULT 0.0,
            third_discount_percent REAL DEFAULT 0.0,
            total_third_discount REAL DEFAULT 0.0,
            total_net_after_third_discount REAL DEFAULT 0.0,
            total_vat REAL,
            total_gross REAL,

            payment_terms TEXT,
            delivery_terms TEXT,
            validity_days INTEGER,
            notes TEXT,
            napomena TEXT,
            is_template INTEGER DEFAULT 0
        );
    """)

    # Offer items table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS offer_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            offer_id INTEGER NOT NULL,
            product_id INTEGER,
            line_order INTEGER,
            item_name TEXT NOT NULL,
            item_description TEXT,
            item_photo_path TEXT,
            quantity REAL NOT NULL,
            unit_price REAL NOT NULL,
            discount_percent REAL DEFAULT 0.0,
            line_net REAL NOT NULL,
            FOREIGN KEY (offer_id) REFERENCES offers(id),
            FOREIGN KEY (product_id) REFERENCES products(id)
        );
    """)

    # Indexes (previously created in pricing.init_db, which owned the stale
    # duplicate CREATEs; they belong with the tables' single definition)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_offers_client_name ON offers(client_name);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_offers_offer_number ON offers(offer_number);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_offer_items_offer_id ON offer_items(offer_id);")

    # Automatic offer numbering: one high-water mark per calendar year so the
    # sequence resets every year and a deleted offer number is never reused.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS offer_number_counters (
            year INTEGER PRIMARY KEY,
            last_seq INTEGER NOT NULL
        );
    """)


# ---------------------------------------------------------------------------
# admin module tables
# ---------------------------------------------------------------------------

def create_admin_tables(cur):
    """text_presets, pdf_templates, price_rounding_rules. Verbatim from
    admin/app.py init_presets_table / init_pdf_templates_table /
    init_rounding_rules_table."""

    cur.execute("""
        CREATE TABLE IF NOT EXISTS text_presets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL, -- 'delivery', 'note', 'extra'
            name TEXT NOT NULL,
            content TEXT,
            is_default INTEGER DEFAULT 0
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS pdf_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            header_html TEXT,
            body_html TEXT,
            footer_html TEXT,
            css TEXT,
            is_readonly INTEGER DEFAULT 0
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS price_rounding_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target TEXT NOT NULL, -- 'price' or 'discount'
            limit_val REAL NOT NULL,
            step_val REAL NOT NULL,
            method TEXT DEFAULT 'UP' -- 'UP', 'DOWN', 'NEAREST'
        );
    """)


# ---------------------------------------------------------------------------
# rent module tables
# ---------------------------------------------------------------------------

def create_rent_tables(cur):
    """rent_clients, rent_contracts, rent_templates,
    rent_contract_documents. Verbatim from rent/app.py init_db.

    rent_equipment is RETIRED (2026-09-24 user request, R-T8): the equipment
    catalog was removed — equipment lives only inside individual rent
    contracts now. The CREATE is gone from the schema; legacy DBs keep an
    inert orphan table (no reader, no writer) until the P5 schema cleanup
    drops it. Old backups that contain the table restore fine (restore
    writes only what the backup has)."""

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rent_clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            mb TEXT,
            pib TEXT,
            account TEXT,
            address TEXT,
            representative TEXT,
            email TEXT,
            rent_address TEXT,
            guarantor TEXT
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rent_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_number TEXT,
            contract_date TEXT,
            client_name TEXT,
            client_mb TEXT,
            client_pib TEXT,
            client_account TEXT,
            client_address TEXT,
            client_representative TEXT,
            client_email TEXT,
            rent_address TEXT,
            guarantor TEXT,
            delivery_time TEXT,
            delivery_date TEXT,
            equipment_model TEXT,
            price REAL DEFAULT 0,
            vat_percent REAL DEFAULT 20.0,
            period_months INTEGER DEFAULT 48,
            downpayment_percent REAL DEFAULT 20.0,
            salvage_value_percent REAL DEFAULT 20.0,
            interest_rate REAL DEFAULT 14.0,
            insurance_rate REAL DEFAULT 1.13,
            guarantee_rate REAL DEFAULT 5.0,
            admin_fee REAL DEFAULT 50.0,
            status TEXT NOT NULL DEFAULT 'u_izradi'
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rent_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            content_html TEXT NOT NULL DEFAULT ''
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rent_contract_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_id INTEGER NOT NULL,
            template_slug TEXT NOT NULL,
            custom_content_html TEXT NOT NULL DEFAULT '',
            updated_at TEXT,
            UNIQUE(contract_id, template_slug)
        );
    """)


# ---------------------------------------------------------------------------
# auth subsystem tables (Phase 3)
# ---------------------------------------------------------------------------

def create_users_table(cur):
    """Single user-account table for the whole stack (Phase 3 step 1).

    Replaces the four legacy per-app passwords stored in global_settings
    (keys admin_password / pricing_password / offer_password / rent_password,
    with shared.auth.DEFAULT_PASSWORDS as the fallback when no row existed).
    Roles: 'admin' (everything) and 'staff' (pricing/offer/rent business
    modules); sale/settings and /api/v1/health stay public.
    password_hash is a werkzeug generate_password_hash() serialization
    (scrypt:"..." for rows created/changed on and after Phase 3).
    must_change_password is retired: the column exists for schema
    compatibility and every writer keeps it at 0 -- password changes live
    exclusively in Admin -> Users (no self-service page, no forced detour).
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'staff',
            is_active INTEGER NOT NULL DEFAULT 1,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            last_login TEXT,
            ui_scale REAL NOT NULL DEFAULT 1.0
                                     -- per-user interface zoom (1.0 = 100%);
                                     -- /settings/ writes it, main.py applies it
        );
    """)

    # Per-user API keys (Phase 3 step 7). The RAW key is shown exactly once
    # at issue time and never stored -- only its SHA-256 hash plus a short
    # display prefix. Revocation is is_active = 0 (rows are kept for the
    # audit trail). The legacy global api_key in global_settings stays valid
    # during the transition and is deprecated (see API_INSTRUCTIONS.md).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            key_hash TEXT NOT NULL UNIQUE,
            key_prefix TEXT NOT NULL,
            label TEXT DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            last_used TEXT
        );
    """)

    # API audit log (Phase 3 step 7): one row per authenticated /api/v1
    # request. kind='user' carries the username attribution; 'user-denied'
    # audits a refused revoked key / deactivated holder. The legacy 'global'
    # kind stopped occurring when the shared key was retired (2026-09-16).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS api_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            method TEXT NOT NULL,
            path TEXT NOT NULL,
            kind TEXT NOT NULL,
            username TEXT,
            status INTEGER NOT NULL
        );
    """)

    # Login audit log (Phase 3 step 8): every login attempt -- successful or
    # not -- with the source IP. detail is a short reason code/message
    # ('ok', 'bad password', 'unknown user', 'inactive account',
    # 'lockout: NNs remaining', ...).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS login_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            username TEXT,
            ip TEXT,
            success INTEGER NOT NULL,
            detail TEXT
        );
    """)

    # Per-user app access (post-Phase-3 user request): WHICH business module
    # a staff user may open. admin-role users bypass this check entirely
    # (superset). Seeding grants existing staff all three modules so the
    # migration never removes access; the admin trims from the Users UI.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_modules (
            user_id INTEGER NOT NULL REFERENCES users(id),
            module TEXT NOT NULL,
            UNIQUE(user_id, module)
        );
    """)


# ---------------------------------------------------------------------------
# idempotent ALTER migrations
# ---------------------------------------------------------------------------

def add_column_if_missing(cur, table, column_ddl):
    """The codebase's try/except OperationalError ALTER idiom, single copy.
    column_ddl is the full 'name TYPE [DEFAULT ...]' fragment."""
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column_ddl};")
    except sqlite3.OperationalError:
        # Already exists (or table missing on an exotic legacy DB) - no-op.
        pass


def migrate_users(cur):
    """Auth-side idempotent migrations (post-Phase-3 evolution).

    ui_scale (2026-12-10): per-user interface zoom, like browser Ctrl+ but
    remembered on the account so it survives logout/other machines.
    """
    add_column_if_missing(cur, "users", "ui_scale REAL NOT NULL DEFAULT 1.0")
    _migrate_users_rest(cur)


def _migrate_users_rest(cur):
    """The pre-existing users migrations (kept separate so the ui_scale ALTER
    above reads as its own step).

    users.modules_set marks that a user's module grants have been
    MATERIALIZED once (either by the one-time all-modules default seed or by
    an explicit admin save in the Users UI). Without the marker, a user
    whose grants the admin deliberately emptied would be re-granted all
    modules on the next boot.

    display_name (2026-12-10): a renameable UI label, separate from the
    stable login key (`username`). NULL means "use username". Keeping the
    login key immutable is what lets a rename propagate through history:
    every reference is either a users.id FK or a known username lookup.
    """
    add_column_if_missing(cur, "users", "modules_set INTEGER NOT NULL DEFAULT 0")
    add_column_if_missing(cur, "users", "display_name TEXT")
    # Komercijala/orders module deleted 2026-12-11: drop its stale grants so
    # no orphan value survives in Admin -> Users or the seed logic.
    cur.execute("DELETE FROM user_modules WHERE module = 'orders';")


def migrate_pricing(cur):
    """Pricing-side migrations. Verbatim pricing/app.py migrate_schema steps
    plus the ALTERs that were duplicated in init_db (site_products.
    included_items; prices discount trio) and the one new, guarded UNIQUE
    index on products.name."""

    # site_products.included_items for older DBs (was in init_db)
    add_column_if_missing(cur, "site_products", "included_items TEXT")
    # site_products.sku: WooCommerce SKU snapshot (maps to product_code)
    add_column_if_missing(cur, "site_products", "sku TEXT")
    # brands.about ("O proizvođaču") for older DBs
    add_column_if_missing(cur, "brands", "about TEXT")
    # Brand-level pricing defaults (2026-12-20). NULL = not set; the UI
    # requires an explicit value instead of treating a missing default as 0.
    for col_name in (
        "import_percent", "warranty_percent",
        "service_percent", "margin_percent",
    ):
        add_column_if_missing(cur, "brands", f"{col_name} REAL")

    # Categories become a pure name list.  Copy every known category name
    # into it once; the retired category_pricing_defaults table is kept as
    # an inert leftover for rollback compatibility, never read again.
    migrate_categories(cur)

    # prices discount columns for legacy DBs (was duplicated in init_db AND
    # migrate_schema; single copy now)
    for col_name, col_type in (
        ("discount_percent", "REAL"),
        ("discount_price", "REAL"),
        ("profit_discount", "REAL"),
    ):
        add_column_if_missing(cur, "prices", f"{col_name} {col_type}")

    # 1. Price coefficient columns added after the original prices CREATE
    new_cols = [
        ("warranty_percent", "REAL"),
        ("service_percent", "REAL"),
        ("instalation", "REAL"),
        ("traning", "REAL"),
        ("other", "REAL")
    ]
    # 2. Add columns to prices if missing
    for col_name, col_type in new_cols:
        add_column_if_missing(cur, "prices", f"{col_name} {col_type}")

    # 3b. Add site_product_id column to products (Sajt <-> CRM sync, 1:1 link)
    # UNIQUE so one CRM product links to at most one site product and vice versa.
    # NOTE: SQLite's ALTER TABLE ADD COLUMN cannot add a column with a UNIQUE
    # constraint, so we add a plain column and enforce uniqueness via a UNIQUE
    # index (NULLs are treated as distinct in a unique index - which is correct).
    add_column_if_missing(cur, "products", "site_product_id INTEGER")

    # 3c. Optional informational fields on the product itself. Deliberately
    # offer-invisible: they never flow into offer_items snapshots or any
    # offer/PDF template -- they surface only on product pages (pricing form,
    # products list, sale view).
    add_column_if_missing(cur, "products", "website_url TEXT")
    add_column_if_missing(cur, "products", "manufacturer_url TEXT")
    # 3c-2. Three optional website-only links (user request 2026-12-15):
    # snapshots/other material, deliberately without a type label and never
    # copied into offer snapshots. Kept as product columns, not description
    # JSON, so they stay editable while a row is still in legacy mode.
    add_column_if_missing(cur, "products", "extra_url_1 TEXT")
    add_column_if_missing(cur, "products", "extra_url_2 TEXT")
    add_column_if_missing(cur, "products", "extra_url_3 TEXT")
    # 3d. Optional external product ID / catalogue code (vendor sku, kataloški
    # broj). Free text, empty-as-NULL. Shown in the offer product picker
    # labels, but never copied into offer item snapshots or PDFs.
    add_column_if_missing(cur, "products", "product_code TEXT")
    # 3d-2. Structured product description (user request 2026-12-15). NULL
    # means a legacy free-text description; a JSON object means the structured
    # fields are the source of truth and products.description is generated
    # from them. Existing descriptions are intentionally left untouched.
    add_column_if_missing(cur, "products", "description_data TEXT")
    # 3e. Item type: physical product or service (user request 2026-09-23,
    # REQUIRED on the form). NOT NULL DEFAULT 'proizvod' backfills every
    # existing row as a physical product (user: everything so far is one).
    add_column_if_missing(cur, "products", "item_type TEXT NOT NULL DEFAULT 'proizvod'")
    # 3f. P5 tracking regime (blueprint §3, amendment 5): 'untracked' is the
    # DEFAULT so the whole existing catalog (254 rows) carries zero tracking
    # burden — small parts stay catalog entries only. 'qty' opts a product
    # into the loose movement ledger; 'serialized' into identity tracking
    # (equipment rows). min_stock/unit_base/pack_size apply to qty only.
    add_column_if_missing(
        cur, "products", "tracking_regime TEXT NOT NULL DEFAULT 'untracked'")
    add_column_if_missing(cur, "products", "min_stock REAL")
    add_column_if_missing(cur, "products", "unit_base TEXT")
    add_column_if_missing(cur, "products", "pack_size REAL")

    # Artikal lifecycle (2026-12-15): all existing rows are active. The
    # marker and successor are plain integers because SQLite ALTER TABLE
    # cannot add an FK/CHECK; the service layer is the integrity boundary.
    # A legacy DB that already has merged aliases gets its source markers
    # backfilled below.
    add_column_if_missing(cur, "products", "status TEXT NOT NULL DEFAULT 'aktivan'")
    add_column_if_missing(cur, "products", "merged_into INTEGER")
    add_column_if_missing(cur, "products", "deactivated_at TEXT")
    add_column_if_missing(cur, "products", "deactivation_note TEXT")
    add_column_if_missing(cur, "products", "replaced_by INTEGER")
    create_product_suggestion_dismissals(cur)
    create_product_promotions(cur)
    create_site_price_sync_tables(cur)
    create_site_sync_dismissals(cur)
    # 2026-12-15: old discount columns on prices are retired.  Existing
    # test/live discounts are intentionally discarded (user decision); the
    # new Akcija is a separate, date-bounded object.
    cur.execute(
        "UPDATE prices SET discount_percent = NULL, discount_price = NULL, "
        "profit_discount = NULL "
        "WHERE discount_percent IS NOT NULL OR discount_price IS NOT NULL "
        "OR profit_discount IS NOT NULL;"
    )

    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_products_site_product_id ON products(site_product_id);")
    # Index for fast lookups by name when building the comparison table
    cur.execute("CREATE INDEX IF NOT EXISTS idx_products_name ON products(name);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_site_products_name ON site_products(name);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_products_status ON products(status, merged_into);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_products_merged_into ON products(merged_into);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_products_replaced_by ON products(replaced_by);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_products_product_code ON products(product_code);")

    # Phase 2 stage 3: the only data-safe new UNIQUE constraint. product
    # add/edit already reject duplicate names case-insensitively, so legacy
    # data should pass; if it does not, boot continues without the index.
    try:
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_products_name_unique ON products(name COLLATE NOCASE);")
    except sqlite3.OperationalError as e:
        print(f"WARNING: could not add UNIQUE index on products(name): {e}")

    # 4. Remove UNIQUE constraint from prices if present
    cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='prices'")
    row = cur.fetchone()
    # Check if constraint exists in definition
    if row and "UNIQUE" in row["sql"] and "product_id" in row["sql"] and "date" in row["sql"]:
        print("Migrating prices table: removing UNIQUE(product_id, date) constraint...")

        # Rename old table
        cur.execute("ALTER TABLE prices RENAME TO prices_old")

        # Re-create table with NEW schema (matches create_pricing_tables)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS prices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                date TEXT NOT NULL,

                base_price REAL NOT NULL,
                extras REAL DEFAULT 0,
                import_percent REAL,
                margin_percent REAL,
                domestic_transport REAL,

                warranty_percent REAL,
                service_percent REAL,
                instalation REAL,
                traning REAL,
                other REAL,

                base_total REAL,
                cost_total REAL,
                calculated_price REAL,
                final_price REAL,
                profit_final REAL,

                discount_percent REAL,
                discount_price REAL,
                profit_discount REAL,

                FOREIGN KEY (product_id) REFERENCES products(id)
            );
        """)

        cur.execute("CREATE INDEX IF NOT EXISTS idx_prices_product_id ON prices(product_id);")

        # Copy data
        # Since we added columns to prices_old (step 2), schemas match
        cur.execute("INSERT INTO prices SELECT * FROM prices_old")
        cur.execute("DROP TABLE prices_old")

    # Two one-way data repairs. Both are idempotent and both use the exact
    # same normalization/resolution rules as product_alias_service.
    from qp_crm.services.product_alias_service import normalize

    alias_rows = cur.execute(
        "SELECT alias, product_id FROM product_aliases;"
    ).fetchall()
    if alias_rows:
        by_name = {row["alias"]: row["product_id"] for row in alias_rows}
        product_rows = cur.execute("SELECT id, name FROM products;").fetchall()
        named = {}
        for row in product_rows:
            named.setdefault(normalize(row["name"]), []).append(row["id"])
        merged = {}
        for row in product_rows:
            key = normalize(row["name"])
            target = by_name.get(key)
            hits = named.get(key, [])
            # A live product whose normalized name is an alias of a DIFFERENT
            # product is the legacy merge source (add_alias refuses this
            # collision). Ambiguous duplicate keys are left for a human.
            if (target is not None and target != row["id"]
                    and len(hits) == 1):
                merged[row["id"]] = target
        if merged:
            def final_target(pid, seen=None):
                seen = set() if seen is None else seen
                while pid in merged and pid not in seen:
                    seen.add(pid)
                    pid = merged[pid]
                return pid
            for source_id, target_id in merged.items():
                cur.execute(
                    "UPDATE products SET merged_into = ? "
                    "WHERE id = ? AND merged_into IS NULL;",
                    (final_target(target_id), source_id),
                )

    # website_url is derived from the site link (2026-12-15): a linked
    # product's site page is authoritative. Unlinked legacy values are left
    # untouched (the field is still shown read-only on the form).
    cur.execute("""
        UPDATE products
        SET website_url = (
            SELECT url FROM site_products WHERE id = products.site_product_id
        )
        WHERE site_product_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM site_products WHERE id = products.site_product_id)
          AND COALESCE(website_url, '') <> COALESCE((
              SELECT url FROM site_products WHERE id = products.site_product_id
          ), '');
    """)


def migrate_offer_tables(cur):
    """offers/offer_items ALTERs for legacy databases (verbatim from
    offer/app.py init_db; no-ops on the canonical fresh schema)."""

    # --- Migration for existing databases ---
    add_column_if_missing(cur, "offers", "napomena TEXT")
    add_column_if_missing(cur, "offers", "is_template INTEGER DEFAULT 0")
    add_column_if_missing(cur, "offers", "client_pib TEXT")
    add_column_if_missing(cur, "offers", "client_mb TEXT")
    add_column_if_missing(cur, "offers", "country TEXT DEFAULT 'Srbija'")
    add_column_if_missing(cur, "offers", "special_discount_percent REAL DEFAULT 0.0")
    add_column_if_missing(cur, "offers", "total_special_discount REAL DEFAULT 0.0")
    add_column_if_missing(cur, "offers", "total_net_after_special_discount REAL DEFAULT 0.0")
    add_column_if_missing(cur, "offers", "third_discount_percent REAL DEFAULT 0.0")
    add_column_if_missing(cur, "offers", "total_third_discount REAL DEFAULT 0.0")
    add_column_if_missing(cur, "offers", "total_net_after_third_discount REAL DEFAULT 0.0")

    add_column_if_missing(cur, "offer_items", "discount_percent REAL DEFAULT 0.0")


def migrate_rent_tables(cur):
    """rent ALTERs for legacy databases (verbatim from rent/app.py)."""
    add_column_if_missing(cur, "rent_contracts", "is_signed INTEGER DEFAULT 0")
    # 2026-09-24 (user request): contract lifecycle status replaces the
    # is_signed boolean. Legacy rows translate once: signed -> 'potpisan_
    # ugovor', everything else -> the default 'u_izradi'. Idempotent (only
    # NULL/unset rows are matched, and the column DEFAULT fills fresh ones);
    # the is_signed column itself stays in the schema untouched -- old
    # backups/fixtures keep inserting it, no reader uses it anymore.
    add_column_if_missing(
        cur, "rent_contracts", "status TEXT NOT NULL DEFAULT 'u_izradi'")
    cur.execute("""
        UPDATE rent_contracts
        SET status = 'potpisan_ugovor'
        WHERE is_signed = 1 AND status = 'u_izradi';
    """)


# ---------------------------------------------------------------------------
# contacts module tables (P5-pre — the shared directory)
# ---------------------------------------------------------------------------

# Fixed KIND list (extend only by migration -- same discipline as the stock
# movement reasons, blueprint §5). One row per directory entry, human OR
# organization; legal-entity fields are simply empty for a person.
CONTACT_KINDS = ("company", "person")

# Fixed ROLE list: what the entry IS to the business. A contact holds at
# most ONE role (2026-12-30 user request: a person cannot be both a client
# and an employee). Legacy rows may still carry several; service writes
# enforce the single-role invariant.
CONTACT_ROLES = (
    "client",                # kupac / klijent
    "supplier",              # dobavljač
    "employee",              # zaposleni
    "external_collaborator", # spoljni saradnik
    "partner",               # partner
    "other",                 # ostalo
)

# Human labels shared by the directory form/list/badges and the offer owner
# picker (single source for UI wording; role keys stay stable in the DB/API).
CONTACT_ROLE_LABELS = {
    "client": "Klijent",
    "supplier": "Dobavljač",
    "employee": "Zaposleni",
    "external_collaborator": "Spoljni saradnik",
    "partner": "Partner",
    "other": "Ostalo",
}


def create_contacts_tables(cur):
    """contacts, contact_roles, contact_links (P5-pre; the deals-spine
    customers tables were REMOVED by user decision 2026-09-16 -- the
    directory is now the ONLY party registry). Roles are ROWS
    (contact_roles), not boolean columns: a role arriving later is a new
    value in the fixed list, never a new column.

    Conventions:
      * contacts archive (archived=1) by default; a hard delete is allowed
        only through the explicit unused-contact flow. Documents that
        reference an archived contact keep resolving it by id (rename-safe).
      * id + snapshot: consumers snapshot the fields they print (rent
        contracts already copy client_* columns; offers keep their client
        header) -- the directory never rewrites issued documents.
      * names resolved at read time: nothing stores a contact's name as a
        key. display_name is THE master name for humans and orgs alike
        (amendment 6b: rename = editing one master row).
      * person OR organization in one table (user decision, P5-pre chat):
        kind='person' rows hold first/last name + JMBG and leave PIB/MB
        empty; kind='company' rows are the inverse. One party model instead
        of two parallel tables that would need a union view everywhere.
      * user_id links an employee role to the app login account
        (nullable: the directory may list employees who never log in, and
        a login account may exist without a directory entry).
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL DEFAULT 'company',
            display_name TEXT NOT NULL,
            first_name TEXT, last_name TEXT,
            jmbg TEXT,
            pib TEXT, mb TEXT,
            account TEXT,
            billing_address TEXT, city TEXT,
            postal_code TEXT, country TEXT,
            email TEXT, phone TEXT,
            job_title TEXT,
            user_id INTEGER REFERENCES users(id),
            notes TEXT,
            created_at TEXT,
            archived INTEGER DEFAULT 0
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS contact_roles (
            contact_id INTEGER NOT NULL REFERENCES contacts(id),
            role TEXT NOT NULL,
            PRIMARY KEY (contact_id, role)
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS contact_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL REFERENCES contacts(id),
            name TEXT,
            address TEXT, city TEXT,
            postal_code TEXT, country TEXT,
            contact_name TEXT, contact_phone TEXT,
            notes TEXT
        );
    """)

    cur.execute("CREATE INDEX IF NOT EXISTS idx_contacts_name ON contacts(display_name);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_contacts_user ON contacts(user_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_contact_locations_contact ON contact_locations(contact_id);")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS contact_duplicate_ignores (
            contact_a INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
            contact_b INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
            created_at TEXT,
            PRIMARY KEY (contact_a, contact_b)
        );
    """)


def migrate_contacts(cur):
    """Contacts-side idempotent migrations (P5-pre + unification).

    1. Link columns: consumers reference the directory by id; issued
       documents keep their field snapshots (amendment 6d -- the directory
       never rewrites them). offers/rent_contracts gain contact_id.
    2. Backfill: legacy rent_clients rows become directory contacts
       (kind=company, role=client) exactly once, tracked by
       rent_clients.migrated_contact_id. The legacy table survives as a
       read-only seed source -- /rent/clients redirects to the directory.
    """
    add_column_if_missing(cur, "offers", "contact_id INTEGER REFERENCES contacts(id)")
    # Offer owner (informational): a directory person who is an employee or
    # external collaborator and is responsible for the offer. Directory
    # reference by id -- names resolve at read time, archived rows still
    # resolve on old offers (2026-12-30 user request).
    add_column_if_missing(
        cur, "offers",
        "responsible_contact_id INTEGER REFERENCES contacts(id)")
    add_column_if_missing(cur, "rent_contracts", "contact_id INTEGER REFERENCES contacts(id)")
    add_column_if_missing(cur, "rent_clients", "migrated_contact_id INTEGER REFERENCES contacts(id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_offers_contact_id ON offers(contact_id);")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_offers_responsible_contact "
        "ON offers(responsible_contact_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_rent_contracts_contact ON rent_contracts(contact_id);")

    # 2026-09-24 (user request): locations gain postal code + country --
    # ALTERs for legacy DBs; the canonical CREATE already carries them.
    add_column_if_missing(cur, "contact_locations", "postal_code TEXT")
    add_column_if_missing(cur, "contact_locations", "country TEXT")
    add_column_if_missing(cur, "contacts", "postal_code TEXT")

    backfill_rent_clients_into_contacts(cur)

    # Musterija-first era (user request 2026-09-22): link legacy documents
    # to the directory so the imenik shows every client's history. Idem-
    # potent: only contact_id IS NULL rows are matched; ambiguous rows
    # (PIB/MB vs name conflicts) stay unlinked for manual review.
    from qp_crm.services.contact_service import link_documents_to_contacts
    link_documents_to_contacts(cur)


def backfill_rent_clients_into_contacts(cur):
    """Copy every not-yet-migrated rent_clients row into contacts.

    One-way, idempotent, name-merge aware:
      * map legacy fields -> directory fields (representative -> job_title,
        rent_address/guarantor -> notes so no legacy data is dropped);
      * a rent_client whose (PIB, MB) already exists on a directory contact
        links to it instead of duplicating (second occurrence of the same
        company is the same party);
      * migrated_contact_id records the copy so re-boots never duplicate;
      * role is always 'client' (these were renters -- the klijent base).
    """
    cur.execute("""
        SELECT id, name, mb, pib, account, address, representative, email,
               rent_address, guarantor, migrated_contact_id
        FROM rent_clients
        WHERE migrated_contact_id IS NULL;
    """)
    legacy_rows = cur.fetchall()
    for row in legacy_rows:
        match = None
        if (row["pib"] and row["pib"].strip()) or (row["mb"] and row["mb"].strip()):
            cur.execute(
                """
                SELECT id FROM contacts
                WHERE (pib IS NOT NULL AND pib = ?) OR (mb IS NOT NULL AND mb = ?)
                LIMIT 1;
                """,
                (row["pib"] or "\0", row["mb"] or "\0"),
            )
            match = cur.fetchone()
        if match is not None:
            contact_id = match["id"]
        else:
            notes_parts = []
            if row["rent_address"]:
                notes_parts.append(f"Adresa zakupa: {row['rent_address']}")
            if row["guarantor"]:
                notes_parts.append(f"Jemac: {row['guarantor']}")
            cur.execute(
                """
                INSERT INTO contacts (kind, display_name, pib, mb, account,
                                      billing_address, email, phone, job_title,
                                      notes, created_at, archived)
                VALUES ('company', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0);
                """,
                (
                    row["name"],
                    row["pib"], row["mb"], row["account"],
                    row["address"], row["email"], None,
                    row["representative"],
                    "\n".join(notes_parts) or None,
                    row["rent_address"] or None,
                ),
            )
            contact_id = cur.lastrowid
            cur.execute(
                "INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?, 'client');",
                (contact_id,),
            )
        cur.execute(
            "UPDATE rent_clients SET migrated_contact_id = ? WHERE id = ?;",
            (contact_id, row["id"]),
        )


# ---------------------------------------------------------------------------
# warehouse module tables (P5 — stock & equipment)
# ---------------------------------------------------------------------------
# Adapted from blueprint §3 + amendments 2/5/6 with the 2026-09-25 user
# answers: NO deal links anywhere (the /deals spine was removed 2026-09-16;
# reservations use a free-text for_whom), custodian counterparty is the
# contacts directory (contact_locations sites resolve through it). The
# Komercijala/purchase-order module was removed 2026-12-11 (its tables and
# the shortfall PO-reference column are dropped on boot).

# Fixed closed sets (extend only by migration — same discipline as
# CONTACT_KINDS/CONTACT_ROLES, blueprint §5):

# What a catalog row IS (products.item_type). 'proizvod'/'usluga' were the
# original pair; the user asked (2026-12-10) for software, spare parts and
# additional equipment so a machine, a part, a licence and an accessory are
# distinguishable inside the ONE shared catalog. Values are stable keys (the
# API writes them); the labels are i18n keys the UI passes through _().
ITEM_TYPES = (
    ("proizvod",       "Physical product"),
    ("usluga",         "Service"),
    ("softver",        "Software"),
    ("deo",            "Part"),
    ("dodatna_oprema", "Additional equipment"),
)
ITEM_TYPE_VALUES = tuple(value for value, _label in ITEM_TYPES)
ITEM_TYPE_LABELS = dict(ITEM_TYPES)

# Artikal lifecycle (2026-12-15). This is the CATALOG row's status, never
# the warehouse device status (equipment.status is a separate lifecycle).
# 'privremen' is the queue state, 'neaktivan' is archive-only, and the
# technical merged marker lives in products.merged_into -- not in this list.
PRODUCT_STATUSES = (
    ("aktivan", "Aktivan"),
    ("privremen", "Privremen"),
    ("neaktivan", "Neaktivan"),
)
PRODUCT_STATUS_VALUES = tuple(value for value, _label in PRODUCT_STATUSES)
PRODUCT_STATUS_LABELS = dict(PRODUCT_STATUSES)
PRODUCT_STATUS_TEMP = "privremen"
PRODUCT_STATUS_ACTIVE = "aktivan"
PRODUCT_STATUS_INACTIVE = "neaktivan"

# WHAT a row is decides HOW it is tracked (user request 2026-12-11): the
# product form no longer asks for a tracking regime, and services/software
# cannot enter the warehouse at all. Changing the item type of an existing
# product therefore fixes a wrongly classified row.
TRACKING_BY_ITEM_TYPE = {
    "proizvod": "serialized",       # one row per physical unit, serial number
    "deo": "qty",                   # parts are counted, not serialized
    "dodatna_oprema": "qty",
    "usluga": "untracked",          # never in the warehouse
    "softver": "untracked",         # never in the warehouse
}

TRACKING_REGIMES = ("untracked", "qty", "serialized")

# P5-ROBA (2026-12-10): 'supplier' is a custodian for devices that are not
# ours yet -- ordered from a supplier, still waiting to be manufactured/
# shipped. It is NOT a physical location: a supplier-custody device is never
# counted as warehouse stock and never appears in the ledger until it is
# received. This is the Excel "poruč." (ordered) column made explicit.
CUSTODIAN_TYPES = ("warehouse", "customer", "supplier", "scrap")

# Lifecycle of ONE device row (the Excel "UREDJAJI" table, rebuilt):
#   to_order  -- committed/planned, not yet ordered from the supplier
#   ordered   -- ordered, waiting for arrival (has ordered_at/expected_at)
#   in_stock  -- physically in our warehouse (arrived_at set)
#   delivered -- handed to the customer (delivered_at set); LEAVES the active
#                table and stays reachable through the registry/history
#   loaned / test_demo / in_service -- temporarily with a customer/service
#   scrapped  -- terminal write-off
EQUIPMENT_STATUSES = (
    ("to_order",   "Treba naručiti"),
    ("ordered",    "Naručeno"),
    ("in_stock",   "U magacinu"),
    ("delivered",  "Isporučen"),
    ("loaned",     "Posuđen"),
    ("test_demo",  "Test/Demo"),
    ("in_service", "Na servisu"),
    ("scrapped",   "Rashodovan"),
)
EQUIPMENT_STATUS_VALUES = tuple(value for value, _label in EQUIPMENT_STATUSES)
EQUIPMENT_STATUS_LABELS = dict(EQUIPMENT_STATUSES)

MOVEMENT_REASONS = (
    ("purchase_in",          "Nabavka (ulaz)"),
    ("sale",                 "Prodaja"),
    ("free_issue",           "Besplatno izdato"),
    ("loan",                 "Zajam / pozajmica"),
    ("test_demo",            "Test / demo"),
    ("return",               "Povraćaj"),
    ("service_in",           "Prihvat na servis"),
    ("scrap",                "Rashod"),
    ("stocktake_adjustment", "Popis / korekcija"),
    ("transfer",             "Premeštanje"),
)
MOVEMENT_REASON_VALUES = tuple(value for value, _label in MOVEMENT_REASONS)
MOVEMENT_REASON_LABELS = dict(MOVEMENT_REASONS)

# Payment state of a device commitment (Excel "plać." column): the customer
# either owes everything, paid a deposit ("kapara" / "del. plaćeno"), or paid
# in full. Deliberately NOT an amount — the finance software is the legal
# truth for money; the device table only needs these states so the
# commercialist can see at a glance which machines are unpaid.
PAYMENT_STATUSES = (
    ("unpaid",  "Neplaćeno"),
    ("loan",    "Pozajmica"),
    ("deposit", "Kapara"),
    ("paid",    "Plaćeno"),
)
PAYMENT_STATUS_VALUES = tuple(value for value, _label in PAYMENT_STATUSES)
PAYMENT_STATUS_LABELS = dict(PAYMENT_STATUSES)

# Warehouse v2 (2026-12-30): the physical unit / obligation / order split.
# The legacy equipment/stock_movements tables stay untouched until the UI
# switch; the new model uses its own tables so old pages keep working.
STOCK_UNIT_STATUSES = (
    ("in_stock",   "U magacinu"),
    ("delivered",  "Isporučen"),
    ("loaned",     "Posuđen"),
    ("test_demo",  "Test/Demo"),
    ("in_service", "Na servisu"),
    ("scrapped",   "Rashodovan"),
)
STOCK_UNIT_STATUS_VALUES = tuple(value for value, _label in STOCK_UNIT_STATUSES)
STOCK_UNIT_STATUS_LABELS = dict(STOCK_UNIT_STATUSES)

STOCK_OBLIGATION_STATES = (
    ("open",    "Otvoreno"),
    ("ordered", "Naručeno"),
)
STOCK_OBLIGATION_STATE_VALUES = tuple(value for value, _label in STOCK_OBLIGATION_STATES)
STOCK_OBLIGATION_STATE_LABELS = dict(STOCK_OBLIGATION_STATES)

STOCK_LEDGER_REASONS = (
    ("initial",              "Početno stanje"),
    ("purchase_in",          "Nabavka"),
    ("transfer",             "Premeštanje"),
    ("sale",                 "Prodaja / isporuka"),
    ("loan",                 "Pozajmica"),
    ("test_demo",            "Test / demo"),
    ("return",               "Povraćaj od kupca"),
    ("permanent_return",     "Trajni povrat od kupca"),
    ("service_in",           "Prihvat na servis"),
    ("service_out",          "Vraćanje sa servisa"),
    ("scrap",                "Rashod"),
    ("stocktake_adjustment", "Popis / korekcija"),
)
STOCK_LEDGER_REASON_VALUES = tuple(value for value, _label in STOCK_LEDGER_REASONS)
STOCK_LEDGER_REASON_LABELS = dict(STOCK_LEDGER_REASONS)

STOCK_LOCATION_KINDS = ("warehouse", "employee", "customer")
STOCK_INTERNAL_LOCATION_KINDS = ("warehouse", "employee")


def create_warehouse_tables(cur):
    """equipment, stock_movements, reservations, equipment_shortfalls (P5).

    Conventions (blueprint §3/§4):
      * id + snapshot: rows reference products by nullable id AND carry
        name_snapshot, so a temp product (ad-hoc part/device with no catalog
        row) is representable everywhere — no forced catalog entries.
      * NO deletes: equipment rows live forever (exit = custodian 'scrap');
        movements are never deleted (correcting = a reversing movement);
        reservations/shortfalls close (released_at/closed_at), never vanish.
      * names resolved at read time: views JOIN products/contacts for
        display; nothing stores another entity's name as its key (rename =
        editing one master row).
      * tracking is opt-in per product (amendment 5): untracked products
        never appear in movements/reservations — the service layer gates.
    """
    # Serialized instances (lifts, PTI lanes, testers): ONE row per physical
    # machine, forever. custodian_type='warehouse' + status='in_stock' IS the
    # warehouse count (derived, no separate qty ledger for serialized goods).
    #
    # P5-ROBA (2026-12-10): the Excel device table lives here. A device row is
    # the WHOLE story from "treba naručiti" through delivery, so the columns
    # below split into three groups:
    #   * ordered lifecycle  -- ordered_at, expected_at
    #   * physical events    -- arrived_at (exact time in), delivered_at (exact
    #                           time handed to the customer)
    #   * commercial promise -- customer_contact_id / customer_name (who it is
    #                           for), payment_status (unpaid/loan/deposit/paid),
    #                           location (which warehouse / van it sits in)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS equipment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER REFERENCES products(id),
                                     -- NULL allowed = temp registration (no catalog row)
            name_snapshot TEXT NOT NULL,
                                     -- what it was called when registered
            serial_number TEXT,
                                     -- free text; duplicates allowed (visible in UI)
            custodian_type TEXT NOT NULL DEFAULT 'warehouse',
                                     -- warehouse | customer | supplier | scrap
            custodian_contact_id INTEGER REFERENCES contacts(id),
                                     -- set when custodian_type='customer'
            since_date TEXT NOT NULL,-- custody "since when" (the machine page's headline fact)
            status TEXT NOT NULL DEFAULT 'in_stock',
                                     -- to_order|ordered|in_stock|delivered|loaned|
                                     -- test_demo|in_service|scrapped
            expected_return_at TEXT, -- loan/test reminder hooks (P7 reads this)
            notes TEXT,
            created_at TEXT,
            -- P5-ROBA: the commercial promise (Excel KUPAC / plać. columns).
            -- customer_name is the free-text snapshot for imported/one-off
            -- customers that were not matched to the Imenik; customer_contact_id
            -- is the live link when it exists. Both are kept: the snapshot
            -- survives a contact rename and no import row is ever lost.
            customer_contact_id INTEGER REFERENCES contacts(id),
            contact_location_id INTEGER,
                                     -- the customer's site: 0 = their main
                                     -- address (virtual, resolved live from
                                     -- contacts), otherwise contact_locations(id).
                                     -- No FK on purpose: id 0 is not a row.
            customer_name TEXT,
            payment_status TEXT NOT NULL DEFAULT 'unpaid',
                                     -- unpaid | loan | deposit | paid
            -- P5-ROBA: the ordered lifecycle (Excel "poruč." + isporuka notes).
            -- ordered_at/expected_at are DATE strings (YYYY-MM-DD);
            -- arrived_at/delivered_at are UTC timestamps (exact time the
            -- device entered the warehouse / left for the customer).
            -- The supplier is deliberately NOT stored: brand already
            -- identifies it for our catalogue (user decision 2026-12-11).
            ordered_at TEXT,
            expected_at TEXT,
            arrived_at TEXT,
            delivered_at TEXT,
            location TEXT,         -- SNAPSHOT: warehouse name or the customer
                                     -- site as written at delivery time
            warehouse_id INTEGER REFERENCES warehouses(id)
                                     -- LIVE link for an in-stock device. The
                                     -- display still uses `location`, but a
                                     -- warehouse rename updates it through
                                     -- this id (never by matching free text).
        );
    """)
    # Our own warehouses / vans (user request 2026-12-10): the pick list for
    # "in stock" locations. Managed ONLY in Admin -> Magacini.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS warehouses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT
        );
    """)

    cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_product ON equipment(product_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_custodian ON equipment(custodian_contact_id);")
    # P5-ROBA indexes (status/customer/serial + products brand-category-name)
    # are created in migrate_warehouse, AFTER the guarded ALTERs that add the
    # columns on legacy DBs -- creating them here would fail on a live DB
    # whose equipment table predates the device-table columns.

    # The single movement ledger. direction='in' adds stock, 'out' removes;
    # contact_id is the counterparty (supplier on purchase_in, customer on
    # sale/loan/free_issue/service_in...). doc refs are deliberately NOT
    # modeled in v1 (optional evidence, blueprint §4.7) — the note carries
    # "po ponudi P-..." until a document-link batch adds them.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER REFERENCES products(id),
                                     -- qty-regime rows
            equipment_id INTEGER REFERENCES equipment(id),
                                     -- serialized rows
            name_snapshot TEXT,      -- temp products / free-text part names
            qty REAL,                -- qty regime only (direction-sign applied on read)
            direction TEXT NOT NULL, -- 'in' | 'out'
            reason TEXT NOT NULL,    -- MOVEMENT_REASONS closed set
            contact_id INTEGER REFERENCES contacts(id),
                                     -- counterparty (supplier/customer), NULL for internal
            note TEXT,
            moved_at TEXT NOT NULL,
            moved_by INTEGER REFERENCES users(id),
            warehouse_id INTEGER REFERENCES warehouses(id),
                                     -- warehouse this event belongs to (destination
                                     -- on in/return/transfer, source on warehouse out)
            warehouse_name_snapshot TEXT
                                     -- name as written into `note`; the history
                                     -- view swaps it for the CURRENT name via id
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_movements_product ON stock_movements(product_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_movements_equipment ON stock_movements(equipment_id);")

    # Coverage loop (user answer 2026-09-25: free-text 'for whom' only — the
    # deals spine is gone). Active = released_at IS NULL. One of
    # product_id (qty regime) / equipment_id (pinned instance) is required.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER REFERENCES products(id),
            equipment_id INTEGER REFERENCES equipment(id),
            qty REAL,
            for_whom TEXT NOT NULL,  -- customer name, job, internal note...
            note TEXT,
            created_at TEXT,
            released_at TEXT
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_reservations_product ON reservations(product_id);")

    # Donor parts = DEBTS, not inventory (amendment 5b): device A owes a part
    # that was taken to fix something else. closed_at = debt settled. The old
    # PO-reference column is gone with the purchase-order module.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS equipment_shortfalls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipment_id INTEGER NOT NULL REFERENCES equipment(id),
            part_product_id INTEGER REFERENCES products(id),
            part_name TEXT NOT NULL,
            taken_at TEXT NOT NULL,
            closed_at TEXT,
            note TEXT
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_shortfalls_equipment ON equipment_shortfalls(equipment_id);")

def _backfill_warehouse_links(cur):
    """Link legacy text locations/notes to warehouses.id (idempotent).

    Before this batch the only warehouse reference was the NAME copied into
    equipment.location / stock_movements.note. We match those strings to the
    seeded rows once, so an existing live DB gets working ids without a
    manual migration step. Matching is exact for the current location and
    longest-name-first for notes ("Magacin 10" wins over "Magacin 1").
    """
    tables = {row[0] for row in cur.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table';").fetchall()}
    if not {"equipment", "stock_movements", "warehouses"} <= tables:
        return
    cur.execute(
        """
        UPDATE equipment
        SET warehouse_id = (SELECT w.id FROM warehouses w
                            WHERE w.name = equipment.location)
        WHERE warehouse_id IS NULL
          AND custodian_type = 'warehouse'
          AND location IS NOT NULL
          AND EXISTS (SELECT 1 FROM warehouses w
                      WHERE w.name = equipment.location);
        """
    )
    rows = cur.execute(
        "SELECT id, note FROM stock_movements "
        "WHERE warehouse_id IS NULL AND note IS NOT NULL;"
    ).fetchall()
    if not rows:
        return
    names = cur.execute(
        "SELECT id, name FROM warehouses ORDER BY LENGTH(name) DESC, id;"
    ).fetchall()
    for row in rows:
        for warehouse in names:
            if warehouse["name"] and warehouse["name"] in row["note"]:
                cur.execute(
                    "UPDATE stock_movements "
                    "SET warehouse_id = ?, warehouse_name_snapshot = ? "
                    "WHERE id = ?;",
                    (warehouse["id"], warehouse["name"], row["id"]),
                )
                break


def migrate_warehouse(cur):
    """Warehouse-side idempotent migrations. All CREATEs are IF NOT EXISTS
    and every column is born in its canonical CREATE, so this is only the
    P5 schema cleanup: the retired rent_equipment orphan table is dropped
    from legacy DBs (fresh ones never had it — R-T8, 2026-09-24).

    P5-ROBA (2026-12-10): the equipment table grew the device-table columns
    (order/payment/customer/timestamps). Legacy DBs get them through the
    guarded ALTERs below; fresh DBs already have them from the CREATE.
    Both paths are idempotent, so this runs on every boot.
    """
    cur.execute("DROP TABLE IF EXISTS rent_equipment;")

    # The Komercijala/purchase-order module was deleted; drop its orphan
    # tables instead of leaving them in every database (child first).
    cur.execute("DROP TABLE IF EXISTS po_lines;")
    cur.execute("DROP TABLE IF EXISTS purchase_orders;")

    for column_ddl in (
        "contact_location_id INTEGER",
        "customer_contact_id INTEGER REFERENCES contacts(id)",
        "customer_name TEXT",
        "payment_status TEXT NOT NULL DEFAULT 'unpaid'",
        "ordered_at TEXT",
        "expected_at TEXT",
        "arrived_at TEXT",
        "delivered_at TEXT",
        "location TEXT",
        "warehouse_id INTEGER REFERENCES warehouses(id)",
    ):
        add_column_if_missing(cur, "equipment", column_ddl)

    # Supplier dropped (user decision 2026-12-11: the brand already
    # identifies the supplier for our catalogue). DROP COLUMN needs SQLite
    # 3.35+; the runtime ships 3.45, and no trigger/index references it.
    if "order_supplier" in {row[1] for row in cur.execute(
            "PRAGMA table_info(equipment);").fetchall()}:
        cur.execute("ALTER TABLE equipment DROP COLUMN order_supplier;")
    # Same for the dead PO reference on shortfall debts.
    if "po_ref" in {row[1] for row in cur.execute(
            "PRAGMA table_info(equipment_shortfalls);").fetchall()}:
        cur.execute("ALTER TABLE equipment_shortfalls DROP COLUMN po_ref;")

    # Movement -> warehouse links (2026-12-10): the note keeps the name that
    # was written at the event, while warehouse_id + snapshot let the history
    # view substitute the CURRENT name after a rename. No snapshot rewriting.
    add_column_if_missing(cur, "stock_movements",
                          "warehouse_id INTEGER REFERENCES warehouses(id)")
    add_column_if_missing(cur, "stock_movements", "warehouse_name_snapshot TEXT")

    # Indexes are what keeps the device table + registry fast once the catalog
    # grows to ~10k. Guarded by table existence: migration also runs on legacy
    # DBs that predate the warehouse module entirely (tests pin that path).
    tables = {row[0] for row in cur.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table';").fetchall()}
    if "equipment" in tables:
        cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_status ON equipment(status);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_customer ON equipment(customer_contact_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_serial ON equipment(serial_number);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_contact_location "
                    "ON equipment(contact_location_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_equipment_warehouse "
                    "ON equipment(warehouse_id);")
    if "stock_movements" in tables:
        cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_movements_warehouse "
                    "ON stock_movements(warehouse_id);")
    if "products" in tables:
        cur.execute("CREATE INDEX IF NOT EXISTS idx_products_brand_category ON products(brand, category, name);")

    # Warehouse pick list (Admin -> Magacini). Created here as well so a live
    # DB that predates the table gets it on boot; the seed is idempotent.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS warehouses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT
        );
    """)
    for name in ("Magacin 1", "Magacin 2", "Magacin 3", "Kombi"):
        cur.execute(
            "INSERT OR IGNORE INTO warehouses (name, is_active, created_at) "
            "VALUES (?, 1, NULL);", (name,))
    _backfill_warehouse_links(cur)

    # 2026-12-11: the ITEM TYPE now drives stock tracking, so existing rows
    # are brought in line with the rule (the product form no longer has a
    # regime selector): proizvod -> serialized, deo/dodatna_oprema -> qty,
    # usluga/softver -> untracked. Idempotent; legacy catalogs (pre-item_type)
    # are skipped by the column guard.
    product_columns = {row[1] for row in cur.execute(
        "PRAGMA table_info(products);").fetchall()}
    if {"item_type", "tracking_regime"} <= product_columns:
        for item_type_value, regime in TRACKING_BY_ITEM_TYPE.items():
            cur.execute(
                "UPDATE products SET tracking_regime = ? "
                "WHERE item_type = ? AND tracking_regime <> ?;",
                (regime, item_type_value, regime))


def create_stock_v2_tables(cur):
    """New warehouse model (2026-12-30), alongside the legacy tables."""
    # Warehouses gain a kind so vans can live in the same managed list.
    cols = {
        row[1] for row in cur.execute("PRAGMA table_info(warehouses);").fetchall()
    }
    if "kind" not in cols:
        cur.execute(
            "ALTER TABLE warehouses ADD COLUMN kind TEXT NOT NULL DEFAULT 'warehouse';")
        cur.execute("UPDATE warehouses SET kind = 'vehicle' WHERE name = 'Kombi';")

    # A customer obligation ("zaduženje") is product-level; it does not point
    # at an S/N and is not tied to a purchase tour.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_obligations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            qty REAL NOT NULL,
            delivered_qty REAL NOT NULL DEFAULT 0,
            returned_qty REAL NOT NULL DEFAULT 0,
            customer_contact_id INTEGER NOT NULL REFERENCES contacts(id),
            payment_status TEXT NOT NULL DEFAULT 'unpaid',
            state TEXT NOT NULL DEFAULT 'open',
            ordered_at TEXT,
            cancelled_at TEXT,
            note TEXT,
            created_at TEXT,
            created_by INTEGER REFERENCES users(id)
        );
    """)
    cols = {
        row[1] for row in cur.execute(
            "PRAGMA table_info(stock_obligations);").fetchall()
    }
    if "cancelled_at" not in cols:
        cur.execute(
            "ALTER TABLE stock_obligations ADD COLUMN cancelled_at TEXT;")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_obligations_product "
                "ON stock_obligations(product_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_obligations_customer "
                "ON stock_obligations(customer_contact_id);")

    # Our own supply tours ("porudžbina / tura"): one raw record per order,
    # even when the same product is ordered again in a later batch.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            qty REAL NOT NULL,
            received_qty REAL NOT NULL DEFAULT 0,
            ordered_at TEXT,
            expected_at TEXT,
            note TEXT,
            created_at TEXT,
            created_by INTEGER REFERENCES users(id),
            cancelled_at TEXT
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_orders_product "
                "ON stock_orders(product_id);")

    # Serialized physical units. A serial is mandatory here; it is created
    # only when the unit arrives. Customer/payment live on the obligation
    # until delivery, then the unit points at that obligation.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_units (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            serial_number TEXT NOT NULL,
            serial_norm TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'in_stock',
            location_kind TEXT,
            location_id INTEGER,
            contact_location_id INTEGER,
            owner_contact_id INTEGER REFERENCES contacts(id),
            obligation_id INTEGER REFERENCES stock_obligations(id),
            created_at TEXT,
            created_by INTEGER REFERENCES users(id),
            arrived_at TEXT,
            delivered_at TEXT,
            scrapped_at TEXT,
            note TEXT
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_units_product "
                "ON stock_units(product_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_units_status "
                "ON stock_units(status);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_units_location "
                "ON stock_units(location_kind, location_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_units_owner "
                "ON stock_units(owner_contact_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_units_obligation "
                "ON stock_units(obligation_id);")

    # Quantity stock per internal location. Only internal locations have a
    # balance; goods at a customer are outside our stock.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_balances (
            product_id INTEGER NOT NULL REFERENCES products(id),
            location_kind TEXT NOT NULL,
            location_id INTEGER NOT NULL,
            qty REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (product_id, location_kind, location_id)
        );
    """)

    # Movement/audit trail for both serialized and quantity stock.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            unit_id INTEGER REFERENCES stock_units(id),
            qty REAL,
            from_kind TEXT,
            from_id INTEGER,
            to_kind TEXT,
            to_id INTEGER,
            reason TEXT NOT NULL,
            note TEXT,
            obligation_id INTEGER REFERENCES stock_obligations(id),
            order_id INTEGER REFERENCES stock_orders(id),
            moved_at TEXT NOT NULL,
            moved_by INTEGER REFERENCES users(id)
        );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_ledger_product "
                "ON stock_ledger(product_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_ledger_unit "
                "ON stock_ledger(unit_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_ledger_moved "
                "ON stock_ledger(moved_at);")


# ---------------------------------------------------------------------------
# Audit log (P-6 User logs, 2026-11-06)
# ---------------------------------------------------------------------------
# ONE append-only audit_log table + AFTER INSERT/UPDATE/DELETE triggers on
# every business table. The user only wants WHO + WHEN (+ created/modified/
# deleted), not a value diff, so each trigger writes a single row with the
# acting user and a UTC timestamp. The acting user is injected per-connection
# by get_db() (see shared/db.py) via the scalar functions audit_user_id(),
# audit_username(), audit_source() and audit_now(); outside a request they
# return NULL/'system'.

# Tables that must NOT be audited: the log itself (recursion), the two
# existing log tables, and high-churn/technical tables (api_keys.last_used
# updates on every API call, users.last_login on every login, user_modules
# seed churn, global_settings config keys, site_products WP-sync snapshot).
AUDIT_EXCLUDE_TABLES = frozenset({
    "audit_log",
    "api_audit",
    "login_audit",
    "api_keys",
    "users",
    "user_modules",
    "global_settings",
    "site_products",
    "site_price_sync",
    "site_price_sync_state",
})


def create_audit_tables(cur):
    """The audit_log table + indexes (append-only, never pruned)."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            table_name TEXT NOT NULL,
            row_id INTEGER,               -- NULL for tables without an id column
            action TEXT NOT NULL,         -- 'created' | 'updated' | 'deleted'
            user_id INTEGER,              -- NULL = system / bootstrap / unknown
            username TEXT,                -- NULL = system
            source TEXT NOT NULL DEFAULT 'web',  -- 'web' | 'api' | 'system'
            record_label TEXT,            -- human label of the row at write time
            ts TEXT NOT NULL              -- UTC ISO 8601 (+00:00)
        );
    """)
    # Live databases created before record_label existed get the column here.
    add_column_if_missing(cur, "audit_log", "record_label TEXT")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_log_ts ON audit_log(ts);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_log_user ON audit_log(user_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_log_table ON audit_log(table_name);")
    # Queue reads the 'created' row for a page of product ids. The
    # (table_name, action, row_id, ts) prefix makes that a bounded lookup
    # instead of scanning the append-only log once per temporary product.
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_log_table_action_row_ts "
        "ON audit_log(table_name, action, row_id, ts);"
    )


def _quote_ident(name):
    """Double-quote a SQLite identifier (names come from our own schema)."""
    return '"' + name.replace('"', '""') + '"'


# Column names tried (in order) as the human label for a table's audit row.
# Chosen generically so a NEW module's table with a `name`/`number` column is
# labelled automatically with zero extra mapping.
AUDIT_LABEL_COLUMNS = (
    "name", "offer_number", "contract_number", "display_name", "name_snapshot",
    "item_name", "alias", "for_whom", "part_name", "category",
    "serial_number", "username", "slug",
)

# Child tables whose useful label is a PARENT row (a subquery), not any
# column on the row itself. `{alias}` is NEW (INSERT/UPDATE) or OLD (DELETE).
AUDIT_LABEL_EXPR = {
    "prices": "(SELECT name FROM products WHERE id = {alias}.product_id)",
}


def _label_expr(name, alias, cols):
    """The SQL expression for a table's human label, or 'NULL'."""
    if name in AUDIT_LABEL_EXPR:
        return AUDIT_LABEL_EXPR[name].format(alias=alias)
    for col in AUDIT_LABEL_COLUMNS:
        if col in cols:
            return f"{alias}.{col}"
    return "NULL"


def create_audit_triggers(cur):
    """Create AFTER INSERT/UPDATE/DELETE triggers on every table NOT in
    AUDIT_EXCLUDE_TABLES. Enumerated from sqlite_master at boot (blacklist
    approach), so a NEW module's tables are audited automatically as long as
    they are created before this step (the last one in init_all_modules).

    Existing audit_* triggers are dropped first: CREATE IF NOT EXISTS alone
    would leave STALE trigger bodies behind when the body changes (e.g. when
    record_label was added)."""
    existing = [
        r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name GLOB 'audit_*';"
        ).fetchall()
    ]
    for trig in existing:
        cur.execute(f"DROP TRIGGER IF EXISTS {_quote_ident(trig)};")

    names = [
        r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
    ]
    for name in names:
        if name in AUDIT_EXCLUDE_TABLES:
            continue
        cols = [
            r[1] for r in cur.execute(f"PRAGMA table_info({_quote_ident(name)});").fetchall()
        ]
        has_id = "id" in cols
        ident = _quote_ident(name)
        safe_name = name.replace("'", "''")  # for the string literal
        # One AFTER trigger per action; row_id = NEW.id/OLD.id where the
        # table has an id column, else NULL (config tables keyed by TEXT).
        for suffix, timing, alias, action in (
            ("ins", "INSERT", "NEW", "created"),
            ("upd", "UPDATE", "NEW", "updated"),
            ("del", "DELETE", "OLD", "deleted"),
        ):
            row_id_expr = f"{alias}.id" if has_id else "NULL"
            label_expr = _label_expr(name, alias, cols)
            label_sql = f"substr({label_expr}, 1, 120)" if label_expr != "NULL" else "NULL"
            cur.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS audit_{name}_{suffix}
                AFTER {timing} ON {ident}
                FOR EACH ROW
                BEGIN
                    INSERT INTO audit_log (table_name, row_id, action, user_id, username, source, record_label, ts)
                    VALUES ('{safe_name}', {row_id_expr}, '{action}',
                            audit_user_id(), audit_username(), audit_source(), {label_sql}, audit_now());
                END;
                """
            )
