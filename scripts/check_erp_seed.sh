#!/usr/bin/env bash
# Seeds the ERP twice and checks row counts, idempotency and per-role privileges.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
. scripts/lib_db_checks.sh

make -s schema-erp || exit 1
first="$(make -s seed-erp)" || exit 1
second="$(make -s seed-erp)" || exit 1
if [ "$first" = "$second" ]; then echo "ok   $second (unchanged by the second run)"; else
  echo "FAIL counts changed: $first / $second"; failures=$((failures + 1)); fi

equals erp_readonly "SELECT count(*) >= 12 FROM erp.suppliers" t
equals erp_readonly "SELECT count(*) >= 40 AND count(DISTINCT category) >= 5 FROM erp.products" t
equals erp_readonly "SELECT count(*) >= 200 FROM erp.purchase_orders" t
equals erp_readonly "SELECT count(*) > 0 FROM erp.inventory WHERE on_hand < reorder_point" t
for table in suppliers supplier_performance products inventory purchase_orders quotation_records quotation_extracts; do
  allowed erp_readonly "SELECT 1 FROM erp.$table LIMIT 1"
done
equals procurement_admin "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'erp' AND table_name = 'documents'" 0

probe="'PO-probe-1', NULL, 1, 1, 'LAP-BIZ-14', 1, 1, DATE '2026-01-01', NULL, 'probe'"
allowed app_rw "INSERT INTO erp.purchase_orders VALUES ($probe)"
allowed procurement_admin "DELETE FROM erp.purchase_orders WHERE po_id = 'PO-probe-1'"
denied app_rw "INSERT INTO erp.suppliers VALUES (999, 'x', 'IN', '{}', true)" "permission denied"
allowed docs_writer "INSERT INTO erp.quotation_extracts VALUES (repeat('0', 64), 'probe', '{}', 0, 0)"
allowed procurement_admin "DELETE FROM erp.quotation_extracts WHERE extractor = 'probe'"
denied docs_writer "INSERT INTO erp.products VALUES ('x', 'x', 'x', 'x')" "permission denied"
denied erp_readonly "DELETE FROM erp.suppliers" "read-only transaction"
READ_WRITE=1
denied erp_readonly "DELETE FROM erp.suppliers" "permission denied"
READ_WRITE=""

finish "erp seed"
