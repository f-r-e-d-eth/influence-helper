/**
 * Create original Influence MongoDB indexes.
 *
 * Default: inspection only.
 * No database connection is made without --apply.
 *
 * Intended for an isolated Mainnet recovery database.
 */

require('module-alias/register');

const mongoose = require('mongoose');
const { entitiesPlugin } = require('/app/src/common/storage/db/plugins');

mongoose.plugin(entitiesPlugin, { tags: ['useEntitiesPlugin'] });
require('/app/src/common/storage/db/models');

const models = Object.values(mongoose.models);
const collections = new Map();

for (const model of models) {
  const name = model.collection.name;

  if (!collections.has(name)) {
    collections.set(name, []);
  }

  for (const [fields, options] of model.schema.indexes()) {
    const item = { fields, options };

    if (!collections.get(name).some(
      existing => JSON.stringify(existing) === JSON.stringify(item)
    )) {
      collections.get(name).push(item);
    }
  }
}

async function main() {
  const apply = process.argv.includes('--apply');

  console.log('Influence index definitions');
  console.log('Collections:', collections.size);
  console.log(
    'Index definitions:',
    [...collections.values()].reduce((n, x) => n + x.length, 0)
  );

  if (!apply) {
    console.log('INSPECTION ONLY — no MongoDB connection');
    return;
  }

  // Never run this initializer against V6, V5, or Testnet.
  const database = 'influence_mainnet_index_test_v6';
  const uri = 'mongodb://127.0.0.1:27017/' + database;

  await mongoose.connect(uri, {
    serverSelectionTimeoutMS: 10000,
    autoIndex: false
  });

  try {
    if (mongoose.connection.db.databaseName !== database) {
      throw new Error('REFUSING: Unexpected database');
    }

    for (const [collection, indexes] of collections) {
      if (!indexes.length) continue;

      console.log('CREATING:', collection, indexes.length);

      const specs = indexes.map(({ fields, options }) => ({
        key: fields,
        ...options
      }));

      const target = mongoose.connection.db.collection(collection);

      for (const spec of specs) {
        try {
          await target.createIndexes([spec]);
        } catch (error) {
          if (error.code === 85 || error.code === 86) {
            console.error(
              'INDEX CONFLICT:',
              collection,
              spec.name || JSON.stringify(spec.key),
              error.message
            );
            continue;
          }
          throw error;
        }
      }
    }

    console.log('INDEX CREATION COMPLETE');
  } finally {
    await mongoose.disconnect();
  }
}

main().catch(error => {
  console.error(error.stack || error.message);
  process.exitCode = 1;
});
