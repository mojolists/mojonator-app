# Mojo Crosslist Sync

Keeps eBay and Vinted in step for discs listed on both. Runs on one always-on Windows PC (the X51).

Every 10 minutes it asks eBay for new orders and reads new Vinted "You sold an item" emails
(mojolists.recycled, read-only). A sale is matched to its Mojonator record by eBay item number
or by the Vinted photo code in the email.

| Mode | What it does |
|---|---|
| `watch` (default) | Changes nothing. Sends a phone alert with the link to remove the other listing yourself. |
| `live` | eBay sale: hides the Vinted listing through Chrome (`vinted-hider.user.js`). Vinted sale: sets the eBay listing to quantity 0. Checks each one and alerts if it did not work. |

To pause it, set `"mode": "watch"` in `config.json` and restart the program.

## Files
- `crosslist-sync.exe` - the program. `Test-connections.bat` runs `crosslist-sync.exe --test` (checks every login, replays the last 7 days, changes nothing).
- `config.json` - settings and logins. Never share this file.
- `vinted-hider.user.js` - Tampermonkey script for Chrome on the same PC, signed in to vinted.com.
- Written while running: `crosslist.log` (everything), `actions.csv` (every action or would-be action), `state.json`.

## Alerts
ntfy topic in `config.json`; optional `alert_email`. The outside watchdog (healthchecks.io) is pinged every cycle and
alerts when the pings stop or a cycle fails.

## Not built yet
- The twice-daily full comparison of both sites.
- Writing Vinted sales into Mojonator (Mojonator still learns of them through its own Vinted sync).

Tests: `python tests/test_crosslist.py path/to/data.json`

## Backup PC (0.2.0)

