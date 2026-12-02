# V12 — 100k-block snapshot producer (prototype v0.4)

This is v0.3's **unchanged** `controller.py`, `worker.js`, and offline tests, plus a new `v12.sh` setup/rebuild/resume launcher. It uses original Influence mainnet retriever and event processor. It cannot be called verified until the separate verifier is built.

## One-command repeatable operation

Place this directory at `/home/iu/Influence-Mainnet/influence-helper/event-archive/v12/v12-prototype-v0.4` on `bahn`.

```bash
cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12/v12-prototype-v0.4
./v12.sh setup
```

`setup` creates/reuses the dedicated V12 network, V12 MongoDB volume and container, and V12 Influence worker; connects the existing Juno mainnet node to the V12 network when necessary. It **does not** retrieve events or create/replace the universe bootstrap. It refuses to reuse a worker with unexpected database, RPC, network or mount configuration. Existing non-V12 databases and production workers are not modified.

A **verified compatible initial universe archive is required** before reconstruction. Do not assume that the V09 baseline from a custom replay is suitable for the original Influence handlers: schema and indexes must be checked first. Determine the archive's source database name.

Once the bootstrap source is confirmed, a new rebuild can be launched with one command (plus a deliberate interactive confirmation):

```bash
cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12/v12-prototype-v0.4
./v12.sh rebuild /absolute/path/to/verified-initial-universe.archive.gz source_database_name
```

This command **drops only `v12_reconstruction` inside `influence-v12-mongo`**, restores the initial universe under the V12 name using `--nsFrom`/`--nsTo`, deletes the previous V12 snapshot/progress files in this directory's `artifacts` folder, and invokes the 100k snapshot controller. It checks for certain unsafe states and asks for `RESET V12` before any deletion. It does **not** delete the MongoDB Docker volume, other MongoDB databases, other project's artifacts, or the bootstrap source archive.

Default first test: `0..99999`. To execute through `599999`, set `V12_END=599999` on the command. Note that first interval is before Influence mainnet origin block `218425` and tests infrastructure and retrieval but **not** event handlers; intervals after that exercise handlers.

When already bootstrapped and a run fails:

```bash
cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12/v12-prototype-v0.4
./v12.sh resume
```

Resume restores the last fully recorded V12 snapshot and redoes any interrupted interval. **Never use `rebuild` when you want to preserve and resume checkpoint progress.** The bootstrap source archive is not part of the V12 artifact directory.

## Safety and limitations

- This launcher assumes the existing `influence-server:latest` image contains the original code, and `influence-juno-mainnet` is the correct Juno mainnet container (both previously inspected).
- MongoDB authentication is intentionally disabled only inside an isolated Docker network; no ports are published.
- The worker runs with `NODE_ENV=production`, `NODE_CONFIG_ENV=production` and mainnet Juno RPC. Its database name guard remains active.
- External dependencies in the original Influence handlers (Redis, IPFS, etc.) are **not** provisioned or verified here. The first event-bearing run may reveal dependencies that need further isolated configuration.
- Initial universe archive must be compatible with original Influence models; checking a nonempty restored database is insufficient proof. Verify content and indexes before first live run.
- A successful `drain` and MongoDB snapshot do not independently prove Juno retrieval completeness or correct reconstruction.
- `rebuild` deletes only previously generated files in the V12 v0.4 `artifacts` directory. Keep archived results elsewhere if you want to retain them for delta creation.
- Do not run overlapping V12 controller instances. The launcher has a basic process check, not a distributed lock.

## Offline checks

```bash
cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12/v12-prototype-v0.4
bash -n v12.sh
python3 -m unittest discover -s tests -v
```
