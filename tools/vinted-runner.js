/* MOJO VINTED RUNNER v1 — saved 2026-11-07 (the low-token eBay -> Vinted listing route, proven 2026-11-06/07).
   Runs inside Doug's signed-in vinted.com tab (his Chrome). Posts straight to Vinted's own API — no clicking
   through the form — a random gap between listings (v5: never a fixed gap), and keeps its progress in localStorage so a run survives the
   tool call that started it and can be resumed.

   LOAD (one call):  inject this file's text into the vinted.com tab (or let the userscript @require it).
   RUN:              MojoVintedRunner.start(jobs)            -> starts in the background, returns at once
   CHECK (once, at the end):  MojoVintedRunner.status()       -> {done, errors, left, finished}
   AFTER:            MojoVintedRunner.dupCheck()              -> duplicate active titles on the profile
                     then end the eBay listings in ONE call:  python3 ebaytrade.py end <ids...>  (tools/ebaytrade.py)
                     then the pull sheet (by eBay SKU/crate).

   EVERY job must also carry  ebayQty: <eBay available quantity, must be >= 1>  and  photosChecked: true
   (main photo viewed and it matches the title) — start() refuses the whole run otherwise. See tools/README.md step 0.
   job = { ebayItemId:'3667…', sku:'GBA' (REQUIRED — his eBay SKU/crate), title:'…', description:'…', price:3, condition:'very good'|'good'|'new',
           media:'CD'|'DVD'|'Blu-ray'|'Cassette', catalogId:3039 (optional override), photos:['https://i.ebayimg.com/…'] }
   Rules baked in (Doug's standing rules for Vinted runs):
     - photos in the order given — put the FRONT cover first; every photo is padded to a 3:4 portrait frame (never trimmed)
     - conditions (Doug 2026-11-21, supersedes 2026-11-14): like new -> Very good (2); very good -> Very good (2); good -> Good (3);
       sealed/new -> New with tags (6). "New without tags" (1) is used ONLY when a job says 'new without tags' in so many words,
       which is for the single items Doug names before a run - never for a plain Like New.
     - the eBay SKU is appended to the end of every title as " - SKU" (Vinted has no SKU field; he reads it
       off the sale when printing the label). Rule from 2026-11-08, new listings only — existing ones untouched
     - package size Small (1); price rounded to the nearest whole dollar (always, Dec 6 2026)
     - pacing (Doug 2026-11-21 / 2026-12-13 "randomize ... time between each"): the wait after every listing is drawn at random,
       default 3 to 7 minutes (his Dec 14 "3 to 7 minutes is better"); start(jobs,{gapMinSec,gapMaxSec}) sets another range for a
       run, but a fixed or near-fixed gap (range under 60 s) or a gap under 60 s is REFUSED - check with Doug first
     - results: localStorage '__vrun' {done:[{e,v,n}],errors:[…]} (read by the Mojonator Vinted Sync userscript)
       and '__mojo_vinted_log' [{vintedId, ebayItemId, title, price, listedAt}] — the sync links each new
       listing to its Mojonator item by eBay item number within a minute (decision 4: written at list time).
   Description style he accepted: eBay title as first line + UPC + tracklist + "Original case with front and back inserts."
   v3 VINTED-ONLY jobs (Mojo Lister 0.8.22 "Vinted" checkbox, exported by Upload All as a vinted-*.json job file):
     { vintedOnly:true, draftId:'d-…', sku, title, description, price (rounded to the nearest whole dollar), condition, media, catalogId, upc, photos, photosChecked }
     No eBay listing exists, so ebayItemId/ebayQty are not required and nothing is ended on eBay. photosChecked stays
     false in the file — set it true per job only after the main photo is checked against the title. DVD/Blu-ray jobs
     arrive with catalogId null. These descriptions carry NO case line (Doug swaps broken cases). Results also go to
     localStorage '__mojo_vinted_only_log' [{vintedId, draftId, sku, upc, title, price, listedAt}]. */
