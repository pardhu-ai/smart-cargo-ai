const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const script = fs.readFileSync(path.join(__dirname, '../js/analysis.js'), 'utf8');

class FakeElement {
  constructor(id = '') {
    this.id = id;
    this.children = [];
    this.listeners = {};
    this.dataset = {};
    this.attributes = {};
    this.className = '';
    this.style = {};
    this.clickCount = 0;
    this.classList = { add() {}, remove() {} };
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.files = [];
    this.textContent = '';
  }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  async dispatch(name, event = {}) {
    for (const callback of this.listeners[name] || []) {
      await callback({ preventDefault() {}, stopPropagation() {}, target: this, ...event });
    }
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  click() { this.clickCount += 1; return this.dispatch('click'); }
  contains() { return false; }
  appendChild(child) { this.append(child); return child; }
  remove() { this.removed = true; }
}

function makeResponse(status, payload) {
  return { ok: status >= 200 && status < 300, status, async json() { return payload; } };
}

function harness(fetchImpl, imageStore = { async save() {} }) {
  const ids = [
    'theme-toggle', 'cargo-image-input', 'drop-zone', 'browse-files', 'selected-images',
    'upload-status', 'analyze-cargo', 'inventory-create-panel', 'create-inventory', 'inventory-feedback',
  ];
  const elements = Object.fromEntries(ids.map((id) => [id, new FakeElement(id)]));
  const document = {
    documentElement: { dataset: {} },
    getElementById(id) { return elements[id]; },
    createElement(tag) { const element = new FakeElement(); element.tagName = tag; return element; },
    createElementNS(_namespace, tag) { const element = new FakeElement(); element.tagName = tag; return element; },
  };
  const testWindow = { addEventListener() {}, SmartCargoImageStore: imageStore, location: { href: '' } };
  const context = {
    document,
    localStorage: { getItem() { return 'light'; }, setItem() {} },
    URL: { createObjectURL(file) { return `blob:${file.name}`; }, revokeObjectURL() {} },
    Image: class {
      naturalWidth = 100;
      naturalHeight = 80;
      set src(value) { if (value) queueMicrotask(() => this.onload?.()); }
    },
    FormData: class { append(name, value, filename) { this.file = { name, value, filename }; } },
    fetch: fetchImpl,
    window: testWindow,
    console,
    setTimeout,
    clearTimeout,
  };
  vm.runInNewContext(script, context);
  elements.testWindow = testWindow;
  return elements;
}

function allText(element) {
  return [element.textContent || '', ...(element.children || []).map(allText)].join(' ');
}

const inventoryId = '6c7475fc-d8c2-488f-98d6-b1f017db3f24';
const imageIds = [
  '18d05721-45dd-4dc2-a6ad-9df93ce11d20',
  'e8c6e3fb-36a5-44dd-b06c-765267e78a12',
];
const cartonIds = [
  '82c10a64-1a30-47b2-9866-5a98c2d929c2',
  '21489f8a-b511-45f8-9455-f12a83258710',
];
const file1 = { name: 'cargo-one.png', size: 200, type: 'image/png', lastModified: 1 };
const file2 = { name: 'cargo-two.jpg', size: 300, type: 'image/jpeg', lastModified: 2 };

function detection(className = 'Carton', x1 = 1) {
  return { class_name: className, confidence: 0.94, bounding_box: { x1, y1: 2, x2: x1 + 49, y2: 60 } };
}
function yoloResult(className = 'Carton', x1 = 1) {
  const detections = [detection(className, x1)];
  return { model_name: 'yolo26n', image_width: 100, image_height: 80, total_carton_detections: detections.length, inference_time_ms: 8, detections };
}
function combined(result = yoloResult(), workflowStatus = 'partial_success') {
  return {
    workflow_status: workflowStatus,
    yolo_detection: { status: 'success', result },
    groq_analysis: { status: 'success', result: {
      carton_count_estimate: { value: 77 },
      observations: { packaging_condition: 'No visible damage.', uncertainties: ['Some edges are unclear.'] },
    } },
  };
}
function batchResponse(files = [file1, file2]) {
  const images = files.map((file, index) => ({
    image_id: imageIds[index], original_filename: file.name, image_width: 100, image_height: 80,
    model_name: 'yolo26n', carton_count: 1,
  }));
  const cartons = files.map((_file, index) => ({
    carton_id: cartonIds[index], source_image_id: imageIds[index], source: 'yolo',
    original_detection: detection('Carton', 1),
  }));
  return { inventory_id: inventoryId, image_count: files.length, primary_image_id: imageIds[0], status: 'draft', carton_count: cartons.length, images, cartons };
}

async function addAndAnalyze(elements, files = [file1, file2], responseFor = (_file, index) => combined(yoloResult(`Carton ${index + 1}`))) {
  elements['cargo-image-input'].files = files;
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  assert.equal(elements['selected-images'].children.length, files.length);
  const calls = [];
  // The fetch implementation is supplied when the harness is created; this helper is for assertions only.
  return calls;
}

test('selecting multiple files creates separate preview cards and independent analysis requests', async () => {
  const calls = [];
  const responses = [combined(yoloResult()), combined(yoloResult())];
  const elements = harness(async (url, options) => {
    calls.push({ url, options });
    return makeResponse(200, responses.shift());
  });
  elements['cargo-image-input'].files = [file1, file2];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  assert.equal(elements['selected-images'].children.length, 2);
  assert.equal(elements['analyze-cargo'].disabled, false);
  await elements['analyze-cargo'].click();
  assert.equal(calls.length, 2);
  assert.ok(calls.every((call) => call.url.endsWith('/analysis/combined')));
  assert.ok(calls.every((call) => call.options.method === 'POST'));
  assert.ok(calls.every((call) => call.options.body.file.name === 'file'));
  assert.equal(calls[0].options.body.file.value, file1);
  assert.equal(calls[1].options.body.file.value, file2);
  assert.equal(elements['inventory-create-panel'].hidden, false);
  assert.match(allText(elements['selected-images']), /1 carton detected/);
  assert.doesNotMatch(allText(elements['selected-images']), /confidence|inference|unverified|77|Carton 1:/i);
  assert.equal(elements['selected-images'].children.length, 2);
  assert.equal(elements['selected-images'].children.length, 2);
});

test('Add Images stays available after selection and subsequent selections append without losing results', async () => {
  const calls = [];
  const elements = harness(async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith('/analysis/combined')) {
      const file = options.body.file.value;
      return makeResponse(200, combined(yoloResult(file === file1 ? 'First image carton' : 'Second image carton')));
    }
    return makeResponse(201, batchResponse([file1, file2]));
  });
  assert.match(fs.readFileSync(path.join(__dirname, '../analysis.html'), 'utf8'), /id="cargo-image-input"[^>]*multiple/);
  assert.match(fs.readFileSync(path.join(__dirname, '../analysis.html'), 'utf8'), /<button id="browse-files"[^>]*>Add Images<\/button>/);

