#!/usr/bin/env bash
# V12 one-command setup and optional verified checkpoint restore.
set -Eeuo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PRODUCER="$ROOT/v12-prototype-v0.4"
DELTA="$ROOT/v12-delta"
OUT="$ROOT/v12_data/snapshots"
VERIFY="$ROOT/v12_data/verification"
# Validate and load names before touching Docker.
CONFIG_VARS="$(python3 "$ROOT/settings.py" shell)" || exit 1
eval "$CONFIG_VARS"
BACKUP=""
CHECK=0
die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo; echo "$*"; }
usage() {
  cat <<'HELP'
Usage: ./install.sh [--check] [BACKUP_DIRECTORY]
No backup: install dependencies and prepare Docker services, without reconstructing.
Backup directory: verify then restore a checkpoint into an EMPTY V12 database.
--check: non-destructive preflight only (no setup, no writes).
An existing running archive Juno container is required (name from settings.json).
Never overwrites databases or existing checkpoint files.
HELP
}
if [[ "$#" -gt 0 && "$1" == "--help" ]]; then usage; exit 0; fi
if [[ "$#" -gt 0 && "$1" == "--check" ]]; then CHECK=1; shift; fi
(( $# <= 1 )) || { usage; exit 2; }
if (( $# == 1 )); then
  BACKUP="$(realpath -e "$1")" || die "Backup directory missing"
  [[ -d "$BACKUP" ]] || die "Not a backup directory"
fi

for cmd in docker python3 go sha256sum taskset; do
  command -v "$cmd" >/dev/null || die "Missing prerequisite: $cmd"
done
docker info >/dev/null 2>&1 || die "Docker daemon unavailable"
[[ -f "$PRODUCER/v12.sh" && -f "$DELTA/requirements.txt" ]] || die "Incomplete repository"
[[ -f "$ROOT/seeds/asteroids-official.json" ]] || die "Seed missing"
[[ -f "$ROOT/../../universe-bootstrap/import_asteroids_v8.js" ]] || die "Importer missing"
bash -n "$PRODUCER/v12.sh"
python3 - "$ROOT" <<'PY'
import ast, pathlib, sys
root=pathlib.Path(sys.argv[1])
for path in [root/'coordinator.py',root/'v12-prototype-v0.4/controller.py']:
    ast.parse(path.read_text())
PY
docker container inspect "$JUNO" >/dev/null 2>&1 || die "Archive Juno container missing"
[[ "$(docker inspect -f '{{.State.Running}}' "$JUNO")" == true ]] || die "Archive Juno stopped"
[[ ! -e "$ROOT/Stop" ]] || die "Stop file present"

END=""
if [[ -n "$BACKUP" ]]; then
  END="$(python3 - "$BACKUP" <<'PY'
import json,pathlib,sys
p=pathlib.Path(sys.argv[1])
r=json.loads((p/'progress.json').read_text())
end=r.get('last_completed')
if r.get('database')!='v12_reconstruction' or type(end)!=int or end<99999 or (end+1)%100000:
    raise SystemExit('Invalid V12 progress')
m=json.loads((p/f'v12-block-{end}.json').read_text())
name=f'v12-block-{end}.archive.gz'
a=p/name
if (m.get('database')!='v12_reconstruction' or m.get('completed_through_block')!=end
    or m.get('archive')!=name or m.get('status')!='unverified_candidate'
    or not a.is_file() or a.is_symlink() or a.stat().st_size!=m.get('archive_bytes')):
    raise SystemExit('Invalid archive metadata or size')
j=json.loads((p/f'apply-{end}.json').read_text())
if j.get('status')!='applied_checkpoint_verified':
    raise SystemExit('Checkpoint has no successful verification journal')
print(end)
PY
  )" || die "Invalid backup"
  ARCHIVE="$BACKUP/v12-block-$END.archive.gz"
  META="$BACKUP/v12-block-$END.json"
  JOURNAL="$BACKUP/apply-$END.json"
  EXPECTED="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["archive_sha256"])' "$META")"
  say "Validating archive SHA-256..."
  [[ "$(sha256sum "$ARCHIVE" | cut -d' ' -f1)" == "$EXPECTED" ]] ||
    die "Checkpoint archive SHA-256 mismatch"
  [[ ! -L "$META" && ! -L "$JOURNAL" && ! -L "$BACKUP/progress.json" ]] ||
    die "Symlinked metadata not accepted"
  if [[ -d "$OUT" && -n "$(ls -A "$OUT")" ]]; then
    die "Snapshot directory is not empty; refusing to overwrite"
  fi
  [[ ! -e "$VERIFY/apply-$END.json" ]] || die "Verification journal already exists"
fi

# A separate clone must not silently reuse the original worker's bind mounts.
if docker container inspect "$WORKER" >/dev/null 2>&1; then
  MOUNT="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/v12/worker.js"}}{{.Source}}{{end}}{{end}}' "$WORKER")"
  [[ "$MOUNT" == "$PRODUCER/worker.js" ]] ||
    die "Existing worker binds a different checkout: $MOUNT"
fi
if docker container inspect "$MONGO" >/dev/null 2>&1; then
  VOL="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data/db"}}{{.Name}}{{end}}{{end}}' "$MONGO")"
  [[ "$VOL" == "$VOLUME" ]] || die "Unexpected Mongo volume"
  if [[ -n "$BACKUP" ]]; then
    [[ "$(docker inspect -f '{{.State.Running}}' "$MONGO")" == true ]] ||
      die "Existing V12 MongoDB is stopped; cannot confirm emptiness"
    COUNT="$(docker exec "$MONGO" mongosh --quiet --eval 'print(db.getSiblingDB("v12_reconstruction").getCollectionNames().length)' | tail -n 1)"
    [[ "$COUNT" == 0 ]] || die "Existing database has $COUNT collections; refusing overwrite"
  fi
