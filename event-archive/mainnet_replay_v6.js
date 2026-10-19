#!/usr/bin/env node
/* One-off Mainnet event replay; no modifications to Influence source.
 * Requires --db=influence_mainnet_replay_vN (N>=2).
 * V2 seeds 30 events from lab.events; V3/V4/V5 seed validated staging collections.
 * First run --seed-only; then --max-events=N. Stop immediately on errors.
 * Run ONLY inside isolated MongoDB's network namespace.
 */
'use strict';
// Validate target before ANY application modules can initialize clients/caches.
const argv = process.argv.slice(2);
const dbArgs = argv.filter(x => x.startsWith('--db='));
const modeArgs = argv.filter(x => !x.startsWith('--db='));
const dbName = dbArgs.length === 1 ? dbArgs[0].slice(5) : '';
if (dbName !== 'influence_mainnet_replay_v6') {
  console.error('Require safe target: --db=influence_mainnet_replay_v2 (or v3, etc.)');
  process.exit(2);
}
const DB_SOURCE='influence_mainnet_lab';
const DB_TARGET=dbName;
const MONGO='mongodb://127.0.0.1:27017/' + DB_TARGET;
// Keyv's Mongo cache uses config.get('MongoDb.uri'), not Mongoose's connection.
// Enforce the same validated loopback URI for both clients before loading handlers.
process.env.NODE_CONFIG=JSON.stringify({MongoDb:{uri:MONGO}});
require('module-alias/register');
const mongoose = require('mongoose');
function isolate(name, value) {
  const file = require.resolve(name);
  require.cache[file] = { id:file, filename:file, loaded:true, exports:value };
}
// Notification transport is deliberately unavailable. If a handler attempts
// explicit socket emission it fails, rather than sending anything.
isolate('@common/lib/sio/emitter', {
  emitTo: async () => { throw Error('Socket emission blocked during bootstrap'); },
  broadcast: async () => { throw Error('Socket emission blocked during bootstrap'); },
  isConnected: false
});
// Prevent Web3 initialization from connecting to the configured Ethereum node.
isolate('@common/lib/web3', new Proxy({}, { get(_, key) {
  throw Error('Live Web3 access blocked: ' + String(key));
}}));
const { entitiesPlugin } = require('/app/src/common/storage/db/plugins');
mongoose.plugin(entitiesPlugin, { tags:['useEntitiesPlugin'] });
mongoose.set('autoIndex', false);
require('/app/src/common/storage/db/models');

const handlers = require('/app/src/common/lib/events/handlers');
const EventConfig = require('/app/src/common/lib/events/processor/config');
EventConfig.buildHandlerConfig({
  '0x603cf837055c64d026a3c5a9e3a83036cea6c4a3f68a9e19f7a687d726fe817': handlers.starknet.Asteroid,
  '0x7280a807c8b79379bec87919433b7b836b93a92e6d71b24ee99f4ffe33dd337': handlers.starknet.Crew,
  '0x241b9c4ce12c06f49fee2ec7c16337386fa5185168f538a7631aacecdf3df74': handlers.starknet.Crewmate,
  '0x422d33a3638dcc4c62e72e1d6942cd31eb643ef596ccac2351e0e21f6cd4bf4': handlers.starknet.Dispatcher,
  '0x04369e47e647ab5fc4d36cee26590276b99a89a83fc3306462d21d366611fde3': handlers.starknet.Ship,
  '0x004878d1148318a31829523ee9c6a5ee563af6cd87f90a30809e5b0d27db8a9b': handlers.starknet.Sway
});

const ORDER={blockNumber:1,transactionIndex:1,logIndex:1};
const replayMatch = modeArgs.length === 1 &&
  /^--max-events=[1-9][0-9]*$/.test(modeArgs[0]) &&
  Number.isSafeInteger(Number(modeArgs[0].split('=')[1]));

if (!replayMatch) {
  console.error('Usage: node mainnet_replay_v6.js --db=influence_mainnet_replay_v6 --max-events=N');
  process.exit(2);
}

const MAX = Number(modeArgs[0].split('=')[1]);

async function main() {
  await mongoose.connect(MONGO, {serverSelectionTimeoutMS:5000});
  if (mongoose.connection.name !== DB_TARGET)
    throw Error('Unexpected target database');

  const Event = mongoose.model('Event');

  const total = await Event.countDocuments({});
  if (total < 30312)
    throw Error('V6 is missing its V5 event history');

  const pendingCount = await Event.countDocuments({
    lastProcessed:null,
    removed:{$ne:true}
  });
  const targetCount = Math.min(MAX, pendingCount);

  const pending = Event.find({
    lastProcessed:null,
    removed:{$ne:true}
  }).sort(ORDER).limit(targetCount).cursor({batchSize:100});

  console.log('V6 REPLAY:', targetCount, 'events');

  let completed = 0;
  const started = Date.now();

  for await (const event of pending) {
    const Handler = EventConfig.getHandlerByAddressAndEvent({
      address:event.address,
      eventName:event.event
    });
    if (!Handler) throw Error('Missing handler: ' + event.event);


    const handler = new Handler(event);
    await handler.processEvent();
    await handler.finalizeEvent();

    completed++;
    if (completed % 1000 === 0 || completed === targetCount) {
      const elapsed = (Date.now() - started) / 1000;
      console.log('PROGRESS', completed + '/' + targetCount,
        'block=' + event.blockNumber,
        'events/s=' + (completed / Math.max(elapsed, 0.001)).toFixed(1));
    }
  }

  console.log('Processed:', await Event.countDocuments({
    lastProcessed:{$ne:null}
  }));
  console.log('Pending:', await Event.countDocuments({
    lastProcessed:null,removed:{$ne:true}
  }));
}

main().then(async()=>{
  await mongoose.disconnect();
  process.exit(0);
}).catch(async err=>{
  console.error('REPLAY STOPPED:',err.stack||err.message);
  try{await mongoose.disconnect();}catch(_){}
  process.exit(1);
});
