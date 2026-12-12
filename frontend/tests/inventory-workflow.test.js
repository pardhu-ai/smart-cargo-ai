const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class Element {
  constructor(id = '') {
    this.id = id;
    this.children = [];
    this.listeners = {};
    this.dataset = {};
    this.attributes = {};
    this.hidden = false;
    this.disabled = false;
    this.textContent = '';
    this.className = '';
    this.value = '';
    this.style = {};
    this.checked = false;
    this.classList = { add() {}, remove() {} };
    this.open = false;
  }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  async dispatch(name, event = {}) {
    const actual = { preventDefault() {}, target: this, ...event };
    for (const fn of this.listeners[name] || []) await fn(actual);
  }
  async click() { return this.dispatch('click'); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  remove() { this.removed = true; }
  removeAttribute(name) { delete this.attributes[name]; }
  focus() { this.focused = true; }
  reset() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  scrollIntoView() { this.scrolledIntoView = true; }
  querySelectorAll(selector) { return selector === 'button' ? this.children.filter((child) => child.tagName === 'button') : []; }
}

function response(status, body) {
  return { status, ok: status >= 200 && status < 300, async json() { return body; } };
}

function inventoryHarness({ search, fetchImpl, imageStore, confirm = true, draftStorage = new Map() } = {}) {
  const names = [
    'theme-toggle', 'inventory-loading', 'inventory-invalid', 'inventory-not-found',
    'inventory-error', 'inventory-error-message', 'retry-inventory', 'inventory-content',
    'session-status', 'refresh-session', 'session-refresh-status', 'session-id', 'session-carton-count', 'session-image-count', 'session-source-images',
    'confirmation-readiness', 'confirmation-feedback', 'confirm-inventory', 'configure-loading-area',
    'image-gallery', 'show-other-boxes', 'save-all-dimensions', 'dimensions-feedback', 'image-lightbox', 'lightbox-close', 'lightbox-image', 'lightbox-caption',
    'inventory-image-unavailable', 'cartons-section-count', 'carton-list', 'carton-empty', 'selected-carton-panel',
    'selected-carton-id', 'selected-review-status', 'selected-carton-source', 'selected-carton-confidence',
    'selected-current-box', 'selected-original-box', 'carton-class-input', 'bbox-x1', 'bbox-y1', 'bbox-x2', 'bbox-y2',
    'carton-draft-note', 'carton-edit-feedback', 'save-carton-edit', 'reset-carton-edit', 'verify-carton',
    'remove-carton', 'carton-edit-form', 'add-carton-toggle', 'add-carton-form', 'new-carton-class',
    'new-bbox-x1', 'new-bbox-y1', 'new-bbox-x2', 'new-bbox-y2', 'add-carton-feedback',
    'add-carton-submit', 'add-carton-cancel',
  ];
  const elements = Object.fromEntries(names.map((name) => [name, new Element(name)]));
  elements['show-other-boxes'].checked = true;
  const documentElement = { dataset: {} };
  const testWindow = {
    location: { search },
    SmartCargoImageStore: imageStore || { async get() { return null; } },
    listeners: {},
    addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); },
    SmartCargoDialog: {
      async confirm(options) {
        dialogCalls.push({ type: 'confirm', options });
        return typeof confirm === 'function' ? confirm(options.message, options) : confirm;
      },
      async alert(options) { dialogCalls.push({ type: 'alert', options }); return true; },
    },
  };
  const dialogCalls = [];
  const context = {
    document: {
      documentElement,
      getElementById(id) { return elements[id]; },
      createElement(tag) { const node = new Element(); node.tagName = tag; return node; },
      createElementNS(_ns, tag) { const node = new Element(); node.tagName = tag; return node; },
    },
    window: testWindow,
    localStorage: { getItem() { return 'light'; }, setItem() {} },
    sessionStorage: {
      getItem(key) { return draftStorage.get(key) ?? null; },
      setItem(key, value) { draftStorage.set(key, String(value)); },
    },
    URLSearchParams,
    URL: { createObjectURL() { return 'blob:inventory'; }, revokeObjectURL() {} },
    Blob,
    fetch: fetchImpl,
    console,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/inventory.js'), 'utf8'), context);
  elements.testWindow = testWindow;
  elements.testDocumentElement = documentElement;
  elements.dialogCalls = dialogCalls;
  return elements;
}

const validId = '6c7475fc-d8c2-488f-98d6-b1f017db3f24';
const primaryImageId = 'cbde3450-5947-43e8-bc20-5af42768f629';
const secondImageId = 'e44bd075-16be-40ce-8f9d-9ccb0bb50371';
const cartonA = {
  carton_id: 'carton-one', source: 'yolo', source_image_id: primaryImageId, class_name: 'Carton', confidence: 0.92,
  review_status: 'pending', dimensions: null,
  bounding_box: { x1: 10, y1: 20, x2: 100, y2: 150 },
  original_detection: { class_name: 'Carton', confidence: 0.92, bounding_box: { x1: 10, y1: 20, x2: 100, y2: 150 } },
};
const cartonB = {
  carton_id: 'carton-two', source: 'yolo', source_image_id: primaryImageId, class_name: '<script>unsafe</script>', confidence: 0.81,
  review_status: 'verified', dimensions: null,
  bounding_box: { x1: 120, y1: 40, x2: 300, y2: 200 },
  original_detection: { class_name: 'Carton', confidence: 0.81, bounding_box: { x1: 120, y1: 40, x2: 300, y2: 200 } },
};
function makeSession(cartons = [cartonA, cartonB]) {
  return { inventory_id: validId, status: 'draft', model_name: 'yolo26n', image_width: 640, image_height: 480, image_count: 1, primary_image_id: primaryImageId, images: [{ image_id: primaryImageId, original_filename: 'cargo.jpg', image_width: 640, image_height: 480, model_name: 'yolo26n', carton_count: cartons.length }], carton_count: cartons.length, cartons: structuredClone(cartons) };
}
function makeReadySession(status = 'draft') {
  const ready = makeSession([cartonA]);
  ready.status = status;
  ready.cartons[0].review_status = 'verified';
  ready.cartons[0].dimensions = {
    length: 20, width: 15, height: 10, unit: 'cm', source: 'manual', is_estimate: false,
    verification_status: 'verified',
    axis_provenance: {
      length: { source: 'manual', is_estimate: false },
      width: { source: 'manual', is_estimate: false },
      height: { source: 'manual', is_estimate: false },
    },
  };
  return ready;
}
const imageBlob = new Blob(['image'], { type: 'image/jpeg' });
const withImage = { async get(_inventoryId, imageId) { assert.equal(imageId, primaryImageId); return { blob: imageBlob, name: 'cargo.jpg' }; }, async delete() { return true; } };
const secondCarton = {
  ...cartonA,
  carton_id: 'carton-three',
  source_image_id: secondImageId,
  bounding_box: { x1: 40, y1: 30, x2: 200, y2: 180 },
  original_detection: { class_name: 'Carton', confidence: 0.92, bounding_box: { x1: 40, y1: 30, x2: 200, y2: 180 } },
};
function makeMultiSession(cartons = [cartonA, secondCarton]) {
  const sourceIds = new Set(cartons.map((carton) => carton.source_image_id));
  const images = [
    sourceIds.has(primaryImageId) && { image_id: primaryImageId, original_filename: 'front.jpg', image_width: 640, image_height: 480, model_name: 'yolo26n', carton_count: cartons.filter((carton) => carton.source_image_id === primaryImageId).length },
    sourceIds.has(secondImageId) && { image_id: secondImageId, original_filename: 'side.jpg', image_width: 800, image_height: 600, model_name: 'yolo26n', carton_count: cartons.filter((carton) => carton.source_image_id === secondImageId).length },
  ].filter(Boolean);
  const primary = images.find((image) => image.image_id === primaryImageId) || images[0];
  return {
    inventory_id: validId,
    status: 'draft',
    model_name: 'yolo26n',
    image_width: 640,
    image_height: 480,
    image_count: images.length,
    primary_image_id: primary?.image_id || null,
    images,
    carton_count: cartons.length,
    cartons: structuredClone(cartons),
  };
}
function makeVerifiedSession(session) {
  session.cartons.forEach((carton) => {
    carton.review_status = 'verified';
    carton.dimensions = {
      length: 30, width: 20, height: 10, unit: 'cm', source: 'manual', is_estimate: false,
      verification_status: 'verified',
      axis_provenance: {
        length: { source: 'manual', is_estimate: false },
        width: { source: 'manual', is_estimate: false },
        height: { source: 'manual', is_estimate: false },
      },
    };
  });
  return session;
}
const multiImageStore = {
  async get(_inventoryId, imageId) { return { blob: new Blob([imageId]), name: imageId === primaryImageId ? 'front.jpg' : 'side.jpg' }; },
  async delete() { return true; },
};
const settle = async () => { await new Promise(setImmediate); await new Promise(setImmediate); };
function allText(node) { return [node.textContent, ...(node.children || []).map(allText)].join(' '); }
function findAll(node, predicate) {
  return [node, ...(node.children || []).flatMap((child) => findAll(child, predicate))].filter(predicate);
}

test('missing and malformed inventory IDs do not call the API', () => {
  for (const search of ['', '?inventory_id=not-a-uuid']) {
    let calls = 0;
    const elements = inventoryHarness({ search, fetchImpl: async () => { calls += 1; } });
    assert.equal(elements['inventory-invalid'].hidden, false);
    assert.equal(calls, 0);
  }
});

