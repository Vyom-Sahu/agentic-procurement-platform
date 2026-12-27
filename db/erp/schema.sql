-- Simulated ERP, applied by `make schema-erp` as procurement_admin (not by alembic). Idempotent.
-- Money and rates are double precision, so query results are plain JSON numbers.

CREATE TABLE IF NOT EXISTS erp.suppliers (
    id integer PRIMARY KEY,
    name text NOT NULL UNIQUE,
    country text NOT NULL,
    categories text[] NOT NULL,
    active boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS erp.supplier_performance (
    supplier_id integer NOT NULL REFERENCES erp.suppliers (id),
    period text NOT NULL,
    on_time_rate double precision NOT NULL,
    defect_rate double precision NOT NULL,
    avg_delay_days double precision NOT NULL,
    orders_count integer NOT NULL,
    PRIMARY KEY (supplier_id, period)
);

CREATE TABLE IF NOT EXISTS erp.products (
    sku text PRIMARY KEY,
    name text NOT NULL,
    category text NOT NULL,
    uom text NOT NULL
);

CREATE TABLE IF NOT EXISTS erp.inventory (
    sku text NOT NULL REFERENCES erp.products (sku),
    warehouse text NOT NULL,
    on_hand integer NOT NULL,
    reorder_point integer NOT NULL,
    lead_time_days integer NOT NULL,
    PRIMARY KEY (sku, warehouse)
);

-- Orders drafted by the platform use po_id = 'PO-' || run_id || '-' || line_no.
CREATE TABLE IF NOT EXISTS erp.purchase_orders (
    po_id text PRIMARY KEY,
    run_id uuid,
    line_no integer NOT NULL DEFAULT 1,
    supplier_id integer NOT NULL REFERENCES erp.suppliers (id),
    sku text NOT NULL REFERENCES erp.products (sku),
    qty double precision NOT NULL,
    unit_price_inr double precision NOT NULL,
    ordered_at date NOT NULL,
    delivered_at date,
    status text NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_purchase_orders_supplier ON erp.purchase_orders (supplier_id, ordered_at);
CREATE INDEX IF NOT EXISTS ix_purchase_orders_run ON erp.purchase_orders (run_id);

CREATE TABLE IF NOT EXISTS erp.quotation_records (
    id integer PRIMARY KEY,
    supplier_id integer NOT NULL REFERENCES erp.suppliers (id),
    sku text NOT NULL REFERENCES erp.products (sku),
    quoted_price_inr double precision NOT NULL,
    quoted_at date NOT NULL
);

-- Extraction cache of the documents server: only what the model read off the PDF, per extractor.
CREATE TABLE IF NOT EXISTS erp.quotation_extracts (
    file_hash char(64) NOT NULL,
    extractor text NOT NULL,
    extracted jsonb NOT NULL,
    input_tokens integer NOT NULL,
    output_tokens integer NOT NULL,
    extracted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (file_hash, extractor)
);

GRANT INSERT, UPDATE ON erp.purchase_orders TO app_rw;
GRANT INSERT, UPDATE ON erp.quotation_extracts TO docs_writer;
