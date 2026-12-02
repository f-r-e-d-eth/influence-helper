#!/usr/bin/env python3
"""V12 prototype: produce 100k MongoDB snapshots using existing Influence handlers.

On restart, discard only the disposable V12 working database and restore the
last completed 100k archive. Full snapshot archives are retained for later delta
production; this prototype deliberately never prunes completed archives.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

INTERVAL = 100_000


def atomic_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('x', encoding='utf-8') as file:
        json.dump(value, file, indent=2)
        file.write('\n')
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def replace_json(path, value):
    temp = path.with_name(path.name + '.new')
    atomic_json(temp, value)
    os.replace(temp, path)


def run(args, **kwargs):
    print('+', ' '.join(args), flush=True)
    subprocess.run(args, check=True, **kwargs)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def snapshot(container, database, output):
    started = time.monotonic()
    digest = hashlib.sha256()
    count = 0
    cmd = ['docker', 'exec', container, 'mongodump', '--db', database, '--archive', '--gzip']
    print('+', ' '.join(cmd), '>', str(output), flush=True)
    # Stderr goes to a temporary file to avoid a PIPE deadlock during long dumps.
    log = output.with_suffix('.dump-stderr.tmp')
    with output.open('xb') as file, log.open('xb') as stderr:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=stderr)
        try:
            for block in iter(lambda: process.stdout.read(1024 * 1024), b''):
                file.write(block)
                digest.update(block)
                count += len(block)
            status = process.wait()
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            process.kill()
            process.wait()
            raise
    if status != 0:
        raise RuntimeError(f'mongodump failed ({status}); see {log}')
    log.unlink()
    if not count:
        raise RuntimeError('Empty dump')
    return {'sha256': digest.hexdigest(), 'bytes': count, 'seconds': time.monotonic() - started}


def plan(start, end, interval=INTERVAL):
    if start < 0 or end < start or interval != INTERVAL or start % interval or (end + 1) % interval:
        raise ValueError('Only aligned 100,000-block intervals are accepted')
    return [(a, a + interval - 1) for a in range(start, end + 1, interval)]


def validate_checkpoint(out, block, database):
    record_path = out / (f'v12-block-{block}.json' if block >= 0 else 'v12-bootstrap.json')
    record = json.loads(record_path.read_text())
    archive_name = f'v12-block-{block}.archive.gz' if block >= 0 else 'v12-bootstrap.archive.gz'
    archive = out / archive_name
    if (record.get('database') != database or record.get('completed_through_block') != block
            or record.get('archive') != archive_name or record.get('status') != 'unverified_candidate'):
        raise RuntimeError(f'Checkpoint metadata mismatch: {record_path}')
    if not archive.is_file() or archive.stat().st_size != record.get('archive_bytes'):
        raise RuntimeError(f'Checkpoint archive missing or size mismatch: {archive}')
    print(f'Checking checkpoint SHA-256: {archive.name}', flush=True)
    if sha256_file(archive) != record.get('archive_sha256'):
        raise RuntimeError(f'Checkpoint hash mismatch: {archive}')
    return archive


def recovery_start(out, requested_start, database):
    """Return next interval and last complete checkpoint, without any writes."""
    progress_path = out / 'progress.json'
    if not progress_path.exists():
        if any(out.iterdir()):
            raise RuntimeError('Nonempty output directory without progress.json; inspect manually')
        return requested_start, None
    p = json.loads(progress_path.read_text())
    last = p.get('last_completed')
    if p.get('database') != database or not isinstance(last, int):
        raise RuntimeError('Invalid progress record or database mismatch')
    if last == requested_start - 1:
        # First interval interrupted: restore the saved initial universe.
        validate_checkpoint(out, -1, database)
        return requested_start, -1
    if last < requested_start or (last + 1) % INTERVAL:
        raise RuntimeError('Unaligned or out-of-range checkpoint in progress.json')
    # A crash can occur after writing the checkpoint record but before updating
    # progress.json. Reconcile the complete next checkpoint on startup only.
    candidate_end = last + INTERVAL
    if (out / f'v12-block-{candidate_end}.json').exists():
        validate_checkpoint(out, candidate_end, database)
        replace_json(out / 'progress.json', {'status': 'running', 'last_completed': candidate_end, 'database': database})
        last = candidate_end
    else:
        validate_checkpoint(out, last, database)
    return last + 1, last


def cleanup_partial_next(out, block):
    """Remove only abandoned files for the next, uncommitted interval."""
    names = [f'v12-block-{block}.archive.gz', f'v12-block-{block}.archive.dump-stderr.tmp',
             f'v12-block-{block}.json', f'v12-block-{block}.json.tmp',
             f'v12-block-{block}.json.new', 'progress.json.new', 'progress-next.json']
    for name in names:
        path = out / name
        if path.is_file() and not path.is_symlink():
            print('Remove incomplete V12 artifact:', path, flush=True)
            path.unlink()


def restore_v12(container, database, archive):
    """Destructive ONLY for the explicitly named dedicated V12 database."""
    if not container.startswith('influence-v12-') or not database.startswith('v12_'):
        raise RuntimeError('Unsafe restore destination')
    print(f'RECOVERY: discard working database {database} in {container}', flush=True)
    # Whole DB drop avoids retaining collections absent from the archive.
    js = (f'const d=db.getSiblingDB({json.dumps(database)}); '
          f'if(d.getName()!=={json.dumps(database)}) throw Error("DB mismatch"); '
          'const r=d.dropDatabase(); if(!r.ok) throw Error(JSON.stringify(r));')
    run(['docker', 'exec', container, 'mongosh', '--quiet', '--eval', js])
    cmd = ['docker', 'exec', '-i', container, 'mongorestore', '--archive', '--gzip',
           '--nsInclude', database + '.*']
    print('+', ' '.join(cmd), '<', archive, flush=True)
    with archive.open('rb') as source:
        subprocess.run(cmd, stdin=source, check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker-container', required=True)
    p.add_argument('--mongo-container', required=True)
    p.add_argument('--database', required=True)
    p.add_argument('--worker-script', default='/v12/worker.js')
    p.add_argument('--server-root', required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--start', type=int, default=0)
    p.add_argument('--end', type=int, default=599999)
    p.add_argument('--execute', action='store_true')
    args = p.parse_args()
    if (not args.database.startswith('v12_') or not args.database.replace('_', '').isalnum()
            or not args.worker_container.startswith('influence-v12-')
            or not args.mongo_container.startswith('influence-v12-')
            or args.worker_container == args.mongo_container):
        p.error('Only isolated v12_* database and separate influence-v12-* containers allowed')
    if not args.server_root.startswith('/') or not args.worker_script.startswith('/'):
        p.error('Worker paths must be absolute')
    ranges = plan(args.start, args.end)
    print('V12 PLAN:', ', '.join(f'{lo}..{hi}' for lo, hi in ranges), flush=True)
    if not args.execute:
        print('DRY RUN: no containers or files changed')
        return
    out = args.output_dir.resolve()
    if not out.is_dir():
        raise RuntimeError('Output directory must already exist')
    next_start, last = recovery_start(out, args.start, args.database)
    if last is not None:
        if next_start > args.end:
            print('All requested checkpoints already complete')
            return
        # A complete archive is validated before any destructive recovery.
        backup = out / (f'v12-block-{last}.archive.gz' if last >= 0 else 'v12-bootstrap.archive.gz')
        restore_v12(args.mongo_container, args.database, backup)
        cleanup_partial_next(out, next_start + INTERVAL - 1)
    else:
        # A small initial bootstrap backup makes first-interval failures recoverable.
        bootstrap = out / 'v12-bootstrap.archive.gz'
        stats = snapshot(args.mongo_container, args.database, bootstrap)
        atomic_json(out / 'v12-bootstrap.json', {
            'database': args.database, 'completed_through_block': -1,
            'archive': bootstrap.name, 'archive_sha256': stats['sha256'],
            'archive_bytes': stats['bytes'], 'status': 'unverified_candidate'
        })
        atomic_json(out / 'progress.json', {'status': 'running', 'last_completed': args.start-1,
                                           'database': args.database})

    for lo, hi in ranges:
        if lo < next_start:
            continue
        if not wait_for_permission(hi):
            return
        if (out / f'v12-block-{hi}.json').exists() or (out / f'v12-block-{hi}.archive.gz').exists():
            raise RuntimeError(f'Refusing to overwrite existing checkpoint for {hi}')
        started = time.monotonic()
        worker = ['docker', 'exec', '-w', args.server_root,
                  '-e', f'V12_EXPECTED_DATABASE={args.database}', args.worker_container,
                  'node', args.worker_script]
        t = time.monotonic()

        run(worker + ['retrieve', str(lo), str(hi)])
        retrieve_seconds = time.monotonic() - t

        # Apply documented historical corrections before event processing.
        run(worker + ['exceptions', str(lo), str(hi)])

        t = time.monotonic()
        run(worker + ['drain'])

        drain_seconds = time.monotonic() - t
        archive = out / f'v12-block-{hi}.archive.gz'
        stats = snapshot(args.mongo_container, args.database, archive)
        record = {'from_block': lo, 'completed_through_block': hi, 'database': args.database,
                  'archive': archive.name, 'archive_sha256': stats['sha256'],
                  'archive_bytes': stats['bytes'], 'retrieve_seconds': retrieve_seconds,
                  'drain_seconds': drain_seconds, 'snapshot_seconds': stats['seconds'],
                  'total_seconds': time.monotonic()-started, 'status': 'unverified_candidate'}
        atomic_json(out / f'v12-block-{hi}.json', record)
        replace_json(out / 'progress.json', {'status': 'running', 'last_completed': hi,
                                            'database': args.database})
        print(json.dumps(record, indent=2), flush=True)
    replace_json(out / 'progress.json', {'status': 'producer_complete',
                                        'last_completed': args.end, 'database': args.database})

def wait_for_permission(block):
    gate = os.environ.get("V12_GATE_FILE")

    if not gate:
        return True

    print(f"Waiting for coordinator: block {block}", flush=True)

    while True:
        try:
            permission = Path(gate).read_text().strip()

            if permission == "STOP":
                print("PRODUCER STOPPED SAFELY", flush=True)
                return False

            permitted = int(permission)

            if permitted >= block:
                return True

        except (FileNotFoundError, ValueError):
            pass

        time.sleep(2)

if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'V12 STOPPED: {error}', file=sys.stderr)
        sys.exit(1)
