# Influence Universe Bootstrap

Reconstructing the Influence Mainnet universe from independently
verifiable static datasets and Starknet event history.

## Goal

Rebuild the complete 250,000-asteroid universe and its dynamic game
state without relying on the original Influence backend.

## Reconstruction sequence (proposed)

1. Create an isolated MongoDB database.
2. Import the original asteroid snapshot from IPFS.
3. Initialize MongoDB indexes from the original Influence schemas.
4. Replay verified Starknet Mainnet events chronologically.
5. Verify reconstructed game state against the V6 reference.
6. Build Elasticsearch and connect the Influence client.

## Essential external data

| Dataset | Identifier | Status |
|---|---|---|
| Asteroid snapshot (250,000 records) | QmdJ7kY74efg8PvcbZ7AzuVdfZAksUiAVUL7koznvYWUq4 | Downloaded |
| Asteroid Merkle tree | QmVS9yNQWMumTJ6wJLrMetKxyiEysuKZaoGjaTMQJTmjty | Not recovered |
| Starknet events (218425–669999) | Local verified archives | Replayed in V6 |
| Block metadata | Local verified metadata | Available |
| Original Influence event handlers | Influence server source | Working in V6 |

## Asteroid snapshot

Local file: `/home/iu/Influence-Mainnet/asteroid-seed/asteroids-official.json`

SHA-256:
`0c88077cd0288ff6ab3f172824c7e53937505680d9428e929b6cf60542c65764`

Size: 55,543,492 bytes.

## Safety

- V6 is the completed replay reference through block 669999.
- V7 is the experimental reconstruction database.
- Never run original seed scripts against V6 or Testnet.
- Preserve original archives and verified recovery checkpoints.
- Pin essential datasets independently on IPFS once verified.

## Current status

Investigating a V7-only bootstrap using the original Influence
Mongoose schemas and official asteroid snapshot.

The full reconstruction sequence has not yet been validated.

## V8 — Complete Asteroid Universe Bootstrap (2026-10-21)

### Results

Successfully imported the official Influence asteroid snapshot into the
isolated MongoDB database `influence_mainnet_replay_v8`.

| Collection | Documents |
|---|---:|
| `entities` | 250,000 |
| `Component_Celestial` | 250,000 |
| `Component_Orbit` | 250,000 |
| **Total** | **750,000** |

The import used the original Influence Mongoose models and entity plugin.

- Importer: `import_asteroids_v8.js`
- Snapshot CID: `QmdJ7kY74efg8PvcbZ7AzuVdfZAksUiAVUL7koznvYWUq4`
- Snapshot SHA-256: `0c88077cd0288ff6ab3f172824c7e53937505680d9428e929b6cf60542c65764`
- Import duration: approximately 4 minutes 9 seconds
- Completion marker: `bootstrap_metadata`, `_id: asteroid-import`, `status: complete`

### Verification

- All 250,000 source records passed ID and property validation.
- All three required unique indexes were verified.
- Final collection counts matched expectations.
- Asteroids #1, #1000, #125000 and #250000 were checked in MongoDB.
- No Starknet events have yet been replayed into V8.

### Baseline MongoDB Checkpoint

Stored outside Git:

`/home/iu/Influence-Mainnet/v8-checkpoints/v8-asteroid-seed.archive.gz`

Compressed size: approximately 19 MB.

SHA-256:

`67d82db5d90fb9788030e84107b3e1ef12bf17f3b4188efc1d398b0da40e7e0e`

Created with `mongodump --archive --gzip`.

A `mongorestore --dryRun` completed without errors. An actual restoration
into a separate database has not yet been tested.

**Preservation rule:** Keep V8 unchanged as the static-universe reference.
Perform subsequent blockchain replay experiments in a separate database.

### Remaining Work

1. Test restoration of the baseline checkpoint into an isolated database.
2. Integrate the asteroid bootstrap with the historical Starknet event replay.
3. Verify blockchain-derived component changes against V6.
4. Recover or reconstruct additional bootstrap dependencies, especially the
   asteroid Merkle tree, NFT ownership and asteroid rewards.
5. Maintain independent copies of essential IPFS files and document pinning status.