test('inventory retrieval renders backend cartons, statuses, and safe text', async () => {
  let requestedUrl = '';
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (url, options) => { requestedUrl = url; assert.equal(options.method, 'GET'); return response(200, makeSession()); },
    imageStore: withImage,
  });
  await settle();
  assert.match(requestedUrl, new RegExp(`/api/v1/inventory/sessions/${validId}$`));
  assert.equal(elements['inventory-content'].hidden, false);
  assert.equal(elements['carton-list'].children.length, 2);
  assert.match(allText(elements['carton-list'].children[1]), /<script>unsafe<\/script>/);
  assert.equal(elements['carton-list'].children[0].attributes['aria-pressed'], 'true');
  assert.equal(elements['session-image-count'].textContent, '1');
  const preview = findAll(elements['image-gallery'], (node) => node.tagName === 'img')[0];
  assert.equal(preview.src, 'blob:inventory');
  assert.equal(findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton')).length, 2);
});

test('confirmation readiness explains pending review and dimensions and blocks confirmation', async () => {
  let confirmationRequests = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (_url, options) => {
      if (options.method === 'POST') confirmationRequests += 1;
      return response(200, makeSession());
    },
    imageStore: withImage,
  });
  await settle();
  assert.equal(elements['confirm-inventory'].hidden, false);
  assert.equal(elements['confirm-inventory'].disabled, true);
  assert.match(elements['confirmation-readiness'].textContent, /carton review is pending/);
  assert.match(elements['confirmation-readiness'].textContent, /length, width, and height have not been saved/);
  await elements['confirm-inventory'].click();
  assert.equal(confirmationRequests, 0);
});

test('confirmation rejects every missing, null, zero, negative, or out-of-range dimension axis', async () => {
  for (const axis of ['length', 'width', 'height']) {
    for (const [caseName, invalidValue] of [
      ['missing', undefined], ['null', null], ['zero', 0], ['negative', -1], ['over-limit', 1001],
    ]) {
      const current = makeReadySession();
      if (caseName === 'missing') delete current.cartons[0].dimensions[axis];
      else current.cartons[0].dimensions[axis] = invalidValue;
      const elements = inventoryHarness({
        search: `?inventory_id=${validId}`,
        fetchImpl: async () => response(200, structuredClone(current)),
        imageStore: withImage,
      });
      await settle();
      assert.equal(elements['confirm-inventory'].disabled, true, `${axis} ${caseName} must block confirmation`);
      assert.match(elements['confirmation-readiness'].textContent, new RegExp(`complete ${axis}`));
    }
  }
});

test('null dimensions, pending dimension-set verification, and a partially verified axis set block confirmation', async () => {
  const cases = [
    {
      name: 'null dimensions',
      mutate(session) { session.cartons[0].dimensions = null; },
      message: /length, width, and height have not been saved/,
    },
    {
      name: 'pending dimension-set verification',
      mutate(session) { session.cartons[0].dimensions.verification_status = 'pending'; },
      message: /verification for length, width, and height is pending/,
    },
    {
      name: 'partial per-axis verification metadata',
      mutate(session) { session.cartons[0].dimensions.axis_provenance.width.verification_status = 'pending'; },
      message: /dimension provenance is incomplete or invalid/,
    },
    {
      name: 'partial axis provenance',
      mutate(session) { delete session.cartons[0].dimensions.axis_provenance.height; },
      message: /dimension provenance is incomplete or invalid/,
    },
  ];
  for (const scenario of cases) {
    const current = makeReadySession();
    scenario.mutate(current);
    const elements = inventoryHarness({
      search: `?inventory_id=${validId}`,
      fetchImpl: async () => response(200, structuredClone(current)),
      imageStore: withImage,
    });
    await settle();
    assert.equal(elements['confirm-inventory'].disabled, true, scenario.name);
    assert.match(elements['confirmation-readiness'].textContent, scenario.message, scenario.name);
  }
});

test('each carton must have completed review verification before confirmation', async () => {
  const current = makeReadySession();
  current.cartons[0].review_status = 'pending';
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, structuredClone(current)),
    imageStore: withImage,
  });
  await settle();
  assert.equal(elements['confirm-inventory'].disabled, true);
  assert.match(elements['confirmation-readiness'].textContent, /carton review is pending/);
});

test('unsaved carton review edits prevent confirmation', async () => {
  const current = makeReadySession();
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, structuredClone(current)),
    imageStore: withImage,
  });
  await settle();
  assert.equal(elements['confirm-inventory'].disabled, false);
  elements['carton-class-input'].value = 'Updated carton';
  await elements['carton-class-input'].dispatch('input');
  assert.equal(elements['confirm-inventory'].disabled, true);
  assert.match(elements['confirmation-readiness'].textContent, /unsaved carton edits/);
});

test('confirmed inventory displays the handoff and keeps carton editing controls enabled', async () => {
  let confirmationRequests = 0;
  const current = makeReadySession('confirmed');
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (_url, options) => {
      if (options.method === 'POST') confirmationRequests += 1;
      return response(200, structuredClone(current));
    },
    imageStore: withImage,
  });
  await settle();
  assert.equal(elements['confirm-inventory'].hidden, true);
  assert.equal(elements['configure-loading-area'].hidden, false);
  assert.equal(elements['configure-loading-area'].href, `loading-area.html?inventory_id=${validId}`);
  const card = elements['image-gallery'].children[0];
  assert.equal(findAll(card, (node) => node.className.includes('image-add-carton-button'))[0].disabled, false);
  assert.equal(findAll(card, (node) => node.className.includes('dimension-input'))[0].disabled, false);
  assert.equal(findAll(card, (node) => node.className.includes('carton-delete-button'))[0].disabled, false);
  assert.equal(elements['carton-class-input'].disabled, false);
  assert.equal(elements['add-carton-toggle'].disabled, false);
  assert.equal(elements['verify-carton'].disabled, true, 'already-verified carton review is not redundantly verified');
  await elements['configure-loading-area'].click();
  assert.equal(confirmationRequests, 0);
});

test('successful explicit confirmation posts no body, refreshes the session, and uses its validated ID', async () => {
  let current = makeReadySession();
  const requests = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    confirm: true,
    fetchImpl: async (url, options) => {
      requests.push({ url, options });
      if (options.method === 'POST') {
        assert.equal(options.body, undefined);
        current = { ...structuredClone(current), status: 'confirmed' };
        return response(200, structuredClone(current));
      }
      return response(200, structuredClone(current));
    },
    imageStore: withImage,
  });
  await settle();
  assert.equal(elements['confirm-inventory'].disabled, false);
  await elements['confirm-inventory'].click();
  assert.equal(requests.filter(({ options }) => options.method === 'POST').length, 1);
  assert.match(requests.find(({ options }) => options.method === 'POST').url, new RegExp(`/api/v1/inventory/sessions/${validId}/confirm$`));
  assert.ok(requests.filter(({ options }) => options.method === 'GET').length >= 2);
  assert.equal(elements['session-status'].textContent, 'confirmed');
  assert.equal(elements['configure-loading-area'].hidden, false);
  assert.equal(elements['configure-loading-area'].href, `loading-area.html?inventory_id=${validId}`);
  const card = elements['image-gallery'].children[0];
  assert.equal(findAll(card, (node) => node.className.includes('image-add-carton-button'))[0].disabled, false);
  assert.equal(findAll(card, (node) => node.className.includes('carton-delete-button'))[0].disabled, false);
  assert.ok(findAll(card, (node) => node.className.includes('dimension-input')).every((input) => input.disabled === false));
  assert.equal(elements['carton-class-input'].disabled, false);
  assert.equal(elements['bbox-x1'].disabled, false);
  assert.equal(elements['remove-carton'].disabled, false);
  assert.match(elements['confirmation-feedback'].textContent, /Inventory confirmed/);
});

test('confirmation requires explicit consent and cancellation sends no request', async () => {
  let confirmationRequests = 0;
  let dialogText = '';
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    confirm(message) { dialogText = message; return false; },
    fetchImpl: async (_url, options) => {
      if (options.method === 'POST') confirmationRequests += 1;
      return response(200, makeReadySession());
    },
    imageStore: withImage,
  });
  await settle();
  await elements['confirm-inventory'].click();
  assert.match(dialogText, /later carton or dimension changes will reopen it/i);
  assert.equal(confirmationRequests, 0);
  assert.equal(elements['session-status'].textContent, 'draft');
});

test('backend confirmation validation errors are shown and session remains retryable', async () => {
  const current = makeReadySession();
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (_url, options) => options.method === 'POST'
      ? response(409, { detail: { message: 'Not ready', carton_failures: [{ carton_id: cartonA.carton_id, reasons: ['dimension_verification_pending'] }] } })
      : response(200, structuredClone(current)),
    imageStore: withImage,
  });
  await settle();
  await elements['confirm-inventory'].click();
  assert.equal(elements['confirmation-feedback'].dataset.state, 'error');
  assert.match(elements['confirmation-feedback'].textContent, /dimension verification is pending/);
  assert.equal(elements['configure-loading-area'].hidden, true);
  assert.equal(elements['confirm-inventory'].disabled, false);
});