fi
# Restoration also needs an empty disposable verifier database; it must
# begin at exactly the same checkpoint as the producer for the next delta.
if [[ -n "$BACKUP" ]] && docker container inspect "$DELTA_MONGO" >/dev/null 2>&1; then
  DELTA_VOL_MOUNT="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data/db"}}{{.Name}}{{end}}{{end}}' "$DELTA_MONGO")"
  [[ "$DELTA_VOL_MOUNT" == "$DELTA_VOLUME" ]] ||
    die "Unexpected disposable MongoDB volume"
  [[ "$(docker inspect -f '{{.State.Running}}' "$DELTA_MONGO")" == true ]] ||
    die "Existing disposable MongoDB is stopped; cannot confirm emptiness"
  DELTA_COUNT="$(docker exec "$DELTA_MONGO" mongosh --quiet --eval 'print(db.getSiblingDB("v12_disposable_regeneration").getCollectionNames().length)' | tail -n 1)"
  [[ "$DELTA_COUNT" == 0 ]] ||
    die "Disposable database contains $DELTA_COUNT collections; refusing overwrite"
fi
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  [[ -n "$BACKUP" && -f "$BACKUP/influence-server-v12.tar" &&
    -f "$BACKUP/influence-server-v12.tar.sha256" ]] ||
    die "Influence image missing. Supply backed-up Docker image and checksum."
  IMAGE_SHA="$(awk 'NR==1 {print $1}' "$BACKUP/influence-server-v12.tar.sha256")"
  [[ "$IMAGE_SHA" =~ ^[0-9a-f]{64}$ ]] || die "Invalid Docker image checksum file"
  [[ "$(sha256sum "$BACKUP/influence-server-v12.tar" | cut -d' ' -f1)" == "$IMAGE_SHA" ]] ||
    die "Docker image archive failed checksum"
fi

if (( CHECK )); then
  say "PREFLIGHT PASSED; no changes made."
  [[ -n "$BACKUP" ]] && echo "Verified checkpoint: $END"
  exit 0
fi

say "Installing Python and Go tools..."
python3 -m venv "$DELTA/.venv"
"$DELTA/.venv/bin/python" -m pip install -r "$DELTA/requirements.txt"
(cd "$DELTA/archive-tools" && go build -o archive-extract .)
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  docker load -i "$BACKUP/influence-server-v12.tar"
  docker image inspect "$IMAGE" >/dev/null 2>&1 ||
    die "Image archive does not contain ${IMAGE}"
fi

say "Preparing V12 Docker services..."
"$PRODUCER/v12.sh" setup
if ! docker container inspect "$REDIS" >/dev/null 2>&1; then
  docker run -d --name "$REDIS" --restart unless-stopped \
    --network "$NETWORK" redis:7.2-alpine
else
  [[ "$(docker inspect -f '{{.State.Running}}' "$REDIS")" == true ]] ||
    docker start "$REDIS"
  docker network inspect "$NETWORK" -f '{{range .Containers}}{{println .Name}}{{end}}' |
    grep -Fxq "$REDIS" || die "Existing Redis not on V12 network"
fi