  elements['cargo-image-input'].files = [file1];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  await elements['analyze-cargo'].click();
  assert.match(allText(elements['selected-images']), /1 carton detected/);

  elements['cargo-image-input'].files = [file2];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  assert.equal(elements['selected-images'].children.length, 2);
  assert.match(allText(elements['selected-images']), /cargo-one\.png/);
  await elements['analyze-cargo'].click();
  assert.match(allText(elements['selected-images']), /cargo-two\.jpg/);
  await elements['create-inventory'].click();

  const body = JSON.parse(calls.find((call) => call.url.endsWith('/inventory/sessions/batch')).options.body);
  assert.deepEqual(body.images.map((image) => image.original_filename), [file1.name, file2.name]);
});

test('drag-and-drop adds files and upload cards show a compact preview and YOLO count', async () => {
  const elements = harness(async () => makeResponse(200, combined({
    ...yoloResult(),
    detections: [detection('Carton', 1), detection('Carton', 20)],
    total_carton_detections: 2,
  })));
  await elements['drop-zone'].dispatch('drop', { dataTransfer: { files: [file1] } });
  await new Promise(setImmediate);
  assert.equal(elements['selected-images'].children.length, 1);
  await elements['analyze-cargo'].click();
  const card = elements['selected-images'].children[0];
  const image = card.children.find((child) => child.tagName === 'img');
  assert.equal(image.src, `blob:${file1.name}`);
  assert.match(allText(card), /2 cartons detected/);
  assert.doesNotMatch(allText(card), /confidence|inference|YOLO-detected|Carton 1:/i);
});

test('clicking the upload rectangle and Add Images each open the file picker once', async () => {
  const elements = harness(async () => makeResponse(200, combined()));
  await elements['drop-zone'].click();
  assert.equal(elements['cargo-image-input'].clickCount, 1);
  await elements['drop-zone'].dispatch('click', { target: { closest: () => ({ tagName: 'BUTTON' }) } });
  assert.equal(elements['cargo-image-input'].clickCount, 1);
  await elements['browse-files'].click();
  assert.equal(elements['cargo-image-input'].clickCount, 2);
  await elements['drop-zone'].dispatch('keydown', { key: 'Enter' });
  assert.equal(elements['cargo-image-input'].clickCount, 3);
});