test('duplicate confirmation clicks send only one request while the first is pending', async () => {
  let current = makeReadySession();
  let postCount = 0;
  let resolveConfirmation;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (_url, options) => {
      if (options.method === 'POST') {
        postCount += 1;
        return new Promise((resolve) => { resolveConfirmation = resolve; });
      }
      return response(200, structuredClone(current));
    },
    imageStore: withImage,
  });
  await settle();
  const firstClick = elements['confirm-inventory'].click();
  await settle();
  await elements['confirm-inventory'].click();
  assert.equal(postCount, 1);
  current = { ...current, status: 'confirmed' };
  resolveConfirmation(response(200, structuredClone(current)));
  await firstClick;
  assert.equal(postCount, 1);
  assert.equal(elements['configure-loading-area'].hidden, false);
});

test('unsaved dimension drafts prevent inventory confirmation', async () => {
  const draftStorage = new Map([[
    `smartcargo-dimension-drafts:${validId}`,
    JSON.stringify({ [cartonA.carton_id]: { length: '21', width: '15', height: '10' } }),
  ]]);
  const current = makeReadySession();
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    draftStorage,
    fetchImpl: async (_url, options) => response(200, structuredClone(current)),
    imageStore: withImage,
  });
  await settle();
  assert.equal(elements['confirm-inventory'].disabled, true);
  assert.match(elements['confirmation-readiness'].textContent, /unsaved dimension edits/);
});

test('carton selection changes the detailed panel and keeps unsaved edits while switching', async () => {
  const elements = inventoryHarness({ search: `?inventory_id=${validId}`, fetchImpl: async () => response(200, makeSession()), imageStore: withImage });
  await settle();
  elements['carton-class-input'].value = 'Draft class';
  await elements['carton-class-input'].dispatch('input');
  assert.equal(elements['carton-draft-note'].hidden, false);
  await elements['carton-list'].children[1].click();
  assert.equal(elements['selected-carton-id'].textContent, 'carton-two');
  await elements['carton-list'].children[0].click();
  assert.equal(elements['selected-carton-id'].textContent, 'carton-one');
  assert.equal(elements['carton-class-input'].value, 'Draft class');
  assert.equal(elements['carton-draft-note'].hidden, false);
});

test('overlay uses original image coordinate viewBox and highlights selected and other boxes', async () => {
  const elements = inventoryHarness({ search: `?inventory_id=${validId}`, fetchImpl: async () => response(200, makeSession()), imageStore: withImage });
  await settle();
  const svg = findAll(elements['image-gallery'], (node) => node.attributes.class === 'image-overlay')[0];
  assert.equal(svg.attributes.viewBox, '0 0 640 480');
  assert.equal(svg.attributes.preserveAspectRatio, 'none');
  assert.equal(svg.children.length, 2);
  assert.equal(svg.children[0].children[1].attributes.points, '10,20 100,20 100,150 10,150');
  assert.equal(svg.children[0].attributes.class, 'is-selected');
  elements['show-other-boxes'].checked = false;
  await elements['show-other-boxes'].dispatch('change');
  const selectedOnlyOverlay = findAll(elements['image-gallery'], (node) => node.attributes.class === 'image-overlay')[0];
  assert.equal(selectedOnlyOverlay.children.length, 2);
  assert.equal(selectedOnlyOverlay.children[0].style.display, '');
  assert.equal(selectedOnlyOverlay.children[1].style.display, 'none');
  await elements['carton-list'].children[1].click();
  assert.equal(selectedOnlyOverlay.children[0].style.display, 'none');
  assert.equal(selectedOnlyOverlay.children[1].style.display, '');
});

test('carton edit validates coordinates, PATCHes exact fields, and refreshes pending status', async () => {
  let current = makeSession();
  let patchBody = null;
  let getCount = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') { getCount += 1; return response(200, structuredClone(current)); }
      assert.equal(options.method, 'PATCH');
      patchBody = JSON.parse(options.body);
      current = makeSession();
      current.cartons[0].class_name = patchBody.class_name;
      current.cartons[0].bounding_box = patchBody.bounding_box;
      current.cartons[0].review_status = 'pending';
      return response(200, structuredClone(current));
    },
  });
  await settle();
  elements['carton-class-input'].value = 'Reclassified carton';
  elements['bbox-x2'].value = '700';
  await elements['carton-class-input'].dispatch('input');
  await elements['bbox-x2'].dispatch('input');
  await elements['carton-edit-form'].dispatch('submit');
  assert.equal(patchBody, null, 'out-of-image coordinates must not be submitted');
  assert.match(elements['carton-edit-feedback'].textContent, /Bounding box must satisfy/);

  elements['bbox-x2'].value = '105';
  await elements['bbox-x2'].dispatch('input');
  await elements['carton-edit-form'].dispatch('submit');
  assert.deepEqual(patchBody, { class_name: 'Reclassified carton', bounding_box: { x1: 10, y1: 20, x2: 105, y2: 150 } });
  assert.equal(getCount, 2, 'the session is fetched after the successful PATCH');
  assert.equal(elements['selected-review-status'].textContent, 'Review pending');
  assert.match(elements['carton-edit-feedback'].textContent, /pending until you complete image review again/);
});

test('adding a manual carton sends only supported fields and refreshes/selects the returned record', async () => {
  let current = makeSession([cartonA]);
  let requestBody;
  const manualCarton = { carton_id: 'manual-uuid', source: 'manual', class_name: 'Missed box', confidence: null, bounding_box: null, original_detection: null, review_status: 'pending', dimensions: null };
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.equal(options.method, 'POST');
      requestBody = JSON.parse(options.body);
      current = makeSession([cartonA, manualCarton]);
      return response(201, structuredClone(current));
    },
  });
  await settle();
  await elements['add-carton-toggle'].click();
  elements['new-carton-class'].value = 'Missed box';
  await elements['add-carton-form'].dispatch('submit');
  assert.deepEqual(requestBody, { class_name: 'Missed box' });
  assert.equal(elements['session-carton-count'].textContent, '2');
  assert.equal(elements['selected-carton-id'].textContent, 'manual-uuid');
  assert.equal(elements['selected-carton-source'].textContent, 'Manually added');
  assert.equal(elements['selected-carton-confidence'].textContent, 'Not available — manual carton');
});

test('remove confirms, deletes selected carton, refreshes, and selects a remaining carton', async () => {
  let current = makeSession();
  let confirmations = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    confirm: true,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.equal(options.method, 'DELETE');
      assert.match(url, /carton-one$/);
      current = makeSession([cartonB]);
      return response(204, null);
    },
  });
  await settle();
  elements['remove-carton'].listeners.click.push(() => { confirmations += 1; });
  await elements['remove-carton'].click();
  assert.equal(confirmations, 1);
  assert.equal(elements['carton-list'].children.length, 1);
  assert.equal(elements['selected-carton-id'].textContent, 'carton-two');
  assert.equal(elements['session-carton-count'].textContent, '1');
});

test('cancelling the remove confirmation does not send a DELETE request', async () => {
  let deletes = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    confirm: false,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') return response(200, makeSession());
      if (options.method === 'DELETE') deletes += 1;
      return response(204, null);
    },
  });
  await settle();
  await elements['remove-carton'].click();
  assert.equal(deletes, 0);
  assert.equal(elements['carton-list'].children.length, 2);
});

test('carton verification is explicit and refreshes review status independently of dimensions', async () => {
  let current = makeSession([cartonA]);
  current.cartons[0].dimensions = { length: 31, width: 22, height: 18, unit: 'cm', source: 'manual', is_estimate: false, verification_status: 'verified' };
  const calls = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      calls.push({ url, method: options.method });
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.equal(options.method, 'POST');
      current = makeSession([cartonA]);
      current.cartons[0].dimensions = { length: 31, width: 22, height: 18, unit: 'cm', source: 'manual', is_estimate: false, verification_status: 'verified' };
      current.cartons[0].review_status = 'verified';
      return response(200, structuredClone(current));
    },
  });
  await settle();
  await elements['verify-carton'].click();
  assert.ok(calls.some((call) => call.method === 'POST' && call.url.endsWith('/carton-one/verify')));
  assert.equal(calls.filter((call) => call.method === 'GET').length, 2);
  assert.equal(elements['selected-review-status'].textContent, 'Review verified');
  assert.equal(elements['carton-list'].children[0].children[0].children[1].textContent, 'Review verified');
  assert.equal(elements['selected-review-status'].dataset.status, 'verified');
  assert.match(allText(elements['carton-list'].children[0]), /Dimension verification.*Verified/);
});

test('duplicate edit submissions are blocked while the first request is pending', async () => {
  let finishPatch;
  let patchCount = 0;
  let current = makeSession();
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      patchCount += 1;
      return new Promise((resolve) => { finishPatch = () => { current.cartons[0].class_name = 'Updated'; resolve(response(200, structuredClone(current))); }; });
    },
  });
  await settle();
  elements['carton-class-input'].value = 'Updated';
  await elements['carton-class-input'].dispatch('input');
  const first = elements['carton-edit-form'].dispatch('submit');
  await new Promise(setImmediate);
  const second = elements['carton-edit-form'].dispatch('submit');
  await new Promise(setImmediate);
  assert.equal(patchCount, 1);
  finishPatch();
  await Promise.all([first, second]);
});

