#!/usr/bin/env bash
# V12-only infrastructure and reconstruction launcher.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# Deployment-specific Docker names come from settings.json.
CONFIG_VARS="$(python3 "$ROOT/../settings.py" shell)" || exit 1
eval "$CONFIG_VARS"
OUT="$ROOT/../v12_data/snapshots"
END="${V12_END:-99999}" # first test; set V12_END=599999 for all six intervals

say() { printf '\n%s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
exists_container() { docker container inspect "$1" >/dev/null 2>&1; }
exists_network() { docker network inspect "$1" >/dev/null 2>&1; }

check() {
  command -v docker >/dev/null || fail 'Docker is required'
  command -v python3 >/dev/null || fail 'Python 3 is required'
  [[ -f "$ROOT/worker.js" && -f "$ROOT/controller.py" ]] || fail 'Missing worker.js or controller.py'
  [[ "$END" =~ ^[0-9]+$ ]] || fail 'Invalid V12_END'
  (( (10#$END + 1) % 100000 == 0 )) || fail 'V12_END must be aligned to 100k blocks'
  exists_container "$JUNO" || fail "Missing Juno container: $JUNO"
}

assert_dedicated_mongo() {
  [[ "$(docker inspect -f '{{.Name}}' "$MONGO")" == "/$MONGO" ]] || fail 'Unexpected mongo container'
  docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data/db"}}{{.Name}}{{end}}{{end}}' "$MONGO" | grep -Fxq "$VOLUME" || fail 'V12 MongoDB is not using its dedicated named volume'
}

setup() {
  check
  if ! exists_network "$NETWORK"; then docker network create "$NETWORK"; fi
  if ! docker volume inspect "$VOLUME" >/dev/null 2>&1; then docker volume create "$VOLUME"; fi
  if ! exists_container "$MONGO"; then
    docker run -d --name "$MONGO" --restart unless-stopped --network "$NETWORK" -v "$VOLUME:/data/db" mongo:7 mongod --wiredTigerCacheSizeGB "$MONGO_CACHE_GB"
  fi
  assert_dedicated_mongo
  docker network inspect "$NETWORK" -f '{{range .Containers}}{{println .Name}}{{end}}' | grep -Fxq "$MONGO" || fail 'V12 MongoDB is not on dedicated network'
  if [[ "$(docker inspect -f '{{.State.Running}}' "$MONGO")" != true ]]; then docker start "$MONGO"; fi
  if ! docker network inspect "$NETWORK" -f '{{range .Containers}}{{println .Name}}{{end}}' | grep -Fxq "$JUNO"; then
    docker network connect "$NETWORK" "$JUNO"
  fi
  # Worker is replaceable; it must be defined by the exact image, environment and script mount.
  if exists_container "$WORKER"; then
    # Don't silently reuse a potentially differently configured worker.
    say "Existing worker $WORKER found; verifying its essential configuration"
    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$WORKER" | grep -Fxq "MONGO_URL=mongodb://$MONGO:27017/$DB" || fail 'Existing worker has a different MongoDB URL; inspect before proceeding'
    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$WORKER" | grep -Fxq "REDIS_URL=redis://$REDIS:6379" || fail 'Existing worker has a different Redis URL; inspect before proceeding'
    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$WORKER" | grep -Fxq 'NODE_CONFIG_ENV=production' || fail 'Existing worker is not on production config'
    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$WORKER" | grep -Fxq "STARKNET_RPC_PROVIDER=http://$JUNO:6060" || fail 'Existing worker has a different RPC URL'
    # A worker created by another checkout may still be safe to reuse.
    # Require the mounted script bytes and every active exception file to match.
    # Files in either tree must be real regular files, not symlinks.
    local worker_source exception_source
    worker_source="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/v12/worker.js"}}{{.Source}}{{end}}{{end}}' "$WORKER")"
    exception_source="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/v12/exceptions"}}{{.Source}}{{end}}{{end}}' "$WORKER")"
    [[ -n "$worker_source" && -f "$worker_source" && ! -L "$worker_source" ]] || fail 'Worker script mount is missing or unsafe'
    [[ -f "$ROOT/worker.js" && ! -L "$ROOT/worker.js" ]] || fail 'Expected worker script is missing or unsafe'
    cmp -s -- "$worker_source" "$ROOT/worker.js" || fail 'Existing worker script differs from current checkout'
    [[ -n "$exception_source" && -d "$exception_source" && ! -L "$exception_source" ]] || fail 'Worker exceptions mount is missing or unsafe'
    [[ -d "$ROOT/exceptions" && ! -L "$ROOT/exceptions" ]] || fail 'Expected exceptions directory is missing or unsafe'
    # Compare only active JS files: historical .backup/.before-* copies do
    # not affect the worker and can remain in the original installation.
    local expected_file installed_file
    for expected_file in "$ROOT"/exceptions/*.js; do
      [[ -f "$expected_file" && ! -L "$expected_file" ]] || fail 'Expected exception script missing or unsafe'
      installed_file="$exception_source/${expected_file##*/}"
      [[ -f "$installed_file" && ! -L "$installed_file" ]] || fail 'Worker exception script missing or unsafe'
      cmp -s -- "$expected_file" "$installed_file" || fail "Worker exception script differs: ${expected_file##*/}"
    done
    for installed_file in "$exception_source"/*.js; do
      [[ -f "$installed_file" && ! -L "$installed_file" ]] || fail 'Unexpected or unsafe worker exception script'
      [[ -f "$ROOT/exceptions/${installed_file##*/}" ]] || fail "Unexpected worker exception script: ${installed_file##*/}"
    done
    if [[ "$worker_source" != "$ROOT/worker.js" || "$exception_source" != "$ROOT/exceptions" ]]; then
      say "Reusing worker mounts from another checkout; active worker scripts match."
    fi
    # A stopped worker is absent from the active endpoint list. Validate its
    # configured network even when stopped, then verify connectivity after start.
    [[ "$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$WORKER")" == "$NETWORK" ]] || fail 'Existing worker has a different Docker network'
  else
    docker create --name "$WORKER" --network "$NETWORK" --workdir /app --entrypoint sleep \
      -e NODE_ENV=production -e NODE_CONFIG_ENV=production \
      -e "ETHEREUM_PROVIDER=http://127.0.0.1:8545" \
      -e "REDIS_URL=redis://$REDIS:6379" \
      -e "REDIS_DISABLE_TLS=1" \
      -e "MONGO_URL=mongodb://$MONGO:27017/$DB" \
      -e "STARKNET_RPC_PROVIDER=http://$JUNO:6060" \
      -e "V12_EXPECTED_DATABASE=$DB" \
      -v "$ROOT/worker.js:/v12/worker.js:ro" \
      -v "$ROOT/exceptions:/v12/exceptions:ro" \
      "$IMAGE" infinity

  fi
  if [[ "$(docker inspect -f '{{.State.Running}}' "$WORKER")" != true ]]; then docker start "$WORKER"; fi
  docker network inspect "$NETWORK" -f '{{range .Containers}}{{println .Name}}{{end}}' | grep -Fxq "$WORKER" || fail 'Worker is not connected to dedicated network after start'
  docker exec "$MONGO" mongosh --quiet --eval 'const r=db.adminCommand({ping:1}); if(r.ok!==1) quit(1)'
  say 'V12 infrastructure ready. No block retrieval performed.'
}

controller() {
  mkdir -p "$OUT"
  python3 "$ROOT/controller.py" --worker-container "$WORKER" --mongo-container "$MONGO" \
    --database "$DB" --server-root /app --worker-script /v12/worker.js \
    --output-dir "$OUT" --start 0 --end "$END" --execute
}

# Rebuild creates V12 from its original official asteroid dataset.
SEED="$ROOT/../seeds/asteroids-official.json"
IMPORTER="$ROOT/../../../universe-bootstrap/import_asteroids_v8.js"
SEED_SHA=0c88077cd0288ff6ab3f172824c7e53937505680d9428e929b6cf60542c65764

rebuild() {
  [[ $# -eq 0 ]] || fail 'Usage: ./v12.sh rebuild'
  [[ -f "$SEED" && -f "$IMPORTER" ]] || fail 'Missing official seed or original V8 importer'
  command -v sha256sum >/dev/null || fail 'sha256sum is required'
  [[ "$(sha256sum "$SEED" | cut -d' ' -f1)" == "$SEED_SHA" ]] || fail 'Asteroid seed checksum mismatch'
  # Confirm expected original version: never patch an unknown/new importer silently.
  grep -Fxq "const DB = 'influence_mainnet_replay_v8';" "$IMPORTER" || fail 'Original importer DB constant changed; inspect manually'
  grep -Fxq "const URI = 'mongodb://127.0.0.1:27017/' + DB;" "$IMPORTER" || fail 'Original importer URI changed; inspect manually'
  setup
  if pgrep -af '[p]ython3 .*controller.py.*influence-v12-' >/dev/null; then
    fail 'A V12 controller appears to be running'
  fi
  # Only allow anticipated generated artifacts, no nested folders or symlinks.
  mkdir -p "$OUT"
  if find "$OUT" -mindepth 1 -maxdepth 1 -type d | grep -q .; then fail 'Artifacts contains subdirectories'; fi
  if find "$OUT" -mindepth 1 -maxdepth 1 -type l | grep -q .; then fail 'Artifacts contains symlinks'; fi
  if find "$OUT" -mindepth 1 -maxdepth 1 -type f ! -name 'v12-*' ! -name 'progress.json' ! -name 'progress.json.new' ! -name 'progress-next.json' | grep -q .; then fail 'Artifacts contains unknown files'; fi
  say "Will DROP ONLY $DB in $MONGO and DELETE V12 checkpoint files in $OUT."
  read -r -p 'Type RESET V12 to continue: ' confirmation
  [[ "$confirmation" == 'RESET V12' ]] || fail 'Cancelled'

  # A fresh rebuild invalidates previous checkpoint metadata before the DB is dropped.
  find "$OUT" -maxdepth 1 -type f \( -name 'v12-*' -o -name 'progress.json' -o -name 'progress.json.new' -o -name 'progress-next.json' \) -delete
  docker exec "$MONGO" mongosh --quiet --eval "const d=db.getSiblingDB('$DB'); const r=d.dropDatabase(); if(r.ok!==1) quit(1)"

  # Copy and adapt just the DB/URI constants into V12's replaceable worker.
  # Never change the original V8 importer or production server image.
  local generated
  generated="$(mktemp --suffix=.js)"
  python3 - "$IMPORTER" "$generated" "$MONGO" "$DB" <<'PY_IMPORTER'
from pathlib import Path
import sys
source=Path(sys.argv[1]).read_text()
old_db="const DB = 'influence_mainnet_replay_v8';"
old_uri="const URI = 'mongodb://127.0.0.1:27017/' + DB;"
assert source.count(old_db)==1 and source.count(old_uri)==1
source=source.replace(old_db, f"const DB = '{sys.argv[4]}';")
source=source.replace(old_uri, f"const URI = 'mongodb://{sys.argv[3]}:27017/' + DB;")
Path(sys.argv[2]).write_text(source)
PY_IMPORTER
  docker cp "$generated" "$WORKER:/app/bin/v12_import_asteroids.js"
  rm -f "$generated"
  docker cp "$ROOT/v12_sync_indexes.js" "$WORKER:/app/bin/v12_sync_indexes.js"
  docker cp "$SEED" "$WORKER:/tmp/asteroids-official.json"

  say 'Synchronizing V12 indexes before inserting asteroid records...'
  docker exec -w /app "$WORKER" node /app/bin/v12_sync_indexes.js
  say 'Importing the official 250,000 asteroids...'
  docker exec -w /app "$WORKER" node /app/bin/v12_import_asteroids.js --import

  # Require the original importer to have successfully marked the bootstrap complete.
  docker exec "$MONGO" mongosh --quiet --eval '
    const d=db.getSiblingDB("v12_reconstruction");
    const m=d.bootstrap_metadata.findOne({_id:"asteroid-import"});
    if(!m || m.status!=="complete" || m.importedAsteroids!==250000) quit(1);
    for(const name of ["entities","Component_Celestial","Component_Orbit"]){
      if(d.getCollection(name).countDocuments({})!==250000) quit(1);
    }
    print("PASS: V12 universe bootstrap complete");'
  # V12 placeholders, not historical purchase prices.
  say 'Initializing V12 purchase-price placeholders...'
  docker exec "$MONGO" mongosh --quiet --eval '
    const d = db.getSiblingDB("v12_reconstruction");

    for (const name of [
      "ADALIAN_PURCHASE_PRICE",
      "ASTEROID_PURCHASE_BASE_PRICE",
      "ASTEROID_PURCHASE_LOT_PRICE"
    ]) {
      d.constants.updateOne(
        {name},
        {$setOnInsert: {name, value: 0}},
        {upsert: true}
      );

      const constant = d.constants.findOne({name});
      if (!constant || constant.value !== 0) quit(1);

      print("PASS: " + name + " = 0");
    }
  ' || fail 'V12 purchase-price initialization failed'
  say "Starting V12 reconstruction through block $END."
  controller
}

case "${1:-}" in
  setup) setup ;;
  resume) setup; controller ;;
  rebuild) shift; rebuild "$@" ;;
  *) cat <<'HELP'
Usage:
  ./v12.sh setup
  ./v12.sh rebuild
  ./v12.sh resume

Default: stop at block 99999 (first test).
For six checkpoints: V12_END=599999 ./v12.sh resume
Rebuild deliberately requires typing RESET V12. Only the V12 DB/artifacts are reset.
The official asteroid seed and original V8 importer are included in the repository.
HELP
  ;;
esac
