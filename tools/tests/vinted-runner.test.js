/* Test of tools/vinted-runner.js with NO Vinted and NO network: a fake browser, made-up items.
   Run: node tools/tests/vinted-runner.test.js
   Checks Doug's rules: Like New -> Very good, whole-dollar prices, SKU at the end of the title, random gaps (never fixed). */
'use strict';
var fs = require('fs'), path = require('path'), assert = require('assert');
var src = fs.readFileSync(path.join(__dirname, '..', 'vinted-runner.js'), 'utf8');

function makeWorld() {
  var store = {}, posted = [], delays = [], pending = [];
  var w = {
    localStorage: { getItem: function (k) { return k in store ? store[k] : null; }, setItem: function (k, v) { store[k] = String(v); } },
    document: { documentElement: { outerHTML: 'CSRF_TOKEN":"11111111-2222-3333-4444-555555555555"' }, cookie: 'anon_id=abc',
      createElement: function () { return { getContext: function () { return { fillRect: function () {}, drawImage: function () {} }; }, toBlob: function (cb) { cb({ fake: 'jpeg' }); } }; } },
    crypto: { randomUUID: function () { return 'uuid-' + Math.random().toString(36).slice(2); } },
    createImageBitmap: function () { return Promise.resolve({ width: 800, height: 800 }); },
    FormData: function () { this.append = function () {}; },
    File: function () {},
    XMLHttpRequest: function () {},
    setTimeout: function (fn, ms) { delays.push(ms); pending.push(fn); return pending.length; },
    clearTimeout: function () {},
    fetch: function (url, opt) {
      url = String(url);
      if (/^https:\/\/img\.test\//.test(url)) return Promise.resolve({ ok: true, blob: function () { return Promise.resolve({}); } });
      if (url === '/api/v2/photos') return Promise.resolve({ ok: true, status: 200, text: function () { return Promise.resolve(JSON.stringify({ id: 9000 + posted.length })); } });
      if (url === '/api/v2/item_upload/items') { var b = JSON.parse(opt.body); posted.push(b); return Promise.resolve({ ok: true, status: 200, text: function () { return Promise.resolve(JSON.stringify({ item: { id: 5000 + posted.length } })); } }); }
      return Promise.reject(new Error('unexpected request in test: ' + url));
    }
  };
  w.window = w; w.XMLHttpRequest.prototype = {};
  new Function('window', 'document', 'localStorage', 'crypto', 'createImageBitmap', 'FormData', 'File', 'XMLHttpRequest', 'setTimeout', 'clearTimeout', 'fetch', src)
    (w, w.document, w.localStorage, w.crypto, w.createImageBitmap, w.FormData, w.File, w.XMLHttpRequest, w.setTimeout, w.clearTimeout, w.fetch);
  w.posted = posted; w.delays = delays; w.store = store;
  w.drain = async function () { for (var i = 0; i < 2000; i++) { await new Promise(function (r) { setImmediate(r); }); if (pending.length) { pending.shift()(); } else { var st = JSON.parse(store.__vrun || '{}'); if (st.finished || st.stopped) return; } } throw new Error('run did not finish'); };
  return w;
}
function job(n, over) { return Object.assign({ vintedOnly: true, draftId: 'd-test-' + n, sku: 'ZZ9', title: 'Made Up Band Test Album ' + n + ' CD', description: 'test', price: 4.99, condition: 'very good', media: 'CD', photos: ['https://img.test/a' + n + '.jpg'], photosChecked: true }, over || {}); }

(async function () {
  var n = 0, ok = function (name) { n++; console.log('ok ' + n + ' - ' + name); };

  // 1. conditions
  var w = makeWorld();
  var conds = [['like new', 2], ['Like New', 2], ['very good', 2], ['good', 3], ['new', 6], ['sealed', 6], ['new without tags', 1]];
  var r = w.MojoVintedRunner.start(conds.map(function (c, i) { return job(i, { condition: c[0] }); }), { fresh: true });
  assert.ok(!r.refused, JSON.stringify(r)); await w.drain();
  assert.strictEqual(w.posted.length, conds.length);
  conds.forEach(function (c, i) { assert.deepStrictEqual(w.posted[i].item.item_attributes, [{ code: 'condition', ids: [c[1]] }], c[0]); });
  ok('Like New goes up as Very good (id 2); New without tags only when a job names it');

  // 2. price, title
  w.posted.forEach(function (b) { assert.strictEqual(b.item.price, '5.00'); assert.ok(/ - ZZ9$/.test(b.item.title)); });
  ok('4.99 posts as 5.00 and every title ends with its SKU');

  // 3. default gaps random 180-420 s, not all the same
  var d = w.delays.map(function (ms) { return ms / 1000; });
  assert.strictEqual(d.length, conds.length);
  d.forEach(function (s) { assert.ok(s >= 180 && s <= 420 && s === Math.round(s), 'gap ' + s); });
  assert.ok(new Set(d).size > 1, 'gaps are all the same: ' + d);
  assert.deepStrictEqual(w.MojoVintedRunner.status().gaps, d);
  ok('default wait is random, 3 to 7 minutes: ' + d.join(', ') + ' s');

  // 4. many draws stay in range and spread out
  w = makeWorld(); var jobs = []; for (var i = 0; i < 60; i++) jobs.push(job('m' + i));
  w.MojoVintedRunner.start(jobs, { fresh: true, gapMinSec: 60, gapMaxSec: 180 }); await w.drain();
  d = w.delays.map(function (ms) { return ms / 1000; });
  assert.strictEqual(w.posted.length, 60);
  d.forEach(function (s) { assert.ok(s >= 60 && s <= 180); });
  assert.ok(new Set(d).size >= 25, 'too few different gaps: ' + new Set(d).size);
  ok('a run can set its own range (60 to 180 s): 60 listings, ' + new Set(d).size + ' different gaps, min ' + Math.min.apply(null, d) + ' max ' + Math.max.apply(null, d));

  // 5. fixed or too-short gaps are refused, nothing posted
  [[60, 60], [120, 150], [30, 200], [200, undefined]].forEach(function (g) {
    var x = makeWorld(), rr = x.MojoVintedRunner.start([job('f')], { fresh: true, gapMinSec: g[0], gapMaxSec: g[1] });
    assert.ok(rr.refused, 'not refused: ' + g); assert.strictEqual(x.posted.length, 0); assert.strictEqual(x.delays.length, 0);
  });
  ok('a fixed gap (60/60), a near-fixed gap (120-150), a gap under 60 s and a half-given range are all refused');

  // 6. the old guards still hold
  w = makeWorld();
  r = w.MojoVintedRunner.start([job('g', { photosChecked: false }), { ebayItemId: '123', ebayQty: 0, sku: 'A1', title: 't', price: 3, photos: ['https://img.test/x.jpg'], photosChecked: true }], { fresh: true });
  assert.ok(r.refused && r.jobs.length === 2); assert.strictEqual(w.posted.length, 0);
  ok('run still refused without the photo check or with eBay quantity 0');

  // 7. an error on one job still waits a random gap before the next
  w = makeWorld();
  w.MojoVintedRunner.start([job('e1', { condition: 'acceptable' }), job('e2')], { fresh: true }); await w.drain();
  assert.strictEqual(w.posted.length, 1); assert.strictEqual(w.delays.length, 2);
  w.delays.forEach(function (ms) { assert.ok(ms >= 180000 && ms <= 420000); });
  ok('after a failed job the next one still waits a random gap');

  console.log('\nall ' + n + ' checks passed (runner ' + w.MojoVintedRunner.version + ')');
})().catch(function (e) { console.error('FAILED: ' + (e && e.stack || e)); process.exit(1); });
