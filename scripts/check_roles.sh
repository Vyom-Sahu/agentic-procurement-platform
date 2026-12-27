#!/usr/bin/env bash
# Proves the role grants and schema fencing from db/init against the running compose postgres.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

. scripts/lib_db_checks.sh

cleanup() {
  as procurement_admin "SET client_min_messages = warning;
    DROP TABLE IF EXISTS erp._grant_probe, app._fence_probe, app._seq_probe, app._vec_probe" >/dev/null
}
cleanup
trap cleanup EXIT

allowed procurement_admin "CREATE TABLE erp._grant_probe(x int)"
allowed erp_readonly "SELECT * FROM erp._grant_probe"
denied erp_readonly "INSERT INTO erp._grant_probe VALUES (1)" "read-only transaction"
denied erp_readonly "CREATE TABLE erp.evil(x int)" "read-only transaction"
READ_WRITE=1
denied erp_readonly "INSERT INTO erp._grant_probe VALUES (1)" "permission denied"
denied erp_readonly "CREATE TABLE erp.evil(x int)" "permission denied"
denied erp_readonly "CREATE TABLE public.evil(x int)" "permission denied"
READ_WRITE=""

allowed procurement_admin "CREATE TABLE app._fence_probe(x int)"
denied erp_readonly "SELECT * FROM app._fence_probe" "permission denied"
denied docs_writer "SELECT * FROM app._fence_probe" "permission denied"
denied audit_writer "SELECT * FROM app._fence_probe" "permission denied"
allowed app_rw "SELECT * FROM app._fence_probe"
denied app_rw "CREATE TABLE app.evil(x int)" "permission denied"

allowed procurement_admin "CREATE TABLE app._seq_probe(id bigserial)"
equals app_rw "SELECT nextval('app._seq_probe_id_seq')" 1

equals erp_readonly "SHOW statement_timeout" 15s
equals erp_readonly "SHOW default_transaction_read_only" on
equals procurement_admin "SELECT extname FROM pg_extension WHERE extname = 'vector'" vector
allowed procurement_admin "CREATE TABLE app._vec_probe(v vector(3))"

finish role
