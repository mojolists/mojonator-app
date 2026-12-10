// ==UserScript==
// @name         Mojo Crosslist - Vinted hider
// @namespace    https://mojolists.com/
// @version      0.4.1
// @description  Reads (only reads) the Vinted inbox, purchases, offers and notifications hourly for the Garage HQ dashboard. Hides a Vinted listing when the Crosslist Sync program on this PC says its twin sold on eBay, puts a spare copy back up on Vinted after a Vinted sale, and keeps Mojonator's Vinted links and cross-listed marks up to date.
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
   (http://127.0.0.1:8765) for listings to hide, hides each with Vinted's own request
   (PUT /api/v2/items/{id}/is_hidden), checks the listing really is hidden, and reports back.
   In watch-only mode the program hands it nothing, so it only checks in.
   One tab does the work at a time (a lock in localStorage), and it stops on any Vinted check page.
   0.3.0: the same tab also keeps Mojonator's Vinted links and cross-listed marks current - see mojoSync() below. */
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
      for (var i = 0; i < items.length; i++) if (String(items[i].id) === String(id)) return items[i].is_hidden ? 'hidden' : (items[i].is_closed ? 'closed' : 'visible');
      if (!items.length || p >= ((j.pagination || {}).total_pages || 1)) break;
    }
    return 'gone';
  }
  async function hide(id) {
    var token = csrf(); if (!token) throw new Error('not signed in to Vinted (no page token)');
    var before = await isHidden(id); // 0.2.0: look first - the other PC (or Doug) may already have dealt with it
    if (before !== 'visible') return { st: before, acted: false };
    var r = await vfetch('/api/v2/items/' + id + '/is_hidden', { method: 'PUT', headers: hdrs(),
      body: JSON.stringify({ is_hidden: true }) });
    if (r.status === 403 || r.status === 429) throw new Error('Vinted refused (' + r.status + ') - possible check page');
    if (!r.ok && r.status !== 404) throw new Error('hide HTTP ' + r.status);
    var st = await isHidden(id);
    if (st === 'visible') throw new Error('still visible after hide');
    return { st: st, acted: true }; // hidden | closed (sold on Vinted) | gone (deleted)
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
     Tampermonkey updates under it) and only a refresh fixed it. So the tab now refreshes itself: every ~30 minutes,
     or sooner if it cannot reach the program twice in a row. Never while a hide is running, never while Doug is
     using the tab (mouse/keys in the last 10 minutes on a visible tab), never on a listing form. */
  var loaded = Date.now(), lastInput = 0, busy = false, misses = 0, holder = false, RELOAD_EVERY = (28 + Math.random() * 6) * 60 * 1000;
  ['mousedown', 'keydown', 'wheel', 'touchstart'].forEach(function (ev) { window.addEventListener(ev, function () { lastInput = Date.now(); }, { passive: true, capture: true }); });
  async function maybeReload() {
    if (busy || !holder) return; // only the one tab doing the work refreshes itself
    var age = Date.now() - loaded;
    if (!(age > RELOAD_EVERY || (misses >= 2 && age > 12 * 60 * 1000))) return;
    if (/\/items\/(new|\d+\/edit)|\/inbox|\/checkout/.test(location.pathname)) return;
    if (!document.hidden && Date.now() - lastInput < 10 * 60 * 1000) return;
    try { var r = await fetch('/api/v2/wardrobe/' + MEMBER + '/items?page=1&per_page=1', { headers: { accept: 'application/json' } }); if (r.status >= 500) return; }
    catch (e) { return; } // Vinted or the internet is down right now: a refresh would land on an error page, so wait
    location.reload();
  }
  async function tick() {
    try { await tick2(); } finally { busy = false; maybeReload(); }
  }
  async function tick2() {
    holder = haveLock(); if (!holder) return;
    var q;
    try { q = await local('GET', '/queue'); misses = 0; } catch (e) { misses++; return; } // program not reachable
    busy = true;
    var list = (q && q.queue) || [];
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      try { var h = await hide(it.vintedId), st = h.st; await local('POST', '/done', { vintedId: it.vintedId, ok: st !== 'closed', acted: h.acted, detail: st === 'closed' ? 'already SOLD on Vinted' : st }); }
      catch (e) { try { await local('POST', '/done', { vintedId: it.vintedId, ok: false, detail: String(e.message || e) }); } catch (e2) {} break; } // stop on the first failure
      await sleep(20000 + Math.random() * 20000); // unhurried, like a person
    }
    var rl = (q && q.relist) || []; // 0.3.8
    for (var k = 0; k < rl.length; k++) {
      var job = rl[k];
      try { var res = await relist(job); await local('POST', '/relisted', { soldId: job.soldId, ok: true, newId: res.newId, title: res.title, photos: res.photos });
            var xs = lget(XKEY, {}); xs.at = 0; lset(XKEY, xs); } // link the new pair in Mojonator on this tick
      catch (e) { try { await local('POST', '/relisted', { soldId: job.soldId, ok: false, final: !!e.final, detail: String(e.message || e) }); } catch (e2) {} if (e.stop) break; }
      await sleep(60000 + Math.random() * 120000); // 1-3 minutes between listings, like every Vinted run
    }
    if (q && q.want_orders) { try { await quickOrders(); } catch (e) {} } // 0.3.4: a sale email just came in - read the whole order now
    try { await mojoSync(); } catch (e) {} // 0.3.0
    if (q && q.role === 'main' && verAtLeast(q.version, '0.4.0')) { try { await hqRead(); } catch (e) {} } // 0.4.0
  }
  /* ---- 0.4.0 (Doug 2026-12-10): Garage HQ dashboard. READ ONLY - it never likes, messages, offers, reprices or relists.
     Once an hour, 8 AM - 10 PM, at a random minute, from this one tab on the main PC: the newest inbox conversations
     (who, last line, unread), the order details of conversations that changed (Doug's purchases and their shipping status,
     open offers on his listings) and the notification list. A Vinted check page or refusal (403/429) stops it for the day.
     The program turns this into the dashboard; nothing here writes to Vinted. */
  var HQKEY = '__mojo_hq', HQCONV = '__mojo_hq_conv2'; // conv2 (0.4.1): re-read once to pick up lost-package dates
  function verAtLeast(v, want) { var a = String(v || '0').split('.').map(Number), b = want.split('.').map(Number); for (var i = 0; i < 3; i++) { if ((a[i] || 0) !== b[i]) return (a[i] || 0) > b[i]; } return true; }
  /* 0.4.1 (Doug 2026-12-10): Vinted's lost-package window. In a late order's conversation Vinted writes e.g.
     "No problem, your order should arrive soon. In case it doesn't, after Jan 01 you'll have 2 days to report a lost
     package and receive a full refund." - the date is what Doug must not miss. Returned as written ("Jan 01"). */
  function lostDate(cv) {
    var s = JSON.stringify(cv || {}).replace(/\\u2019/g, "'");
    var m = s.match(/after ([A-Z][a-z]{2,8}\.? \d{1,2})(?:,? (\d{4}))?[^"]{0,120}?2 days to report a lost (?:package|parcel|order)/i);
    return m ? m[1].replace('.', '') + (m[2] ? ' ' + m[2] : '') : null;
  }
  function txInfo(cv) {
    var t = cv && cv.transaction; if (!t) return null;
    var code = Number(t.status) || 0, ship = Number(t.shipment_status) || 0;
    return { side: t.current_user_side || '', txId: String(t.id || ''), title: String(t.item_title || '').slice(0, 120), offer: t.offer_price && t.offer_price.amount,
      statusCode: code, ship: ship, status: code >= 500 ? 'canceled' : (code >= 450 ? 'completed' : (ship >= 300 ? 'shipped' : (code >= 200 ? 'paid' : 'offer'))),
      at: cv.updated_at || '', lost: lostDate(cv) };
  }
  function refused(e) { return /\b(403|429)\b/.test(String(e && e.message || e)); }
  async function hqRead() {
    var st = lget(HQKEY, {}), d = new Date(), h = d.getHours();
    if (h < 8 || h >= 22 || st.stopDay === d.toDateString() || Date.now() < (st.next || 0)) return;
    if (/\/items\/(new|\d+\/edit)|\/checkout/.test(location.pathname)) return;
    st.next = Date.now() + (50 + Math.random() * 20) * 60000; lset(HQKEY, st);
    var out = { inbox: [], buys: [], offers: [], notes: [], notesOk: null, diag: { helper: HVER } }, stop = false;
    try {
      var j = await vget('/api/v2/inbox?page=1&per_page=30'), convs = j.conversations || [], cache = lget(HQCONV, {}), opened = 0;
      if (convs[0]) out.diag.convKeys = Object.keys(convs[0]).slice(0, 40);
      for (var i = 0; i < convs.length; i++) {
        var c = convs[i], who = String((c.opposite_user || {}).login || '');
        out.inbox.push({ id: c.id, unread: !!(c.unread || c.is_unread), text: String(c.description || (c.last_message && c.last_message.body) || '').slice(0, 160),
          at: c.updated_at || '', who: who, title: String(c.item_title || c.title || '').slice(0, 100) });
        var key = c.id + '@' + (c.updated_at || ''), info = cache[key];
        if (info === undefined && opened < 12 && Date.now() - Date.parse(c.updated_at || 0) < 21 * 86400000) {
          opened++;
          try { info = txInfo((await vget('/api/v2/conversations/' + c.id)).conversation); }
          catch (e) { if (refused(e)) { stop = true; break; } info = null; }
          cache[key] = info || false;
          await sleep(1500 + Math.random() * 1500);
        }
        if (!info) continue;
        if (info.side === 'buyer') out.buys.push(Object.assign({ conv: c.id, who: who }, info));
        else if (info.status === 'offer' && info.offer) out.offers.push({ site: 'vinted', title: info.title, offer: info.offer, buyer: who, expires: null, url: 'https://www.vinted.com/inbox/' + c.id, at: c.updated_at || '' });
      }
      var ks = Object.keys(cache); if (ks.length > 500) ks.slice(0, ks.length - 400).forEach(function (k) { delete cache[k]; });
      lset(HQCONV, cache);
    } catch (e) { if (refused(e)) stop = true; out.diag.inboxErr = String(e.message || e).slice(0, 160); }
    if (!stop) {
      try {
        var r = await vfetch('/api/v2/notifications?page=1&per_page=30', { headers: { accept: 'application/json' }, credentials: 'include' });
        if (r.ok) {
          var nj = await r.json(), list = nj.notifications || nj.items || []; out.notesOk = true;
          if (list[0]) out.diag.noteKeys = Object.keys(list[0]).slice(0, 40);
          out.notes = list.map(function (x) { return { id: x.id, text: String(x.body || x.text || x.message || x.title || '').replace(/<[^>]+>/g, ' ').slice(0, 240),
            at: x.updated_at || x.created_at || x.created_at_ts || '', title: String(x.subject_title || x.item_title || '').slice(0, 100), read: !!x.is_read, link: x.link || x.url || '' }; });
        } else { out.notesOk = false; out.diag.notesStatus = r.status; if (r.status === 403 || r.status === 429) stop = true; }
      } catch (e) { out.notesOk = false; out.diag.notesErr = String(e.message || e).slice(0, 160); }
    }
    if (stop) { st.stopDay = d.toDateString(); lset(HQKEY, st); out.diag.stopped = 'Vinted refused a read - no more dashboard reads today'; }
    await local('POST', '/hq', out);
  }
  /* ---- 0.3.0 (2026-11-17): keep Mojonator's Vinted links and "eBay + Vinted" marks current, from this always-open tab.
     Why: Mojonator only learned about Vinted listings when its own sync was run, and that had not happened since Nov 8.
     A cassette then sold on Vinted with a twin live on eBay and the program had nothing to go on.
     Every 15 minutes this reads the profile (listings + sold orders), tells the local program what is on Vinted, and - when
     something changed - runs Mojonator's own Vinted sync (vinted-merge.js syncAll: links listings by exact eBay item number
     from the listing runner's records, marks those live on both sites; a title match is never a link, only an alert) and saves data.json with the GitHub token from the program's config.json. The backup PC gives the main PC
     20 minutes to do it first. Nothing is written between :12 and :30 (the hourly eBay sync commits at :17). */
  var SYNC_EVERY = 15 * 60 * 1000, XKEY = '__mojo_xsync', CKEY = '__mojo_vconv';
  /* 0.3.4 (2026-11-27): a Vinted bundle sale email shows only its first item. Vinted's messages hold the whole order (every item id),
     so the helper reads recent sales there and hands them to the program, which takes every item with an exact eBay pair off eBay.
     Each conversation is read once and kept here (keyed by its last change), so later reads only open changed ones. */
  function convCache() {
    var m = lget(CKEY, {}), dirty = false;
    return { get: function (k) { return m[k]; }, set: function (k, v) { m[k] = v; dirty = true; },
      save: function () { if (!dirty) return; var ks = Object.keys(m); if (ks.length > 600) ks.slice(0, ks.length - 500).forEach(function (k) { delete m[k]; }); lset(CKEY, m); } };
  }
  function slimOrders(list) { return (list || []).map(function (o) { return { txId: o.txId, itemIds: o.itemIds, side: o.side, sale: o.sale, statusCode: o.statusCode, date: o.date, title: o.title, status: o.status, price: o.price }; }); }
  async function quickOrders() {
    if (typeof MojoVinted === 'undefined' || !MojoVinted.readOrders) return;
    var c = convCache(), list = await MojoVinted.readOrders(vget, { cache: c, days: 3, pages: 1 }); c.save();
    await local('POST', '/orders', { orders: slimOrders(list) });
  }
  function lget(k, d) { try { var v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; } catch (e) { return d; } }
  function lset(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  async function vget(url) { var r = await vfetch(url, { headers: { accept: 'application/json' }, credentials: 'include' }); if (!r.ok) throw new Error('Vinted ' + r.status + ' on ' + url.split('?')[0]); return r.json(); }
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
  async function mojoSync() {
    var st = lget(XKEY, {});
    if (Date.now() - (st.at || 0) < SYNC_EVERY) return;
    if (typeof MojoVinted === 'undefined' || !MojoVinted.syncAll) return;
    if (/\/items\/(new|\d+\/edit)|\/checkout/.test(location.pathname)) return;
    st.at = Date.now(); lset(XKEY, st);
    var cc = convCache(), snap = await MojoVinted.collect(vget, MEMBER, runnerLog(), { cache: cc, days: 60 }); cc.save();
    snap.vintedOnly = lget('__mojo_vinted_only_log', []);
    if (!snap.wardrobe.length) return;
    var out = { items: snap.wardrobe.map(function (o) { return { id: o.id, title: o.title, closed: o.closed, closing: o.closing, hidden: o.hidden, url: o.url, photos: o.photos,
      favs: o.favs, views: o.views, created: o.created, price: o.price }; }), orders: slimOrders(snap.orders) }; // 0.4.0: counts for the dashboard
    var cfg = null; try { cfg = await local('GET', '/ghtoken'); } catch (e) {}
    var hash = hashOf(snap), need = hash !== st.hash || Date.now() - (st.synced || 0) > 12 * 3600 * 1000;
    if (cfg && cfg.token && cfg.repo && need) {
      if (hash !== st.pendingHash) { st.pendingHash = hash; st.pendingSince = Date.now(); }
      var wait = cfg.role === 'backup' ? 20 * 60 * 1000 : 0, min = new Date().getMinutes();
      if (Date.now() - st.pendingSince >= wait && !(min >= 12 && min < 30)) {
        try {
          var rep = await pushMojonator(cfg, snap);
          st.hash = hash; st.synced = Date.now();
          out.sync = (rep.changed ? 'saved' : 'up to date') + ': ' + rep.listings + ' listings, ' + (rep.runnerLinked + rep.autoLinked.length) + ' linked, ' + rep.crossMarked.length + ' marked eBay + Vinted, ' + rep.pending.length + ' to confirm, ' + rep.newSales.length + ' new sale(s)';
          out.marked = rep.crossMarked; var items = rep._items; delete rep._items;
          out.unsure = settleUnsure(rep.unsure, items);
        } catch (e) { out.sync = 'FAILED ' + String(e.message || e); }
      }
    }
    if (cfg && cfg.token && cfg.repo && out.unsure === undefined && Object.keys(lget(UKEY, {})).length) {
      try { out.unsure = settleUnsure([], (await readData(cfg)).data.items); } catch (e) {}
    }
    lset(XKEY, st);
    try { await local('POST', '/wardrobe', out); } catch (e) {}
  }
  setTimeout(tick, 15000); setInterval(tick, EVERY);
})();