test('API mutation errors are shown without silently changing the displayed record', async () => {
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => options.method === 'GET'
      ? response(200, makeSession())
      : response(422, { detail: 'Invalid carton coordinates' }),
  });
  await settle();
  elements['carton-class-input'].value = 'Changed';
  await elements['carton-class-input'].dispatch('input');
  await elements['carton-edit-form'].dispatch('submit');
  assert.match(elements['carton-edit-feedback'].textContent, /Invalid carton coordinates/);
  assert.equal(elements['carton-class-input'].value, 'Changed');
  assert.equal(elements['carton-draft-note'].hidden, false);
});

test('missing original image keeps review controls usable', async () => {
  const elements = inventoryHarness({ search: `?inventory_id=${validId}`, fetchImpl: async () => response(200, makeSession()) });
  await settle();
  assert.equal(elements['inventory-content'].hidden, false);
  assert.equal(elements['inventory-image-unavailable'].hidden, false);
  assert.equal(elements['carton-list'].children.length, 2);
});

test('inventory API errors expose retry and retry successfully', async () => {
  let attempts = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => ++attempts === 1 ? response(503, { detail: 'unavailable' }) : response(200, makeSession()),
  });
  await settle();
  assert.equal(elements['inventory-error'].hidden, false);
  await elements['retry-inventory'].click();
  assert.equal(attempts, 2);
  assert.equal(elements['inventory-content'].hidden, false);
});

test('multi-image gallery groups cartons by source image and restarts marker numbers per image', async () => {
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, makeMultiSession()),
    imageStore: multiImageStore,
  });
  await settle();
  assert.equal(elements['session-image-count'].textContent, '2');
  assert.equal(elements['session-carton-count'].textContent, '2');
  const cards = elements['image-gallery'].children;
  assert.equal(cards.length, 2);
  assert.match(allText(cards[0]), /front\.jpg/);
  assert.match(allText(cards[1]), /side\.jpg/);
  const firstOverlay = findAll(cards[0], (node) => node.attributes.class === 'image-overlay')[0];
  const secondOverlay = findAll(cards[1], (node) => node.attributes.class === 'image-overlay')[0];
  assert.equal(firstOverlay.attributes.viewBox, '0 0 640 480');
  assert.equal(secondOverlay.attributes.viewBox, '0 0 800 600');
  assert.equal(firstOverlay.children[0].children[3].textContent, '1');
  assert.equal(secondOverlay.children[0].children[3].textContent, '1');
  assert.equal(firstOverlay.children[0].attributes['data-carton-id'], 'carton-one');
  assert.equal(secondOverlay.children[0].attributes['data-carton-id'], 'carton-three');
  const firstForm = findAll(cards[0], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const secondForm = findAll(cards[1], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  assert.doesNotMatch(allText(firstForm), /carton-one/);
  assert.doesNotMatch(allText(secondForm), /carton-three/);
});

test('default gallery hides internal IDs and technical editing while keeping compact user details', async () => {
  const elements = inventoryHarness({ search: `?inventory_id=${validId}`, fetchImpl: async () => response(200, makeSession()), imageStore: withImage });
  await settle();
  const html = fs.readFileSync(path.join(__dirname, '../inventory.html'), 'utf8');
  const styles = fs.readFileSync(path.join(__dirname, '../css/inventory.css'), 'utf8');
  const galleryText = allText(elements['image-gallery']);
  assert.match(galleryText, /cargo\.jpg/);
  assert.match(galleryText, /640 × 480 px · 2 cartons/);
  assert.doesNotMatch(galleryText, /carton-one|carton-two|Image ID:/);
  assert.match(html, /<details class="advanced-carton-tools">\s*<summary>Advanced carton editing<\/summary>/);
  assert.doesNotMatch(html, /<details class="advanced-carton-tools" open/);
  assert.match(styles, /\.inventory-image-stage[^\n]*max-height: 190px/);
  assert.match(styles, /\.source-image-preview[^\n]*max-height: 190px/);
  assert.match(styles, /\.image-gallery \{[^}]*repeat\(3, minmax\(0, 1fr\)\)/);
  assert.match(styles, /@media \(max-width: 1199\.98px\)[\s\S]*?\.image-gallery \{ grid-template-columns: repeat\(2/);
  assert.match(styles, /@media \(max-width: 575\.98px\)[\s\S]*?\.image-gallery \{ grid-template-columns: 1fr/);
});

test('dimension form and overlay selection stay mapped to the same backend carton ID', async () => {
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, makeMultiSession()),
    imageStore: multiImageStore,
  });
  await settle();
  const secondImageCard = elements['image-gallery'].children[1];
  const marker = findAll(secondImageCard, (node) => node.attributes['data-carton-id'] === 'carton-three')[0];
  await marker.click();
  assert.equal(elements['selected-carton-id'].textContent, 'carton-three');
  const form = findAll(secondImageCard, (node) => node.className.split(' ').includes('dimension-carton'))[0];
  assert.equal(form.dataset.selected, 'true');
  assert.equal(marker.attributes.class, 'is-selected');
});

test('dimension validation opens the shared dialog and preserves the incomplete draft', async () => {
  let mutationCalls = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') return response(200, makeMultiSession());
      mutationCalls += 1;
      return response(200, {});
    },
    imageStore: multiImageStore,
  });
  await settle();
  const firstForm = findAll(elements['image-gallery'].children[0], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const input = findAll(firstForm, (node) => node.className.includes('dimension-input'))[0];
  input.value = '0';
  await input.dispatch('input');
  await elements['save-all-dimensions'].click();
  assert.equal(mutationCalls, 0);
  const validationDialog = elements.dialogCalls.find((call) => call.options.title === 'Complete carton dimensions');
  assert.ok(validationDialog);
  assert.match(validationDialog.options.details.join(' '), /front\.jpg · Carton 1/);
  assert.match(validationDialog.options.details.join(' '), /length/);
  assert.equal(input.value, '0');
  assert.equal(input.scrolledIntoView, true);
  assert.equal(input.focused, true);
});

test('Save Dimensions uses PUT for a complete new set and leaves verification pending', async () => {
  let current = makeSession([cartonA]);
  let savedBody;
  let savedMethod;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      savedMethod = options.method;
      savedBody = JSON.parse(options.body);
      current = makeSession([cartonA]);
      current.cartons[0].dimensions = { ...savedBody, source: 'manual', is_estimate: false, verification_status: 'pending' };
      return response(200, structuredClone(current.cartons[0]));
    },
  });
  await settle();
  const form = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const inputs = findAll(form, (node) => node.className.includes('dimension-input'));
  ['32.5', '24', '18'].forEach((value, index) => { inputs[index].value = value; });
  for (const input of inputs) await input.dispatch('input');
  assert.equal(elements['save-all-dimensions'].disabled, false);
  await elements['save-all-dimensions'].click();
  assert.equal(savedMethod, 'PUT');
  assert.deepEqual(savedBody, { length: 32.5, width: 24, height: 18, unit: 'cm' });
  assert.match(elements['dimensions-feedback'].textContent, /Complete image review again to verify/);
  const refreshedForm = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  assert.match(allText(refreshedForm), /Saved/);
});

test('editing one existing axis retains drafts across refresh and PATCHes only that axis', async () => {
  const current = makeSession([cartonA]);
  current.cartons[0].dimensions = {
    length: 31, width: 22, height: 18, unit: 'cm', source: 'mixed', is_estimate: true,
    verification_status: 'verified',
    axis_provenance: {
      length: { source: 'opencv_planar_estimate', is_estimate: true },
      width: { source: 'opencv_planar_estimate', is_estimate: true },
      height: { source: 'manual', is_estimate: false },
    },
  };
  let patchBody = null;
  let saved = false;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') {
        const result = structuredClone(current);
        if (saved) {
          result.cartons[0].dimensions.length = 35;
          result.cartons[0].dimensions.verification_status = 'pending';
        }
        return response(200, result);
      }
      assert.equal(options.method, 'PATCH');
      patchBody = JSON.parse(options.body);
      saved = true;
      return response(200, { ...structuredClone(current.cartons[0]), dimensions: { ...current.cartons[0].dimensions, length: 35, verification_status: 'pending' } });
    },
    imageStore: withImage,
  });
  await settle();
  const form = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const inputs = findAll(form, (node) => node.className.includes('dimension-input'));
  inputs[0].value = '35';
  await inputs[0].dispatch('input');
  assert.match(allText(form), /Unsaved changes/);
  await elements['refresh-session'].click();
  const refreshedForm = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const refreshedInputs = findAll(refreshedForm, (node) => node.className.includes('dimension-input'));
  assert.deepEqual(refreshedInputs.map((input) => input.value), ['35', '22', '18']);
  await elements['save-all-dimensions'].click();
  assert.deepEqual(patchBody, { length: 35 });
  assert.match(elements['dimensions-feedback'].textContent, /saved/);
});

test('dimension drafts survive page reload through sessionStorage', async () => {
  const draftStorage = new Map();
  let elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, makeSession([cartonA])),
    imageStore: withImage,
    draftStorage,
  });
  await settle();
  let form = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  let inputs = findAll(form, (node) => node.className.includes('dimension-input'));
  inputs[0].value = '32';
  await inputs[0].dispatch('input');
  elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, makeSession([cartonA])),
    imageStore: withImage,
    draftStorage,
  });
  await settle();
  form = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  inputs = findAll(form, (node) => node.className.includes('dimension-input'));
  assert.equal(inputs[0].value, '32');
  assert.match(allText(form), /Unsaved changes/);
});