# The delta verifier expects a dedicated Mongo endpoint on localhost:27019.
if ! docker container inspect "$DELTA_MONGO" >/dev/null 2>&1; then
  docker volume create "$DELTA_VOLUME" >/dev/null
  docker run -d --name "$DELTA_MONGO" --restart unless-stopped \
    --network "$NETWORK" -p 127.0.0.1:${DELTA_PORT}:27017 \
    -v "$DELTA_VOLUME:/data/db" mongo:7 \
    mongod --wiredTigerCacheSizeGB "$DELTA_MONGO_CACHE_GB"
else
  PORT="$(docker inspect -f '{{(index (index .HostConfig.PortBindings "27017/tcp") 0).HostIp}}:{{(index (index .HostConfig.PortBindings "27017/tcp") 0).HostPort}}' "$DELTA_MONGO" 2>/dev/null || true)"
  [[ "$PORT" == "127.0.0.1:${DELTA_PORT}" ]] || die "Existing delta Mongo has wrong host port"
  [[ "$(docker inspect -f '{{.State.Running}}' "$DELTA_MONGO")" == true ]] ||
    docker start "$DELTA_MONGO"
fi

if [[ -z "$BACKUP" ]]; then
  say "SETUP COMPLETE. Database unchanged."
  echo "To reconstruct from zero use v12-prototype-v0.4/v12.sh rebuild (requires confirmation)."
  exit 0
fi

# Must be empty; mongorestore does not use --drop.
COUNT="$(docker exec "$MONGO" mongosh --quiet --eval 'print(db.getSiblingDB("v12_reconstruction").getCollectionNames().length)' | tail -n 1)"
[[ "$COUNT" == 0 ]] || die "V12 database became nonempty; restore aborted"
DELTA_COUNT="$(docker exec "$DELTA_MONGO" mongosh --quiet --eval 'print(db.getSiblingDB("v12_disposable_regeneration").getCollectionNames().length)' | tail -n 1)"
[[ "$DELTA_COUNT" == 0 ]] || die "Disposable database became nonempty; restore aborted"
say "Restoring V12 checkpoint $END..."
docker exec -i "$MONGO" mongorestore --archive --gzip \
  --nsInclude="${DB}.*" \
  --numParallelCollections="$RESTORE_PARALLEL_COLLECTIONS" \
  --numInsertionWorkersPerCollection="$RESTORE_INSERTION_WORKERS" \
  < "$ARCHIVE"
COLLECTIONS="$(docker exec "$MONGO" mongosh --quiet --eval 'print(db.getSiblingDB("v12_reconstruction").getCollectionNames().length)' | tail -n 1)"
[[ "$COLLECTIONS" =~ ^[0-9]+$ && "$COLLECTIONS" -gt 0 ]] || die "Restore appears empty"
say "Seeding disposable delta verifier at block $END..."
docker exec -i "$DELTA_MONGO" mongorestore --archive --gzip \
  --nsFrom="${DB}.*" --nsTo="${DISPOSABLE_DB}.*" \
  --numParallelCollections="$RESTORE_PARALLEL_COLLECTIONS" \
  --numInsertionWorkersPerCollection="$RESTORE_INSERTION_WORKERS" \
  < "$ARCHIVE"
# Cache collection keyv is intentionally excluded from all delta packages.
# Drop it ONLY inside the disposable verifier database after a successful
# restore. This mirrors generate_v12_delta.py's EXCLUDED={"keyv"}.
docker exec "$DELTA_MONGO" mongosh --quiet --eval '
  const d = db.getSiblingDB("v12_disposable_regeneration");
  if (d.getCollectionNames().includes("keyv")) {
    if (!d.keyv.drop()) quit(1);
  }
  if (d.getCollectionNames().length !== 63) quit(1);
  print("PASS: disposable verifier contains 63 persistent collections");
' || die "Disposable verifier collection preflight failed"
DISPOSABLE_COUNT="$(docker exec "$DELTA_MONGO" mongosh --quiet --eval 'print(db.getSiblingDB("v12_disposable_regeneration").getCollectionNames().length)' | tail -n 1)"
[[ "$DISPOSABLE_COUNT" == 63 ]] ||
  die "Disposable verifier must contain exactly 63 persistent collections"

mkdir -p "$OUT" "$VERIFY"
cp -n "$ARCHIVE" "$OUT/" || die "Checkpoint archive copy failed"
cp -n "$META" "$OUT/" || die "Checkpoint metadata copy failed"
cp -n "$BACKUP/progress.json" "$OUT/" || die "Progress copy failed"
cp -n "$JOURNAL" "$VERIFY/" || die "Journal copy failed"
say "RESTORE COMPLETE: block $END; $COLLECTIONS collections."
echo "Resume: cd '$ROOT' && python3 -u coordinator.py $((END+100000))"
echo "The controller will re-restore the checkpoint at resume as a safety check."
