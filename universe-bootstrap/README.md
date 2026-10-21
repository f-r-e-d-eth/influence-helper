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