test('partial dimension save failures retain failed carton values and report per-image results', async () => {
  const current = makeMultiSession();
  const requests = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      requests.push(url);
      return requests.length === 1 ? response(200, {}) : response(422, { detail: 'Dimension rejected' });
    },
  });
  await settle();
  for (const imageCard of elements['image-gallery'].children) {
    const form = findAll(imageCard, (node) => node.className.split(' ').includes('dimension-carton'))[0];
    const inputs = findAll(form, (node) => node.className.includes('dimension-input'));
    for (const [index, input] of inputs.entries()) {
      input.value = String(20 + index);
      await input.dispatch('input');
    }
  }
  await elements['save-all-dimensions'].click();
  assert.equal(requests.length, 2);
  assert.match(elements['dimensions-feedback'].textContent, /1 carton dimension set saved/);
  assert.match(elements['dimensions-feedback'].textContent, /side\.jpg · Carton 1/);
  const sideForm = findAll(elements['image-gallery'].children[1], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const values = findAll(sideForm, (node) => node.className.includes('dimension-input')).map((input) => input.value);
  assert.deepEqual(values, ['20', '21', '22']);
});

test('dimension verification remains explicit and is coordinated with review by the image action', async () => {
  const current = makeSession([cartonA]);
  current.cartons[0].dimensions = { length: 31, width: 22, height: 18, unit: 'cm', source: 'manual', is_estimate: false, verification_status: 'pending' };
  let verified = false;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') {
        const result = structuredClone(current);
        if (verified) result.cartons[0].dimensions.verification_status = 'verified';
        if (verified) result.cartons[0].review_status = 'verified';
        return response(200, result);
      }
      assert.match(url, /carton-one\/(?:verify|dimensions\/verify)$/);
      verified = true;
      return response(200, {});
    },
  });
  await settle();
  const review = findAll(elements['image-gallery'], (node) => node.className.includes('image-complete-review-button'))[0];
  await review.click();
  const refreshed = findAll(elements['image-gallery'], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  assert.match(allText(refreshed), /Saved/);
  assert.equal(elements['selected-review-status'].textContent, 'Review verified');
});

test('Complete Image Review requires saved dimensions and runs both verification operations', async () => {
  const current = makeSession([cartonA]);
  current.cartons[0].dimensions = { length: 31, width: 22, height: 18, unit: 'cm', source: 'manual', is_estimate: false, verification_status: 'pending' };
  let reviewVerified = false;
  let dimensionsVerified = false;
  const requests = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      requests.push({ url, options });
      if (options.method === 'GET') {
        const result = structuredClone(current);
        if (reviewVerified) result.cartons[0].review_status = 'verified';
        if (dimensionsVerified) result.cartons[0].dimensions.verification_status = 'verified';
        return response(200, result);
      }
      if (url.endsWith('/carton-one/verify')) reviewVerified = true;
      else if (url.endsWith('/carton-one/dimensions/verify')) dimensionsVerified = true;
      else assert.fail(`Unexpected verification request: ${url}`);
      return response(200, {});
    },
  });
  await settle();
  const imageCard = elements['image-gallery'].children[0];
  const review = findAll(imageCard, (node) => node.className.includes('image-complete-review-button'))[0];
  assert.equal(review.textContent, 'Complete Image Review');
  assert.equal(review.disabled, false);
  await review.click();
  assert.ok(requests.some((request) => /carton-one\/verify$/.test(request.url)));
  assert.ok(requests.some((request) => /carton-one\/dimensions\/verify$/.test(request.url)));
  assert.equal(reviewVerified, true);
  assert.equal(dimensionsVerified, true);
  assert.match(allText(elements['image-gallery'].children[0]), /Image Review Complete/);
});

test('Complete Image Review blocks incomplete dimensions before either verification request', async () => {
  let requests = 0;
  const current = makeSession([cartonA]);
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => {
      if (options.method !== 'GET') requests += 1;
      return response(200, structuredClone(current));
    },
  });
  await settle();
  await findAll(elements['image-gallery'], (node) => node.className.includes('image-complete-review-button'))[0].click();
  assert.equal(requests, 0);
  assert.ok(elements.dialogCalls.some((call) => call.options.title === 'Complete carton dimensions'));
});

test('Complete Image Review prevents duplicate requests and reports partial failures for retry', async () => {
  const current = makeSession([cartonA]);
  current.cartons[0].dimensions = { length: 31, width: 22, height: 18, unit: 'cm', source: 'manual', is_estimate: false, verification_status: 'pending' };
  const requests = [];
  let reviewVerified = false;
  let dimensionsVerified = false;
  let releaseFirst;
  const firstRequest = new Promise((resolve) => { releaseFirst = resolve; });
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') {
        const result = structuredClone(current);
        if (reviewVerified) result.cartons[0].review_status = 'verified';
        if (dimensionsVerified) result.cartons[0].dimensions.verification_status = 'verified';
        return response(200, result);
      }
      requests.push(url);
      if (url.endsWith('/carton-one/verify')) {
        await firstRequest;
        reviewVerified = true;
        return response(200, {});
      }
      if (url.endsWith('/carton-one/dimensions/verify')) {
        if (!dimensionsVerified) return response(503, { detail: 'Unavailable' });
        return response(200, {});
      }
      throw new Error(`Unexpected verification request ${url}`);
    },
  });
  await settle();
  const button = findAll(elements['image-gallery'].children[0], (node) => node.className.includes('image-complete-review-button'))[0];
  const first = button.click();
  await settle();
  await button.click();
  assert.equal(requests.length, 1);
  releaseFirst();
  await first;
  assert.equal(requests.length, 2);
  assert.equal(reviewVerified, true);
  assert.equal(dimensionsVerified, false);
  assert.ok(elements.dialogCalls.some((call) => call.type === 'alert' && call.options.title === 'Image review is not complete'));
  dimensionsVerified = true;
  await findAll(elements['image-gallery'].children[0], (node) => node.className.includes('image-complete-review-button'))[0].click();
  assert.equal(requests.filter((url) => url.endsWith('/carton-one/verify')).length, 1);
  assert.equal(requests.filter((url) => url.endsWith('/carton-one/dimensions/verify')).length, 2);
});

