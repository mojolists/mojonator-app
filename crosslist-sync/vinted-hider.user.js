// ==UserScript==
// @name         Mojo Crosslist - Vinted hider
// @namespace    https://mojolists.com/
// @version      0.5.1
// @description  Nothing on a clock: touches Vinted only when something happened. Deletes (never hides) a Vinted listing when the Crosslist Sync program on this PC says its exact twin sold on eBay, puts a spare copy back up on Vinted after a Vinted sale, and reads the closet once (a few random minutes later) when the program asks after a sale, a shipping label, a hide, a relist or a new listing run.
// @match        https://www.vinted.com/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @connect      api.github.com
// @require      https://mojolists.com/mojonator-app/vinted-merge.js?v=145
// @run-at       document-idle
// @updateURL    https://raw.githubusercontent.com/mojolists/mojonator-app/main/crosslist-sync/vinted-hider.user.js
// @downloadURL  https://raw.githubusercontent.com/mojolists/mojonator-app/main/crosslist-sync/vinted-hider.user.js
// ==/UserScript==
/* Runs only in the top window of a signed-in vinted.com tab. Every 3 minutes it asks the local program
   (http://127.0.0.1:8765) for listings to take off Vinted, deletes each with Vinted's own request
   (0.5.1: POST /api/v2/items/{id}/delete - never a hide), checks the listing really is gone, and reports back.
   In watch-only mode the program hands it nothing, so it only checks in.
   One tab does the work at a time (a lock in localStorage), and it stops on any Vinted check page.
   0.3.0: the same tab also keeps Mojonator's Vinted links and cross-listed marks current - see mojoSync() below.
   0.5.0 (Doug 2026-12-17: "convert everything to using email reads"): NO Vinted request runs on a clock any more.
     - the hourly dashboard read of the inbox, conversations and notifications is gone (the dashboard reads Doug's Vinted emails)
     - the 15-minute closet + inbox read is gone: the closet is read once, 2-9 random minutes after the program asks
       (want_sync: a Vinted sale or shipping-label email, a hide, a relist, or a listing run's new pairs on the main PC)
     - Vinted's inbox and conversations are never requested
     - a listing run's pairs go to Mojonator straight from this browser's run records, with no Vinted read at all
     - the tab no longer reloads itself every ~30 minutes; only when it cannot reach the program, at most once an hour,
       or before Vinted work if the page is more than 6 hours old
   The 3-minute check-in only talks to the program on this PC (127.0.0.1), never to Vinted.
   0.5.1 (Doug's rule of 2026-12-04, built in 2026-12-18): a Vinted listing whose twin sold on eBay is DELETED, not hidden
     (POST /api/v2/items/{id}/delete, the request the Dec 4 and rotation pulls used), then checked: its edit form must answer 404.
     A listing that is already sold on Vinted is never deleted (that is a double sale - the program alerts). A listing an
     older helper left hidden is deleted too. No hide request is sent any more. The id is written to localStorage
     __mojo_vinted_removed first, so Mojonator records it as removed on purpose. */
