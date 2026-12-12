const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const frontend = path.join(__dirname, '..');
const homepage = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8');
const authPage = fs.readFileSync(path.join(frontend, 'auth.html'), 'utf8');

test('homepage Get Started opens cargo analysis directly', () => {
  const action = homepage.match(/<a\b[^>]*\bid="get-started"[^>]*>([\s\S]*?)<\/a>/);
  assert.ok(action, 'homepage Get Started action exists');
  assert.match(action[0], /href="analysis\.html"/);
  assert.doesNotMatch(action[0], /href="auth\.html"/);
});

test('account navigation remains available and points to the unavailable auth page', () => {
  assert.match(homepage, /<a class="nav-link" href="auth\.html">Login<\/a>/);
  assert.match(authPage, /Sign in and registration are unavailable until the backend is connected\./i);
  assert.match(authPage, />Sign In<\/button>/);
  assert.match(authPage, />Sign Up<\/button>/);
});
