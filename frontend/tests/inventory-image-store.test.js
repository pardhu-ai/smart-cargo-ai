const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const script = fs.readFileSync(path.join(__dirname, '../js/inventory-image-store.js'), 'utf8');
const inventoryId = 'a4e2cf3f-5928-4370-9f19-fac99611607e';
const imageA = '78921d2d-3cc8-4eab-82a4-5e9b2fd0c643';
const imageB = 'e0f9d10a-792a-478c-8c96-e6f8cc3d349c';
const LEGACY = 'inventory-images';
const CURRENT = 'inventory-image-records';
const INDEX = 'by-inventory-id';

function keyString(key) { return JSON.stringify(key); }

function mockIndexedDB({ version = 0, legacyRecord = null, unavailable = false, transactionFailure = false } = {}) {
  const state = { version, stores: new Map(), schemas: new Map() };
  if (version >= 1) {
    state.stores.set(LEGACY, new Map());
    state.schemas.set(LEGACY, { keyPath: 'inventoryId', indexes: new Map() });
    if (legacyRecord) state.stores.get(LEGACY).set(keyString(legacyRecord.inventoryId), legacyRecord);
  }

  function makeStore(name, transaction) {
    const schema = state.schemas.get(name);
    const data = state.stores.get(name);
    const keyFor = (record) => {
      if (Array.isArray(schema.keyPath)) return schema.keyPath.map((field) => record[field]);
      return record[schema.keyPath];
    };
    const schedule = (request, operation) => {
      transaction.pending += 1;
      queueMicrotask(() => {
        try {
          request.result = operation();
          request.onsuccess?.();
        } catch (error) {
          request.error = error;
          let prevented = false;
          request.onerror?.({ preventDefault() { prevented = true; } });
          if (!prevented) transaction.onabort?.();
        } finally {
          transaction.pending -= 1;
          if (transaction.pending === 0) {
            queueMicrotask(() => {
              if (transaction.pending === 0) transaction.oncomplete?.();
            });
          }
        }
      });
      return request;
    };

    return {
      indexNames: { contains(indexName) { return schema.indexes.has(indexName); } },
      createIndex(indexName, keyPath) { schema.indexes.set(indexName, keyPath); return {}; },
      add(record) {
        return schedule({}, () => {
          const key = keyString(keyFor(record));
          if (data.has(key)) {
            const error = new Error('Duplicate key');
            error.name = 'ConstraintError';
            throw error;
          }
          data.set(key, record);
          return keyFor(record);
        });
      },
      get(key) { return schedule({}, () => data.get(keyString(key))); },
      getAll() { return schedule({}, () => Array.from(data.values())); },
      delete(key) { return schedule({}, () => data.delete(keyString(key))); },
      index(indexName) {
        const indexKeyPath = schema.indexes.get(indexName);
        return {
          getAll(query) {
            return schedule({}, () => Array.from(data.values()).filter((record) => record[indexKeyPath] === query));
          },
        };
      },
    };
  }

  function database() {
    return {
      objectStoreNames: { contains(name) { return state.stores.has(name); } },
      createObjectStore(name, options) {
        state.stores.set(name, new Map());
        state.schemas.set(name, { keyPath: options.keyPath, indexes: new Map() });
        return makeStore(name, { pending: 0 });
      },
      transaction(storeNames) {
        if (transactionFailure) throw new Error('simulated transaction failure');
        const transaction = {
          pending: 0,
          objectStore(name) { return makeStore(name, transaction); },
          oncomplete: null,
          onerror: null,
          onabort: null,
        };
        assert.ok((Array.isArray(storeNames) ? storeNames : [storeNames]).every((name) => state.stores.has(name)));
        return transaction;
      },
      close() {},
    };
  }

  return {
    state,
    indexedDB: {
      open(_name, requestedVersion) {
        const request = { result: database(), transaction: null };
        queueMicrotask(() => {
          if (unavailable) {
            request.error = new Error('blocked');
            request.onerror?.();
            return;
          }
          if (requestedVersion > state.version) {
            const oldVersion = state.version;
            state.version = requestedVersion;
            request.onupgradeneeded?.({ oldVersion, newVersion: requestedVersion });
          }
          request.onsuccess?.();
        });
        return request;
      },
    },
  };
}

