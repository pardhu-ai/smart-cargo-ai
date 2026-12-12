(() => {
  const DATABASE_NAME = 'smartcargo-ai-local-data';
  const DATABASE_VERSION = 2;
  const LEGACY_STORE_NAME = 'inventory-images';
  const IMAGE_STORE_NAME = 'inventory-image-records';
  const INVENTORY_INDEX = 'by-inventory-id';

  function openDatabase() {
    return new Promise((resolve, reject) => {
      if (!('indexedDB' in window) || !window.indexedDB) {
        reject(new Error('IndexedDB is unavailable in this browser.'));
        return;
      }

      let request;
      try {
        request = window.indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
      } catch (_) {
        reject(new Error('The local image store could not be opened.'));
        return;
      }

      request.onupgradeneeded = () => {
        const database = request.result;
        // Keep the v1 store intact. Its rows lack backend image IDs, so copying
        // them into the compound-key store would invent an image association.
        if (!database.objectStoreNames.contains(LEGACY_STORE_NAME)) {
          database.createObjectStore(LEGACY_STORE_NAME, { keyPath: 'inventoryId' });
        }
        if (!database.objectStoreNames.contains(IMAGE_STORE_NAME)) {
          const imageStore = database.createObjectStore(IMAGE_STORE_NAME, {
            keyPath: ['inventoryId', 'imageId'],
          });
          imageStore.createIndex(INVENTORY_INDEX, 'inventoryId', { unique: false });
        } else {
          const transaction = request.transaction;
          const imageStore = transaction.objectStore(IMAGE_STORE_NAME);
          if (!imageStore.indexNames.contains(INVENTORY_INDEX)) {
            imageStore.createIndex(INVENTORY_INDEX, 'inventoryId', { unique: false });
          }
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(new Error('The local image store could not be opened.'));
      request.onblocked = () => reject(new Error('The local image store is blocked by another tab.'));
    });
  }

  function validId(value) {
    return typeof value === 'string' && value.trim().length > 0;
  }

  function transactionRequest(database, storeName, mode, operation, message) {
    return new Promise((resolve, reject) => {
      let transaction;
      let settled = false;
      let result;
      let operationError = null;
      const finish = (callback, value) => {
        if (settled) return;
        settled = true;
        database.close();
        callback(value);
      };
      try {
        transaction = database.transaction(storeName, mode);
        operation(
          transaction.objectStore(storeName),
          transaction,
          (value) => { result = value; },
          (error) => { operationError = error; },
        );
      } catch (_) {
        finish(reject, new Error(message));
        return;
      }
      transaction.oncomplete = () => finish(operationError ? reject : resolve, operationError || result);
      transaction.onerror = () => finish(reject, operationError || new Error(message));
      transaction.onabort = () => finish(reject, operationError || new Error(message));
    });
  }

  async function save(inventoryId, imageId, file) {
    if (!validId(inventoryId) || !validId(imageId) || !(file instanceof Blob)) {
      throw new Error('A valid inventory ID, image ID, and original image Blob are required.');
    }
    const database = await openDatabase();
    return transactionRequest(database, IMAGE_STORE_NAME, 'readwrite', (store, _transaction, setResult, setError) => {
      const request = store.add({
        inventoryId,
        imageId,
        blob: file,
        name: typeof file.name === 'string' ? file.name : 'cargo-image',
        type: typeof file.type === 'string' ? file.type : 'application/octet-stream',
        savedAt: Date.now(),
      });
      request.onerror = (event) => {
        if (request.error?.name === 'ConstraintError') {
          event.preventDefault?.();
          setError(new Error('An original image is already stored for this inventory image ID.'));
        }
      };
      request.onsuccess = () => setResult();
    }, 'The original image could not be saved in this browser.');
  }

  async function getExact(inventoryId, imageId) {
    const database = await openDatabase();
    return transactionRequest(database, IMAGE_STORE_NAME, 'readonly', (store, _transaction, setResult) => {
      const request = store.get([inventoryId, imageId]);
      request.onsuccess = () => setResult(request.result || null);
    }, 'The original image could not be retrieved.');
  }

  async function list(inventoryId) {
    if (!validId(inventoryId)) return [];
    const database = await openDatabase();
    const images = await transactionRequest(database, IMAGE_STORE_NAME, 'readonly', (store, _transaction, setResult) => {
      const request = store.index(INVENTORY_INDEX).getAll(inventoryId);
      request.onsuccess = () => setResult(Array.isArray(request.result) ? request.result : []);
    }, 'The original images could not be retrieved.');
    const legacy = await getLegacy(inventoryId);
    // Expose an unmapped v1 row with an explicit marker and no image ID. This
    // preserves access without claiming it belongs to a particular v2 image.
    return legacy ? [...images, { ...legacy, imageId: null, legacy: true }] : images;
  }

  async function getLegacy(inventoryId) {
    const database = await openDatabase();
    return transactionRequest(database, LEGACY_STORE_NAME, 'readonly', (store, _transaction, setResult) => {
      const request = store.get(inventoryId);
      request.onsuccess = () => setResult(request.result || null);
    }, 'The legacy original image could not be retrieved.');
  }

  async function get(inventoryId, imageId) {
    if (!validId(inventoryId)) return null;
    if (imageId !== undefined && imageId !== null) {
      if (!validId(imageId)) return null;
      return getExact(inventoryId, imageId);
    }

    // Legacy callers without an image ID work only when a single new image is
    // unambiguous. Existing v1 rows remain available through their old key.
    const images = await list(inventoryId);
    if (images.length === 1) return images[0];
    if (images.length > 1) return null;
    return null;
  }

  async function remove(inventoryId, imageId) {
    if (!validId(inventoryId) || !validId(imageId)) return false;
    const database = await openDatabase();
    return transactionRequest(database, IMAGE_STORE_NAME, 'readwrite', (store, _transaction, setResult) => {
      const request = store.get([inventoryId, imageId]);
      request.onsuccess = () => {
        const found = Boolean(request.result);
        if (found) store.delete([inventoryId, imageId]);
        setResult(found);
      };
    }, 'The original image could not be deleted.');
  }

  window.SmartCargoImageStore = Object.freeze({
    save,
    get,
    list,
    getAll: list,
    delete: remove,
    getLegacy,
  });
})();
