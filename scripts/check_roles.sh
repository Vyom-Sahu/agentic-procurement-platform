#!/usr/bin/env bash
# Proves the role grants and schema fencing from db/init against the running compose postgres.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

setting() {
  local name="$1" file value
  value="${!name:-}"
  for file in .env .env.example; do
    [ -z "$value" ] && [ -f "$file" ] && value="$(sed -n "s/^${name}=//p" "$file" | tail -n 1)"
  done
  printf '%s' "$value"
}

DB="$(setting POSTGRES_DB)"
failures=0

# Connects over the container network address, so the role password is really checked.
# With READ_WRITE=1 the session first turns its read-only default off (a separate transaction),
# which leaves the grants as the only remaining defence.
as() {
  local role="$1" sql="$2" upper
  local -a statements=(-c "$sql")
  [ -n "${READ_WRITE:-}" ] && statements=(-c "SET default_transaction_read_only = off" -c "$sql")
  upper="$(printf '%s' "$role" | tr '[:lower:]' '[:upper:]')"
  docker compose exec -T -e PGPASSWORD="$(setting "${upper}_PASSWORD")" postgres \
    psql -h postgres -U "$role" -d "$DB" -v ON_ERROR_STOP=1 -qAt "${statements[@]}" 2>&1
}

allowed() {
  local out
  if out="$(as "$1" "$2")"; then echo "ok   $1 may: $2"; else
    echo "FAIL $1 should be allowed: $2 -> $out"; failures=$((failures + 1)); fi
}

denied() {
  local out
  if out="$(as "$1" "$2")"; then
    echo "FAIL $1 should be denied: $2"; failures=$((failures + 1))
  elif [[ "$out" == *"$3"* ]]; then echo "ok   $1 denied ($3): $2"; else
    echo "FAIL $1 denied for the wrong reason: $2 -> $out"; failures=$((failures + 1)); fi
}

equals() {
  local out
  out="$(as "$1" "$2")"
  if [ "$out" = "$3" ]; then echo "ok   $1: $2 -> $3"; else
    echo "FAIL $1: $2 -> $out (expected $3)"; failures=$((failures + 1)); fi
}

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

if [ "$failures" -ne 0 ]; then echo "$failures role check(s) failed"; exit 1; fi
echo "all role checks passed"