(function () {
  'use strict';
  var CATALOG = { CD: 3039 };            // DVD / Blu-ray / Cassette: capture once with captureCatalog(), then add here
  var COND = { 'new': 6, 'new with tags': 6, 'sealed': 6, 'new without tags': 1, 'like new': 2, 'very good': 2, 'good': 3 };  // Like New -> Very good (Doug 2026-11-21); 1 = New without tags only when a job names it
  /* v5 pacing: no fixed gap anywhere. Each wait is a random whole number of seconds inside the run's range. */
  var GAP_DEFAULT = { min: 180, max: 420 }, GAP_FLOOR = 60, GAP_SPREAD = 60;
  function paceOf(opts) {
    var has = opts && (opts.gapMinSec != null || opts.gapMaxSec != null);
    if (!has) return { min: GAP_DEFAULT.min, max: GAP_DEFAULT.max };
    var mn = Number(opts.gapMinSec), mx = Number(opts.gapMaxSec);
    if (!isFinite(mn) || !isFinite(mx)) return { error: 'give both gapMinSec and gapMaxSec, or neither' };
    if (mn < GAP_FLOOR) return { error: 'gap under ' + GAP_FLOOR + ' s' };
    if (mx - mn < GAP_SPREAD) return { error: 'that is a fixed gap (range under ' + GAP_SPREAD + ' s) - gaps must be random; check with Doug before a fixed pace' };
    return { min: Math.round(mn), max: Math.round(mx) };
  }
  function nextGapMs(st) {
    var p = (st && st.pace && st.pace.max - st.pace.min >= GAP_SPREAD && st.pace.min >= GAP_FLOOR) ? st.pace : GAP_DEFAULT;
    return (p.min + Math.floor(Math.random() * (p.max - p.min + 1))) * 1000;
  }
  function waitThenStep() {
    var st = load(RUN_KEY, null), ms = nextGapMs(st);
    if (st) { st.gaps = (st.gaps || []).concat(Math.round(ms / 1000)).slice(-200); st.nextAt = new Date(Date.now() + ms).toISOString(); saveK(RUN_KEY, st); }
    timer = setTimeout(step, ms);
  }
  var RUN_KEY = '__vrun', LOG_KEY = '__mojo_vinted_log', CAP_KEY = '__vcap';
  var timer = null;

  // Rule (Doug, Dec 6 2026): every Vinted price is a whole dollar, rounded to the nearest (half up), whatever price a job carries.
  function wholeDollar(p) { var n = Number(p); if (!isFinite(n) || n <= 0) throw new Error('bad price ' + p); return Math.max(1, Math.floor(n + 0.5 + 1e-9)); }
  function load(k, d) { try { var v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; } catch (e) { return d; } }
  function saveK(k, v) { localStorage.setItem(k, JSON.stringify(v)); }
  function uuid() { return (crypto.randomUUID ? crypto.randomUUID() : 'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, function () { return (Math.random() * 16 | 0).toString(16); })); }
  function csrf() { var m = document.documentElement.outerHTML.match(/CSRF_TOKEN\\?"[:,]\\?"([0-9a-f-]{36})/); return m ? m[1] : ''; }
  function anon() { var m = document.cookie.match(/(?:^|;\s*)anon_id=([^;]+)/); return m ? decodeURIComponent(m[1]) : ''; }
  function headers(json) {
    var h = { 'Accept': 'application/json, text/plain, */*', 'X-CSRF-Token': csrf(), 'X-Upload-Form': 'true', 'Locale': 'en-US' };
    var a = anon(); if (a) h['X-Anon-Id'] = a;
    if (json) h['Content-Type'] = 'application/json';
    return h;
  }

  /* ---- photo framing (2026-11-16): NO trimming. Doug's photos are already framed; the old backdrop crop
     made them wide and Vinted's tall (3:4) tiles then chopped the sides off the case. Each photo is now
     padded with white top/bottom (or sides) to a 3:4 portrait frame so the whole case shows. */
  function cropBlob(blob) {
    return createImageBitmap(blob).then(function (bmp) {
      var W = bmp.width, H = bmp.height, TW = W, TH = Math.round(W * 4 / 3);
      if (H > TH) { TH = H; TW = Math.max(W, Math.round(H * 3 / 4)); }
      var o = document.createElement('canvas'); o.width = TW; o.height = TH; var x = o.getContext('2d');
      x.fillStyle = '#ffffff'; x.fillRect(0, 0, TW, TH); x.drawImage(bmp, Math.round((TW - W) / 2), Math.round((TH - H) / 2));
      return new Promise(function (res) { o.toBlob(function (bb) { res({ blob: bb || blob, box: { pad: true, W: W, H: H, TW: TW, TH: TH } }); }, 'image/jpeg', 0.92); });
    });
  }
  function bigEbay(u) { return String(u).replace(/s-l\d+(\.\w+)$/, 's-l1600$1').replace(/\$_\d+\.(jpe?g|png|webp)/i, '$$_57.$1'); } // $_1 is a 400 px thumbnail; $_57 is full size

  function uploadPhoto(url, i, tempUuid) {
    return fetch(bigEbay(url)).then(function (r) { if (!r.ok) throw new Error('photo ' + r.status); return r.blob(); })
      .then(cropBlob).then(function (c) {
        var fd = new FormData();
        fd.append('photo[type]', 'item'); fd.append('photo[file]', new File([c.blob], 'p' + i + '.jpg', { type: 'image/jpeg' })); fd.append('photo[temp_uuid]', tempUuid);
        return fetch('/api/v2/photos', { method: 'POST', headers: headers(false), body: fd, credentials: 'include' });
      }).then(function (r) { return r.text().then(function (t) { if (!r.ok) throw new Error('photo upload ' + r.status + (/<html/i.test(t) ? ' (Vinted check page — stop and let Doug clear it)' : '')); return JSON.parse(t); }); });
  }

  function listOne(job) {
    job.price = wholeDollar(job.price);
    var media = job.media || 'CD', cat = job.catalogId || CATALOG[media];
    if (!cat) return Promise.reject(new Error('no Vinted catalog id for ' + media + ' — run captureCatalog() once'));
    var cond = COND[String(job.condition || 'very good').toLowerCase()];
    if (!cond) return Promise.reject(new Error('unknown condition "' + job.condition + '"'));
    if (!job.photos || !job.photos.length) return Promise.reject(new Error('no photos'));
    var sku = String(job.sku || '').trim();
    if (!sku) return Promise.reject(new Error('no SKU — every Vinted title must end with its eBay SKU'));
    var tail = ' - ' + sku, fullTitle = String(job.title).trim();
    if (fullTitle.slice(-tail.length).toLowerCase() !== tail.toLowerCase()) fullTitle += tail;
    job.title = fullTitle;
    var tu = uuid(), ids = [];
    return job.photos.reduce(function (p, u, i) { return p.then(function () { return uploadPhoto(u, i, tu).then(function (j) { ids.push(j.id); }); }); }, Promise.resolve())
      .then(function () {
        var body = { item: { id: null, currency: 'USD', temp_uuid: tu, title: job.title, description: job.description, brand_id: null, brand: null, catalog_id: cat, isbn: null, ai_photo: false,
          price: String(wholeDollar(job.price).toFixed(2)), package_size_id: 1, shipment_prices: { domestic: null }, color_ids: [],
          assigned_photos: ids.map(function (id) { return { id: id, orientation: 0, ai_detected: false, digital_source_type: [], c2pa_read_error: 'other' }; }),
          measurement_length: null, measurement_width: null, item_attributes: [{ code: 'condition', ids: [cond] }], manufacturer: null, manufacturer_labelling: null },
          push_up: false, parcel: null, upload_session_id: tu };
        return fetch('/api/v2/item_upload/items', { method: 'POST', headers: headers(true), body: JSON.stringify(body), credentials: 'include' });
      }).then(function (r) { return r.text().then(function (t) { var j; try { j = JSON.parse(t); } catch (e) { throw new Error('create ' + r.status + ' (not JSON — Vinted check page?)'); } if (!r.ok || !j.item || !j.item.id) throw new Error('create ' + r.status + ' ' + t.slice(0, 160)); return { id: j.item.id, n: ids.length }; }); });
  }

  function step() {
    var st = load(RUN_KEY, null); if (!st || st.stopped || st.finished || !Array.isArray(st.jobs)) return;
    var doneIds = {}; (st.done || []).forEach(function (d) { doneIds[d.e] = 1; }); (st.errors || []).forEach(function (d) { doneIds[d.e] = 1; });
    var job = (st.jobs || []).filter(function (j) { return !doneIds[jobKey(j)]; })[0];
    if (!job) { st.finished = new Date().toISOString(); st.current = null; saveK(RUN_KEY, st); return; }
    st.current = jobKey(job); st.heartbeat = new Date().toISOString(); saveK(RUN_KEY, st);
    listOne(job).then(function (res) {
      var s2 = load(RUN_KEY, st); s2.done = s2.done || []; s2.done.push({ e: jobKey(job), v: res.id, n: res.n }); s2.current = null; saveK(RUN_KEY, s2);
      if (job.vintedOnly) { var vl = load('__mojo_vinted_only_log', []); vl.push({ vintedId: String(res.id), draftId: String(job.draftId), sku: job.sku, upc: job.upc || '', title: job.title, price: Number(job.price), listedAt: new Date().toISOString() }); saveK('__mojo_vinted_only_log', vl); }
      else { var lg = load(LOG_KEY, []); lg.push({ vintedId: String(res.id), ebayItemId: String(job.ebayItemId), title: job.title, price: Number(job.price), listedAt: new Date().toISOString() }); saveK(LOG_KEY, lg); }
      waitThenStep();
    }).catch(function (e) {
      var s2 = load(RUN_KEY, st); s2.errors = s2.errors || []; s2.current = null;
      var fatal = /check page|not JSON|401|403|429/.test(e.message);
      s2.errors.push({ e: jobKey(job), title: job.title, msg: e.message, fatal: fatal });
      if (fatal) { s2.stopped = 'stopped on: ' + e.message + ' — clear Vinted\'s check, then MojoVintedRunner.resume()'; s2.errors.pop(); s2.lastError = e.message; }
      saveK(RUN_KEY, s2);
      if (!fatal) waitThenStep();
    });
  }

  /* v3 (2026-11-14): Vinted-only items from Mojo Lister's Vinted checkbox have no eBay listing.
     They carry vintedOnly:true + draftId instead of ebayItemId/ebayQty; the photo check still applies. */
  function jobKey(j) { return j.ebayItemId ? String(j.ebayItemId) : (j.vintedOnly && j.draftId ? 'draft:' + j.draftId : ''); }

  var api = {
    version: 'v5',
    /* Start a run. Jobs already done in the current __vrun are skipped, so calling start() again with the
       same list resumes. Pass {fresh:true} to begin a new run (the old __vrun is kept under __vrun_prev). */
    start: function (jobs, opts) {
      opts = opts || {};
      var pace = paceOf(opts);
      if (pace.error) return { refused: true, reason: 'Run not started: ' + pace.error, jobs: [] };
      /* GUARD (2026-11-14, after an MC Hammer cassette that had already sold on eBay was listed here and sold again):
         nothing is listed unless every job proves (1) eBay still has a copy to sell and (2) its photos were looked at.
         ebayQty      = eBay's "Available quantity" for the listing, read at pick time (Mojonator item.quantity or
                        Seller Hub). An out-of-stock listing stays in the Active list at 0 - "active" is NOT stock.
         photosChecked = true only after the main photo was viewed and matches the title (artist + album). */
      var okStock = function (j) { return j.vintedOnly ? Boolean(j.draftId) : (Number(j.ebayQty) >= 1 && Boolean(j.ebayItemId)); };
      var bad = (jobs || []).filter(function (j) { return !okStock(j) || j.photosChecked !== true; })
        .map(function (j) { return (jobKey(j) || '?') + ' ' + String(j.title || '').slice(0, 40) + (!okStock(j) ? (j.vintedOnly ? ' [vintedOnly job missing draftId]' : ' [ebayQty missing or 0 - sold out?]') : '') + (j.photosChecked !== true ? ' [photos not checked]' : ''); });
      if (bad.length) return { refused: true, reason: 'Run not started. Fix or drop these jobs first:', jobs: bad };
      var st = load(RUN_KEY, null);
      if (opts.fresh || !st || st.finished || !Array.isArray(st.jobs)) { if (st) saveK(RUN_KEY + '_prev', st); st = { started: new Date().toISOString(), jobs: [], done: [], errors: [] }; }
      var have = {}; st.jobs.forEach(function (j) { have[jobKey(j)] = 1; });
      (jobs || []).forEach(function (j) { if (!have[jobKey(j)]) st.jobs.push(j); });
      st.pace = pace; delete st.stopped; delete st.finished; delete st.nextAt; saveK(RUN_KEY, st);
      clearTimeout(timer); step();
      var leftN = Math.max(0, st.jobs.length - st.done.length - st.errors.length);
      return { queued: st.jobs.length, done: st.done.length, gapSec: [pace.min, pace.max], etaMin: Math.round(Math.max(0, leftN - 1) * (pace.min + pace.max) / 2 / 60) };
    },
    resume: function () { var st = load(RUN_KEY, null); if (!st) return 'nothing to resume'; delete st.stopped; saveK(RUN_KEY, st); clearTimeout(timer); step(); return 'resumed'; },
    stop: function () { clearTimeout(timer); var st = load(RUN_KEY, null); if (st) { st.stopped = 'stopped by hand'; saveK(RUN_KEY, st); } return 'stopped'; },
    /* Compact status — read this ONCE at the end of a run. */
    status: function () {
      var st = load(RUN_KEY, null); if (!st) return { none: true };
      var jobs = st.jobs || [], done = st.done || [], errs = st.errors || [];
      var left = Math.max(0, jobs.length - done.length - errs.length);
      return { started: st.started, finished: st.finished || null, stopped: st.stopped || null, left: left, current: st.current || null,
        gapSec: st.pace ? [st.pace.min, st.pace.max] : null, gaps: st.gaps || [], nextAt: (!st.finished && !st.stopped && st.nextAt) || null,
        done: done.map(function (d) { return d.e + '>' + d.v; }), errors: errs.map(function (e) { return e.e + ': ' + e.msg; }) };
    },
    /* After a run: duplicate active titles on the profile (Doug asked for this after every run). */
    dupCheck: function (memberId) {
      memberId = memberId || '3201332793'; var all = [];
      function page(p) { return fetch('/api/v2/wardrobe/' + memberId + '/items?page=' + p + '&per_page=96&order=newest_first', { headers: { accept: 'application/json' } }).then(function (r) { return r.json(); }).then(function (j) { all = all.concat(j.items || []); var tp = (j.pagination && j.pagination.total_pages) || 1; if (p < tp) return page(p + 1); }); }
      return page(1).then(function () {
        var by = {}; all.filter(function (o) { return !o.is_closed; }).forEach(function (o) { var k = o.title.toLowerCase().replace(/\s+/g, ' ').trim(); (by[k] = by[k] || []).push(o.id); });
        return Object.keys(by).filter(function (k) { return by[k].length > 1; }).map(function (k) { return { title: k, ids: by[k] }; });
      });
    },
    /* One-time: list ONE DVD (or Blu-ray/cassette) by hand through Vinted's form; this records the catalog_id
       it sends (survives the page reload after Upload) in localStorage '__vcap'. Then add it to CATALOG above. */
    captureCatalog: function () {
      var of = window.fetch;
      window.fetch = function (u, o) { try { if (/item_upload\/items/.test(String(u)) && o && o.body) { var b = JSON.parse(o.body); var c = load(CAP_KEY, []); c.push({ at: new Date().toISOString(), title: b.item.title, catalog_id: b.item.catalog_id, package_size_id: b.item.package_size_id }); saveK(CAP_KEY, c); } } catch (e) { } return of.apply(this, arguments); };
      var oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function (m, u) { this.__u = u; return oo.apply(this, arguments); };
      XMLHttpRequest.prototype.send = function (b) { try { if (/item_upload\/items/.test(String(this.__u)) && b) { var j = JSON.parse(b); var c = load(CAP_KEY, []); c.push({ at: new Date().toISOString(), title: j.item.title, catalog_id: j.item.catalog_id, package_size_id: j.item.package_size_id }); saveK(CAP_KEY, c); } } catch (e) { } return os.apply(this, arguments); };
      return 'capturing — submit one listing through the Vinted form, then read localStorage __vcap';
    },
    /* Check the crop on one photo without listing anything. */
    cropTest: function (url) { return fetch(bigEbay(url)).then(function (r) { return r.blob(); }).then(cropBlob).then(function (c) { return c.box; }); },
    CATALOG: CATALOG
  };
  window.MojoVintedRunner = api;
  // no auto-resume on load: a second open Vinted tab must never start posting by itself — call resume().
})();
