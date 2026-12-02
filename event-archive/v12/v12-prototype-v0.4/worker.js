#!/usr/bin/env node
'use strict';
// Run INSIDE a dedicated Influence server runtime, with cwd at the influence-server root.
// This worker uses existing Influence retrieval and event handler code; no game logic here.
const { createRequire } = require('module');
const path = require('path');
const req = createRequire(path.join(process.cwd(), 'package.json'));
// Reject an unsafe target before importing the Influence DB connection module.
const expected = process.env.V12_EXPECTED_DATABASE;
if (!expected || !/^v12_[a-zA-Z0-9_]+$/.test(expected)) {
  console.error('V12_EXPECTED_DATABASE must be v12_*');
  process.exit(1);
}
req('module-alias/register');
req('dotenv').config({ silent: true });

// V12 reconstruction must not contact external NFT marketplaces.
// Install before loading event handlers, which capture these functions.
let skippedMarketplaceUpdates = 0;

const marketplaces = req('@common/lib/marketplaces');

marketplaces.updateAsteroidAsset = async () => {
  skippedMarketplaceUpdates++;
};

marketplaces.updateCrewmateAsset = async () => {
  skippedMarketplaceUpdates++;
};

console.log('V12: External NFT marketplace updates disabled');

process.on('exit', () => {
  console.log(
    `V12: Marketplace updates skipped: ${skippedMarketplaceUpdates}`
  );
});

req('@common/storage/db');
// V12: Skip off-chain referral bookkeeping.
let skippedReferrals = 0;

const { ReferralService } = req('@common/services');

ReferralService.createReferralForBuyer = async () => {
  skippedReferrals++;
  return null;
};

process.on('exit', () => {
  console.log(`V12: Referral creations skipped: ${skippedReferrals}`);
});

// V12: Make missing component event references readable.
// V12: Classify expected bootstrap warnings.
const logger = req('@common/lib/logger');
const originalWarn = logger.warn;

const bootstrapComponentIds = new Set();

let expectedBootstrapWarnings = 0;
let unexpectedEventWarnings = 0;

logger.warn = (...args) => {
  if (
    args[0] === 'No associated event found for component:' &&
    args.length === 2 &&
    typeof args[1]?.toHexString === 'function'
  ) {
    const id = args[1].toHexString();

    if (bootstrapComponentIds.delete(id)) {
      expectedBootstrapWarnings++;
      return;
    }

    unexpectedEventWarnings++;
    return originalWarn(args[0], id);
  }

  return originalWarn(...args);
};

process.on('exit', () => {
  console.log(
    `V12: Expected bootstrap warnings: ${expectedBootstrapWarnings}`
  );
  console.log(
    `V12: Unexpected missing event references: ${unexpectedEventWarnings}`
  );
});


const mongoose = req('mongoose');
const { StarknetRetriever } = req('@common/lib/events/retrievers/starknet/retriever');
const EventProcessor = req('@common/lib/events/processor/EventProcessor');
const EventService = req('@common/services/Event');
const EventConfig = req('@common/lib/events/processor/config');

function integer(s, name) {
  const n = Number(s);
  if (!Number.isSafeInteger(n) || n < 0) throw new Error(`Invalid ${name}: ${s}`);
  return n;
}
async function main() {
  const [action, first, last] = process.argv.slice(2);
  if (!['retrieve', 'drain', 'exceptions'].includes(action)) {
    throw new Error('Usage: worker.js retrieve <from> <to> | exceptions <from> <to> | drain');
  }
  await mongoose.connection.asPromise();
  if (mongoose.connection.name !== expected) {
    throw new Error(`REFUSING: connected to ${mongoose.connection.name}, expected ${expected}`);
  }

  if (action === 'exceptions') {
      const from = integer(first, 'from');
      const to = integer(last, 'to');

      if (to < from || to - from >= 100000) {
        throw new Error('Invalid exception interval');
      }

      const applyExceptions = require('/v12/exceptions/apply.js');

      await applyExceptions({
        mongoose,
        from,
        to
      });

      await mongoose.disconnect();
      return;
  }

  if (action === 'retrieve') {
    const from = integer(first, 'from');
    const to = integer(last, 'to');
    if (to < from || to - from >= 100000) throw new Error('Invalid retrieval interval');
    console.log(JSON.stringify({phase: 'retrieve_start', from, to}));
    // Important: this call does not update the normal L2 block cache (useCache=false).
    await new StarknetRetriever().runOnce({fromBlock: from, toBlock: to, useCache: false});
    console.log(JSON.stringify({phase: 'retrieve_done', from, to}));
  } else {

      // Register asteroid components without historical event references.
    for (const collection of [
      'Component_Celestial',
      'Component_Orbit'
    ]) {
      const cursor = mongoose.connection.db
        .collection(collection)
        .find(
          {
            event: { $exists: false },
            snapshot: { $exists: false }
          },
          { projection: { _id: 1 } }
        );

      for await (const doc of cursor) {
        bootstrapComponentIds.add(doc._id.toHexString());
      }
    }

    console.log(
      `V12: Bootstrap components registered: ${bootstrapComponentIds.size}`
    );

    const processor = new EventProcessor({runDelay: 1});
    let total = 0;
    for (;;) {
      const events = await EventService.getNonProcessed({limit: 1000});
      if (!events.length) break;
      // The standard processor silently skips unknown handlers. Fail instead.
      for (const event of events) {
        if (!EventConfig.getHandlerByAddressAndEvent({address: event.address, eventName: event.event})) {
          throw new Error(`Missing event handler for event ${event._id}`);
        }
      }
      await processor.process({events});
      total += events.length;
      console.log(JSON.stringify({phase: 'drain_progress', completed: total}));
    }
    const pending = await mongoose.model('Event').countDocuments({lastProcessed: null, removed: {$ne: true}});
    if (pending !== 0) throw new Error(`Pending events: ${pending}`);
    console.log(JSON.stringify({phase: 'drain_done', processed: total, pending}));
  }
  console.log("V12 DEBUG: Before MongoDB disconnect");
  await mongoose.disconnect();
  console.log("V12 DEBUG: After MongoDB disconnect");
}

main()
  .then(() => {
    process.exit(0);
  })
  .catch(async error => {
    console.error(error.stack || String(error));

    try {
        console.log("V12 DEBUG: Before MongoDB disconnect_2");
        await mongoose.disconnect();
        console.log("V12 DEBUG: After MongoDB disconnect_2");
    } catch (closeError) {
      console.error('MongoDB disconnect failed:', closeError.message);
    }

    process.exit(1);
  });