test('editing dimensions after readiness invalidates only the image until saved and reverified', async () => {
  let current = makeVerifiedSession(makeSession([cartonA]));
  const verificationCalls = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'PATCH') {
        const body = JSON.parse(options.body);
        Object.assign(current.cartons[0].dimensions, body, { verification_status: 'pending' });
        return response(200, structuredClone(current.cartons[0]));
      }
      if (options.method === 'POST') {
        verificationCalls.push(url);
        assert.match(url, /carton-one\/dimensions\/verify$/);
        current.cartons[0].dimensions.verification_status = 'verified';
        return response(200, {});
      }
      throw new Error(`Unexpected ${options.method} ${url}`);
    },
  });
  await settle();
  const card = elements['image-gallery'].children[0];
  const dimensionInput = findAll(card, (node) => node.className.includes('dimension-input'))[0];
  dimensionInput.value = '31';
  await dimensionInput.dispatch('input');
  assert.equal(findAll(card, (node) => node.className === 'image-review-state')[0].textContent, 'Changes not saved');
  assert.equal(findAll(card, (node) => node.className.includes('image-complete-review-button'))[0].disabled, false);
  await findAll(card, (node) => node.className.includes('image-complete-review-button'))[0].click();
  assert.equal(verificationCalls.length, 0, 'unsaved edits cannot be verified');
  assert.ok(elements.dialogCalls.some((call) => call.options.title === 'Complete carton dimensions'));

  await elements['save-all-dimensions'].click();
  const refreshedCard = elements['image-gallery'].children[0];
  assert.equal(findAll(refreshedCard, (node) => node.className === 'image-review-state')[0].textContent, 'Needs review');
  assert.equal(findAll(refreshedCard, (node) => node.className.includes('image-complete-review-button'))[0].disabled, false);
  await findAll(refreshedCard, (node) => node.className.includes('image-complete-review-button'))[0].click();
  assert.equal(verificationCalls.length, 1);
  assert.equal(findAll(elements['image-gallery'].children[0], (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
});

test('adding a carton after completion makes only its source image incomplete', async () => {
  let current = makeVerifiedSession(makeMultiSession());
  const manual = { carton_id: 'manual-after-ready', source_image_id: primaryImageId, source: 'manual', class_name: 'Carton', confidence: null, bounding_box: null, review_status: 'pending', dimensions: null };
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.equal(options.method, 'POST');
      current = makeVerifiedSession(makeMultiSession([cartonA, secondCarton]));
      current.cartons.splice(1, 0, structuredClone(manual));
      current.carton_count = current.cartons.length;
      current.images.find((image) => image.image_id === primaryImageId).carton_count = 2;
      return response(201, structuredClone(current));
    },
  });
  await settle();
  const frontCard = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  assert.equal(findAll(frontCard, (node) => node.className.includes('image-add-carton-button'))[0].disabled, false);
  assert.equal(findAll(frontCard, (node) => node.className.includes('dimension-input'))[0].disabled, false);
  assert.equal(findAll(frontCard, (node) => node.className.includes('carton-delete-button'))[0].disabled, false);
  await findAll(frontCard, (node) => node.className.includes('image-add-carton-button'))[0].click();
  const updatedFront = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  const unchangedSide = elements['image-gallery'].children.find((card) => card.dataset.imageId === secondImageId);
  assert.equal(findAll(updatedFront, (node) => node.className === 'image-review-state')[0].textContent, 'Needs dimensions');
  assert.equal(findAll(updatedFront, (node) => node.className.includes('image-complete-review-button'))[0].disabled, false);
  assert.equal(findAll(unchangedSide, (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
  assert.equal(findAll(unchangedSide, (node) => node.className.includes('image-complete-review-button'))[0].disabled, true);
});

test('editing carton class after completion invalidates and rechecks review without disturbing dimensions', async () => {
  let current = makeVerifiedSession(makeSession([cartonA]));
  const verificationCalls = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'PATCH') {
        current.cartons[0].class_name = JSON.parse(options.body).class_name;
        current.cartons[0].review_status = 'pending';
        return response(200, structuredClone(current));
      }
      assert.equal(options.method, 'POST');
      verificationCalls.push(url);
      assert.match(url, /carton-one\/verify$/);
      current.cartons[0].review_status = 'verified';
      return response(200, {});
    },
  });
  await settle();
  elements['carton-class-input'].value = 'Parcel';
  await elements['carton-class-input'].dispatch('input');
  assert.equal(findAll(elements['image-gallery'].children[0], (node) => node.className === 'image-review-state')[0].textContent, 'Changes not saved');
  await elements['carton-edit-form'].dispatch('submit');
  let card = elements['image-gallery'].children[0];
  assert.equal(findAll(card, (node) => node.className === 'image-review-state')[0].textContent, 'Needs review');
  assert.equal(current.cartons[0].dimensions.verification_status, 'verified');
  await findAll(card, (node) => node.className.includes('image-complete-review-button'))[0].click();
  assert.equal(verificationCalls.length, 1);
  assert.ok(verificationCalls[0].endsWith('/carton-one/verify'));
  card = elements['image-gallery'].children[0];
  assert.equal(findAll(card, (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
});

test('deleting a carton invalidates only its image and re-completes with stable IDs', async () => {
  const primarySecond = { ...cartonB, source_image_id: primaryImageId };
  let current = makeVerifiedSession(makeMultiSession([cartonA, primarySecond, secondCarton]));
  const verificationCalls = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'DELETE') {
        current.cartons = current.cartons.filter((carton) => carton.carton_id !== 'carton-one');
        current.cartons.filter((carton) => carton.source_image_id === primaryImageId).forEach((carton) => {
          carton.review_status = 'pending';
          carton.dimensions.verification_status = 'pending';
        });
        current.carton_count = current.cartons.length;
        current.images.find((image) => image.image_id === primaryImageId).carton_count = 1;
        return response(204, null);
      }
      assert.equal(options.method, 'POST');
      verificationCalls.push(url);
      const carton = current.cartons.find((item) => url.includes(encodeURIComponent(item.carton_id)));
      assert.ok(carton, 'verification request uses a backend carton ID');
      if (url.endsWith('/verify')) carton.review_status = 'verified';
      if (url.endsWith('/dimensions/verify')) carton.dimensions.verification_status = 'verified';
      return response(200, {});
    },
  });
  await settle();
  const front = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  await findAll(front, (node) => node.className.includes('carton-delete-button'))[0].click();
  const updatedFront = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  const side = elements['image-gallery'].children.find((card) => card.dataset.imageId === secondImageId);
  assert.equal(findAll(updatedFront, (node) => node.className === 'image-review-state')[0].textContent, 'Needs review');
  assert.equal(findAll(side, (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
  await findAll(updatedFront, (node) => node.className.includes('image-complete-review-button'))[0].click();
  assert.deepEqual(verificationCalls.map((url) => url.split('/cartons/')[1].split('/')[0]), ['carton-two', 'carton-two']);
  assert.equal(findAll(elements['image-gallery'].children.find((card) => card.dataset.imageId === secondImageId), (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
});

test('Add Carton on an image uses its image-scoped API and creates no box or confidence', async () => {
  let current = makeMultiSession();
  const calls = [];
  const manualId = 'manual-carton-id';
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'POST' && url.endsWith(`/images/${primaryImageId}/cartons`)) {
        current.cartons.push({ carton_id: manualId, source_image_id: primaryImageId, source: 'manual', class_name: 'Carton', confidence: null, bounding_box: null, review_status: 'pending', dimensions: null });
        current.carton_count = current.cartons.length;
        current.images[0].carton_count = current.cartons.filter((carton) => carton.source_image_id === primaryImageId).length;
        return response(201, structuredClone(current));
      }
      throw new Error(`Unexpected request ${options.method} ${url}`);
    },
  });
  await settle();
  const add = findAll(elements['image-gallery'].children[0], (node) => node.className.includes('image-add-carton-button'))[0];
  await add.click();
  const request = calls.find((call) => call.options.method === 'POST');
  assert.match(request.url, new RegExp(`/images/${primaryImageId}/cartons$`));
  assert.deepEqual(JSON.parse(request.options.body), { class_name: 'Carton' });
  assert.equal(current.cartons.at(-1).confidence, null);
  assert.equal(current.cartons.at(-1).bounding_box, null);
  const card = elements['image-gallery'].children.find((node) => node.dataset.imageId === primaryImageId);
  const forms = card.children.find((node) => node.className === 'image-carton-dimensions');
  assert.equal(findAll(forms, (node) => node.className.split(' ').includes('dimension-carton')).length, 2);
  assert.match(allText(card), /Manually added/);
  assert.match(allText(card), /no image location assigned/);
});

test('per-carton Delete uses the stable backend ID and refreshes the image count and numbering', async () => {
  let current = makeMultiSession([cartonA, { ...cartonB, source_image_id: primaryImageId }]);
  const calls = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      calls.push({ url, method: options.method });
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'DELETE') {
        assert.match(url, /carton-one$/);
        current.cartons = current.cartons.filter((carton) => carton.carton_id !== 'carton-one');
        current.carton_count = current.cartons.length;
        current.images[0].carton_count = current.cartons.length;
        return response(204, null);
      }
      throw new Error(`Unexpected request ${options.method} ${url}`);
    },
  });
  await settle();
  const firstCard = elements['image-gallery'].children.find((node) => node.dataset.imageId === primaryImageId);
  const deletion = findAll(firstCard, (node) => node.className.includes('carton-delete-button'))[0];
  await deletion.click();
  assert.equal(calls.filter((call) => call.method === 'DELETE').length, 1);
  assert.equal(elements['session-carton-count'].textContent, '1');
  const refreshedFirstCard = elements['image-gallery'].children.find((node) => node.dataset.imageId === primaryImageId);
  const refreshedForms = refreshedFirstCard.children.find((node) => node.className === 'image-carton-dimensions');
  assert.equal(findAll(refreshedForms, (node) => node.className.split(' ').includes('dimension-carton')).length, 1);
  const remainingMarker = findAll(refreshedFirstCard, (node) => node.attributes['data-carton-id'] === 'carton-two')[0];
  assert.ok(remainingMarker);
  assert.equal(remainingMarker.children[3].textContent, '1');
  assert.match(allText(refreshedForms), /Carton 1/);
});

test('HTTP 409 deletion failure keeps confirmed backend state and carton draft visible', async () => {
  const current = makeVerifiedSession(makeSession([cartonA]));
  current.status = 'confirmed';
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => options.method === 'GET'
      ? response(200, structuredClone(current))
      : response(409, { detail: 'Inventory was confirmed' }),
  });
  await settle();
  const card = elements['image-gallery'].children[0];
  const deletion = findAll(card, (node) => node.className.includes('carton-delete-button'))[0];
  await deletion.click();
  assert.equal(elements['session-carton-count'].textContent, '1');
  assert.equal(findAll(card.children.find((node) => node.className === 'image-carton-dimensions'), (node) => node.className.split(' ').includes('dimension-carton')).length, 1);
  assert.match(allText(elements['image-gallery']), /Inventory was confirmed/i);
  assert.equal(elements['session-status'].textContent, 'confirmed');
  assert.equal(elements['configure-loading-area'].hidden, false);
  assert.ok(elements.dialogCalls.some((call) => call.type === 'alert' && call.options.title === 'Inventory changed'));
});

