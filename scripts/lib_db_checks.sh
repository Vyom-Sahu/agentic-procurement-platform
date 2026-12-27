# Sourced by the database check scripts: run SQL as a role and assert the outcome.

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

finish() {
  if [ "$failures" -ne 0 ]; then echo "$failures $1 check(s) failed"; exit 1; fi
  echo "all $1 checks passed"
}
