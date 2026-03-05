import sqlite3
import os

DATABASE_NAME = "rice_mill_erp.db"

def get_db():
    """Get database connection."""
    conn = sqlite3.connect(DATABASE_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    """Initialize the database with all tables."""
    conn = get_db()
    cursor = conn.cursor()

    # ─────────────────────────────────────────
    # LOOKUP / REFERENCE TABLES
    # ─────────────────────────────────────────

    cursor.executescript("""

        -- Item Categories
        -- e.g. Raw Material, Finished Good, By-product, Packaging, Spare Parts
        CREATE TABLE IF NOT EXISTS item_categories (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            description     TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Units of Measure
        -- e.g. Sack, Kilo, Piece, Liter, Bag
        CREATE TABLE IF NOT EXISTS uom (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            abbreviation    TEXT NOT NULL,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Warehouses / Storage Locations
        CREATE TABLE IF NOT EXISTS warehouses (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            location        TEXT,
            description     TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Suppliers / Farmers
        CREATE TABLE IF NOT EXISTS suppliers (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL,
            contact_number  TEXT,
            address         TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Users
        CREATE TABLE IF NOT EXISTS users (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            username        TEXT NOT NULL UNIQUE,
            password_hash   TEXT NOT NULL,
            full_name       TEXT NOT NULL,
            role            TEXT NOT NULL DEFAULT 'encoder',
            -- roles: admin, manager, encoder, cashier, miller
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- ─────────────────────────────────────────
        -- INVENTORY CORE TABLES
        -- ─────────────────────────────────────────

        -- Master Item List
        CREATE TABLE IF NOT EXISTS items (
            id                      INTEGER PRIMARY KEY AUTOINCREMENT,
            item_code               TEXT NOT NULL UNIQUE,
            name                    TEXT NOT NULL,
            description             TEXT,
            category_id             INTEGER NOT NULL,
            uom_id                  INTEGER NOT NULL,

            -- Pricing
            cost_per_unit           REAL NOT NULL DEFAULT 0,
            selling_price_per_unit  REAL NOT NULL DEFAULT 0,

            -- Stock Control
            min_stock_level         REAL NOT NULL DEFAULT 0,
            max_stock_level         REAL NOT NULL DEFAULT 0,
            reorder_point           REAL NOT NULL DEFAULT 0,

            -- Item-specific fields
            rice_grade              TEXT,
            -- For finished goods: Premium, Well-milled, Regular
            palay_variety           TEXT,
            -- For raw materials: IR64, RC222, Sinandomeng, etc.
            compatible_equipment    TEXT,
            -- For spare parts: which machine this part belongs to

            -- Status
            is_active               INTEGER NOT NULL DEFAULT 1,

            -- Audit
            created_by              INTEGER,
            updated_by              INTEGER,
            created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (category_id)   REFERENCES item_categories(id),
            FOREIGN KEY (uom_id)        REFERENCES uom(id),
            FOREIGN KEY (created_by)    REFERENCES users(id),
            FOREIGN KEY (updated_by)    REFERENCES users(id)
        );

        -- Item Stock Per Warehouse (Inventory Ledger)
        -- Tracks how much of each item is in each warehouse
        CREATE TABLE IF NOT EXISTS item_stock (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id         INTEGER NOT NULL,
            warehouse_id    INTEGER NOT NULL,
            quantity        REAL NOT NULL DEFAULT 0,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            UNIQUE(item_id, warehouse_id),
            FOREIGN KEY (item_id)       REFERENCES items(id),
            FOREIGN KEY (warehouse_id)  REFERENCES warehouses(id)
        );

        -- Item Batch / Lot Tracking
        -- Tracks each batch of stock with its own dates and quantity
        CREATE TABLE IF NOT EXISTS item_batches (
            id                      INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id                 INTEGER NOT NULL,
            warehouse_id            INTEGER NOT NULL,
            batch_number            TEXT,
            quantity                REAL NOT NULL DEFAULT 0,
            remaining_quantity      REAL NOT NULL DEFAULT 0,
            cost_per_unit           REAL NOT NULL DEFAULT 0,

            -- Dates
            acquisition_date        DATE,
            production_date         DATE,
            best_before_date        DATE,

            -- Source tracking
            supplier_id             INTEGER,
            -- For palay: which farmer/supplier
            moisture_content        REAL,
            -- For palay: moisture % at delivery
            milling_job_id          INTEGER,
            -- For finished goods: which milling job produced this

            -- Reference document
            reference_type          TEXT,
            -- Purchase, Milling, Adjustment, Opening
            reference_id            INTEGER,
            -- ID of the source transaction

            -- Audit
            created_by              INTEGER,
            created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (item_id)       REFERENCES items(id),
            FOREIGN KEY (warehouse_id)  REFERENCES warehouses(id),
            FOREIGN KEY (supplier_id)   REFERENCES suppliers(id),
            FOREIGN KEY (created_by)    REFERENCES users(id)
        );

        -- ─────────────────────────────────────────
        -- STOCK MOVEMENT LOG
        -- Every stock in/out is recorded here automatically
        -- ─────────────────────────────────────────

        CREATE TABLE IF NOT EXISTS stock_movements (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id             INTEGER NOT NULL,
            warehouse_id        INTEGER NOT NULL,
            batch_id            INTEGER,
            movement_type       TEXT NOT NULL,
            -- IN: Purchase, Milling Output, Adjustment In, Opening Balance
            -- OUT: Sale, Milling Input, Adjustment Out, Damaged, Expired

            quantity            REAL NOT NULL,
            -- Positive = IN, Negative = OUT

            quantity_before     REAL NOT NULL,
            quantity_after      REAL NOT NULL,
            unit_cost           REAL,

            -- What triggered this movement
            reference_type      TEXT,
            -- Purchase, Sale, MillingJob, Adjustment
            reference_id        INTEGER,
            -- ID of the triggering transaction

            notes               TEXT,
            adjustment_reason   TEXT,
            -- Required when movement_type is Adjustment

            -- Audit
            created_by          INTEGER,
            created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (item_id)       REFERENCES items(id),
            FOREIGN KEY (warehouse_id)  REFERENCES warehouses(id),
            FOREIGN KEY (batch_id)      REFERENCES item_batches(id),
            FOREIGN KEY (created_by)    REFERENCES users(id)
        );

        -- ─────────────────────────────────────────
        -- PALAY BUYING MODULE
        -- ─────────────────────────────────────────

        -- Agents / Brokers
        -- The person who physically delivers the palay
        CREATE TABLE IF NOT EXISTS agents (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL,
            contact_number  TEXT,
            address         TEXT,
            notes           TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Palay Varieties
        -- e.g. IR64, RC222, Sinandomeng, NSIC Rc222
        CREATE TABLE IF NOT EXISTS palay_varieties (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            description     TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Palay Purchase Header
        -- One record per delivery transaction
        CREATE TABLE IF NOT EXISTS palay_purchases (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            purchase_no         TEXT NOT NULL UNIQUE,
            -- e.g. PB-2025-001 (auto-generated)
            purchase_date       DATE NOT NULL,

            -- Agent / Broker who delivered
            agent_id            INTEGER NOT NULL,

            -- Vehicle details
            vehicle_plate       TEXT,
            driver_name         TEXT,

            -- Warehouse where palay will be stored
            warehouse_id        INTEGER NOT NULL,

            -- Palay details
            variety_id          INTEGER,
            number_of_sacks     INTEGER NOT NULL DEFAULT 0,
            gross_weight_kg     REAL NOT NULL DEFAULT 0,
            -- Weight including sacks
            net_weight_kg       REAL NOT NULL DEFAULT 0,
            -- Final payable weight (no deductions in this setup)

            -- Pricing
            price_per_kg        REAL NOT NULL DEFAULT 0,
            total_amount        REAL NOT NULL DEFAULT 0,
            -- net_weight_kg × price_per_kg

            -- Payment
            payment_status      TEXT NOT NULL DEFAULT 'Unpaid',
            -- Unpaid, Paid
            payment_date        DATE,
            payment_notes       TEXT,

            -- Status
            status              TEXT NOT NULL DEFAULT 'Received',
            -- Received, Cancelled

            notes               TEXT,

            -- Audit
            created_by          INTEGER,
            updated_by          INTEGER,
            created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (agent_id)      REFERENCES agents(id),
            FOREIGN KEY (warehouse_id)  REFERENCES warehouses(id),
            FOREIGN KEY (variety_id)    REFERENCES palay_varieties(id),
            FOREIGN KEY (created_by)    REFERENCES users(id),
            FOREIGN KEY (updated_by)    REFERENCES users(id)
        );

        -- Palay Purchase Payments
        -- Tracks cash payments made for a purchase
        CREATE TABLE IF NOT EXISTS palay_payments (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            purchase_id     INTEGER NOT NULL,
            payment_date    DATE NOT NULL,
            amount_paid     REAL NOT NULL DEFAULT 0,
            payment_method  TEXT NOT NULL DEFAULT 'Cash',
            -- Cash, Check
            reference_no    TEXT,
            -- Check number if applicable
            notes           TEXT,
            created_by      INTEGER,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (purchase_id)   REFERENCES palay_purchases(id),
            FOREIGN KEY (created_by)    REFERENCES users(id)
        );

        -- ─────────────────────────────────────────
        -- SALES MODULE
        -- ─────────────────────────────────────────

        -- Customers
        -- Walk-in customers can be saved or recorded as "Walk-in"
        CREATE TABLE IF NOT EXISTS customers (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL,
            contact_number  TEXT,
            address         TEXT,
            customer_type   TEXT NOT NULL DEFAULT 'Regular',
            -- Walk-in, Regular, Wholesale
            notes           TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Sales Order Header
        -- One record per sale transaction
        CREATE TABLE IF NOT EXISTS sales_orders (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            so_number           TEXT NOT NULL UNIQUE,
            -- e.g. SO-2025-001 (auto-generated)
            sale_date           DATE NOT NULL,
            customer_id         INTEGER,
            -- NULL = walk-in (anonymous)
            customer_name       TEXT,
            -- Snapshot of customer name at time of sale
            customer_address    TEXT,
            -- Snapshot of address at time of sale

            -- Vehicle / Delivery
            vehicle_plate       TEXT,
            driver_name         TEXT,

            -- Payment
            payment_term        TEXT NOT NULL DEFAULT 'Cash',
            -- Cash, Credit, Partial, Prepaid
            payment_status      TEXT NOT NULL DEFAULT 'Unpaid',
            -- Unpaid, Partial, Paid

            -- Totals (computed from line items)
            total_sacks         INTEGER NOT NULL DEFAULT 0,
            subtotal            REAL NOT NULL DEFAULT 0,
            discount_amount     REAL NOT NULL DEFAULT 0,
            total_amount        REAL NOT NULL DEFAULT 0,
            -- subtotal - discount
            amount_paid         REAL NOT NULL DEFAULT 0,
            balance             REAL NOT NULL DEFAULT 0,

            -- Status
            status              TEXT NOT NULL DEFAULT 'Completed',
            -- Completed, Cancelled

            notes               TEXT,

            -- Audit
            created_by          INTEGER,
            updated_by          INTEGER,
            created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (customer_id)   REFERENCES customers(id),
            FOREIGN KEY (created_by)    REFERENCES users(id),
            FOREIGN KEY (updated_by)    REFERENCES users(id)
        );

        -- Sales Order Line Items
        -- Each row = one rice grade/item in a sale
        CREATE TABLE IF NOT EXISTS sales_order_items (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            so_id           INTEGER NOT NULL,
            item_id         INTEGER NOT NULL,
            warehouse_id    INTEGER NOT NULL,

            -- Snapshot of item details at time of sale
            item_name       TEXT NOT NULL,
            rice_grade      TEXT,

            -- Quantity & Pricing
            quantity_sacks  INTEGER NOT NULL DEFAULT 0,
            price_per_sack  REAL NOT NULL DEFAULT 0,
            subtotal        REAL NOT NULL DEFAULT 0,
            -- quantity_sacks × price_per_sack

            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (so_id)         REFERENCES sales_orders(id),
            FOREIGN KEY (item_id)       REFERENCES items(id),
            FOREIGN KEY (warehouse_id)  REFERENCES warehouses(id)
        );

        -- Sales Payments
        -- Tracks payments for credit/partial sales
        CREATE TABLE IF NOT EXISTS sales_payments (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            so_id           INTEGER NOT NULL,
            payment_date    DATE NOT NULL,
            amount_paid     REAL NOT NULL DEFAULT 0,
            payment_method  TEXT NOT NULL DEFAULT 'Cash',
            -- Cash, Check, Bank Transfer
            reference_no    TEXT,
            notes           TEXT,
            created_by      INTEGER,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (so_id)         REFERENCES sales_orders(id),
            FOREIGN KEY (created_by)    REFERENCES users(id)
        );

        -- ─────────────────────────────────────────
        -- MILLING OPERATIONS MODULE
        -- ─────────────────────────────────────────

        -- Machines / Mills
        -- The physical milling equipment
        CREATE TABLE IF NOT EXISTS machines (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            -- e.g. Mill 1, Huller A
            description     TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Milling Job Header
        -- One record per milling run
        CREATE TABLE IF NOT EXISTS milling_jobs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            job_number      TEXT NOT NULL UNIQUE,
            -- e.g. MJ-2025-001
            job_date        DATE NOT NULL,
            machine_id      INTEGER,

            -- Palay input
            palay_item_id   INTEGER NOT NULL,
            -- Which item in inventory was used
            palay_warehouse_id INTEGER NOT NULL,
            -- Where was it taken from
            variety_id      INTEGER,
            -- Palay variety (informational)
            palay_input_kg  REAL NOT NULL DEFAULT 0,
            -- Total palay consumed (kg)

            -- Status
            status          TEXT NOT NULL DEFAULT 'Completed',
            -- Completed, Cancelled

            notes           TEXT,

            -- Audit
            created_by      INTEGER,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (machine_id)        REFERENCES machines(id),
            FOREIGN KEY (palay_item_id)     REFERENCES items(id),
            FOREIGN KEY (palay_warehouse_id) REFERENCES warehouses(id),
            FOREIGN KEY (variety_id)        REFERENCES palay_varieties(id),
            FOREIGN KEY (created_by)        REFERENCES users(id)
        );

        -- Milling Job Outputs
        -- Each row = one output product from a milling job
        -- e.g. Rice Premium, Rice Bran, Rice Husk, Broken Rice
        CREATE TABLE IF NOT EXISTS milling_outputs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id          INTEGER NOT NULL,
            item_id         INTEGER NOT NULL,
            -- The output item (must already exist in items table)
            warehouse_id    INTEGER NOT NULL,
            -- Where the output will be stored
            item_name       TEXT NOT NULL,
            -- Snapshot of item name
            rice_grade      TEXT,
            -- Snapshot of grade (if applicable)
            output_kg       REAL NOT NULL DEFAULT 0,
            -- Weight produced
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (job_id)        REFERENCES milling_jobs(id),
            FOREIGN KEY (item_id)       REFERENCES items(id),
            FOREIGN KEY (warehouse_id)  REFERENCES warehouses(id)
        );

        -- ─────────────────────────────────────────
        -- BUSINESS PARTNERS
        -- ─────────────────────────────────────────

        -- Unified Suppliers & Customers master list
        -- A partner can be Supplier, Customer, or Both
        CREATE TABLE IF NOT EXISTS business_partners (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            code            TEXT NOT NULL UNIQUE,
            -- e.g. SUP-001, CUS-001
            name            TEXT NOT NULL,
            partner_type    TEXT NOT NULL DEFAULT 'Supplier',
            -- Supplier, Customer, Both
            contact_person  TEXT,
            contact_number  TEXT,
            address         TEXT,
            city            TEXT,
            province        TEXT,
            credit_limit    REAL NOT NULL DEFAULT 0,
            -- For customers: max credit allowed
            current_balance REAL NOT NULL DEFAULT 0,
            -- Running receivable / payable balance
            notes           TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- ─────────────────────────────────────────
        -- SEED DEFAULT DATA
        -- Order matters: parent tables first, then children
        -- ─────────────────────────────────────────

        -- 1. Item Categories (no dependencies)
        INSERT OR IGNORE INTO item_categories (name, description) VALUES
            ('Raw Materials',       'Palay and other raw inputs'),
            ('Finished Goods',      'Milled rice by grade'),
            ('By-products',         'Bran, husk, broken rice'),
            ('Packaging Materials', 'Sacks, bags, and other packaging'),
            ('Spare Parts',         'Machine parts and supplies');

        -- 2. Units of Measure (no dependencies)
        INSERT OR IGNORE INTO uom (name, abbreviation) VALUES
            ('Sack',    'sack'),
            ('Kilogram','kg'),
            ('Piece',   'pc'),
            ('Liter',   'L'),
            ('Bag',     'bag'),
            ('Ton',     'ton');

        -- 3. Warehouses (no dependencies)
        INSERT OR IGNORE INTO warehouses (name, location, description) VALUES
            ('Main Warehouse',  'Main Building',    'Primary storage location'),
            ('Palay Storage',   'Warehouse A',      'Raw palay storage'),
            ('Rice Storage',    'Warehouse B',      'Milled rice storage'),
            ('By-products',     'Warehouse C',      'Bran and husk storage');

        -- 4. Palay Varieties (no dependencies)
        INSERT OR IGNORE INTO palay_varieties (name, description) VALUES
            ('IR64',            'Inbred variety, most common'),
            ('RC222',           'NSIC Rc222, high-yielding'),
            ('Sinandomeng',     'Premium aromatic variety'),
            ('NSIC Rc160',      'Hybrid variety'),
            ('PSB Rc18',        'Mestizo, popular in Luzon'),
            ('RC216',           'Dwarf variety');

        -- 5. Machines (no dependencies)
        INSERT OR IGNORE INTO machines (name, description) VALUES
            ('Mill 1', 'Main milling machine'),
            ('Mill 2', 'Secondary milling machine');

        -- 6. Admin User (no dependencies)
        INSERT OR IGNORE INTO users (username, password_hash, full_name, role) VALUES
            ('admin', 'changeme', 'System Administrator', 'admin');

        -- 7. Walk-in Customer (no dependencies)
        INSERT OR IGNORE INTO customers (id, name, customer_type, notes) VALUES
            (1, 'Walk-in Customer', 'Walk-in', 'Default walk-in customer for anonymous sales');

        -- 8. Items (depends on item_categories and uom)
        -- Raw Materials
        INSERT OR IGNORE INTO items (item_code, name, description, category_id, uom_id, cost_per_unit, selling_price_per_unit, reorder_point, palay_variety, is_active) VALUES
            ('PAL-IR64',  'Palay - IR64',        'Inbred variety, most common',       1, 2, 18.00,  0.00, 5000, 'IR64',        1),
            ('PAL-RC222', 'Palay - RC222',        'High-yielding NSIC variety',        1, 2, 19.00,  0.00, 5000, 'RC222',       1),
            ('PAL-SIND',  'Palay - Sinandomeng',  'Premium aromatic variety',          1, 2, 22.00,  0.00, 3000, 'Sinandomeng', 1);

        -- Finished Goods
        INSERT OR IGNORE INTO items (item_code, name, description, category_id, uom_id, cost_per_unit, selling_price_per_unit, reorder_point, rice_grade, is_active) VALUES
            ('RIC-PREM',  'Rice - Premium',       'Premium grade milled rice',         2, 1, 0.00, 2400.00, 50, 'Premium',    1),
            ('RIC-WELM',  'Rice - Well-milled',   'Well-milled grade rice',            2, 1, 0.00, 2200.00, 50, 'Well-milled',1),
            ('RIC-REG',   'Rice - Regular',       'Regular grade milled rice',         2, 1, 0.00, 2000.00, 30, 'Regular',    1),
            ('RIC-SPEC',  'Rice - Special',       'Special grade, aromatic varieties', 2, 1, 0.00, 2600.00, 20, 'Special',    1);

        -- By-products
        INSERT OR IGNORE INTO items (item_code, name, description, category_id, uom_id, cost_per_unit, selling_price_per_unit, reorder_point, is_active) VALUES
            ('BYP-BRAN',  'Rice Bran (Darak)',    'Rice bran, used for animal feed',   3, 2, 0.00,   8.00, 500, 1),
            ('BYP-HUSK',  'Rice Husk (Ipa)',      'Rice husk / ipa, used as fuel',     3, 2, 0.00,   2.00, 500, 1),
            ('BYP-BRKN',  'Broken Rice (Binlid)', 'Broken rice, lower grade',          3, 2, 0.00,  18.00, 200, 1);

        -- Packaging Materials
        INSERT OR IGNORE INTO items (item_code, name, description, category_id, uom_id, cost_per_unit, selling_price_per_unit, reorder_point, is_active) VALUES
            ('PKG-S50',   'Rice Sack 50kg',       'Woven polypropylene sack, 50kg',    4, 3, 12.00,   0.00, 200, 1),
            ('PKG-S25',   'Rice Sack 25kg',       'Woven polypropylene sack, 25kg',    4, 3,  8.00,   0.00, 100, 1),
            ('PKG-BAG5',  'Rice Bag 5kg',         'Retail bag, 5kg printed',           4, 3,  4.50,   0.00, 100, 1),
            ('PKG-TWINE', 'Sack Twine',           'Twine for sewing sacks',            4, 3,  0.50,   0.00, 500, 1);

        -- Spare Parts
        INSERT OR IGNORE INTO items (item_code, name, description, category_id, uom_id, cost_per_unit, selling_price_per_unit, reorder_point, compatible_equipment, is_active) VALUES
            ('SPR-BELT1', 'Drive Belt (Type A)',  'Main drive belt for huller',        5, 3, 350.00,  0.00, 5, 'Huller',     1),
            ('SPR-BELT2', 'Drive Belt (Type B)',  'Secondary drive belt',              5, 3, 280.00,  0.00, 5, 'Polisher',   1),
            ('SPR-RUBB',  'Rubber Roll',          'Rubber roll for dehusker',          5, 3, 850.00,  0.00, 2, 'Dehusker',   1),
            ('SPR-SIEVE', 'Sieve Screen',         'Mesh sieve for separating rice',    5, 3, 450.00,  0.00, 3, 'Separator',  1),
            ('SPR-BRG',   'Bearing Set',          'Standard bearing set for shafts',   5, 3, 180.00,  0.00, 4, 'All Mills',  1);

        -- 9. Business Partners (no dependencies)
        INSERT OR IGNORE INTO business_partners (code, name, partner_type, contact_number, address, city, province) VALUES
            ('SUP-001', 'Dela Cruz Farms',        'Supplier', '09171234567', 'Brgy. San Jose',    'Cabanatuan', 'Nueva Ecija'),
            ('SUP-002', 'Santos Palay Trading',   'Supplier', '09281234567', 'Brgy. Poblacion',   'Talavera',   'Nueva Ecija'),
            ('SUP-003', 'Reyes Agri Supply',      'Supplier', '09391234567', 'Brgy. Mabini',      'Gapan',      'Nueva Ecija'),
            ('CUS-001', 'Metro Rice Distributor', 'Customer', '09171111111', 'Brgy. Bagong Silang','Quezon City','Metro Manila'),
            ('CUS-002', 'LuzMinda General Store', 'Customer', '09282222222', 'Brgy. Centro',      'Cabanatuan', 'Nueva Ecija'),
            ('CUS-003', 'Northgate Supermarket',  'Customer', '09393333333', 'Maharlika Highway',  'San Jose',   'Nueva Ecija');

    """)

    conn.commit()
    conn.close()
    print("✅ Database initialized: rice_mill_erp.db")

if __name__ == "__main__":
    init_db()

def migrate_db():
    """Run schema migrations for new features."""
    conn   = get_db()
    cursor = conn.cursor()

    # 1. Add kg_per_sack to items
    try:
        cursor.execute("ALTER TABLE items ADD COLUMN kg_per_sack REAL NOT NULL DEFAULT 50")
        print("✓ Migration: items.kg_per_sack added")
    except Exception:
        pass  # already exists

    # 2. Add sack_brand_id to items
    try:
        cursor.execute("ALTER TABLE items ADD COLUMN sack_brand_id INTEGER REFERENCES sack_brands(id)")
        print("✓ Migration: items.sack_brand_id added")
    except Exception:
        pass

    # 3. Sack brands table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sack_brands (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            description     TEXT,
            design_code     TEXT,
            capacity_kg     REAL NOT NULL DEFAULT 50,
            cost_per_sack   REAL NOT NULL DEFAULT 0,
            current_stock   INTEGER NOT NULL DEFAULT 0,
            reorder_point   INTEGER NOT NULL DEFAULT 100,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 4. Sack transactions table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sack_transactions (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            sack_brand_id   INTEGER NOT NULL REFERENCES sack_brands(id),
            transaction_type TEXT NOT NULL,
            -- Received, Issued, Returned, Damaged, Lost, Adjustment
            quantity        INTEGER NOT NULL,
            -- positive = IN, negative = OUT
            quantity_before INTEGER NOT NULL DEFAULT 0,
            quantity_after  INTEGER NOT NULL DEFAULT 0,
            reference_type  TEXT,
            -- Purchase, MillingJob, Adjustment
            reference_id    INTEGER,
            notes           TEXT,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()
    print("✓ Migrations complete")
