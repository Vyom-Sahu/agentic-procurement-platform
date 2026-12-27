#!/usr/bin/env bash
# Prove that a fresh clone works: clone the repository and run "make demo" there twice, beside
# nothing else. The exit status is the one of the clone's demo. Run from the repository root.
set -uo pipefail

repository="$(pwd)"
clone="/tmp/apx-fresh-$$"

# The clone needs the memory and CPU of this stack. Its volumes are kept.
docker compose -p "${COMPOSE_PROJECT_NAME:-apx}" down

git clone --quiet "$repository" "$clone" || exit 1
cd "$clone" || exit 1

export COMPOSE_PROJECT_NAME=apxfresh POSTGRES_PORT=5543 APP_PORT=8100 PORTAL_PORT=8110
make demo && make demo
status=$?

docker compose -p apxfresh down -v
cd "$repository" && rm -rf "$clone"
exit "$status"
