# Vinted run tools (saved 2026-11-07)

The low-token eBay → Vinted route, proven on the 2026-11-06/07 CD runs. Nothing here holds a key.

| Step | Tool | Where it runs |
|---|---|---|
| 1. List on Vinted | `tools/vinted-runner.js` (this repo, served at https://mojolists.com/mojonator-app/tools/vinted-runner.js) | Doug's signed-in vinted.com tab (his Chrome) |
| 2. Link to Mojonator | `vinted-sync.user.js` / `vinted-merge.js` (repo root) | same tab — picks up the runner's records within a minute |
| 3. End on eBay | `tools/ebaytrade.py` in the **private** repo `mojolists/mojonator` (copy also in `Mojo Lister\Claude outputs\tools\` on the data PC) | device VM, from the Mojo Lister settings folder |

## Run order (≈8 tool calls per batch, any size)
0. **Pick only stock that still exists — and look at it (added 2026-11-14).** On 2026-11-13 an MC Hammer cassette that had
   sold on eBay four days earlier was listed on Vinted and sold again, and a Fastway tape went up with another band's
   photos. Both checks are now mandatory and the runner refuses a run without them:
   - **Stock:** an eBay listing being *active* proves nothing — with out-of-stock control a sold-out listing stays in the
     Active list at quantity 0. Pick with `tools/vinted-pick.js` in the Mojonator tab (`MojoVintedPick({match:/cassette/i,maxPrice:4.99,count:10})`),
     which only returns records with eBay available quantity ≥ 1 and no sale on them, and put that number in each job as `ebayQty`.
     If picking by hand, read "Available quantity" in Seller Hub for every item.
   - **Photos:** download the main photo of every job and look at it; the artist and album on the case must match the title.
     Only then set `photosChecked: true`. A mismatch is reported to Doug, not listed.
1. Prepare the job list (`ebayQty` and `photosChecked: true` from step 0, eBay item id, **eBay SKU** (required — the runner appends ` - SKU` to the end of every Vinted title, since Vinted has no SKU field; rule from 2026-11-08, new listings only), title, description, Doug's price, condition, media, eBay photo URLs — **front cover first**).
2. In the vinted.com tab: load the runner, then `MojoVintedRunner.start(jobs)` — returns at once; it lists in the background with a random wait after every listing (3 to 7 minutes unless the run sets another range with `{gapMinSec, gapMaxSec}`; a fixed gap is refused).
3. Wait (about 5 min per item at the default pace; `start()` returns `etaMin`), then read `MojoVintedRunner.status()` **once**.
4. `MojoVintedRunner.dupCheck()` — duplicate active titles on the profile.
5. End the whole batch on eBay in ONE call: `cd "$HOME/mnt/Mojo Lister" && python3 "Claude outputs/tools/ebaytrade.py" end <id> <id> …`
6. Pull sheet by eBay SKU/crate for Doug.

Condition map: like new / very good → Very good (2) · good → Good (3) · sealed/new → New with tags (6). Package size Small (1).
CD catalog id 3039. DVD/Blu-ray/cassette: run `MojoVintedRunner.captureCatalog()` and list ONE by hand through the form, then add the id to `CATALOG` in the runner.
If Vinted shows a check page, the runner stops itself — clear it in the browser, then `MojoVintedRunner.resume()`.

## Cross-listing (one disc live on eBay AND Vinted) — added 2026-11-11
- To cross-list, run steps 1–4 above and **skip step 5** (do not end the eBay listing). The runner record links the
  Vinted listing to the item; the next eBay sync sees the eBay listing still live and marks the item `crossStatus: both`.
- One disc = one Mojonator record, whatever happens: `both` → `sold-vinted` (Vinted sale) or
  `sold-ebay-pending-vinted-hide` → `sold-ebay` (eBay sale, then hidden/deleted on Vinted). `double-sale` = sold on both.
- Singles only. Never cross-list a disc that is inside a bundle, or two listings with the same title.
- Hide/unhide a Vinted listing: `PUT /api/v2/items/{id}/is_hidden` with `{"is_hidden":true|false}` and the same
  headers the runner uses (X-CSRF-Token, X-Anon-Id). Verified 2026-11-09.
- The original first-listed date is never changed by a relist, a cross-list or a sale.

## Vinted-only items (Mojo Lister 0.8.22, 2026-11-14)
Drafts with Mojo Lister's **Vinted** box checked never go in the eBay file. Upload All hosts their photos on eBay
Picture Services and writes a `vinted-*.json` job file (copy in `Mojo Lister\data\exports\`). Doug says when to list.
- Jobs carry `vintedOnly: true` + `draftId` — no eBay listing, so no ebayQty check and nothing to end on eBay.
- REQUIRED last step for these too: put each one in the mark-run file as `{ "vintedOnly": true, "vintedId", "draftId", "sku", "upc", "title", "price", "cost" }`. Mojonator then makes it its OWN new record (vinted-merge v7). A new item is never the eBay listing with the same title, even an identical tape - an identical copy going to eBay is handled by Doug raising that listing's quantity.
- Price is what Doug typed (no floor, no $4.99 math), rounded to the nearest whole dollar.
- Conditions: Like New -> Very good (rule of 2026-11-21), Very Good -> Very good, Good -> Good, Brand New -> New with tags, Acceptable -> flagged. "New without tags" only for an item Doug names before the run - set `condition: 'new without tags'` on that job by hand.
- Before `start()`: view each main photo against the title, check edition/UPC against the case photo, fill any
  `needs` (missing SKU, DVD/Blu-ray catalogId, Acceptable grade), then set `photosChecked: true` per job.
- Descriptions: title + UPC + tracklist — NO case line (he swaps broken cases).
- The eBay HTML description is saved in `Mojo Lister\data\ebay-description-library.json` (keyed by UPC) for a later identical item.
- After the run: `dupCheck()`; results also in localStorage `__mojo_vinted_only_log`.

## Marking in Mojonator - REQUIRED last step of every run (2026-11-17)

The crosslist sync tool only acts on items that are MARKED as cross-listed, and a mark is an exact pair of eBay item number and
Vinted listing id - never a matching title (same title = often another copy, another condition, or a multi-quantity listing).
So a run is not finished until its pairs are in Mojonator:

1. Read the pairs once the run is done: `MojoVintedRunner.status().done` ("ebayItemId>vintedId") or localStorage `__mojo_vinted_log`.
2. Save them as pairs.json: `[{ "vintedId": "...", "ebayItemId": "...", "title": "... - SKU", "price": 5 }]`
3. In a clone of mojolists/mojonator: `node <mojonator-app>/tools/mark-run.js data.json pairs.json`, commit, push
   (not between :12 and :30 past the hour - the hourly eBay sync commits at :17).
4. The output must list every job that stays live on eBay under "eBay + Vinted". Anything under NOT LINKED is fixed before
   telling Doug the run is done.

Items ended on eBay after the run (moved, not cross-listed) get the same link; they simply are not marked "eBay + Vinted".
The Chrome helper (crosslist-sync/vinted-hider.user.js) repeats this from the runner's records within 15 minutes as a backstop.


**Prices (rule from Dec 6, 2026):** the runner rounds every Vinted price to the nearest whole dollar (half up, minimum $1) before posting, whatever price a job carries, so no cents ever reach Vinted.

**Pacing (rules from Nov 21 and Dec 13, 2026, built in as runner v5 on Dec 18):** every wait between listings is random. Default 3 to 7 minutes. A run can pass `MojoVintedRunner.start(jobs, {fresh:true, gapMinSec:180, gapMaxSec:420})`; the runner refuses a gap under 60 s or a range narrower than 60 s. `status()` shows the range, the gaps used so far and when the next listing is due.

**Test (no Vinted, made-up items):** `node tools/tests/vinted-runner.test.js`
