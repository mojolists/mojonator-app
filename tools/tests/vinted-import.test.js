/* Test of the Mojonator paste-in / bookmarklet Vinted import with made-up items (no network).
   Run: node tools/tests/vinted-import.test.js
   Rule (Doug 2026-11-17): a matching title is never a link. Only an exact eBay item number <-> Vinted id pair links. */
'use strict';
var path = require('path'), fs = require('fs'), assert = require('assert');
var MV = require(path.join(__dirname, '..', '..', 'vinted-merge.js'));
var html = fs.readFileSync(path.join(__dirname, '..', '..', 'index.html'), 'utf8');
function data() {
  return { settings: {}, items: [
    // ended on eBay, same title as the Vinted listing below - the pool the old title matching drew from
    { id: 'e1', title: 'Made Up Band Zebra Songs CD 1999', account: 'A', marketplace: 'eBay', status: 'sourced', ebayItemId: '990000000001', sku: 'ZZ9', location: 'ZZ9', quantity: 1 },
    // live on eBay, paired with a Vinted listing by the listing run
    { id: 'e2', title: 'Made Up Band Yak Songs CD 2001', account: 'A', marketplace: 'eBay', status: 'listed', ebayItemId: '990000000002', sku: 'ZZ8', location: 'ZZ8', quantity: 1, askingPrice: 6.99 }
  ] };
}
var snap = function () { return { at: new Date().toISOString(), complete: false, orders: [],
  wardrobe: [{ id: '99000001', title: 'Made Up Band Zebra Songs CD 1999 - ZZ9', price: 3, closed: false, hidden: false, reserved: false, closing: '', url: 'https://www.vinted.com/items/99000001', photos: [] },
             { id: '99000002', title: 'Made Up Band Yak Songs CD 2001 - ZZ8', price: 7, closed: false, hidden: false, reserved: false, closing: '', url: 'https://www.vinted.com/items/99000002', photos: [] }],
  runner: [{ vintedId: '99000002', ebayItemId: '990000000002', title: 'Made Up Band Yak Songs CD 2001 - ZZ8', price: 7, listedAt: '2026-12-18' }] }; };
var n = 0, ok = function (name) { n++; console.log('ok ' + n + ' - ' + name); };

// the title candidate really is one the old code would have linked
var d0 = data(), r0 = MV.merge(d0, snap(), { by: 'test', autoMatch: true });
assert.strictEqual(r0.autoLinked.length, 1, 'fixture: the title match must be a confident one');
ok('fixture is a confident title match (old behaviour linked it: ' + r0.autoLinked[0].title + ')');

// merge() called bare - what the app's import did - no longer links by title
var d1 = data(), r1 = MV.merge(d1, snap(), { by: 'app import' });
assert.strictEqual(r1.autoLinked.length, 0);
assert.ok(!d1.items.filter(function (i) { return i.id === 'e1'; })[0].vintedId, 'the ended eBay record got a Vinted link by title');
assert.strictEqual(r1.pending.length, 1); assert.strictEqual(r1.runnerLinked, 1);
ok('merge() called bare links nothing by title: the look-alike goes to the confirm queue');

// what the app now calls
var d2 = data(), r2 = MV.syncAll(d2, snap(), { by: 'app import', autoMatch: false });
var e1 = d2.items.filter(function (i) { return i.id === 'e1'; })[0], e2 = d2.items.filter(function (i) { return i.id === 'e2'; })[0];
assert.ok(!e1.vintedId && e1.status === 'sourced');
assert.strictEqual(String(e2.vintedId), '99000002'); assert.strictEqual(e2.vintedMatch, 'runner'); assert.strictEqual(e2.crossStatus, 'both');
var q = d2.items.filter(function (i) { return String(i.vintedId) === '99000001'; })[0];
assert.ok(q && q.vintedMatch === 'pending' && !q.ebayItemId);
assert.ok(!d2.items.some(function (i) { return i.vintedMatch === 'auto'; }));
ok('the import links the exact pair (runner record), marks it eBay + Vinted, and parks the title look-alike for Doug to confirm');

// the app file really calls it that way, and nothing calls merge() bare
assert.ok(!/MojoVinted\.merge\(/.test(html), 'index.html still calls MojoVinted.merge directly');
assert.strictEqual((html.match(/MojoVinted\.syncAll\(/g) || []).length, 2);
assert.strictEqual((html.match(/autoMatch:false\}\); \/\* MOJO_B146_NOTITLE/g) || []).length, 2);
ok('index.html: preview and apply both go through syncAll with title matching off');
console.log('\nall ' + n + ' checks passed (vinted-merge ' + MV.VERSION + ')');
