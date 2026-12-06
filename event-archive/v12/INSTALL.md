# Influence V12 installer (experimental)

Run from the V12 folder after cloning the `feature/v12-cleanup` branch:

```bash
cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12
bash install.sh --check
bash install.sh
```

With a **new, empty** V12 database and a verified backup directory containing
`v12-block-<end>.archive.gz`, the matching `.json`, `progress.json`,
and `apply-<end>.json`:

```bash
bash install.sh --check /mnt/external/Influence-Mainnet
bash install.sh /mnt/external/Influence-Mainnet
```

The installer validates the archive checksum before restoration, installs the
Python requirements, compiles the Go decoder, prepares the V12 infrastructure,
and restores checkpoint metadata. It can load `influence-server-v12.tar`
if the image is missing and its checksum file is available.

**Prerequisites:** Docker, Python 3 with venv support, Go, taskset, sufficient
disk space, and an existing running archive Juno container named
`influence-juno-mainnet`. The Influence server Docker image is not built from
upstream source by this installer. Existing containers must be compatible.

**Safety:** It never drops an existing MongoDB database and refuses to restore
if the V12 database or the local snapshot directory is nonempty. It also refuses
to reuse a V12 worker whose bind mount points at another Git checkout. Do not
remove existing V12 containers or volumes to bypass these safeguards.

**After installation:** `python3 -u coordinator.py 18099999` resumes a restored
checkpoint at block 17,999,999 (provided archive Juno contains the next range).
On resume, the controller re-imports its last checkpoint from the local snapshot
as part of its established recovery behavior.

**Limitations:** This first installer version has not yet been run end-to-end
on a fresh host. Verify Docker services and the delta verification MongoDB
before treating the installation as production-ready. An existing host with a
working V12 database is **not** a valid target for restore testing; use a
separate test environment.

A new database from block zero still requires the separate, explicitly
confirmed `v12-prototype-v0.4/v12.sh rebuild` command.
