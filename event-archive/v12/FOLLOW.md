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