A second copy can run on another always-on PC with `"role": "backup"` in its `config.json` (plus `"mode": "live"`, a `pc_name`
for alert wording, and its OWN `healthcheck_url` or a blank one - never the main PC's, or a dead main PC would look alive).

The backup watches the same eBay orders and Vinted sale emails, but leaves each sale alone for `backup_delay_minutes` (20).
Then it checks the real listing: if the eBay quantity is already 0, or the Vinted listing is already hidden/gone, it does nothing
and says nothing. If the listing is still for sale it does the job itself and sends a `BACKUP ...` alert, which means the main PC
missed one and needs a look. It needs the same Tampermonkey script in a signed-in Vinted tab in Chrome on the backup PC.
Alerts the main PC already sent are not repeated (it reads the ntfy channel to check).

Easiest set-up: copy the main PC's `config.json` unchanged and start the program with `Start-backup.bat`
(`crosslist-sync.exe --backup --live`). In the backup role the program ignores `healthcheck_url` and pings only
`backup_healthcheck_url` (blank by default).

## 0.3.5 (2026-11-29) - a Vinted sale takes ONE copy off a multi-quantity eBay listing
- A cross-listed item whose eBay listing has more than one copy (e.g. qty 2 after a second identical disc came in) now loses
  exactly one copy when the Vinted copy sells: 2 -> 1, checked on eBay afterwards. One copy left still goes to 0 as before.
  (ReviseInventoryStatus Quantity is the new AVAILABLE quantity - eBay adds QuantitySold back itself.)
- The success alert says so: "One copy taken off eBay (quantity 2 -> 1) and checked - 1 still for sale there."
- Backup PC: before acting it looks for the main PC's "Sold on Vinted, off eBay" alert for that title and does nothing if it is
  there, so a 2 -> 1 is never repeated as 1 -> 0. If it cannot read the alert history and the listing still has more than one
  copy, it alerts instead of changing anything.
- The backstop no longer skips multi-copy listings with an alert - it takes one copy off the same way.

## 0.3.4 (2026-11-27) - Vinted bundles: every item comes off eBay
A Vinted bundle sale email shows only its first item, so only that one came off eBay. Now three more signals catch
every item of a Vinted sale, and each acts only on an exact Mojonator pair (listing-runner link, Doug-confirmed link,
or marked live on both sites):
- the Vinted order itself: the browser helper (vinted-hider 0.3.4) reads recent sales from Vinted's messages, with every
  item id, and posts them to `/orders`. A sale email makes the program ask the helper for them at once (`want_orders`).
- the Vinted profile: a listing the helper sees closed as sold.
- Mojonator's own "sold on Vinted" mark (backstop, every cycle).
Recent sales only (7 days). Already off eBay = recorded quietly. More than one copy left on eBay = alert, never zeroed.
A title-only link = alert, never changed. More than 40 in one cycle = stop and alert. New file: vinted-orders.json.
Mojonator (vinted-merge.js v8) reads sold orders from Vinted's messages too, since /api/v2/my_orders is gone.

## 0.3.3 (2026-11-19) - every sale says something

A sale that needed nothing is no longer silent, on either site, so a quiet phone never has to be read as "it worked":

- `Sold on eBay, not cross-listed: <title>` - the eBay item is not marked as cross-listed and no active Vinted listing has its title.
- `Sold on Vinted, not on eBay: <title>` - the Vinted item is not marked as cross-listed and no live eBay listing has its title.

Normal priority, live mode only, sent once per sale. The backup PC sends the same title about 20 minutes later only if the main PC has not.
`"notify_every_sale": false` in config.json turns these off (handled-sale confirmations and problem alerts are unaffected).

## 0.3.2 (2026-11-18) - a handled sale always says so

Before this, a cross-listed sale that was handled correctly produced no alert at all, so silence could mean "handled" or
"never seen". Now every handled sale sends one normal-priority alert with the item's location:
`Sold on Vinted, off eBay: <title>` or `Sold on eBay, off Vinted: <title>`. The backup PC sends the same confirmation
20 minutes later only if the main PC has not already sent it (so it also covers a main PC on an older version).
Problems still arrive as high-priority alerts. `"notify_success": false` in config.json turns the confirmations off.

## 0.3.1 (2026-11-17) - only MARKED items are ever changed; marks come from exact ids

What went wrong: a cassette sold on Vinted while the same title was live on eBay. The program only knows a Vinted listing through
its link in Mojonator, and Mojonator's Vinted sync had not run since Nov 8, so listings made after that - including 9 CDs that
really were cross-listed - were unknown to it.

The rule (Doug, 2026-11-17): **a matching title is never proof.** The same title is often another copy, another condition, or a
multi-quantity listing (the Criterion Princess Bride). The program must KNOW which item is cross-listed.

1. **A mark is an exact pair**: eBay item number <-> Vinted listing id, recorded when the listing is made.
   - Listing runs: the runner records the pair; `node tools/mark-run.js data.json pairs.json` writes it into Mojonator right
     after the run (required step, see tools/README.md), and the Chrome helper on the PC where the run was made does the same
     within 15 minutes as a second line.
   - The Chrome helper (`vinted-hider.user.js` 0.3.1) runs Mojonator's Vinted sync from the always-open Vinted tab every 15
     minutes when Vinted changed (GitHub token from this program's `config.json`, 127.0.0.1 only), so Mojonator no longer
     depends on anyone running a sync. Never at :12-:30 past the hour. The backup PC gives the main PC 20 minutes first.
2. **Only marked items are acted on.** Vinted sale of a marked item -> its eBay listing goes to quantity 0. eBay sale of a marked
   item -> its Vinted listing is hidden. Nothing else is ever ended or hidden.
3. **Unmarked sale, same title live on the other site -> alert only**, naming the listing(s): "Sold on Vinted - on eBay too?" /
   "Sold on eBay - on Vinted too?". Doug decides. No title on the other site -> log line, no alert.
4. **"Is this cross-listed?"** - once per new Vinted listing whose title is also live on eBay and that has no mark (e.g. listed by
   hand). Link it in Mojonator (Vinted, Needs confirmation) or tell Claude; until then the program will not touch it.

Updating a PC: replace `crosslist-sync.exe` (close the window first, start it again after), and let Tampermonkey update the helper
(or open `vinted-hider.user.js` from GitHub once and press Update). `/status` shows `version`, `live_ebay_unlinked`, `vinted_seen`.

## 0.3.6 (2026-12-07) - a Vinted sale with spare copies on eBay goes straight back up on Vinted
- Vinted sale of a cross-listed item: one copy comes off eBay as before. If the eBay listing still has copies after that, the
  Chrome helper (vinted-hider.user.js 0.3.8) copies the sold Vinted listing as a new one - same title with the eBay SKU at the end,
  description, photos, whole-dollar price and condition - and records the new listing against that eBay item number, so its own
  sale is handled like any cross-listed sale. Alert: "Back up on Vinted: <title>". Once per sold listing; 1-3 min between relists.
- A Vinted-only copy whose spare copies are on an eBay listing (Mojonator field `relistEbayItemId` on the Vinted record) is relisted
  the same way when it sells; eBay is not changed (that copy was never counted there). Main PC only.
- eBay sale of a cross-listed item when the eBay listing still has copies: the Vinted listing is left up (it is one of those copies).
- Not in watch mode. Off switch: `"relist_on_vinted": false`. Delay after the sale: `relist_delay_minutes` (5).
- Failure: retried once after 20 min, then a high alert "Relist on Vinted failed: <title>". Not done after 45 min: "Relist on Vinted waiting".
- Tests: `python tests/test_relist.py path/to/data.json` (and the older tests/test_crosslist.py still pass).

## 0.4.0 - Garage HQ dashboard (2026-12-10) - REMOVED in 0.4.7
On the main PC the program now also builds the Garage HQ dashboard (https://mojolists.com/mojonator-app/hq/) every ~10 minutes, read-only:
eBay sales / to pack / shipped / your purchases / messages / Best Offers (hourly: listings with watchers, views if the eBay sign-in allows),
Vinted pickup and "should have arrived" emails from the Gmail inbox, and the Vinted inbox / purchases / offers / notifications that the
browser helper (0.4.0) reads once an hour in the daytime. The data is encrypted on this PC and published as hq.enc on the hq-data branch.
The first run sends "Your Garage HQ dashboard link" to the phone: open it once on each device. The 2-day Vinted report windows alert the phone
when they open, at 24 h left and at 6 h left, until "Got it" is tapped on the page. Optional config: "hq": {"token": "...", "enabled": true}.

## 0.4.6 + helper 0.5.0 (2026-12-17) - no Vinted reads on a clock
Doug: "You were already supposed to convert everything to using email reads... fix this now". Before this, the Chrome helper read
the whole Vinted closet and inbox every 15 minutes on BOTH PCs around the clock, read the inbox, conversations and notifications
hourly for the dashboard, and reloaded the Vinted page every ~30 minutes. Now:
- **Sales**: from the Vinted sale and shipping-label emails, in All Mail AND Trash (Doug trashes mail as it comes in).
  Only exact eBay <-> Vinted pairs are acted on, as before. A label email never acts by title; it only asks for one closet read.
- **Closet read** (the only Vinted read left, apart from hide/relist themselves): once, 2-9 random minutes after the program asks
  (`want_sync` in /queue), never at :12-:30. The main PC asks after a Vinted sale or shipping-label email, after a hide, after a
  relist, and when a listing run's new pairs reach Mojonator without photos. The backup PC asks only when it had to act or alert
  itself (the main PC was silent). The inbox, conversations and notifications are never requested.
- **Listing-run pairs**: the helper in the Chrome where the run was made sends the NEW pairs to Mojonator straight from its run
  records (like tools/mark-run.js), with no Vinted read.
- **Dashboard**: Vinted messages, purchases, lost-package dates and offers come from Doug's Vinted emails. The browser helper's
  hq-vinted.json is no longer used. Vinted favorites/views on the dashboard only change when the closet is read at an event.
- **Page reload**: only when the program on that PC cannot be reached (at most hourly), or before Vinted work on a page more than
  6 hours old.
- Mojonator Vinted Sync userscript 1.1.0: manual only ("Sync now" / the button), no 30-minute timer.
- Not verified against real emails: the wording of Vinted's "new message" and purchase emails (the dashboard's mailKinds list shows
  how each recent email was classified).

## 0.4.7 (2026-12-18) - Garage HQ dashboard removed
The dashboard is gone: the `hq/` page, `hq.py` (data builder, encryption, publishing, "Got it" reads), `tests/test_hq.py`, and the
dashboard hooks in `crosslist.py` (the build step at the end of each cycle, `GET /hq-link`, `POST /hq`, and the dashboard-only fields
stored with closet items and helper orders). The program no longer makes the dashboard's eBay calls (messages, Best Offers, active
listings, pictures) or its wide Gmail read of Vinted emails, and no longer publishes anything.
- Also gone with it: the phone alerts for the Vinted lost-package / 2-day report windows on purchases. They were built from the
  dashboard's email read and pointed at the dashboard page.
- Unchanged: eBay order checks, Vinted sale and shipping-label emails, exact-pair matching, hide / take-one / relist, the backstop,
  the backup role, every sale alert, the watchdog ping, and all other helper endpoints. `vinted-hider.user.js` (0.5.0) and
  `vinted-merge.js` are untouched; the helper still sends favorites / views / price with a closet read and the program now drops them.
- Left behind on a PC that ran 0.4.x, unused: `hq-cache.json`, `hq-vinted.json`, the `hq` entry in `state.json`, and an optional
  `"hq"` block in `config.json`. All can stay or be deleted.
- To bring the dashboard back: commit 8a33458 (release crosslist-sync-build-26) is the last version with it.
- Tests: `python tests/test_crosslist.py path/to/data.json`, `python tests/test_relist.py path/to/data.json`.

## 0.4.8 + helper 0.5.1 (2026-12-18) - Doug's rules built in

- **Exact pairs on every path.** An eBay order, a Vinted sale email and the backstop all act ONLY on an exact eBay item
  number <-> Vinted id pair (`vintedMatch` `runner` or `confirmed`; a `crossStatus` alone no longer counts). A record linked
  by title (`auto`) gets one high alert ("Sold on eBay - on Vinted too?" / "Sold on Vinted - on eBay too?") and nothing changes.
- **No title fallback for sale emails.** When the photo in a Vinted sale email is not recognized, the program no longer
  acts on a single title match. It alerts, and the closet read it already asks for settles it by the listing id (backstop).
- **Delete, never hide.** After an eBay sale the helper deletes the Vinted listing (`POST /api/v2/items/{id}/delete`),
  checks its edit form answers 404, and reports `deleted: true`. A listing already sold on Vinted is never deleted.
  A listing an older helper left hidden is deleted too. No hide request is sent. If the delete fails the alert says
  "Delete on Vinted" and the helper tries again on its next check-in. Program 0.4.8 with an older helper still works and
  raises "Vinted helper is out of date"; helper 0.5.1 with program 0.4.6 works too (its alert text still says "hidden").
- Tests (no Vinted, no eBay, made-up items): `python3 tests/test_crosslist.py <data.json>`, `python3 tests/test_relist.py <data.json>`,
  `node tests/helper-takedown.test.js`.
- **eBay sync every hour (0.4.8).** Mojonator's eBay sync is scheduled on GitHub at :17 and :47, but GitHub skips most
  scheduled runs for that repo (Dec 14-18: 1.7 to 12.7 hours apart). The main PC now asks GitHub to run it
  (`POST .../actions/workflows/ebay-sync.yml/dispatches`) when `lastSync` in data.json is older than
  `ebay_sync_kick_minutes` (default 50; 0 = off), once, and only between :13 and :24. The token in config.json needs the
  **Actions: read and write** permission on mojolists/mojonator for this; without it GitHub answers 403, Doug gets one
  alert a week, and nothing else changes. Live mode, main role only.