(function () {
  'use strict';
  if (window.top !== window.self) return;
  var BASE = 'http://127.0.0.1:8765', EVERY = 3 * 60 * 1000, LOCK = '__mojo_hider_lock', MEMBER = '3201332793';
  var me = Math.random().toString(36).slice(2);

  function local(method, path, body) {
    return new Promise(function (res, rej) {
      setTimeout(function () { rej(new Error('program did not answer')); }, 25000); // a stale tab may never get an answer at all
      GM_xmlhttpRequest({ method: method, url: BASE + path, data: body ? JSON.stringify(body) : undefined,
        headers: { 'Content-Type': 'application/json' }, timeout: 15000,
        onload: function (r) { try { res(JSON.parse(r.responseText)); } catch (e) { rej(e); } },
        onerror: function () { rej(new Error('program not reachable')); }, ontimeout: function () { rej(new Error('program timeout')); } });
    });
  }
  function csrf() { var m = document.documentElement.outerHTML.match(/CSRF_TOKEN\\?"[:,]\\?"([0-9a-f-]{36})/); return m ? m[1] : ''; }
  function anon() { var m = document.cookie.match(/anon_id=([^;]+)/); return m ? m[1] : ''; }
  function hdrs() { return { 'Accept': 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf(), 'X-Anon-Id': anon() }; }
  /* 0.1.1: a tab left open for hours has an expired Vinted login pass, and Vinted answers 401. Ask Vinted for a new
     pass (the same request the site itself makes) and try once more. If that fails the account is really signed out. */
  async function vfetch(url, opt) {
    var r = await fetch(url, opt);
    if (r.status !== 401) return r;
    var f = await fetch('/web/api/auth/refresh', { method: 'POST', headers: hdrs() });
    if (!f.ok) throw new Error('signed out of Vinted (login refresh ' + f.status + ') - sign in again in this Chrome');
    return fetch(url, opt);
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function haveLock() {
    try {
      var l = JSON.parse(localStorage.getItem(LOCK) || 'null'), t = Date.now();
      if (l && l.id !== me && t - l.at < EVERY * 1.5) return false;
      localStorage.setItem(LOCK, JSON.stringify({ id: me, at: t })); return true;
    } catch (e) { return true; }
  }
  async function isHidden(id) {
    for (var p = 1; p < 12; p++) {
      var r = await vfetch('/api/v2/wardrobe/' + MEMBER + '/items?page=' + p + '&per_page=96&order=newest_first', { headers: { accept: 'application/json' } });
      if (!r.ok) throw new Error('wardrobe ' + r.status);
      var j = await r.json(), items = j.items || [];
      for (var i = 0; i < items.length; i++) if (String(items[i].id) === String(id)) return items[i].is_closed ? 'closed' : (items[i].is_hidden ? 'hidden' : 'visible'); // 0.5.1: sold wins over hidden - a sold listing is never deleted
      if (!items.length || p >= ((j.pagination || {}).total_pages || 1)) break;
    }
    return 'gone';
  }
  async function formGone(id) { // the listing's own edit form answers 404 only once the listing is deleted
    var g = await vfetch('/api/v2/item_upload/items/' + id, { headers: { accept: 'application/json' }, credentials: 'include' });
    if (g.status === 403 || g.status === 429) throw new Error('Vinted refused (' + g.status + ') - possible check page');
    return g.status === 404;
  }
  /* 0.5.1: take a listing off Vinted after its twin sold on eBay = DELETE it (Doug 2026-12-04: "deleted, not hidden"). */
  async function takeDown(id) {
    var token = csrf(); if (!token) throw new Error('not signed in to Vinted (no page token)');
    var before = await isHidden(id); // look first - the other PC (or Doug) may already have dealt with it
    if (before === 'gone' || before === 'closed') return { st: before, acted: false }; // gone = nothing to do; closed = SOLD on Vinted, never deleted
    var rm = lget('__mojo_vinted_removed', []);
    if (!rm.some(function (x) { return String((x && x.id) || x) === String(id); })) { rm.push({ id: String(id), at: new Date().toISOString(), why: 'sold on eBay' }); lset('__mojo_vinted_removed', rm.slice(-2000)); }
    var r = await vfetch('/api/v2/items/' + id + '/delete', { method: 'POST', headers: hdrs(), body: '{}' });
    if (r.status === 403 || r.status === 429) throw new Error('Vinted refused (' + r.status + ') - possible check page');
    if (!r.ok && r.status !== 404) throw new Error('delete HTTP ' + r.status);
    if (!(await formGone(id))) throw new Error('still on Vinted after delete');
    return { st: 'deleted', acted: true };
  }
  /* 0.3.8 (Doug 2026-12-07): "if one of these sells on Vinted, it goes back up on Vinted automatically". The program hands over a sold
     Vinted listing whose eBay listing still has copies. This copies it as a NEW listing - same title (with the eBay SKU at the end),
     description, photos, price and condition - and records the new listing against that eBay item number for Mojonator (the same
     runner record a listing run writes), so the next sale of it is handled like any cross-listed sale. Done once per sold listing. */
  var RKEY = '__mojo_relisted';
  function uuid() { return crypto.randomUUID ? crypto.randomUUID() : 'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, function () { return (Math.random() * 16 | 0).toString(16); }); }
  function upHdrs(json) { var h = { 'Accept': 'application/json, text/plain, */*', 'X-CSRF-Token': csrf(), 'X-Upload-Form': 'true', 'Locale': 'en-US' }, a = anon(); if (a) h['X-Anon-Id'] = decodeURIComponent(a); if (json) h['Content-Type'] = 'application/json'; return h; }
  function fail(msg, opt) { var e = new Error(msg); if (opt) { e.final = !!opt.final; e.stop = !!opt.stop; } return e; }
  async function ownItems() {
    var out = [];
    for (var p = 1; p <= 20; p++) {
      var r = await vfetch('/api/v2/wardrobe/' + MEMBER + '/items?page=' + p + '&per_page=96&order=newest_first', { headers: { accept: 'application/json' }, credentials: 'include' });
      if (!r.ok) break;
      var it = ((await r.json()).items) || []; out = out.concat(it); if (it.length < 96) break;
    }
    return out;
  }
  async function relist(job) {
    var done = lget(RKEY, {});
    if (done[job.soldId]) return done[job.soldId]; // already relisted (the report back may have been lost)
    if (!csrf()) throw fail('not signed in to Vinted (no page token)', { stop: true });
    var st = await isHidden(job.soldId);
    if (st !== 'closed') throw fail('the sold Vinted listing shows as ' + st + ', not sold - nothing relisted', { final: true });
    // 0.3.9: another copy of this title already up on Vinted (Doug lists second copies) -> nothing to relist; a title match only ever SKIPS here
    var base = function (t) { return String(t || '').replace(/ - [A-Z0-9]{2,6}(?: [A-Z0-9]+)?\s*$/, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim(); };
    var want = base(job.title), mine = await ownItems(), twin = mine.filter(function (w) { return String(w.id) !== String(job.soldId) && !w.is_closed && !w.is_hidden && base(w.title) === want; })[0];
    if (twin) throw fail('another copy is already up on Vinted (listing ' + twin.id + ') - nothing relisted, nothing wrong', { final: true });
    var r = await vfetch('/api/v2/item_upload/items/' + job.soldId, { headers: { accept: 'application/json' }, credentials: 'include' });
    if (r.status === 403 || r.status === 429) throw fail('Vinted refused (' + r.status + ') - possible check page', { stop: true });
    if (!r.ok) throw fail('reading the sold listing: HTTP ' + r.status);
    var it = (await r.json()).item || {};
    var title = String(it.title || job.title || '').replace(/ - [A-Z0-9]{2,6}(?: [A-Z0-9]+)?\s*$/, '').trim();
    if (job.sku) title += ' - ' + job.sku;
    var amount = Number((it.price && it.price.amount != null) ? it.price.amount : it.price);
    if (!(amount > 0)) throw fail('the sold listing has no price', { final: true });
    var price = String(Math.max(1, Math.round(amount)).toFixed(2)); // whole dollars only (Doug 2026-12-06)
    var ph = (it.photos || []).slice().sort(function (a, b) { return (b.is_main ? 1 : 0) - (a.is_main ? 1 : 0) || (a.image_no || 0) - (b.image_no || 0); });
    if (!ph.length) throw fail('the sold listing has no photos', { final: true });
    var tu = uuid(), ids = [];
    for (var i = 0; i < ph.length; i++) {
      var b = await fetch(ph[i].full_size_url || ph[i].url).then(function (x) { if (!x.ok) throw fail('photo ' + x.status); return x.blob(); });
      var fd = new FormData(); fd.append('photo[type]', 'item'); fd.append('photo[file]', new File([b], 'p' + i + '.jpg', { type: b.type || 'image/jpeg' })); fd.append('photo[temp_uuid]', tu);
      var pr = await vfetch('/api/v2/photos', { method: 'POST', headers: upHdrs(false), body: fd, credentials: 'include' }), pt = await pr.text();
      if (pr.status === 403 || pr.status === 429 || /<html/i.test(pt)) throw fail('photo upload refused (' + pr.status + ') - possible check page', { stop: true });
      if (!pr.ok) throw fail('photo upload HTTP ' + pr.status);
      ids.push(JSON.parse(pt).id);
    }
    var body = { item: { id: null, currency: 'USD', temp_uuid: tu, title: title, description: it.description || title, brand_id: null, brand: null, catalog_id: it.catalog_id, isbn: null, ai_photo: false,
      price: price, package_size_id: it.package_size_id || 1, shipment_prices: { domestic: null }, color_ids: [],
      assigned_photos: ids.map(function (id) { return { id: id, orientation: 0, ai_detected: false, digital_source_type: [], c2pa_read_error: 'other' }; }),
      measurement_length: null, measurement_width: null, item_attributes: it.item_attributes || [], manufacturer: null, manufacturer_labelling: null },
      push_up: false, parcel: null, upload_session_id: tu };
    var cr = await vfetch('/api/v2/item_upload/items', { method: 'POST', headers: upHdrs(true), body: JSON.stringify(body), credentials: 'include' }), ct = await cr.text(), cj = null;
    try { cj = JSON.parse(ct); } catch (e) { throw fail('create ' + cr.status + ' (not JSON - Vinted check page?)', { stop: true }); }
    if (!cr.ok || !cj.item || !cj.item.id) throw fail('create ' + cr.status + ' ' + ct.slice(0, 120));
    var newId = String(cj.item.id), photos = [];
    try { var g = await vfetch('/api/v2/item_upload/items/' + newId, { headers: { accept: 'application/json' }, credentials: 'include' }); photos = (((await g.json()).item || {}).photos || []).map(function (p) { return p.full_size_url || p.url; }); } catch (e) {}
    var lg = lget('__mojo_vinted_log', []); lg.push({ vintedId: newId, ebayItemId: String(job.ebayId), title: title, price: Number(price), listedAt: new Date().toISOString(), relistOf: String(job.soldId) }); lset('__mojo_vinted_log', lg);
    var out = { newId: newId, title: title, photos: photos, at: Date.now() };
    done[job.soldId] = out; Object.keys(done).forEach(function (k) { if (Date.now() - (done[k].at || 0) > 30 * 86400000) delete done[k]; }); lset(RKEY, done);
    return out;
  }
  /* 0.2.1: a tab left open for a long time can stop talking to the program (the page goes stale, or Chrome or
     Tampermonkey updates under it) and only a refresh fixed it.  0.5.0: no refresh on a clock any more - only when the
     program could not be reached twice in a row (at most once an hour), or right before Vinted work when the page is more
     than 6 hours old.  Never while a job is running, never while Doug is using the tab, never on a listing form. */
  var loaded = Date.now(), lastInput = 0, busy = false, misses = 0, holder = false, RKEYR = '__mojo_last_reload';
  ['mousedown', 'keydown', 'wheel', 'touchstart'].forEach(function (ev) { window.addEventListener(ev, function () { lastInput = Date.now(); }, { passive: true, capture: true }); });
  function canReload() {
    if (busy || !holder || navigator.onLine === false) return false;
    if (/\/items\/(new|\d+\/edit)|\/inbox|\/checkout/.test(location.pathname)) return false;
    if (!document.hidden && Date.now() - lastInput < 10 * 60 * 1000) return false;
    return true;
  }
  function doReload() { lset(RKEYR, Date.now()); location.reload(); }
  function maybeReload() {
    if (!(misses >= 2 && Date.now() - loaded > 12 * 60 * 1000)) return;
    if (Date.now() - (lget(RKEYR, 0) || 0) < 60 * 60 * 1000 || !canReload()) return;
    doReload();
  }
  function staleBeforeWork() { // true = the page was reloaded instead; the work runs on a later check-in
    if (Date.now() - loaded < 6 * 3600 * 1000 || !canReload()) return false;
    doReload(); return true;
  }
  async function tick() {
    try { await tick2(); } finally { busy = false; maybeReload(); }
  }
  async function tick2() {
    holder = haveLock(); if (!holder) return;
    var q;
    try { q = await local('GET', '/queue'); misses = 0; } catch (e) { misses++; return; } // program not reachable
    var list = (q && q.queue) || [], rl = (q && q.relist) || [];
    if ((list.length || rl.length || dueNow(q)) && staleBeforeWork()) return;
    busy = true;
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      try { var h = await takeDown(it.vintedId), st = h.st; await local('POST', '/done', { vintedId: it.vintedId, ok: st !== 'closed', acted: h.acted, deleted: st === 'deleted', detail: st === 'closed' ? 'already SOLD on Vinted' : st }); }
      catch (e) { try { await local('POST', '/done', { vintedId: it.vintedId, ok: false, detail: String(e.message || e) }); } catch (e2) {} break; } // stop on the first failure
      await sleep(20000 + Math.random() * 20000); // unhurried, like a person
    }
    for (var k = 0; k < rl.length; k++) { // 0.3.8
      var job = rl[k];
      try { var res = await relist(job); await local('POST', '/relisted', { soldId: job.soldId, ok: true, newId: res.newId, title: res.title, photos: res.photos }); }
      catch (e) { try { await local('POST', '/relisted', { soldId: job.soldId, ok: false, final: !!e.final, detail: String(e.message || e) }); } catch (e2) {} if (e.stop) break; }
      await sleep(60000 + Math.random() * 120000); // 1-3 minutes between listings, like every Vinted run
    }
    try { await runnerPush(); } catch (e) {} // 0.5.0: no Vinted request
    try { await mojoSync(q); } catch (e) {}  // 0.5.0: only when the program asks
  }
  /* ---- 0.3.0 (2026-11-17): keep Mojonator's Vinted links and "eBay + Vinted" marks current, from this always-open tab.
     Why: Mojonator only learned about Vinted listings when its own sync was run, and that had not happened since Nov 8.
     A cassette then sold on Vinted with a twin live on eBay and the program had nothing to go on.
     Every 15 minutes this reads the profile (listings + sold orders), tells the local program what is on Vinted, and - when
     something changed - runs Mojonator's own Vinted sync (vinted-merge.js syncAll: links listings by exact eBay item number
     from the listing runner's records, marks those live on both sites; a title match is never a link, only an alert) and saves data.json with the GitHub token from the program's config.json. The backup PC gives the main PC
     20 minutes to do it first. Nothing is written between :12 and :30 (the hourly eBay sync commits at :17). */
  var XKEY = '__mojo_xsync', CKEY = '__mojo_vconv', RNKEY = '__mojo_runner_sent';
  /* 0.3.4 (2026-11-27): a Vinted bundle sale email shows only its first item. Vinted's messages hold the whole order (every item id),
     so the helper reads recent sales there and hands them to the program, which takes every item with an exact eBay pair off eBay.
     Each conversation is read once and kept here (keyed by its last change), so later reads only open changed ones. */
  function convCache() {
    var m = lget(CKEY, {}), dirty = false;
    return { get: function (k) { return m[k]; }, set: function (k, v) { m[k] = v; dirty = true; },
      save: function () { if (!dirty) return; var ks = Object.keys(m); if (ks.length > 600) ks.slice(0, ks.length - 500).forEach(function (k) { delete m[k]; }); lset(CKEY, m); } };
  }
  function slimOrders(list) { return (list || []).map(function (o) { return { txId: o.txId, itemIds: o.itemIds, side: o.side, sale: o.sale, statusCode: o.statusCode, date: o.date, title: o.title, status: o.status, price: o.price }; }); }
  function lget(k, d) { try { var v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; } catch (e) { return d; } }
  function lset(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  async function vget(url) {
    if (/\/api\/v2\/(inbox|conversations|notifications)/.test(url)) throw new Error('0.5.0: Vinted inbox reads are off'); // never requested
    var r = await vfetch(url, { headers: { accept: 'application/json' }, credentials: 'include' }); if (!r.ok) throw new Error('Vinted ' + r.status + ' on ' + url.split('?')[0]); return r.json(); }
  function runnerLog() {
    var out = lget('__mojo_vinted_log', []).slice();
    var o = lget('__vrun', null);
    ((o && o.done) || []).forEach(function (d) { if (d && d.v && d.e && !/^draft:/.test(String(d.e))) out.push({ vintedId: String(d.v), ebayItemId: String(d.e) }); });
    return out;
  }
  function gh(token, method, url, body, accept) {
    return new Promise(function (resolve, reject) {
      GM_xmlhttpRequest({ method: method, url: 'https://api.github.com' + url,
        headers: { Authorization: 'Bearer ' + token, Accept: accept || 'application/vnd.github+json', 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' },
        data: body ? JSON.stringify(body) : undefined, timeout: 120000,
        onload: function (r) { resolve({ status: r.status, text: r.responseText }); },
        onerror: function () { reject(new Error('network error talking to GitHub')); }, ontimeout: function () { reject(new Error('GitHub timed out')); } });
    });
  }
  function b64(str) { var bytes = new TextEncoder().encode(str), bin = '', CH = 0x8000; for (var i = 0; i < bytes.length; i += CH) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH)); return btoa(bin); }
  async function readData(cfg) {
    var r = await gh(cfg.token, 'GET', '/repos/' + cfg.repo + '/contents/data.json?ref=main&t=' + Date.now());
    if (r.status !== 200) throw new Error('GitHub read ' + r.status);
    var meta = JSON.parse(r.text);
    if (meta.content && meta.encoding === 'base64') return { sha: meta.sha, data: JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(meta.content.replace(/\s/g, '')), function (c) { return c.charCodeAt(0); }))) };
    var b = await gh(cfg.token, 'GET', '/repos/' + cfg.repo + '/git/blobs/' + meta.sha, null, 'application/vnd.github.raw+json');
    if (b.status !== 200) throw new Error('GitHub blob ' + b.status);
    return { sha: meta.sha, data: JSON.parse(b.text) };
  }
  async function pushMojonator(cfg, snap) {
    for (var attempt = 1; attempt <= 3; attempt++) {
      var got = await readData(cfg);
      var tag = 'crosslist helper ' + HVER + ' ' + (cfg.role === 'backup' ? 'backup' : 'main');
      var rep = MojoVinted.syncAll(got.data, snap, { by: tag });
      rep._items = got.data.items;
      if (!rep.changed) return rep;
      if (got.data.settings) got.data.settings.ghToken = '';
      var msg = 'Vinted sync (' + tag + '): ' + (rep.runnerLinked + rep.autoLinked.length) + ' linked, ' + rep.crossMarked.length + ' marked eBay + Vinted, ' + rep.pending.length + ' to confirm, ' + rep.newSales.length + ' new sale(s)';
      var w = await gh(cfg.token, 'PUT', '/repos/' + cfg.repo + '/contents/data.json', { message: msg, content: b64(JSON.stringify(got.data, null, 2)), branch: 'main', sha: got.sha });
      if (w.status === 200 || w.status === 201) return rep;
      if (w.status !== 409 && w.status !== 422) throw new Error('GitHub write ' + w.status);
      await sleep(3000);
    }
    throw new Error('data.json kept changing');
  }
  /* 0.3.5 (2026-11-28): a listing run marks each eBay + Vinted pair a few minutes after the listing goes up, often from the other PC's
     Chrome. A new Vinted listing whose title is live on eBay is therefore held here for 45 minutes and only reported ("Is this
     cross-listed?") if Mojonator still has it parked in the confirm queue by then. Once the run's pair (or its Vinted-only record)
     reaches Mojonator, the question is dropped without an alert. */
  var HVER = (typeof GM_info !== 'undefined' && GM_info.script && GM_info.script.version) || '0.3.5';
  var UKEY = '__mojo_unsure_hold', HOLD = 45 * 60 * 1000;
  function parked(rec) { return !!(rec && rec.vintedCreated && rec.vintedMatch === 'pending' && !rec.ebayItemId); }
  function settleUnsure(fresh, items) {
    var held = lget(UKEY, {}), t = Date.now(), send = [];
    (fresh || []).forEach(function (u) { if (u && u.vintedId && !held[u.vintedId]) held[u.vintedId] = { u: u, at: t }; });
    if (items) Object.keys(held).forEach(function (vid) {
      var h = held[vid], rec = items.filter(function (y) { return String(y.vintedId) === String(vid); })[0];
      if (rec && !parked(rec)) { delete held[vid]; return; } // marked by the run (pair or Vinted-only) - nothing to ask
      if (t - h.at < HOLD) return;
      var tw = rec ? MojoVinted.ebayTwin(items, rec.title) : { same: [] };
      if (tw.same.length) { h.u.ebay = tw.same.map(function (it) { return { ebayItemId: String(it.ebayItemId), sku: it.sku || '' }; }); send.push(h.u); }
      delete held[vid];
    });
    Object.keys(held).forEach(function (vid) { if (t - held[vid].at > 3 * 86400000) delete held[vid]; });
    lset(UKEY, held);
    return send;
  }
  function hashOf(snap) {
    var s = JSON.stringify([snap.wardrobe.map(function (o) { return [o.id, o.title, o.price, o.closed, o.hidden, o.reserved]; }), (snap.orders || []).map(function (o) { return [o.txId, o.status]; }), (snap.runner || []).length]);
    var h = 0; for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return String(h) + ':' + s.length;
  }
  /* 0.5.0: the closet is read only when the program on this PC asks (want_sync), once, 2-9 random minutes later, and never
     between :12 and :30 (the hourly eBay sync writes data.json then).  On the backup PC the program asks only when the main
     PC stayed silent. */
  function dueNow(q) {
    var st = lget(XKEY, {});
    if (!(q && q.want_sync)) { if (st.due) { delete st.due; lset(XKEY, st); } return false; }
    if (!st.due) { st.due = Date.now() + (2 + Math.random() * 7) * 60000; lset(XKEY, st); return false; }
    return Date.now() >= st.due;
  }
  async function mojoSync(q) {
    if (!dueNow(q)) return;
    var st = lget(XKEY, {}), min = new Date().getMinutes();
    if (min >= 12 && min < 30) { st.due = Date.now() + (31 - min + Math.random() * 4) * 60000; lset(XKEY, st); return; }
    if (typeof MojoVinted === 'undefined' || !MojoVinted.syncAll) return;
    if (/\/items\/(new|\d+\/edit)|\/checkout/.test(location.pathname)) return;
    delete st.due; st.at = Date.now(); lset(XKEY, st);
    var snap = await MojoVinted.collect(vget, MEMBER, runnerLog(), { days: 1, pages: 0 }); // the closet only: the orders part asks for the inbox, which vget refuses
    snap.orders = []; snap.vintedOnly = lget('__mojo_vinted_only_log', []);
    if (!snap.wardrobe.length) return;
    var out = { items: snap.wardrobe.map(function (o) { return { id: o.id, title: o.title, closed: o.closed, closing: o.closing, hidden: o.hidden, url: o.url, photos: o.photos,
      favs: o.favs, views: o.views, created: o.created, price: o.price }; }) };
    var cfg = null; try { cfg = await local('GET', '/ghtoken'); } catch (e) {}
    var hash = hashOf(snap);
    if (cfg && cfg.token && cfg.repo && hash !== st.hash) {
      try {
        var rep = await pushMojonator(cfg, snap);
        st.hash = hash; st.synced = Date.now();
        out.sync = (rep.changed ? 'saved' : 'up to date') + ': ' + rep.listings + ' listings, ' + (rep.runnerLinked + rep.autoLinked.length) + ' linked, ' + rep.crossMarked.length + ' marked eBay + Vinted, ' + rep.pending.length + ' to confirm, ' + rep.newSales.length + ' new sale(s)';
        out.marked = rep.crossMarked; var items = rep._items; delete rep._items;
        out.unsure = settleUnsure(rep.unsure, items);
      } catch (e) { out.sync = 'FAILED ' + String(e.message || e); }
    }
    lset(XKEY, st);
    try { await local('POST', '/wardrobe', out); } catch (e) {}
  }
  /* 0.5.0: a listing run (or the Mojo Lister Vinted checkbox) in THIS browser left new eBay <-> Vinted pairs in its records.
     They go to Mojonator straight from those records - the same way tools/mark-run.js does it - with no Vinted request.
     The main PC's program then sees the new pairs and asks its own helper for one closet read (for the listing photos). */
  async function runnerPush() {
    var runner = runnerLog(), only = lget('__mojo_vinted_only_log', []), sent = lget(RNKEY, null);
    var idsNow = runner.map(function (r) { return String(r.vintedId); }).concat(only.map(function (p) { return 'o' + p.vintedId; }));
    if (sent === null || !sent.ids) { lset(RNKEY, { ids: idsNow.slice(-3000) }); return; } // first run of 0.5.0: what is there now was sent by the old helper
    var had = {}; sent.ids.forEach(function (i) { had[i] = 1; });
    // ONLY the pairs that are new since the last push: an old pair's listing may have sold since, and this snapshot says "for sale"
    var nr = runner.filter(function (r) { return !had[String(r.vintedId)]; }), no = only.filter(function (p) { return !had['o' + p.vintedId]; });
    if (!nr.length && !no.length) { if (sent.due) { delete sent.due; lset(RNKEY, sent); } return; }
    if (!sent.due) { sent.due = Date.now() + (2 + Math.random() * 7) * 60000; lset(RNKEY, sent); return; }
    var min = new Date().getMinutes();
    if (Date.now() < sent.due || (min >= 12 && min < 30)) return;
    if (typeof MojoVinted === 'undefined' || !MojoVinted.syncAll) return;
    var cfg = await local('GET', '/ghtoken'); if (!(cfg && cfg.token && cfg.repo)) return;
    var today = new Date().toISOString().slice(0, 10), all = nr.concat(no);
    var snap = { at: new Date().toISOString(), complete: false, orders: [], runner: nr,
      vintedOnly: no.map(function (p) { return { vintedId: String(p.vintedId), draftId: p.draftId || '', sku: p.sku || '', upc: p.upc || '', title: p.title || '', price: p.price, cost: p.cost, listedAt: p.listedAt || today }; }),
      wardrobe: all.map(function (p) { return { id: String(p.vintedId), title: p.title || '', price: p.price, closed: false, hidden: false, reserved: false, closing: '', url: 'https://www.vinted.com/items/' + p.vintedId, photos: [], listedAt: String(p.listedAt || today).slice(0, 10) }; }) };
    var rep = await pushMojonator(cfg, snap); delete rep._items;
    lset(RNKEY, { ids: sent.ids.concat(nr.map(function (r) { return String(r.vintedId); }), no.map(function (p) { return 'o' + p.vintedId; })).slice(-3000), at: Date.now() });
    try { await local('POST', '/wardrobe', { items: [], sync: 'listing-run pairs (no Vinted read): ' + nr.length + ' pair(s), ' + no.length + ' Vinted-only; ' + rep.runnerLinked + ' linked, ' + rep.crossMarked.length + ' marked eBay + Vinted', marked: rep.crossMarked }); } catch (e) {}
  }
  setTimeout(tick, 15000); setInterval(tick, EVERY);
})();
