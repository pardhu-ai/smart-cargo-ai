const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class FakeElement {
  constructor(tagName, documentRef) {
    this.tagName = tagName;
    this.documentRef = documentRef;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.dataset = {};
    this.hidden = false;
    this.textContent = '';
    this.className = '';
    this.open = false;
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; delete this.dataset[name.replace(/^data-/, '').replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())]; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  focus() { this.documentRef.activeElement = this; this.focused = true; }
  async click() { for (const handler of this.listeners.click || []) await handler({ target: this, preventDefault() {} }); }
  async dispatch(type, event = {}) {
    const actual = { target: this, preventDefault() { this.defaultPrevented = true; }, ...event };
    for (const handler of this.listeners[type] || []) await handler(actual);
    return actual;
  }
}

function dialogHarness() {
  const document = {
    activeElement: null,
    body: null,
    createElement(tag) { return new FakeElement(tag, document); },
  };
  document.body = new FakeElement('body', document);
  const window = {
    setTimeout,
    requestAnimationFrame(callback) { callback(); },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/dialog.js'), 'utf8'), { document, window });
  return { document, window, opener: new FakeElement('button', document) };
}

test('shared dialog renders API-provided strings as text and cancel resolves false', async () => {
  const { document, window, opener } = dialogHarness();
  document.activeElement = opener;
  const pending = window.SmartCargoDialog.confirm({
    title: 'Delete this image?',
    message: '<img src=x onerror=alert(1)>',
    details: ['cargo.jpg · 2 cartons'],
    tone: 'danger',
    confirmLabel: 'Delete Image',
  });
  const dialog = document.body.children[0];
  assert.equal(dialog.open, true);
  assert.equal(dialog._parts.title.textContent, 'Delete this image?');
  assert.equal(dialog._parts.message.textContent, '<img src=x onerror=alert(1)>');
  assert.equal(dialog._parts.details.children[0].textContent, 'cargo.jpg · 2 cartons');
  assert.equal(dialog._parts.confirm.dataset.danger, 'true');
  await dialog._parts.cancel.click();
  assert.equal(await pending, false);
  assert.equal(dialog.open, false);
  assert.equal(document.activeElement, opener);
});

test('dialog confirmation resolves true only from the explicit confirm control', async () => {
  const { document, window } = dialogHarness();
  const pending = window.SmartCargoDialog.confirm({ title: 'Delete?', message: 'Cannot undo.' });
  await document.body.children[0]._parts.confirm.click();
  assert.equal(await pending, true);
});

test('Escape and outside-click dismissal cancel destructive confirmation', async () => {
  for (const dismissal of ['cancel', 'outside']) {
    const { document, window } = dialogHarness();
    const pending = window.SmartCargoDialog.confirm({ title: 'Delete?', message: 'Cannot undo.' });
    const dialog = document.body.children[0];
    if (dismissal === 'cancel') await dialog.dispatch('cancel');
    else await dialog.dispatch('click', { target: dialog });
    assert.equal(await pending, false, `${dismissal} must not approve deletion`);
  }
});

test('alert dialog has no destructive cancel action and native dialogs are absent from app workflows', () => {
  const { document, window } = dialogHarness();
  const pending = window.SmartCargoDialog.alert({ title: 'Saved', message: 'Done.' });
  const dialog = document.body.children[0];
  assert.equal(dialog._parts.cancel.hidden, true);
  assert.equal(dialog._parts.confirm.textContent, 'Close');
  dialog._parts.confirm.click();
  return pending.then((result) => {
    assert.equal(result, true);
    for (const scriptPath of ['analysis.js', 'inventory.js']) {
      const script = fs.readFileSync(path.join(__dirname, '../js', scriptPath), 'utf8');
      assert.doesNotMatch(script, /window\.(?:alert|confirm|prompt)\s*\(/);
      assert.doesNotMatch(script, /(?<![\w$.])(?:alert|confirm|prompt)\s*\(/);
    }
  });
});

