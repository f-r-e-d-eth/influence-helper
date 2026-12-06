# Influence V12 installation (experimental)

The V12 installation uses **one installer** and a validated JSON configuration.

## Production defaults

`settings.json` contains the production Docker names and port (27019).
The installer reads `settings.local.json` **if present**, overriding the entire
default configuration. This local file is Git-ignored.

```bash
cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12
bash install.sh --check
bash install.sh
```

With a database backup:

```bash
bash install.sh --check /mnt/external/Influence-Mainnet
bash install.sh /mnt/external/Influence-Mainnet
```

The backup folder must contain `progress.json`, the matching V12
`v12-block-<end>.json` and `.archive.gz`, and `apply-<end>.json`.
The installer verifies the archive checksum, restores the source database
**and seeds the disposable delta verifier database** at the same checkpoint,
then saves checkpoint metadata locally. It will refuse nonempty databases and
existing checkpoint files; it never drops data.

## Isolated test deployment on the same host

Use the **test clone**, not the existing production V12 checkout:

```bash
cd /home/iu/Influence-Mainnet/influence-helper-test/event-archive/v12
cp settings.test.example.json settings.local.json
python3 settings.py shell
bash install.sh --check /mnt/external/Influence-Mainnet
bash install.sh /mnt/external/Influence-Mainnet
```

The test configuration creates separate V12 MongoDB/Redis/worker containers,
MongoDB volumes and network, using localhost port **27029** for delta verification.
Both instances can use the existing read-only archive Juno container and the
same verified Influence server image. The **database name stays
`v12_reconstruction` inside each separate MongoDB instance** to keep existing
archive metadata and delta packages compatible. Do not configure conflicting
container names, volumes or ports.

**Prerequisites:** Docker daemon access; Python 3 with `venv`; Go; `taskset`;
a running archive Juno container named `influence-juno-mainnet`; sufficient
disk space; and a compatible `influence-server:latest` image. If the image is
absent, the installer can load `influence-server-v12.tar` and its saved checksum
from the backup directory. It does not build the Influence server from source.

## Starting or resuming

For an already-restored block 17,999,999:

```bash
python3 -u coordinator.py 18099999
```

For reconstruction from zero, the separate `v12-prototype-v0.4/v12.sh rebuild`
command still requires `RESET V12` confirmation. The installer does not start
historical replay automatically. Existing controller recovery logic restores
the last checkpoint again on resume.

## Important limits

- This code has **not yet passed an end-to-end isolated installer test**.
- Its snapshot restore is intentionally one-time: if a restore is interrupted,
  inspect or dispose of *only the isolated test volumes* before retrying.
- The coordinator's delta verification retains the established 100,000-block
  interval and currently only supports the original V12 database names.
- The configuration changes resource names and endpoints; it does not yet
  provide the proposed database-only mode or arbitrary checkpoint intervals.
- Do not delete the original working instance or external backup until the
  isolated installation and subsequent verification have passed.

## MongoDB memory and restore settings

Both JSON examples configure `mongo_cache_gb: 1` and
`delta_mongo_cache_gb: 1`, along with one parallel collection and one
insertion worker per collection. These were chosen after a low-memory host
suffered an interrupted restore with the default MongoDB cache.
Cache limits apply **only when a MongoDB container is created**; changing the
JSON does not mutate or recreate an existing container. The installer will
never delete or reset a volume to apply cache changes.

If a restore was interrupted, the installer refuses to overwrite a partially
restored database. Preserve the completed main V12 test database and repair
only the disposable test database; do not rerun the full installer against
nonempty databases. The restored checkpoint and verified journal need to be
placed in the local snapshot/verification directories before a resume.