test('analysis image gallery has desktop, tablet and mobile columns with bounded scrolling', () => {
  const css = fs.readFileSync(path.join(__dirname, '../css/analysis.css'), 'utf8');
  assert.match(css, /\.selected-images\s*\{[^}]*repeat\(3, minmax\(0, 1fr\)\)[^}]*max-height:[^}]*overflow-y: auto/s);
  assert.match(css, /@media \(max-width: 767\.98px\)[\s\S]*?\.selected-images \{ grid-template-columns: repeat\(2/);
  assert.match(css, /@media \(max-width: 575\.98px\)[\s\S]*?\.selected-images \{ grid-template-columns: 1fr/);
});

test('batch creation submits successful YOLO results only and saves originals using returned image IDs', async () => {
  const calls = [];
  const saved = [];
  const files = [file1, file2];
  const elements = harness(async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith('/analysis/combined')) return makeResponse(200, combined(yoloResult()));
    return makeResponse(201, batchResponse(files));
  }, { async save(id, imageId, blob) { saved.push({ id, imageId, blob }); } });
  elements['cargo-image-input'].files = files;
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  await elements['analyze-cargo'].click();
  await elements['create-inventory'].click();

  const batch = calls.find((call) => call.url.endsWith('/inventory/sessions/batch'));
  assert.ok(batch);
  assert.equal(batch.options.method, 'POST');
  assert.equal(batch.options.headers['Content-Type'], 'application/json');
  const request = JSON.parse(batch.options.body);
  assert.deepEqual(request.images, files.map((file) => ({ original_filename: file.name, source_detection: yoloResult() })));
  assert.equal(JSON.stringify(request).includes('carton_count_estimate'), false);
  assert.deepEqual(saved, [
    { id: inventoryId, imageId: imageIds[0], blob: file1 },
    { id: inventoryId, imageId: imageIds[1], blob: file2 },
  ]);
  assert.equal(elements.testWindow.location.href, `inventory.html?inventory_id=${inventoryId}`);
  assert.match(allText(elements['inventory-feedback']), new RegExp(imageIds[0]));
  assert.match(allText(elements['inventory-feedback']), new RegExp(cartonIds[0]));
});

test('failed image is excluded from batch while successful image remains available', async () => {
  const calls = [];
  const elements = harness(async (url, options) => {
    calls.push({ url, options });
    if (options.method === 'POST' && url.endsWith('/analysis/combined')) {
      if (options.body.file.value === file1) return makeResponse(200, combined(yoloResult()));
      return makeResponse(200, { workflow_status: 'partial_success', yolo_detection: { status: 'failed', error: { message: 'Detection unavailable' } }, groq_analysis: { status: 'success', result: { carton_count_estimate: { value: 12 } } } });
    }
    return makeResponse(201, batchResponse([file1]));
  });
  elements['cargo-image-input'].files = [file1, file2];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  await elements['analyze-cargo'].click();
  assert.equal(elements['inventory-create-panel'].hidden, false);
  assert.match(allText(elements['selected-images']), /YOLO failed/);
  await elements['create-inventory'].click();
  const request = JSON.parse(calls.find((call) => call.url.endsWith('/sessions/batch')).options.body);
  assert.deepEqual(request.images.map((image) => image.original_filename), [file1.name]);
});

test('retrying a failed image preserves the successful image and batches both after recovery', async () => {
  const callsByFile = new Map();
  const calls = [];
  const elements = harness(async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith('/analysis/combined')) {
      const file = options.body.file.value;
      const count = (callsByFile.get(file) || 0) + 1;
      callsByFile.set(file, count);
      if (file === file2 && count === 1) {
        return makeResponse(503, { detail: 'unavailable' });
      }
      return makeResponse(200, combined(yoloResult(file === file1 ? 'First carton' : 'Recovered carton')));
    }
    return makeResponse(201, batchResponse([file1, file2]));
  });
  elements['cargo-image-input'].files = [file1, file2];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  await elements['analyze-cargo'].click();
  const failedCard = elements['selected-images'].children.find((card) => card.className.includes('failed'));
  assert.ok(failedCard);
  assert.match(allText(elements['selected-images']), /cargo-one\.png/);
  const retry = failedCard.children.find((child) => child.className === 'image-job-footer').children
    .find((child) => child.className.includes('image-retry-button'));
  await retry.click();
  assert.match(allText(elements['selected-images']), /cargo-one\.png/);
  assert.match(allText(elements['selected-images']), /cargo-two\.jpg/);
  await elements['create-inventory'].click();
  const request = JSON.parse(calls.find((call) => call.url.endsWith('/inventory/sessions/batch')).options.body);
  assert.deepEqual(request.images.map((image) => image.original_filename), [file1.name, file2.name]);
  assert.equal(callsByFile.get(file1), 1);
  assert.equal(callsByFile.get(file2), 2);
});

