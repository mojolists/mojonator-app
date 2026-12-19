/* Test of vinted-hider.user.js 0.5.1 with NO Vinted and NO network: a fake browser, a fake local program, made-up ids.
   Run: node crosslist-sync/tests/helper-takedown.test.js
   Rule (Doug 2026-12-04): a Vinted listing taken off sale is DELETED, not hidden. */
'use strict';
var fs = require('fs'), path = require('path'), assert = require('assert');
var src = fs.readFileSync(path.join(__dirname, '..', 'vinted-hider.user.js'), 'utf8');

async function run(scn) {
  var store = {}, calls = [], reported = [], timers = [];
  var deleted = {};
  var w = {
    top: null, self: null, location: { pathname: '/member/1', reload: function () { calls.push('RELOAD'); } },
    navigator: { onLine: true }, addEventListener: function () {},
    document: { documentElement: { outerHTML: 'CSRF_TOKEN":"11111111-2222-3333-4444-555555555555"' }, cookie: 'anon_id=abc', hidden: true },
    localStorage: { getItem: function (k) { return k in store ? store[k] : null; }, setItem: function (k, v) { store[k] = String(v); } },
    crypto: {}, GM_info: { script: { version: 'test' } },
    setTimeout: function (fn, ms) { timers.push({ fn: fn, ms: ms }); return timers.length; }, setInterval: function () {},
    GM_xmlhttpRequest: function (o) {
      var url = o.url.replace('http://127.0.0.1:8765', ''), body = o.data ? JSON.parse(o.data) : null, out = { ok: true };
      if (url === '/queue') out = { mode: 'live', queue: scn.queue, relist: [], want_sync: false };
      else if (url === '/done') reported.push(body);
      o.onload({ responseText: JSON.stringify(out) });
    },
    fetch: function (url, opt) {
      url = String(url); var m = (opt && opt.method) || 'GET'; calls.push(m + ' ' + url.split('?')[0]);
      var res = function (status, obj) { return Promise.resolve({ ok: status >= 200 && status < 300, status: status, json: function () { return Promise.resolve(obj); }, text: function () { return Promise.resolve(JSON.stringify(obj)); } }); };
      if (/\/wardrobe\//.test(url)) return res(200, { items: scn.wardrobe.filter(function (i) { return !deleted[i.id]; }), pagination: { total_pages: 1 } });
      var d = url.match(/\/api\/v2\/items\/(\d+)\/delete$/);
      if (d && m === 'POST') { if (scn.deleteStatus) return res(scn.deleteStatus, {}); if (!scn.deleteDoesNothing) deleted[d[1]] = 1; return res(200, {}); }
      var f = url.match(/\/api\/v2\/item_upload\/items\/(\d+)$/);
      if (f && m === 'GET') return res(deleted[f[1]] ? 404 : 200, { item: {} });
      return Promise.reject(new Error('unexpected request in test: ' + m + ' ' + url));
    }
  };
  w.top = w.self = w; w.window = w;
  new Function('window', 'document', 'localStorage', 'location', 'navigator', 'crypto', 'GM_info', 'GM_xmlhttpRequest', 'setTimeout', 'setInterval', 'fetch', src)
    (w, w.document, w.localStorage, w.location, w.navigator, w.crypto, w.GM_info, w.GM_xmlhttpRequest, w.setTimeout, w.setInterval, w.fetch);
  // first timer is the tick; later timers are sleeps and the 25 s answer timeout - fire sleeps at once
  var tick = timers.shift().fn, p = tick();
  for (var i = 0; i < 400; i++) { await new Promise(function (r) { setImmediate(r); }); while (timers.length) { var t = timers.shift(); if (t.ms !== 25000) t.fn(); } }
  await Promise.race([p, new Promise(function (r) { setTimeout(r, 200); })]);
  return { calls: calls, reported: reported, store: store };
}
var item = function (id, o) { return Object.assign({ id: id, title: 'Made Up Tape - ZZ9', is_hidden: false, is_closed: false }, o || {}); };

(async function () {
  var n = 0, ok = function (name) { n++; console.log('ok ' + n + ' - ' + name); };
  var noHide = function (r) { assert.ok(!r.calls.some(function (c) { return /is_hidden/.test(c) || /^PUT/.test(c); }), 'a hide request was sent: ' + r.calls); };

  var r = await run({ queue: [{ vintedId: '1001', title: 'x' }], wardrobe: [item(1001), item(1002)] });
  noHide(r); assert.ok(r.calls.indexOf('POST /api/v2/items/1001/delete') >= 0);
  assert.strictEqual(r.calls.filter(function (c) { return /\/delete$/.test(c); }).length, 1, 'only the queued listing is deleted');
  assert.deepStrictEqual(r.reported, [{ vintedId: '1001', ok: true, acted: true, deleted: true, detail: 'deleted' }]);
  assert.strictEqual(JSON.parse(r.store.__mojo_vinted_removed)[0].id, '1001');
  ok('a listing whose twin sold on eBay is deleted (no hide request), checked gone, logged as removed on purpose');

  r = await run({ queue: [{ vintedId: '1001' }], wardrobe: [item(1001, { is_hidden: true })] });
  noHide(r); assert.ok(r.calls.indexOf('POST /api/v2/items/1001/delete') >= 0); assert.strictEqual(r.reported[0].detail, 'deleted');
  ok('a listing an older helper left hidden is deleted too');

  r = await run({ queue: [{ vintedId: '1001' }], wardrobe: [item(1001, { is_closed: true, is_hidden: true })] });
  noHide(r); assert.ok(!r.calls.some(function (c) { return /\/delete$/.test(c); }));
  assert.deepStrictEqual(r.reported, [{ vintedId: '1001', ok: false, acted: false, deleted: false, detail: 'already SOLD on Vinted' }]);
  ok('a listing already SOLD on Vinted is never deleted - reported as a double sale');

  r = await run({ queue: [{ vintedId: '1001' }], wardrobe: [] });
  assert.ok(!r.calls.some(function (c) { return /\/delete$/.test(c); })); assert.deepStrictEqual(r.reported, [{ vintedId: '1001', ok: true, acted: false, deleted: false, detail: 'gone' }]);
  ok('a listing already gone needs nothing');

  r = await run({ queue: [{ vintedId: '1001' }, { vintedId: '1002' }], wardrobe: [item(1001), item(1002)], deleteDoesNothing: true });
  noHide(r); assert.strictEqual(r.reported.length, 1); assert.strictEqual(r.reported[0].ok, false); assert.ok(/still on Vinted after delete/.test(r.reported[0].detail));
  assert.strictEqual(r.calls.filter(function (c) { return /\/delete$/.test(c); }).length, 1);
  ok('if the delete does not take, it says so, does NOT fall back to hiding, and stops before the next listing');

  r = await run({ queue: [{ vintedId: '1001' }], wardrobe: [item(1001)], deleteStatus: 403 });
  noHide(r); assert.ok(/possible check page/.test(r.reported[0].detail)); assert.strictEqual(r.reported[0].ok, false);
  ok('a Vinted refusal (check page) stops the work and is reported');

  r = await run({ queue: [], wardrobe: [item(1001)] });
  assert.deepStrictEqual(r.calls, []);
  ok('with nothing queued the helper makes no Vinted request at all');

  console.log('\nall ' + n + ' checks passed');
})().catch(function (e) { console.error('FAILED: ' + (e && e.stack || e)); process.exit(1); });