function loadStore(indexedDB = mockIndexedDB().indexedDB) {
  const testWindow = { indexedDB };
  vm.runInNewContext(script, { window: testWindow, Blob, Date });
  return testWindow.SmartCargoImageStore;
}

test('database upgrades to v2 with a compound key and inventory index', async () => {
  const mock = mockIndexedDB();
  const store = loadStore(mock.indexedDB);
  await store.list(inventoryId);
  assert.equal(mock.state.version, 2);
  assert.equal(mock.state.schemas.get(CURRENT).keyPath[0], 'inventoryId');
  assert.equal(mock.state.schemas.get(CURRENT).keyPath[1], 'imageId');
  assert.equal(mock.state.schemas.get(CURRENT).indexes.get(INDEX), 'inventoryId');
  assert.ok(mock.state.stores.has(LEGACY));
});

test('stores and lists multiple original Blobs under one inventory ID', async () => {
  const mock = mockIndexedDB();
  const store = loadStore(mock.indexedDB);
  const originalA = new Blob(['original A'], { type: 'image/jpeg' });
  const originalB = new Blob(['original B'], { type: 'image/png' });
  originalA.name = 'front.jpg';
  originalB.name = 'side.png';
  await store.save(inventoryId, imageA, originalA);
  await store.save(inventoryId, imageB, originalB);

  const records = await store.list(inventoryId);
  assert.equal(records.length, 2);
  assert.deepEqual(records.map((record) => record.imageId).sort(), [imageA, imageB].sort());
  assert.ok(records.some((record) => record.blob === originalA));
  assert.ok(records.some((record) => record.blob === originalB));
  assert.equal(records.find((record) => record.imageId === imageA).name, 'front.jpg');
});

test('retrieves a specific image by inventory and image IDs', async () => {
  const store = loadStore();
  const original = new Blob(['image'], { type: 'image/webp' });
  await store.save(inventoryId, imageA, original);
  assert.equal((await store.get(inventoryId, imageA)).blob, original);
  assert.equal(await store.get(inventoryId, imageB), null);
});

test('deleting one image leaves other images in the inventory intact', async () => {
  const store = loadStore();
  await store.save(inventoryId, imageA, new Blob(['A']));
  await store.save(inventoryId, imageB, new Blob(['B']));
  assert.equal(await store.delete(inventoryId, imageA), true);
  assert.equal(await store.delete(inventoryId, imageA), false);
  const records = await store.list(inventoryId);
  assert.equal(records.length, 1);
  assert.equal(records[0].imageId, imageB);
});

test('v1 single-image rows are preserved without guessing a backend image ID', async () => {
  const legacyRecord = { inventoryId, blob: new Blob(['old image']), name: 'legacy.jpg' };
  const mock = mockIndexedDB({ version: 1, legacyRecord });
  const store = loadStore(mock.indexedDB);
  assert.equal(await store.get(inventoryId, imageA), null);
  const listed = await store.list(inventoryId);
  assert.equal(listed.length, 1);
  assert.equal(listed[0].imageId, null);
  assert.equal(listed[0].legacy, true);
  assert.equal(listed[0].blob, legacyRecord.blob);
  assert.equal((await store.get(inventoryId)).blob, legacyRecord.blob);
  assert.equal(mock.state.stores.get(LEGACY).get(JSON.stringify(inventoryId)), legacyRecord);
  assert.equal(mock.state.version, 2);
});

test('missing images and malformed optional lookup IDs are handled without a database read', async () => {
  const store = loadStore();
  assert.equal(await store.get(inventoryId, imageA), null);
  assert.equal(await store.get('', imageA), null);
  assert.equal(await store.delete(inventoryId, imageA), false);
});

test('unavailable IndexedDB and duplicate image keys fail with safe errors', async () => {
  const unavailable = loadStore(mockIndexedDB({ unavailable: true }).indexedDB);
  await assert.rejects(unavailable.list(inventoryId), /could not be opened/);

  const store = loadStore();
  await store.save(inventoryId, imageA, new Blob(['original']));
  await assert.rejects(
    store.save(inventoryId, imageA, new Blob(['replacement'])),
    /already stored/,
  );

  const failedTransaction = loadStore(mockIndexedDB({ transactionFailure: true }).indexedDB);
  await assert.rejects(failedTransaction.list(inventoryId), /could not be retrieved/);
});