test('saving dimensions on a confirmed inventory reopens it, requires review, then allows explicit reconfirmation', async () => {
  let current = makeReadySession('confirmed');
  current.revision = 7;
  current.confirmed_revision = 7;
  const requests = [];
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (url, options) => {
      requests.push({ url, options });
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'PATCH' && url.endsWith('/dimensions')) {
        Object.assign(current.cartons[0].dimensions, JSON.parse(options.body), { verification_status: 'pending' });
        current.status = 'draft'; current.confirmed_revision = null; current.revision += 1;
        return response(200, structuredClone(current.cartons[0]));
      }
      if (options.method === 'POST' && url.endsWith('/dimensions/verify')) {
        current.cartons[0].dimensions.verification_status = 'verified';
        current.revision += 1;
        return response(200, structuredClone(current.cartons[0]));
      }
      if (options.method === 'POST' && url.endsWith('/confirm')) {
        current.status = 'confirmed'; current.confirmed_revision = current.revision;
        return response(200, structuredClone(current));
      }
      throw new Error(`Unexpected request ${options.method} ${url}`);
    },
  });
  await settle();
  assert.equal(elements['configure-loading-area'].hidden, false);
  const form = findAll(elements['image-gallery'].children[0], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const lengthInput = findAll(form, (node) => node.className.includes('dimension-input'))[0];
  lengthInput.value = '31';
  await lengthInput.dispatch('input');
  await elements['save-all-dimensions'].click();

  assert.equal(elements['session-status'].textContent, 'draft');
  assert.equal(elements['configure-loading-area'].hidden, true);
  assert.equal(elements['confirm-inventory'].hidden, false);
  assert.equal(elements['confirm-inventory'].disabled, true);
  assert.equal(requests.filter(({ options }) => options.method === 'POST').length, 0, 'saving does not auto-verify or confirm');

  const complete = findAll(elements['image-gallery'].children[0], (node) => node.className.includes('image-complete-review-button'))[0];
  await complete.click();
  assert.equal(requests.filter(({ url }) => url.endsWith('/dimensions/verify')).length, 1);
  assert.equal(elements['confirm-inventory'].disabled, false);
  await elements['confirm-inventory'].click();
  assert.equal(current.status, 'confirmed');
  assert.equal(elements['session-status'].textContent, 'confirmed');
  assert.equal(elements['configure-loading-area'].hidden, false);
  assert.ok(requests.some(({ url }) => url.endsWith('/confirm')));
});

test('adding a carton to a confirmed inventory hides packing handoff and keeps other images verified', async () => {
  let current = makeVerifiedSession(makeMultiSession());
  current.status = 'confirmed'; current.revision = 3; current.confirmed_revision = 3;
  const manual = { carton_id: 'manual-confirmed', source_image_id: primaryImageId, source: 'manual', class_name: 'Carton', confidence: null, bounding_box: null, review_status: 'pending', dimensions: null };
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.match(url, new RegExp(`/images/${primaryImageId}/cartons$`));
      current.status = 'draft'; current.confirmed_revision = null; current.revision += 1;
      current.cartons.push(structuredClone(manual)); current.carton_count += 1;
      current.images.find((image) => image.image_id === primaryImageId).carton_count += 1;
      return response(201, structuredClone(current));
    },
  });
  await settle();
  assert.equal(elements['configure-loading-area'].hidden, false);
  const front = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  await findAll(front, (node) => node.className.includes('image-add-carton-button'))[0].click();
  assert.equal(elements['session-status'].textContent, 'draft');
  assert.equal(elements['configure-loading-area'].hidden, true);
  assert.equal(elements['confirm-inventory'].disabled, true);
  const updatedFront = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  const unchangedSide = elements['image-gallery'].children.find((card) => card.dataset.imageId === secondImageId);
  assert.equal(findAll(updatedFront, (node) => node.className === 'image-review-state')[0].textContent, 'Needs dimensions');
  assert.equal(findAll(unchangedSide, (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
});

test('deleting a carton from confirmed inventory reopens only its affected image', async () => {
  let current = makeVerifiedSession(makeMultiSession([cartonA, cartonB, secondCarton]));
  current.status = 'confirmed'; current.revision = 5; current.confirmed_revision = 5;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.equal(options.method, 'DELETE');
      current.status = 'draft'; current.confirmed_revision = null; current.revision += 1;
      current.cartons = current.cartons.filter((carton) => carton.carton_id !== cartonA.carton_id);
      current.carton_count = current.cartons.length;
      current.cartons.filter((carton) => carton.source_image_id === primaryImageId).forEach((carton) => {
        carton.review_status = 'pending'; carton.dimensions.verification_status = 'pending';
      });
      current.images.find((image) => image.image_id === primaryImageId).carton_count = 1;
      return response(204, null);
    },
  });
  await settle();
  const front = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  await findAll(front, (node) => node.className.includes('carton-delete-button'))[0].click();
  assert.equal(elements['session-status'].textContent, 'draft');
  assert.equal(elements['configure-loading-area'].hidden, true);
  const updatedFront = elements['image-gallery'].children.find((card) => card.dataset.imageId === primaryImageId);
  const unchangedSide = elements['image-gallery'].children.find((card) => card.dataset.imageId === secondImageId);
  assert.equal(findAll(updatedFront, (node) => node.className === 'image-review-state')[0].textContent, 'Needs review');
  assert.equal(findAll(unchangedSide, (node) => node.className === 'image-review-state')[0].textContent, 'Ready');
});

test('editing carton class on confirmed inventory reopens it and preserves verified dimensions', async () => {
  let current = makeVerifiedSession(makeSession([cartonA]));
  current.status = 'confirmed'; current.revision = 2; current.confirmed_revision = 2;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      const body = JSON.parse(options.body);
      current.cartons[0].class_name = body.class_name;
      current.cartons[0].review_status = 'pending';
      current.status = 'draft'; current.confirmed_revision = null; current.revision += 1;
      return response(200, structuredClone(current));
    },
  });
  await settle();
  assert.equal(elements['configure-loading-area'].hidden, false);
  elements['carton-class-input'].value = 'Reclassified carton';
  await elements['carton-class-input'].dispatch('input');
  await elements['carton-edit-form'].dispatch('submit');
  assert.equal(elements['session-status'].textContent, 'draft');
  assert.equal(elements['configure-loading-area'].hidden, true);
  assert.equal(current.cartons[0].review_status, 'pending');
  assert.equal(current.cartons[0].dimensions.verification_status, 'verified');
  assert.equal(findAll(elements['image-gallery'].children[0], (node) => node.className === 'image-review-state')[0].textContent, 'Needs review');
});

test('successful mutation with failed follow-up refresh hides stale handoff and reports both outcomes', async () => {
  let current = makeReadySession('confirmed');
  current.revision = 8; current.confirmed_revision = 8;
  let gets = 0;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => {
      if (options.method === 'GET') {
        gets += 1;
        return gets === 1 ? response(200, structuredClone(current)) : response(503, { detail: 'temporarily unavailable' });
      }
      current.status = 'draft'; current.confirmed_revision = null; current.revision += 1;
      current.cartons[0].class_name = 'Changed carton';
      current.cartons[0].review_status = 'pending';
      return response(200, structuredClone(current));
    },
  });
  await settle();
  elements['carton-class-input'].value = 'Changed carton';
  await elements['carton-class-input'].dispatch('input');
  await elements['carton-edit-form'].dispatch('submit');
  assert.equal(elements['session-status'].textContent, 'draft');
  assert.equal(elements['configure-loading-area'].hidden, true);
  assert.match(elements['carton-edit-feedback'].textContent, /backend accepted the change, but refresh failed/i);
  assert.equal(elements['inventory-content'].hidden, false);
});

test('failed confirmed-inventory dimension mutation keeps confirmed state and unsaved values', async () => {
  const current = makeReadySession('confirmed');
  current.revision = 4; current.confirmed_revision = 4;
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: withImage,
    fetchImpl: async (_url, options) => options.method === 'GET'
      ? response(200, structuredClone(current))
      : response(409, { detail: 'Inventory changed; refresh and retry.' }),
  });
  await settle();
  const form = findAll(elements['image-gallery'].children[0], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  const lengthInput = findAll(form, (node) => node.className.includes('dimension-input'))[0];
  lengthInput.value = '29';
  await lengthInput.dispatch('input');
  await elements['save-all-dimensions'].click();

  assert.equal(elements['session-status'].textContent, 'confirmed');
  assert.equal(elements['configure-loading-area'].hidden, true, 'local unsaved edits block the handoff');
  assert.equal(elements['confirm-inventory'].hidden, true);
  assert.equal(elements['dimensions-feedback'].dataset.state, 'error');
  const refreshedForm = findAll(elements['image-gallery'].children[0], (node) => node.className.split(' ').includes('dimension-carton'))[0];
  assert.equal(findAll(refreshedForm, (node) => node.className.includes('dimension-input'))[0].value, '29');
  assert.ok(elements.dialogCalls.some((call) => call.type === 'alert' && /Dimensions were not saved/.test(call.options.title)));
});

test('each image carton-list scroll position survives adding and deleting cartons', async () => {
  let current = makeMultiSession();
  const manualId = 'manual-added-to-front';
  const manual = { carton_id: manualId, source_image_id: primaryImageId, source: 'manual', class_name: 'Carton', confidence: null, bounding_box: null, review_status: 'pending', dimensions: null };
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: multiImageStore,
    fetchImpl: async (url, options) => {
      if (options.method === 'GET') return response(200, structuredClone(current));
      if (options.method === 'POST') {
        current = makeMultiSession([cartonA, manual, secondCarton]);
        return response(201, structuredClone(current));
      }
      if (options.method === 'DELETE') {
        current = makeMultiSession([manual, secondCarton]);
        return response(204, null);
      }
      throw new Error(`Unexpected ${options.method} ${url}`);
    },
  });
  await settle();
  const formFor = (imageId) => {
    const card = elements['image-gallery'].children.find((item) => item.dataset.imageId === imageId);
    return card.children.find((item) => item.className === 'image-carton-dimensions');
  };
  formFor(primaryImageId).scrollTop = 118;
  formFor(secondImageId).scrollTop = 64;
  const frontCard = elements['image-gallery'].children.find((item) => item.dataset.imageId === primaryImageId);
  await findAll(frontCard, (node) => node.className.includes('image-add-carton-button'))[0].click();
  assert.equal(formFor(primaryImageId).scrollTop, 118);
  assert.equal(formFor(secondImageId).scrollTop, 64);
  const deleteFirst = findAll(frontCard, (node) => node.className.includes('carton-delete-button'))[0];
  await deleteFirst.click();
  assert.equal(formFor(primaryImageId).scrollTop, 118);
  assert.equal(formFor(secondImageId).scrollTop, 64);
});

