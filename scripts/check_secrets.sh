#!/usr/bin/env bash
# Secret scan over tracked and staged files. Run from the repository root.
# git grep exit status: 0 = match (fail), 1 = no match (pass), 2 or more = error (fail).
set -uo pipefail

ALLOW=(':(exclude).env.example' ':(exclude)scripts/check_secrets.sh' ':(exclude)tests/' ':(exclude)*.test.ts' ':(exclude)*.test.tsx' ':(exclude)console/src/test-utils/')

failed=0

report() {
  local name="$1" status="$2"
  if [ "$status" -eq 0 ]; then
    echo "FAIL: $name found the matches above" >&2
    failed=1
  elif [ "$status" -ge 2 ]; then
    echo "FAIL: $name could not run (git grep exit $status)" >&2
    failed=1
  fi
}

if ! git check-ignore -q .env; then
  echo "FAIL: .env is not gitignored" >&2
  failed=1
fi

git grep -inE "(api[-_]?key|secret|password|passwd|token|credential)[\"']?[[:space:]]*[:=][[:space:]]*[\"'][^\"'$]{8,}[\"']" -- "${ALLOW[@]}"
report "scan (a) quoted literals" $?

git grep -inE "^[[:space:]]*(export[[:space:]]+)?-?[[:space:]]*[A-Za-z0-9_]*(API[-_]?KEY|SECRET|PASSWORD|PASSWD|TOKEN|CREDENTIAL)[A-Za-z0-9_]*[[:space:]]*[:=][[:space:]]*[^[:space:]\$\"'#{][^[:space:]]{7,}" -- '*.yml' '*.yaml' '*.env*' '*.sh' '*.toml' '*.ini' '*.cfg' "${ALLOW[@]}"
report "scan (b) unquoted assignments" $?

git grep -nE "sk-ant-|ghp_|github_pat_|gho_" -- "${ALLOW[@]}"
report "scan (c) provider key prefixes" $?

if [ "$failed" -ne 0 ]; then
  exit 1
fi
echo "secret scan: clean"
