#!/usr/bin/env node
'use strict';
require('module-alias/register');
require('dotenv').config({ silent: true });
const { mongoose } = require('@common/storage/db');

async function main() {
  await mongoose.connection.asPromise();
  if (mongoose.connection.name !== 'v12_reconstruction') {
    throw new Error(`REFUSING: connected to ${mongoose.connection.name}`);
  }
  const models = Object.keys(mongoose.models);
  if (!models.length) throw new Error('REFUSING: No Influence models loaded');
  for (const name of models) {
    const model = mongoose.model(name);
    console.log(`Syncing indexes: ${name}`);
    await model.syncIndexes();
  }
  console.log(`PASS: Synced indexes for ${models.length} models`);
}
main().catch(err => { console.error(err); process.exitCode = 1; })
  .finally(async () => { await mongoose.disconnect(); });