test('image deletion asks before cascade and clears IndexedDB only after backend success', async () => {
  let current = makeMultiSession([cartonA, { ...cartonB, source_image_id: primaryImageId }]);
  const calls = [];
  const deletedLocally = [];
  const store = {
    async get(_id, imageId) { return { blob: new Blob([imageId]), name: imageId }; },
    async delete(_id, imageId) { deletedLocally.push(imageId); return true; },
  };
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: store,
    confirm: true,
    fetchImpl: async (url, options) => {
      calls.push({ url, method: options.method });
      if (options.method === 'GET') return response(200, structuredClone(current));
      assert.match(url, /delete_cartons=true/);
      current = makeMultiSession([secondCarton]);
      current.primary_image_id = secondImageId;
      current.image_width = 800;
      current.image_height = 600;
      return response(200, { deleted_image_id: primaryImageId, deleted_carton_ids: ['carton-one'], inventory: structuredClone(current) });
    },
  });
  await settle();
  const firstCard = elements['image-gallery'].children[0];
  const deleteButton = findAll(firstCard, (node) => node.className === 'image-delete-button')[0];
  await deleteButton.click();
  const confirmation = elements.dialogCalls.find((call) => call.type === 'confirm');
  assert.equal(confirmation.options.title, 'Delete this image?');
  assert.match(confirmation.options.message, /2 associated cartons/);
  assert.equal(Array.from(confirmation.options.details).join(','), 'front.jpg');
  assert.doesNotMatch(JSON.stringify(confirmation.options), /[0-9a-f]{8}-[0-9a-f-]{27,}|delete_cartons=true/i);
  const deleteCalls = calls.filter((call) => call.method === 'DELETE');
  assert.equal(deleteCalls.length, 1);
  assert.match(deleteCalls[0].url, /delete_cartons=true/);
  assert.deepEqual(deletedLocally, [primaryImageId]);
  assert.equal(elements['session-image-count'].textContent, '1');
  assert.equal(elements['session-carton-count'].textContent, '1');
  assert.equal(elements['image-gallery'].children.length, 1);
});

test('cancelling cascade or backend deletion failure never removes the local image', async () => {
  const deletedLocally = [];
  const store = {
    async get() { return { blob: imageBlob, name: 'cargo.jpg' }; },
    async delete(_id, imageId) { deletedLocally.push(imageId); return true; },
  };
  let elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: store,
    confirm: false,
    fetchImpl: async (_url, options) => options.method === 'GET'
      ? response(200, makeSession())
      : response(409, { detail: { message: 'Has cartons.', carton_ids: ['carton-one'] } }),
  });
  await settle();
  let button = findAll(elements['image-gallery'], (node) => node.className === 'image-delete-button')[0];
  await button.click();
  assert.deepEqual(deletedLocally, []);

  elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    imageStore: store,
    confirm: true,
    fetchImpl: async (_url, options) => options.method === 'GET' ? response(200, makeSession()) : response(503, { detail: 'Service unavailable.' }),
  });
  await settle();
  button = findAll(elements['image-gallery'], (node) => node.className === 'image-delete-button')[0];
  await button.click();
  assert.deepEqual(deletedLocally, []);
});

test('lightbox opens, closes from outside click and Escape, preserving its source image', async () => {
  const elements = inventoryHarness({
    search: `?inventory_id=${validId}`,
    fetchImpl: async () => response(200, makeMultiSession()),
    imageStore: multiImageStore,
  });
  await settle();
  const expand = findAll(elements['image-gallery'].children[0], (node) => node.className === 'image-expand-button')[0];
  await expand.click();
  assert.equal(elements['image-lightbox'].hidden, false);
  assert.equal(elements['lightbox-image'].src, 'blob:inventory');
  elements.testWindow.listeners.keydown[0]({ key: 'Escape' });
  assert.equal(elements['image-lightbox'].hidden, true);
  await expand.click();
  await elements['image-lightbox'].dispatch('click');
  assert.equal(elements['image-lightbox'].hidden, true);
});

test('gallery CSS defines three, two, and one column breakpoints', () => {
  const css = fs.readFileSync(path.join(__dirname, '../css/inventory.css'), 'utf8');
  assert.match(css, /\.image-gallery\s*\{[^}]*repeat\(3,/s);
  assert.match(css, /@media\s*\(max-width:\s*1199\.98px\)[\s\S]*?\.image-gallery\s*\{[^}]*repeat\(2,/);
  assert.match(css, /@media\s*\(max-width:\s*575\.98px\)[\s\S]*?\.image-gallery\s*\{[^}]*1fr/);
});

test('only long carton forms scroll internally while gallery and page use natural document scrolling', async () => {
  const elements = inventoryHarness({ search: `?inventory_id=${validId}`, fetchImpl: async () => response(200, makeSession()), imageStore: withImage });
  await settle();
  const gallery = elements['image-gallery'];
  const card = gallery.children[0];
  const header = card.children[0];
  const visual = card.children[1];
  const forms = card.children.find((child) => child.className === 'image-carton-dimensions');
  assert.equal(header.className, 'source-image-heading');
  assert.equal(visual.className, 'source-image-visual');
  assert.equal(forms.attributes.role, 'region');
  assert.equal(forms.attributes.tabindex, '0');

  const css = fs.readFileSync(path.join(__dirname, '../css/inventory.css'), 'utf8');
  const script = fs.readFileSync(path.join(__dirname, '../js/inventory.js'), 'utf8');
  const galleryRules = [...css.matchAll(/\.image-gallery\s*\{([^}]*)\}/g)].map((match) => match[1]);
  const finalGalleryRule = galleryRules.at(-1) || '';
  const formRules = [...css.matchAll(/\.image-carton-dimensions\s*\{([^}]*)\}/g)].map((match) => match[1]);
  const scrollableFormRule = formRules.find((rule) => /overflow-y:\s*auto/.test(rule)) || '';
  assert.match(scrollableFormRule, /max-height:/);
  assert.match(scrollableFormRule, /overflow-y:\s*auto/);
  assert.doesNotMatch(finalGalleryRule, /max-height|overflow-y|overscroll-behavior/);
  assert.ok(formRules.every((rule) => !/(^|[;\s])height\s*:/.test(rule)));
  assert.match(css, /\.source-image-card \{[^}]*overflow:\s*clip/);
  assert.doesNotMatch(css, /\.source-image-card\s*\{[^}]*overflow:\s*hidden/);
  assert.match(css, /\.source-image-card \{[^}]*max-height:/s);
  assert.match(css, /\.source-image-heading, \.source-image-visual \{ flex:\s*0\s+0\s+auto;/);
  assert.match(css, /\.inventory-header \{[^}]*position:\s*sticky/);
  assert.doesNotMatch(css, /\.inventory-summary-card \{[^}]*position:\s*sticky|\.inventory-summary-card \{[^}]*top:/);
  assert.match(css, /\.inventory-main \{[^}]*overflow-x:\s*clip/);
  assert.doesNotMatch(script, /addEventListener\s*\(\s*['"](?:wheel|scroll)['"]/);
});

test('inventory dark theme styles primary, outlined, disabled, input, icon, scrollbar and focus states', async () => {
  const elements = inventoryHarness({ search: `?inventory_id=${validId}`, fetchImpl: async () => response(200, makeSession()), imageStore: withImage });
  await settle();
  await elements['theme-toggle'].click();
  assert.equal(elements.testDocumentElement.dataset.theme, 'dark');
  const css = fs.readFileSync(path.join(__dirname, '../css/inventory.css'), 'utf8');
  const sharedCss = fs.readFileSync(path.join(__dirname, '../css/styles.css'), 'utf8');
  assert.match(sharedCss, /\[data-theme="dark"\]\s*\{[^}]*--text:/s);
  assert.match(css, /\[data-theme="dark"\] \.inventory-page \.btn-primary\s*\{[^}]*--bs-btn-color:/s);
  assert.match(css, /\[data-theme="dark"\] \.inventory-page \.btn-outline-secondary,[\s\S]*?\.btn-outline-primary\s*\{[^}]*--bs-btn-disabled-color:/);
  assert.match(css, /\[data-theme="dark"\] \.inventory-page \.btn:disabled \{ opacity:/);
  assert.match(css, /\.dimension-input::placeholder, \.inventory-page \.review-input::placeholder/);
  assert.match(css, /\.dimension-input:disabled, \.inventory-page \.review-input:disabled/);
  assert.match(css, /\.image-delete-button:focus-visible, \.image-expand-button:focus-visible, \.lightbox-close:focus-visible/);
  assert.match(css, /\.image-carton-dimensions \{ scrollbar-color:/);
  assert.match(css, /:focus-visible \{ outline: 3px solid var\(--blue-strong\)/);
});
