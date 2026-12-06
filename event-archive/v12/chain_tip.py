#!/usr/bin/env python3
"""Read-only Starknet checkpoint readiness for the Influence V12 coordinator.

No MongoDB access, block retrieval, writes, or service startup.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

from settings import load_settings

ROOT = Path(__file__).resolve().parent
PROGRESS = ROOT / "v12_data/snapshots/progress.json"
VERIFICATION = ROOT / "v12_data/verification"
INTERVAL = 100_000

# Called inside a disposable node container sharing Juno's network namespace;
# no published ports or newly connected network needed.
QUERY_JS = r"""
const url = 'http://127.0.0.1:6060';
const controller = new AbortController();
const timeout = setTimeout(() => controller.abort(), 15000);
fetch(url, {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({jsonrpc:'2.0', method:'starknet_blockNumber', params:[], id:1}),
  signal: controller.signal
}).then(async response => {
  if (!response.ok) throw Error('HTTP '+response.status);
  const data = await response.json();
  if (data.jsonrpc !== '2.0' || data.id !== 1 ||
      !Number.isSafeInteger(data.result) || data.result < 0)
    throw Error('Invalid Starknet blockNumber JSON-RPC response');
  console.log(data.result);
}).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
}).finally(() => clearTimeout(timeout));
"""


def latest_juno_block(juno_container, image):
    """Read-only RPC from the running Juno container's network namespace."""
    command = [
        "docker", "run", "--rm", "--network", f"container:{juno_container}",
        "--entrypoint", "node", image, "-e", QUERY_JS,
    ]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
    value = completed.stdout.strip()
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"Unexpected Juno response: {value[:200]!r}")
    return int(value)


def last_verified(progress_path=PROGRESS, verification_dir=VERIFICATION):
    """Require a verified journal before accepting a completed checkpoint."""
    record = json.loads(Path(progress_path).read_text())
    block = record.get("last_completed")
    if record.get("database") != "v12_reconstruction":
        raise ValueError("Unexpected checkpoint database")
    if type(block) is not int or block < -1 or (block + 1) % INTERVAL:
        raise ValueError("Invalid checkpoint boundary")
    if block >= 0:
        journal = json.loads((Path(verification_dir) / f"apply-{block}.json").read_text())
        if journal.get("status") != "applied_checkpoint_verified":
            raise ValueError("Last checkpoint is not delta-verified")
    return block


def readiness(last_block, latest_block, confirmation_blocks=100):
    """Return a checkpoint decision without touching any external systems."""
    if type(last_block) is not int or last_block < -1 or (last_block + 1) % INTERVAL:
        raise ValueError("Invalid last completed checkpoint")
    if type(latest_block) is not int or latest_block < 0:
        raise ValueError("Invalid Juno block")
    if type(confirmation_blocks) is not int or not 0 <= confirmation_blocks <= 100_000:
        raise ValueError("Confirmation margin must be 0..100000")
    end = last_block + INTERVAL
    required = end + confirmation_blocks
    return {
        "last_verified": last_block,
        "next_start": last_block + 1,
        "next_end": end,
        "juno_latest": latest_block,
        "confirmation_blocks": confirmation_blocks,
        "required_juno_block": required,
        "blocks_to_wait": max(0, required - latest_block),
        "status": "READY" if latest_block >= required else "WAITING",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--last-verified", type=int,
                        help="Override progress record for read-only simulations")
    parser.add_argument("--simulate-latest", type=int,
                        help="Simulate Juno height; do not query Docker or RPC")
    parser.add_argument("--confirmation-blocks", type=int, default=100)
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args()
    settings = load_settings()
    last = last_verified() if args.last_verified is None else args.last_verified
    latest = latest_juno_block(settings["juno_container"], settings["influence_image"]) if args.simulate_latest is None else args.simulate_latest
    report = readiness(last, latest, args.confirmation_blocks)
    report["source"] = "simulated" if args.simulate_latest is not None else "juno_rpc"
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Last verified:      {report['last_verified']:,}")
        print(f"Next checkpoint:    {report['next_start']:,}–{report['next_end']:,}")
        print(f"Juno latest:        {report['juno_latest']:,}" +
              (" (simulated)" if report["source"] == "simulated" else ""))
        print(f"Confirmation margin:{report['confirmation_blocks']:>11,}")
        print(f"Required Juno:      {report['required_juno_block']:,}")
        print(f"Status:             {report['status']}")
        if report["blocks_to_wait"]:
            print(f"Blocks to wait:     {report['blocks_to_wait']:,}")


if __name__ == "__main__":
    main()
