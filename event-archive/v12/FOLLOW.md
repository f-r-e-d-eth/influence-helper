# Continuous downloader — milestone 1: chain-tip detection

`chain_tip.py` is read-only. It queries the Starknet block number from the
configured Juno container (RPC at port 6060), checks a verified local V12
checkpoint, then reports whether another 100,000-block interval is available
with a confirmation margin (100 blocks by default).

The RPC query runs using a temporary `influence-server:latest` container in
the existing Juno container's **network namespace**. It does not expose ports,
join Juno to a new network, start processing, or write to MongoDB.

In a test clone where `v12_data` was cleaned up:

```bash
cd /home/iu/Influence-Mainnet/influence-helper-test/event-archive/v12
python3 -m unittest discover -s tests -v
python3 chain_tip.py --last-verified 17999999 --simulate-latest 18050000
python3 chain_tip.py --last-verified 17999999
```

On an installed instance with a verified `progress.json` and
`apply-<block>.json` journal:

```bash
python3 chain_tip.py
python3 chain_tip.py --json
```

The `--last-verified` and `--simulate-latest` overrides are intended for
read-only testing. They never update recorded checkpoint progress. The status
is READY only if the latest block is at least the next interval endpoint plus
the confirmation margin. **This indicates block-height readiness only**; it
does not guarantee historical RPC availability or verify chain finality.

Next milestone: integrate the detector into coordinator `--follow` mode
without changing fixed-endpoint operation.

## Milestone 2: coordinator follow mode

The fixed endpoint remains available:

```bash
python3 -u coordinator.py 18099999
```

Continuous mode is opt-in. It checks the verified checkpoint and queries Juno
before launching each existing 100k-block producer+delta verification cycle:

```bash
python3 -u coordinator.py --follow
```

**Read-only tests (safe after cleaning test databases):**

```bash
cd /home/iu/Influence-Mainnet/influence-helper-test/event-archive/v12
python3 -m unittest discover -s tests -v
python3 -u coordinator.py --follow --check --last-verified 17999999 --simulate-latest 18050000
python3 -u coordinator.py --follow --check --last-verified 17999999
```

The check command makes one decision, never starts the producer, and does not
require a local database when `--last-verified` is provided. By default,
follow polls every 60 seconds and waits for 100 extra blocks. Options:
`--poll-seconds 60`, `--confirmation-blocks 100`. A `Stop` file in the
V12 directory ends follow while waiting or after the currently running
checkpoint finishes. Unexpected reconstruction or verification errors stop
follow rather than silently proceeding.

**Important:** Do not start `--follow` against the cleaned test clone: its
MongoDB volumes and snapshot/journal are gone. Continuous processing must be
tested with a separate restored, isolated installation first. Systemd
integration and automated recovery from partial delta verification failures
are future milestones. Fixed checkpoint mode remains available.

## Milestone 3: read-only recovery assessment

After an interrupted run, **do not launch follow automatically**. Inspect the
producer progress, target snapshot metadata, delta package, and verification
journals first:

```bash
cd /home/iu/Influence-Mainnet/influence-helper-test/event-archive/v12
python3 -u coordinator.py --recovery-check --simulate-recovery ready
python3 -u coordinator.py --recovery-check --simulate-recovery snapshot
python3 -u coordinator.py --recovery-check --simulate-recovery delta-failed
python3 -u coordinator.py --recovery-check --simulate-recovery inconsistent
```

These simulations do not require `v12_data`. Use
`python3 -u coordinator.py --recovery-check` on an installed instance
to inspect local evidence; or `python3 recovery_check.py --json` for JSON.

- `READY`: producer progress matches the latest locally verified journal.
- `SNAPSHOT_READY`: a candidate snapshot exists, but its delta is not verified.
- `DELTA_REVIEW`: a delta package exists without confirmed verification;
  the disposable verifier database may have been partly modified.
- `INCOMPLETE_OR_MISSING_SNAPSHOT`: producer progress has advanced but the
  expected candidate archive/metadata is absent.
- `MULTIPLE_UNVERIFIED` / `INCONSISTENT`: require manual investigation.
- `NOT_INSTALLED`: no producer progress record.

This is **not** an automatic repair tool. No filesystem marker can establish
the live MongoDB state or prove every journal in a contiguous history; the
tool therefore never declares automatic resume safe in real-file mode. It
does not hash complete snapshot archives (that would require additional I/O).

For safety, resolve an interrupted snapshot/delta verification manually
before enabling unattended recovery.
