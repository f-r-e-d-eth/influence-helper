'use strict';

require('module-alias/register');

const fs = require('fs');
const crypto = require('crypto');
const mongoose = require('mongoose');
const { Asteroid, Entity } = require('@influenceth/sdk');
const { constants } = require('@influenceth/astro');
const { entitiesPlugin } = require('/app/src/common/storage/db/plugins');

const DB = 'influence_mainnet_replay_v8';
const URI = 'mongodb://127.0.0.1:27017/' + DB;
const SNAPSHOT = '/tmp/asteroids-official.json';

const EXPECTED_SHA256 =
  '0c88077cd0288ff6ab3f172824c7e53937505680d9428e929b6cf60542c65764';

const EXPECTED_ASTEROIDS = 250000;

mongoose.plugin(entitiesPlugin, { tags: ['useEntitiesPlugin'] });
mongoose.set('autoIndex', false);
require('/app/src/common/storage/db/models');

async function main() {
  const contents = fs.readFileSync(SNAPSHOT);
  const checksum = crypto.createHash('sha256').update(contents).digest('hex');

  if (checksum !== EXPECTED_SHA256) {
    throw new Error('REFUSING: Asteroid snapshot checksum mismatch');
  }

  const asteroids = JSON.parse(contents.toString('utf8'));

  if (!Array.isArray(asteroids) || asteroids.length !== EXPECTED_ASTEROIDS) {
    throw new Error('REFUSING: Unexpected asteroid count');
  }

  console.log('Snapshot SHA-256 verified');
  console.log('Asteroids:', asteroids.length);

  await mongoose.connect(URI, {
    autoIndex: false,
    serverSelectionTimeoutMS: 10000
  });

  if (mongoose.connection.db.databaseName !== DB) {
    throw new Error('REFUSING: Unexpected database');
  }

  const collections = await mongoose.connection.db
    .listCollections({}, { nameOnly: true }).toArray();

  for (const collection of collections) {
    const count = await mongoose.connection.db
      .collection(collection.name).countDocuments({});

    if (count !== 0) {
      throw new Error(
        'REFUSING: Nonempty V8 collection: ' + collection.name
      );
    }
  }

  console.log(
    'PASS: All ' + collections.length + ' V8 collections are empty'
  );

  const requiredIndexes = [
    ['entities', 'uuid'],
    ['Component_Celestial', 'entity.uuid'],
    ['Component_Orbit', 'entity.uuid']
  ];

  for (const [collectionName, field] of requiredIndexes) {
    const indexes = await mongoose.connection.db
      .collection(collectionName).indexes();

    const found = indexes.some(index =>
      index.unique === true &&
      Object.keys(index.key).length === 1 &&
      index.key[field] === 1
    );

    if (!found) {
      throw new Error(
        'REFUSING: Missing unique index on ' +
        collectionName + '.' + field
      );
    }

    console.log('PASS: Unique index', collectionName, field);
  }

  console.log('PASS: V8 preflight complete');
  const Celestial = mongoose.model('CelestialComponent');
  const Orbit = mongoose.model('OrbitComponent');

  const sample = asteroids.slice(0, 10);
  const seen = new Set();

  for (const asteroid of sample) {
    if (!Number.isSafeInteger(asteroid.i) || asteroid.i <= 0 ||
        seen.has(asteroid.i)) {
      throw new Error('Invalid or duplicate asteroid ID: ' + asteroid.i);
    }
    seen.add(asteroid.i);

    const entity = { id: asteroid.i, label: Entity.IDS.ASTEROID };

    const celestial = new Celestial({
      entity,
      bonuses: asteroid.bonuses || 0,
      celestialType: asteroid.spectralType + 1,
      mass: Math.round(Asteroid.getMass(
        asteroid.spectralType + 1, asteroid.r / 1000
      )),
      purchaseOrder: asteroid.purchaseOrder || 0,
      radius: asteroid.r / 1000,
      scanStatus: asteroid.scanStatus || 0
    });

    const orbit = new Orbit({
      entity,
      a: (asteroid.orbital.a * constants.AU) / 1000,
      ecc: asteroid.orbital.e,
      inc: asteroid.orbital.i,
      raan: asteroid.orbital.o,
      argp: asteroid.orbital.w,
      m: asteroid.orbital.m
    });

    await celestial.validate();
    await orbit.validate();

    if (celestial.entity.uuid !== orbit.entity.uuid) {
      throw new Error('Entity UUID mismatch: ' + asteroid.i);
    }

    console.log(
      'PASS asteroid', asteroid.i,
      'UUID:', celestial.entity.uuid,
      'radius:', celestial.radius,
      'orbit a:', orbit.a
    );
  }

  console.log('PASS: 10 asteroids validated; no components saved');
  if (!process.argv.includes('--import')) {
    console.log('DRY RUN COMPLETE: No database writes requested');
    return;
  }

  // Validate every source ID before writing anything.
  const allIds = new Set();

  for (const asteroid of asteroids) {
    if (!Number.isSafeInteger(asteroid.i) ||
        asteroid.i < 1 ||
        asteroid.i > EXPECTED_ASTEROIDS ||
        allIds.has(asteroid.i)) {
      throw new Error('REFUSING: Invalid or duplicate asteroid ID: ' + asteroid.i);
    }

    allIds.add(asteroid.i);

    if (!asteroid.orbital ||
        !Number.isFinite(asteroid.r) ||
        !Number.isInteger(asteroid.spectralType) ||
        !['a', 'e', 'i', 'o', 'w', 'm'].every(
          key => Number.isFinite(asteroid.orbital[key])
        )) {
      throw new Error('REFUSING: Invalid asteroid properties: ' + asteroid.i);
    }
  }

  console.log('PASS: All 250000 asteroid records validated');
  console.log('STARTING FULL V8 IMPORT');

  const metadata = mongoose.connection.db.collection('bootstrap_metadata');

  await metadata.insertOne({
    _id: 'asteroid-import',
    status: 'running',
    snapshotSha256: EXPECTED_SHA256,
    expectedAsteroids: EXPECTED_ASTEROIDS,
    importedAsteroids: 0,
    startedAt: new Date()
  });

  try {
    for (let index = 0; index < asteroids.length; index++) {
      const asteroid = asteroids[index];
      const entity = { id: asteroid.i, label: Entity.IDS.ASTEROID };

      const celestial = new Celestial({
        entity,
        bonuses: asteroid.bonuses || 0,
        celestialType: asteroid.spectralType + 1,
        mass: Math.round(Asteroid.getMass(
          asteroid.spectralType + 1, asteroid.r / 1000
        )),
        purchaseOrder: asteroid.purchaseOrder || 0,
        radius: asteroid.r / 1000,
        scanStatus: asteroid.scanStatus || 0
      });

      const orbit = new Orbit({
        entity,
        a: (asteroid.orbital.a * constants.AU) / 1000,
        ecc: asteroid.orbital.e,
        inc: asteroid.orbital.i,
        raan: asteroid.orbital.o,
        argp: asteroid.orbital.w,
        m: asteroid.orbital.m
      });

      await celestial.save();
      await orbit.save();

      if ((index + 1) % 1000 === 0) {
        await metadata.updateOne(
          { _id: 'asteroid-import', status: 'running' },
          {
            $set: {
              importedAsteroids: index + 1,
              updatedAt: new Date()
            }
          }
        );

        console.log(
          'Imported:', index + 1, '/', EXPECTED_ASTEROIDS
        );
      }
    }

    const db = mongoose.connection.db;
    const counts = {
      celestial: await db.collection('Component_Celestial').countDocuments({}),
      orbit: await db.collection('Component_Orbit').countDocuments({}),
      entities: await db.collection('entities').countDocuments({})
    };

    console.log('Final counts:', counts);

    if (Object.values(counts).some(count => count !== EXPECTED_ASTEROIDS)) {
      throw new Error('REFUSING: Final component/entity count mismatch');
    }

    await metadata.updateOne(
      { _id: 'asteroid-import', status: 'running' },
      {
        $set: {
          status: 'complete',
          importedAsteroids: EXPECTED_ASTEROIDS,
          counts,
          completedAt: new Date()
        }
      }
    );

    console.log('PASS: V8 asteroid universe imported successfully');
  } catch (error) {
    await metadata.updateOne(
      { _id: 'asteroid-import', status: 'running' },
      {
        $set: {
          status: 'failed',
          failedAt: new Date(),
          error: String(error)
        }
      }
    );
    throw error;
  }
}

main()
  .catch(error => {
    console.error(error);
    process.exitCode = 1;
  })
  .finally(() => mongoose.disconnect());