test('invalid and duplicate files are rejected without losing already selected images', async () => {
  const elements = harness(async () => makeResponse(200, combined()));
  const oversized = { name: 'large.png', size: 10 * 1024 * 1024 + 1, type: 'image/png' };
  const unsupported = { name: 'notes.txt', size: 30, type: 'text/plain' };
  elements['cargo-image-input'].files = [file1, file1, oversized, unsupported];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  assert.equal(elements['selected-images'].children.length, 1);
  assert.match(elements['upload-status'].textContent, /already selected/i);
  assert.match(elements['upload-status'].textContent, /10 MiB/i);
  assert.match(elements['upload-status'].textContent, /unsupported file type/i);
});

test('image removal works before processing and retries are limited to failed images', async () => {
  let callCount = 0;
  const elements = harness(async () => {
    callCount += 1;
    return callCount === 1
      ? makeResponse(503, { detail: 'unavailable' })
      : makeResponse(200, combined());
  });
  elements['cargo-image-input'].files = [file1, file2];
  await elements['cargo-image-input'].dispatch('change');
  await new Promise(setImmediate);
  const firstCard = elements['selected-images'].children[0];
  const remove = firstCard.children.find((child) => child.className === 'image-job-footer').children
    .find((child) => child.className === 'image-job-actions').children[0];
  await remove.click();
  assert.equal(elements['selected-images'].children.length, 1);
  await elements['analyze-cargo'].click();
  assert.equal(callCount, 1);
  assert.match(allText(elements['selected-images']), /YOLO failed/);
});

test('duplicate inventory clicks submit only one batch request', async () => {
  let finishBatch;
  let batchCalls = 0;
  const elements = harness(async (url) => {
    if (url.endsWith('/analysis/combined')) return makeResponse(200, combined());
    batchCalls += 1;
    return new Promise((resolve) => { finishBatch = resolve; });
  });
  await addAndAnalyze(elements, [file1]);
  await elements['analyze-cargo'].click();
  const first = elements['create-inventory'].click();
  const second = elements['create-inventory'].click();
  await new Promise(setImmediate);
  assert.equal(batchCalls, 1);
  finishBatch(makeResponse(201, batchResponse([file1])));
  await Promise.all([first, second]);
  assert.equal(elements.testWindow.location.href, `inventory.html?inventory_id=${inventoryId}`);
});

test('batch errors remain visible and can be retried without changing files', async () => {
  let batches = 0;
  const elements = harness(async (url) => {
    if (url.endsWith('/analysis/combined')) return makeResponse(200, combined());
    batches += 1;
    return batches === 1 ? makeResponse(422, { detail: 'Invalid detection data' }) : makeResponse(201, batchResponse([file1]));
  });
  await addAndAnalyze(elements, [file1]);
  await elements['analyze-cargo'].click();
  await elements['create-inventory'].click();
  assert.match(allText(elements['inventory-feedback']), /request was not valid/i);
  assert.equal(elements['create-inventory'].disabled, false);
  await elements['create-inventory'].click();
  assert.equal(batches, 2);
});

test('IndexedDB failures keep the session visible and prevent navigation until image saves succeed', async () => {
  let fail = true;
  const elements = harness(async (url) => url.endsWith('/analysis/combined')
    ? makeResponse(200, combined())
    : makeResponse(201, batchResponse([file1])), {
    async save() { if (fail) throw new Error('storage details stay private'); },
    async get() { return null; },
  });
  await addAndAnalyze(elements, [file1]);
  await elements['analyze-cargo'].click();
  await elements['create-inventory'].click();
  assert.match(allText(elements['inventory-feedback']), /could not be stored/i);
  assert.equal(elements.testWindow.location.href, '');
  assert.equal(elements['create-inventory'].disabled, false);
  fail = false;
  await elements['create-inventory'].click();
  assert.equal(elements.testWindow.location.href, `inventory.html?inventory_id=${inventoryId}`);
});

test('malformed batch mapping locks repeat submission and reports that the session may already exist', async () => {
  let batches = 0;
  const elements = harness(async (url) => {
    if (url.endsWith('/analysis/combined')) return makeResponse(200, combined());
    batches += 1;
    return makeResponse(201, { ...batchResponse([file1]), images: [] });
  });
  await addAndAnalyze(elements, [file1]);
  await elements['analyze-cargo'].click();
  await elements['create-inventory'].click();
  assert.match(elements['inventory-feedback'].textContent, /Do not submit again/i);
  assert.equal(elements['create-inventory'].disabled, true);
  await elements['create-inventory'].click();
  assert.equal(batches, 1);
});
