#!/usr/bin/env python3
"""Mojo Crosslist Sync - keeps eBay and Vinted in step for items listed on both.

Every few minutes it:
  1. asks eBay for new orders (Trading API GetOrders)
  2. reads new Vinted "You sold an item" emails over IMAP (read-only, never marks them read)
  3. matches each sale to its Mojonator record (eBay item number / Vinted photo code)
     Only items MARKED as cross-listed in Mojonator are ever changed. A sale of an unmarked item whose title is
     also live on the other site gets an alert naming that listing - never an automatic end/hide (0.3.1).
  4. watch mode: logs and alerts what it WOULD do.  live mode: takes ONE copy off the eBay listing
     (quantity 1 -> 0, or e.g. 2 -> 1 on a multi-quantity listing - 0.3.5), or queues the Vinted listing for the browser helper
     (vinted-hider.user.js 0.5.1) to DELETE - never hide (0.4.8, Doug's rule of 2026-12-04)
     0.4.8: every path (eBay order, Vinted sale email, backstop) acts ONLY on an exact eBay item number <-> Vinted id pair.
     An old title-only link, or a sale email whose photo is not recognized, is an alert - never a change.
  5. pings the outside watchdog (healthchecks.io)

A second copy can run on another PC with "role": "backup".  The backup looks at every sale again
backup_delay_minutes later, checks the real listing, and acts only if the main PC has not.

Python standard library only.  Settings: config.json beside the program.
  crosslist-sync            run the service
  crosslist-sync --test     check every connection once, replay the last 7 days, change nothing
"""
import base64, calendar, csv, email, email.policy, html, imaplib, json, os, re, smtplib, ssl, sys, threading, time, traceback
import urllib.error, urllib.parse, urllib.request
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = '0.4.8'
BASE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, 'frozen', False) else __file__))
CONFIG_FILE = os.path.join(BASE, 'config.json')
STATE_FILE = os.path.join(BASE, 'state.json')
LOG_FILE = os.path.join(BASE, 'crosslist.log')
ACTIONS_FILE = os.path.join(BASE, 'actions.csv')
CACHE_FILE = os.path.join(BASE, 'mojonator-cache.json')
WARD_FILE = os.path.join(BASE, 'vinted-wardrobe.json')
ORDERS_FILE = os.path.join(BASE, 'vinted-orders.json')   # 0.3.4: Vinted orders (every item in each sale) from the browser helper

DEFAULT_CONFIG = {
    'mode': 'watch',                       # 'watch' = alert only, change nothing.  'live' = act.
    'poll_minutes': 10,
    'gmail': {'user': 'mojolists.recycled@gmail.com', 'app_password': ''},
    'ebay': {'client_id': '', 'client_secret': '', 'refresh_token': ''},
    'github': {'token': '', 'repo': 'mojolists/mojonator'},
    'ntfy_topic': '',
    'healthcheck_url': '',
    'alert_email': '',                     # optional second alert channel (sent through the Gmail account above)
    'port': 8765,
    'hide_alert_minutes': 30,
    'role': 'main',                        # 'main' = acts at once.  'backup' = second PC: re-checks each sale later, acts only if still needed.
    'backup_delay_minutes': 20,
    'pc_name': '',                         # shown in alerts; blank = 'X51' for main, 'backup PC' for backup
    'backup_healthcheck_url': '',          # backup role pings this one, never healthcheck_url
    'backup_pc_name': 'data PC',
    'notify_success': True,                # 0.3.2: also send a (normal priority) alert when a cross-listed sale WAS handled
    'notify_every_sale': True,             # 0.3.3: also say so when a sale needed nothing (item is on one site only)
    'relist_on_vinted': True,              # 0.3.6: a Vinted sale with copies still on eBay puts a copy straight back up on Vinted
    'relist_delay_minutes': 5,             # 0.3.6: wait this long after the sale before relisting
    'ebay_sync_kick_minutes': 50,          # 0.4.8: main PC starts Mojonator's eBay sync on GitHub when the last one is older than this (0 = never)
    'ebay_sync_workflow': 'ebay-sync.yml',
}

PHOTO_RE = re.compile(r'images\d*\.vinted\.net/t[a-z]*/(\d+_[0-9a-fA-F]+_[A-Za-z0-9]+)/')
EBAY_SCOPE = 'https://api.ebay.com/oauth/api_scope/sell.inventory'
lock = threading.RLock()
wake = threading.Event()   # 0.3.4: the browser helper sent new Vinted orders - run a cycle now instead of waiting


# ---------------------------------------------------------------- small helpers
def now(): return time.time()
def iso(t=None): return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t if t is not None else now()))


def log(msg):
    line = iso() + ' ' + msg
    try: print(line, flush=True)
    except Exception: pass
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f: f.write(line + '\n')
    except Exception: pass


def record_action(kind, title, ebay_id, vinted_id, result):
    new = not os.path.exists(ACTIONS_FILE)
    try:
        with open(ACTIONS_FILE, 'a', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            if new: w.writerow(['time', 'action', 'title', 'ebay_item', 'vinted_item', 'result'])
            w.writerow([iso(), kind, title, ebay_id, vinted_id, result])
    except Exception as e:
        log('could not write actions.csv: %s' % e)


def load_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f: return json.load(f)
    except Exception: return default


def save_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def merged_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    user = load_json(CONFIG_FILE, None)
    if user is None: return None
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict): cfg[k].update(v)
        else: cfg[k] = v
    return cfg


def http(url, data=None, headers=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), r.read()


# ---------------------------------------------------------------- alerts
class Alerts:
    def __init__(self, cfg, state):
        self.cfg, self.state = cfg, state

    def send(self, title, body, click=None, key=None, repeat_hours=6, high=False):
        """key: the same key is not re-sent within repeat_hours."""
        if key:
            sent = self.state.setdefault('alerts', {})
            if now() - sent.get(key, 0) < repeat_hours * 3600: return False
            sent[key] = now()
        log('ALERT: %s | %s%s' % (title, body, (' | ' + click) if click else ''))
        ok = False
        topic = self.cfg.get('ntfy_topic')
        if topic:
            try:
                h = {'Title': title.encode('utf-8').decode('latin-1', 'replace'), 'Priority': 'high' if high else 'default'}
                if click: h['Click'] = click
                http('https://ntfy.sh/' + topic, data=body.encode('utf-8'), headers=h, timeout=20)
                ok = True
            except Exception as e:
                log('ntfy send failed: %s' % e)
        to = self.cfg.get('alert_email'); g = self.cfg.get('gmail', {})
        if to and g.get('app_password'):
            try:
                m = EmailMessage(); m['Subject'] = '[Crosslist] ' + title; m['From'] = g['user']; m['To'] = to
                m.set_content(body + ('\n\n' + click if click else ''))
                with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=30) as s:
                    s.login(g['user'], g['app_password'].replace(' ', '')); s.send_message(m)
                ok = True
            except Exception as e:
                log('email alert failed: %s' % e)
        return ok


    def recent_titles(self, hours=12):
        """Titles already sent to the phone channel (by any PC) in the last hours.  None = could not tell."""
        topic = self.cfg.get('ntfy_topic')
        if not topic: return None
        try:
            st, hd, raw = http('https://ntfy.sh/%s/json?poll=1&since=%dh' % (topic, hours), timeout=20)
            out = set()
            for line in raw.decode('utf-8', 'replace').splitlines():
                try: out.add(json.loads(line).get('title') or '')
                except Exception: pass
            return out
        except Exception as e:
            log('could not read the alert channel: %s' % e); return None


# ---------------------------------------------------------------- Mojonator links (data.json)
class Links:
    """Which eBay item number / Vinted photo belongs to which Mojonator record."""
    def __init__(self, cfg, state):
        self.cfg, self.state = cfg, state
        self.by_ebay, self.by_photo, self.by_title, self.by_vinted, self.count = {}, {}, {}, {}, 0
        self.live, self.sku_of, self.items_seen, self.nophoto = [], {}, 0, set()
        self.last_sync = None  # 0.4.8: when Mojonator's eBay sync last wrote data.json (epoch seconds)

    def refresh(self):
        g = self.cfg['github']
        if g.get('local_file'):  # testing: read a local copy of data.json
            d = load_json(g['local_file'], {}); self.last_sync = parse_iso(d.get('lastSync')); self.build(d.get('items', [])); return
        h = {'Accept': 'application/vnd.github.raw', 'User-Agent': 'mojo-crosslist-sync'}
        if g.get('token'): h['Authorization'] = 'Bearer ' + g['token']
        etag = self.state.get('data_etag')
        if etag and os.path.exists(CACHE_FILE): h['If-None-Match'] = etag
        try:
            st, hd, body = http('https://api.github.com/repos/%s/contents/data.json' % g['repo'], headers=h, timeout=60)
            data = json.loads(body.decode('utf-8'))
            with open(CACHE_FILE, 'wb') as f: f.write(body)
            self.state['data_etag'] = hd.get('ETag') or hd.get('Etag') or ''
        except urllib.error.HTTPError as e:
            if e.code != 304: raise
            data = load_json(CACHE_FILE, None)
            if data is None: self.state['data_etag'] = ''; raise RuntimeError('Mojonator cache missing')
        self.last_sync = parse_iso(data.get('lastSync'))
        self.build(data.get('items', []))

    def build(self, items):
        by_ebay, by_photo, by_title, by_vinted, n = {}, {}, {}, {}, 0
        live, sku_of, nophoto = [], {}, set()
        for it in items:
            if it.get('ebayItemId'): sku_of[str(it['ebayItemId'])] = it.get('sku') or it.get('location') or ''
            q = it.get('quantity')
            if (it.get('status') == 'listed' and it.get('account') != 'V' and it.get('ebayItemId') and not it.get('vintedId')
                    and not (q not in (None, '') and float(q) < 1)):
                # 0.3.0: live on eBay, no Vinted link in Mojonator - the fallback for unlinked Vinted sales searches these
                live.append({'id': it.get('id'), 'title': html.unescape(it.get('title') or ''), 'sku': it.get('sku') or it.get('location') or '', 'ebayItemId': str(it['ebayItemId'])})
        self.live, self.sku_of, self.items_seen = live, sku_of, len(items)
        for it in items:
            if not it.get('vintedId'): continue
            if it.get('status') == 'bundled': continue
            n += 1
            rec = {'id': it.get('id'), 'title': html.unescape(it.get('title') or ''), 'location': it.get('location') or it.get('sku') or '',
                   'ebayItemId': str(it.get('ebayItemId') or ''), 'vintedId': str(it.get('vintedId')),
                   'vintedUrl': it.get('vintedUrl') or ('https://www.vinted.com/items/' + str(it.get('vintedId'))),
                   'vintedStatus': it.get('vintedStatus') or '', 'crossStatus': it.get('crossStatus') or '',
                   'status': it.get('status') or '', 'account': it.get('account') or '',
                   # 0.3.4: an EXACT eBay <-> Vinted pair - made by the listing runner from the eBay item number, confirmed by Doug,
                   # or marked as live on both sites by Mojonator.  Never an old title-only link.
                   # 0.4.8: how the link was MADE decides, nothing else - 'runner' (the listing run's own id pair, or the helper's relist) or
                   # 'confirmed' (Doug linked it himself).  A link made by title ('auto') is never exact, whatever crossStatus says.
                   'exact': bool(it.get('ebayItemId')) and it.get('vintedMatch') in ('runner', 'confirmed'),
                   'saleDate': str(it.get('saleDate') or '')[:10], 'ebayQty': it.get('ebayQty'),
                   # 0.3.6: a Vinted-only copy whose spare copies are on this eBay listing (set by hand / by Claude at Doug's word)
                   'relistTo': str(it.get('relistEbayItemId') or '')}
            by_vinted.setdefault(rec['vintedId'], []).append(rec)
            ids = [rec['ebayItemId']] + [str(p) for p in ((it.get('relist') or {}).get('prevIds') or [])]
            for i in ids:
                if i: by_ebay.setdefault(i, []).append(rec)
            got_photo = False
            for u in it.get('vintedPhotos') or []:
                m = PHOTO_RE.search(u)
                if m: by_photo.setdefault(m.group(1), []).append(rec); got_photo = True
            if rec['exact'] and not got_photo and rec['vintedStatus'] in ('', 'active') and rec['status'] == 'listed': nophoto.add(rec['vintedId'])
            by_title.setdefault(norm_title(rec['title']), []).append(rec)
        # 0.3.6: a copy the program just relisted on Vinted is known at once - Mojonator learns of it on the browser helper's next sync
        for vid, t in list((self.state.get('relist_links') or {}).items()):
            if vid in by_vinted: continue
            rec = dict(t['rec']); n += 1
            by_vinted.setdefault(vid, []).append(rec)
            if rec.get('ebayItemId'): by_ebay.setdefault(rec['ebayItemId'], []).append(rec)
            for c in t.get('codes') or []: by_photo.setdefault(c, []).append(rec)
            by_title.setdefault(norm_title(rec['title']), []).append(rec)
        self.by_ebay, self.by_photo, self.by_title, self.by_vinted, self.count = by_ebay, by_photo, by_title, by_vinted, n
        self.nophoto = nophoto

    def for_ebay_item(self, item_id):
        recs = {r['id']: r for r in self.by_ebay.get(str(item_id), [])}
        return list(recs.values())

    def for_vinted(self, vinted_id):
        recs = {r['id']: r for r in self.by_vinted.get(str(vinted_id), [])}
        return list(recs.values())

    def for_photo_codes(self, codes):
        recs = {}
        for c in codes:
            for r in self.by_photo.get(c, []): recs[r['id']] = r
        return list(recs.values())


def parse_iso(s):
    """'2026-12-19T00:54:37.141Z' -> epoch seconds, or None."""
    try: return calendar.timegm(time.strptime(str(s)[:19], '%Y-%m-%dT%H:%M:%S'))
    except Exception: return None


def norm_title(s): return re.sub(r'\s+', ' ', html.unescape(s or '')).strip().lower()


# ---------------------------------------------------------------- 0.3.0: matching a sale that Mojonator has not linked
SKU_TAIL_RE = re.compile(r'^(.*\S)\s+-\s+([A-Za-z0-9]{1,8}(?: [A-Za-z0-9]{1,8})?)$')
STOP = set('cd cds dvd dvds blu ray bluray the of a an and with new like good very used disc discs edition lot in to for by on movie movies album'.split())
NEAR = 0.75   # token overlap from which a listing is named in the alert as a possible twin (never acted on)


def split_sku(title):
    """'Queen The Game Cassette ... - A4' -> ('Queen The Game Cassette ...', 'A4').  The listing runner ends every Vinted title with the eBay SKU."""
    t = (title or '').strip(); m = SKU_TAIL_RE.match(t)
    return (m.group(1), m.group(2)) if m else (t, '')


def toks(s):
    return set(w for w in re.findall(r'[a-z0-9]+', html.unescape(s or '').lower().replace('&', ' and ').replace("'", '')) if len(w) > 1 and w not in STOP)


def score(a, b):
    a, b = toks(a), toks(b)
    return len(a & b) / ((len(a) * len(b)) ** 0.5) if a and b else 0.0


def twins(title, pool, sku_hint=''):
    """pool: [{'title','sku',...}].  -> (pick, exact, near)
    exact = entries whose title IS this title (with or without its ' - SKU' tail); pick = the one to act on, or None
    when there are several and the SKU does not single one out; near = [(score, entry)] close but not identical."""
    base, tail = split_sku(title)
    full_n, base_n = norm_title(title), norm_title(base)
    exact = []
    for e in pool:
        eb, et = split_sku(e['title'])
        if norm_title(e['title']) in (full_n, base_n) or norm_title(eb) in (full_n, base_n): exact.append(e)
    pick = None
    want = (tail or sku_hint or '').strip().lower()
    if len(exact) == 1: pick = exact[0]
    elif len(exact) > 1 and want:
        same = [e for e in exact if (e.get('sku') or split_sku(e['title'])[1] or '').strip().lower() == want]
        if len(same) == 1: pick = same[0]
    near = []
    if not exact:
        near = sorted(((score(base, split_sku(e['title'])[0]), e) for e in pool), key=lambda x: -x[0])[:2]
        near = [(sc, e) for sc, e in near if sc >= NEAR]
    return pick, exact, near


# ---------------------------------------------------------------- eBay (Trading API)
class Ebay:
    def __init__(self, cfg):
        self.c = cfg['ebay']; self.tok = None; self.exp = 0

    def token(self):
        if self.tok and self.exp > now() + 120: return self.tok
        b = base64.b64encode(('%s:%s' % (self.c['client_id'], self.c['client_secret'])).encode()).decode()
        body = urllib.parse.urlencode({'grant_type': 'refresh_token', 'refresh_token': self.c['refresh_token'], 'scope': EBAY_SCOPE}).encode()
        try:
            st, hd, raw = http('https://api.ebay.com/identity/v1/oauth2/token', data=body,
                               headers={'Authorization': 'Basic ' + b, 'Content-Type': 'application/x-www-form-urlencoded'})
        except urllib.error.HTTPError as e:
            raise RuntimeError('eBay sign-in failed (%s): %s' % (e.code, e.read().decode('utf-8', 'replace')[:200]))
        j = json.loads(raw); self.tok = j['access_token']; self.exp = now() + int(j.get('expires_in', 7200))
        return self.tok

    def call(self, name, inner):
        xml = '<?xml version="1.0" encoding="utf-8"?><%sRequest xmlns="urn:ebay:apis:eBLBaseComponents">%s</%sRequest>' % (name, inner, name)
        h = {'X-EBAY-API-SITEID': '0', 'X-EBAY-API-COMPATIBILITY-LEVEL': '1227', 'X-EBAY-API-CALL-NAME': name,
             'X-EBAY-API-IAF-TOKEN': self.token(), 'Content-Type': 'text/xml'}
        st, hd, raw = http('https://api.ebay.com/ws/api.dll', data=xml.encode('utf-8'), headers=h, timeout=45)
        out = raw.decode('utf-8', 'replace')
        ack = xval(out, 'Ack')
        if ack not in ('Success', 'Warning'):
            raise RuntimeError('%s failed: %s' % (name, ' | '.join(re.findall(r'<LongMessage>(.*?)</LongMessage>', out, re.S))[:300] or 'no detail'))
        return out

    def orders_since(self, since_ts):
        """[(order_id, created, [(item_id, title)])] for orders created since since_ts."""
        out, page = [], 1
        while True:
            inner = ('<CreateTimeFrom>%s</CreateTimeFrom><CreateTimeTo>%s</CreateTimeTo><OrderRole>Seller</OrderRole><OrderStatus>All</OrderStatus>'
                     '<Pagination><EntriesPerPage>100</EntriesPerPage><PageNumber>%d</PageNumber></Pagination>'
                     % (ebay_time(since_ts), ebay_time(now()), page))
            x = self.call('GetOrders', inner)
            out.extend(parse_orders(x))
            if xval(x, 'HasMoreOrders') != 'true' or page >= 20: break
            page += 1
        return out

    def item_state(self, item_id, follow=3):
        """{'id','status','available','title'} - follows a relist chain to the newest listing."""
        cur = str(item_id)
        for _ in range(follow + 1):
            x = self.call('GetItem', '<ItemID>%s</ItemID>' % cur)
            nxt = xval(x, 'RelistedItemID')
            status = xval(x, 'ListingStatus')
            if nxt and status != 'Active': cur = nxt; continue
            q = int(xval(x, 'Quantity') or 0); sold = int(xval(x, 'QuantitySold') or 0)
            return {'id': cur, 'status': status, 'available': max(0, q - sold) if status == 'Active' else 0, 'title': html.unescape(xval(x, 'Title'))}
        return {'id': cur, 'status': 'Unknown', 'available': 0, 'title': ''}

    def take_one(self, item_id, available):
        """0.3.5 (Doug 2026-11-29): a Vinted sale removes ONE copy.  ReviseInventoryStatus Quantity is the new AVAILABLE
        quantity (eBay adds QuantitySold back itself), so 2 available -> send 1.  One copy left -> zero()."""
        if available > 1:
            self.call('ReviseInventoryStatus', '<InventoryStatus><ItemID>%s</ItemID><Quantity>%d</Quantity></InventoryStatus>' % (item_id, available - 1))
            return 'quantity %d -> %d' % (available, available - 1)
        return self.zero(item_id)

    def zero(self, item_id):
        """Take a listing off sale: quantity 0 (out-of-stock control keeps the listing); falls back to ending it."""
        try:
            self.call('ReviseInventoryStatus', '<InventoryStatus><ItemID>%s</ItemID><Quantity>0</Quantity></InventoryStatus>' % item_id)
            return 'quantity set to 0'
        except Exception as e1:
            self.call('EndFixedPriceItem', '<ItemID>%s</ItemID><EndingReason>NotAvailable</EndingReason>' % item_id)
            return 'listing ended (quantity 0 was refused: %s)' % str(e1)[:120]


def xval(x, tag):
    m = re.search(r'<%s(?:\s[^>]*)?>(.*?)</%s>' % (tag, tag), x, re.S)
    return m.group(1) if m else ''


def ebay_time(t): return time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))


def parse_orders(x):
    out = []
    for o in re.findall(r'<Order>(.*?)</Order>', x, re.S):
        oid = xval(o, 'OrderID'); created = xval(o, 'CreatedTime'); status = xval(o, 'OrderStatus')
        if status in ('Cancelled', 'Inactive'): continue
        lines = []
        for t in re.findall(r'<Transaction>(.*?)</Transaction>', o, re.S):
            item = xval(t, 'Item')
            iid = xval(item, 'ItemID') or xval(t, 'ItemID')
            if iid: lines.append((iid, html.unescape(xval(item, 'Title'))))
        if oid and lines: out.append((oid, created, lines))
    return out


# ---------------------------------------------------------------- Vinted sale emails (Gmail IMAP, read-only)
def parse_vinted_email(raw_bytes):
    """-> {'id','subject','sold':bool,'codes':[...],'titles':[...]}"""
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    subject = str(msg.get('Subject') or '')
    mid = str(msg.get('Message-ID') or '').strip() or ('no-id:' + subject + str(msg.get('Date')))
    body_html, body_text = '', ''
    for part in msg.walk():
        ct = part.get_content_type()
        if ct == 'text/html' and not body_html:
            try: body_html = part.get_content()
            except Exception: body_html = (part.get_payload(decode=True) or b'').decode('utf-8', 'replace')
        elif ct == 'text/plain' and not body_text:
            try: body_text = part.get_content()
            except Exception: body_text = (part.get_payload(decode=True) or b'').decode('utf-8', 'replace')
    both = body_html + '\n' + body_text
    codes = []
    for c in PHOTO_RE.findall(both):
        if c not in codes: codes.append(c)
    titles = []
    for m in re.finditer(r'<img[^>]+src="[^"]*vinted\.net/t[^"]*"[^>]*alt="([^"]*)"', body_html):
        t = html.unescape(m.group(1)).strip()
        if t and t not in titles: titles.append(t)
    for m in re.finditer(r'<img[^>]+alt="([^"]*)"[^>]+src="[^"]*vinted\.net/t[^"]*"', body_html):
        t = html.unescape(m.group(1)).strip()
        if t and t not in titles: titles.append(t)
    sold = bool(re.search(r'you sold an item|has bought', subject + ' ' + both[:4000], re.I)) and bool(re.search(r'sold', subject, re.I))
    return {'id': mid, 'subject': subject, 'sold': sold, 'codes': codes, 'titles': titles}


class Mail:
    def __init__(self, cfg): self.g = cfg['gmail']

    def sale_emails(self, days=3):
        """Raw bytes of recent Vinted sale and shipping-label emails, from All Mail AND Trash (0.4.6: Doug trashes mail as it
        comes in, and Gmail's All Mail leaves Trash out).  A label email lists every item of an order, a sale email often
        only the first."""
        M = imaplib.IMAP4_SSL('imap.gmail.com', 993, ssl_context=ssl.create_default_context(), timeout=60)
        try:
            M.login(self.g['user'], self.g['app_password'].replace(' ', ''))
            boxes = {}
            typ, lst = M.list()
            for b in lst or []:
                s = b.decode('utf-8', 'replace')
                m = re.search(r'"([^"]+)"\s*$', s) or re.search(r'(\S+)\s*$', s)
                if not m: continue
                if '\\All' in s: boxes['all'] = m.group(1)
                if '\\Trash' in s: boxes['trash'] = m.group(1)
            q = 'from:vinted.com (subject:(sold) OR subject:(shipping label)) newer_than:%dd' % days
            out = []
            for which in ('all', 'trash'):
                box = boxes.get(which) or ('INBOX' if which == 'all' else None)
                if not box: continue
                typ, _ = M.select('"%s"' % box, readonly=True)
                if typ != 'OK': continue
                typ, data = M.uid('SEARCH', None, 'X-GM-RAW', '"%s"' % q)
                if typ != 'OK':
                    if which == 'all': raise RuntimeError('mail search failed')
                    continue
                for uid in (data[0] or b'').split()[-60:]:
                    typ, d = M.uid('FETCH', uid, '(BODY.PEEK[])')
                    if typ == 'OK' and d and isinstance(d[0], tuple): out.append(d[0][1])
            return out
        finally:
            try: M.logout()
            except Exception: pass


# ---------------------------------------------------------------- the service
class Service:
    def __init__(self, cfg, dry=False):
        self.cfg = cfg; self.dry = dry
        self.state = load_json(STATE_FILE, {}) if not dry else {}
        self.state.setdefault('orders', {}); self.state.setdefault('emails', {}); self.state.setdefault('sold', {})
        self.state.setdefault('queue', []); self.state.setdefault('alerts', {}); self.state.setdefault('sold_v', {})
        self.alerts = Alerts(cfg, self.state); self.links = Links(cfg, self.state)
        self.ebay = Ebay(cfg); self.mail = Mail(cfg)
        self.report = []; self.started = now()

    live = property(lambda self: self.cfg.get('mode') == 'live' and not self.dry)
    backup = property(lambda self: self.cfg.get('role') == 'backup')
    pc = property(lambda self: self.cfg.get('pc_name') or ('backup PC' if self.backup else 'X51'))

    # ---- 0.4.6 (Doug 2026-12-17: "convert everything to using email reads"): the browser helper no longer reads the Vinted
    #      closet on a clock.  It reads it once, a few random minutes later, only when this asks: after a Vinted sale or
    #      shipping-label email, after it hid or relisted something, or after a new listing run's pairs reached Mojonator.
    #      Main PC only; the backup asks only when it had to act or alert itself (the main PC was silent).
    def want_sync(self, why):
        if self.dry: return
        if not self.state.get('want_sync') or (self.state.get('sync_at') or 0) >= self.state['want_sync']: log('closet read requested from the browser helper: %s' % why)
        self.state['want_sync'] = now()

    def new_pairs_check(self):
        """Main PC: exact pairs in Mojonator whose Vinted photos are not known yet (a listing run just marked them) -> one closet read."""
        if self.backup or self.dry: return
        ids = sorted(self.links.nophoto)
        seen = self.state.get('nophoto_seen')
        self.state['nophoto_seen'] = ids[-500:]
        if seen is None: return  # first look is the baseline
        fresh = set(ids) - set(seen)
        if fresh: self.want_sync('%d new cross-listed pair(s) in Mojonator' % len(fresh))

    def too_fresh(self, key):
        """Backup only: a sale is left alone until backup_delay_minutes after this PC first saw it, so the main PC goes first."""
        if not self.backup or self.dry: return False
        seen = self.state.setdefault('first_seen', {})
        seen.setdefault(key, now())
        if now() - seen[key] < float(self.cfg.get('backup_delay_minutes', 20)) * 60: return True
        seen.pop(key, None); return False

    def save(self):
        if self.dry: return
        with lock:
            for k in ('orders', 'emails', 'alerts', 'sold_v'):  # keep the state file small
                d = self.state[k]
                if len(d) > 3000:
                    for key in sorted(d, key=lambda x: d[x] if isinstance(d[x], (int, float)) else 0)[:len(d) - 2000]: d.pop(key, None)
            save_json(STATE_FILE, self.state)

    def note(self, msg):
        self.report.append(msg)
        if not self.dry: log(msg)

    def act(self, kind, rec, ebay_id, result):
        if not self.dry: record_action(kind, rec['title'], ebay_id, rec['vintedId'], result)

    def tell(self, title, body, click=None, key=None, high=False):
        if self.dry: self.note('  (alert it would send) %s - %s' % (title, body)); return
        if self.backup and not title.startswith('BACKUP'):
            got = self.alerts.recent_titles()
            if got is not None and title in got:  # the main PC already told Doug exactly this
                log('alert not repeated (already sent by the main PC): %s' % title); return
        if self.alerts.send(title, body, click=click, key=key, high=high) and self.backup: self.want_sync('backup alert: ' + title[:40])

    # ---- 0.3.2 (Doug 2026-11-18): silence must never be the 'it worked' signal - every handled cross-listed sale says so.
    #      The backup PC uses the same titles, so tell() drops its copy when the main PC already sent it, and sends it
    #      when the main PC did not (e.g. an older version there).
    def ok_note(self, site, rec_title, body, click, rid):
        if not self.live or not self.cfg.get('notify_success', True): return
        head = 'Sold on Vinted, off eBay: ' if site == 'vinted' else 'Sold on eBay, off Vinted: '
        self.tell(head + (rec_title or '')[:45], body, click=click, key='ok-%s:%s' % (site, rid))

    # ---- 0.3.3 (Doug 2026-11-19): a sale that needed nothing says so too, on BOTH sites - otherwise a quiet night
    #      cannot be told apart from a program that is not running.
    def seen_note(self, site, title, body, rid, click=None):
        if not self.live or not self.cfg.get('notify_every_sale', True): return
        head = 'Sold on eBay, not cross-listed: ' if site == 'ebay' else 'Sold on Vinted, not on eBay: '
        self.tell(head + (title or '')[:45], body, click=click, key='seen-%s:%s' % (site, rid))

    # ---- 0.4.8 (Doug 2026-11-17 "a matching title is never proof", enforced on EVERY path 2026-12-18): a record that ties an eBay
    #      listing to a Vinted listing by title only is never acted on - not from an eBay order, not from a sale email, not from the
    #      backstop.  One alert per sale names the other listing; Doug decides.
    def title_only(self, site, rec, ref):
        key = '%s:%s' % (site, rec['id'])
        seen = self.state.setdefault('title_only', {})
        if key in seen: return
        seen[key] = now()
        for k in [k for k, v in seen.items() if now() - v > 45 * 86400]: seen.pop(k, None)
        if site == 'ebay':
            self.note('  eBay sale: "%s" - linked to Vinted listing %s by title only, NOT changed - alert' % (rec['title'][:60], rec['vintedId']))
            self.tell('Sold on eBay - on Vinted too? ' + rec['title'][:45], 'Sold on eBay (%s). Mojonator links it to Vinted listing %s by title only, so nothing was changed. Delete it on Vinted only if it is the same item. Location %s.' % (ref, rec['vintedId'], rec['location'] or '?'),
                      click=rec['vintedUrl'], key='tonly-e:' + rec['id'], high=True)
        else:
            self.note('  Vinted sale: "%s" - linked to eBay %s by title only, NOT changed - alert' % (rec['title'][:60], rec['ebayItemId']))
            self.tell('Sold on Vinted - on eBay too? ' + rec['title'][:45], 'Sold on Vinted. Mojonator links it to eBay listing %s by title only, so nothing was changed. End it only if it is the same item. Location %s.' % (rec['ebayItemId'], rec['location'] or '?'),
                      click='https://www.ebay.com/itm/' + rec['ebayItemId'], key='tonly-v:' + rec['id'], high=True)
        self.act('title-only', rec, rec['ebayItemId'], 'alert only (%s sale)' % site)

    # ---- an item sold on one site
    def sold_on(self, site, rec, ref):
        if rec.get('ebayItemId') and rec.get('vintedId') and not rec.get('exact'):
            return self.title_only(site, rec, ref)
        other = 'vinted' if site == 'ebay' else 'ebay'
        prev = self.state['sold'].get(rec['id'])
        vk = '%s:%s' % (site, rec.get('vintedId') or '')
        if not prev and rec.get('vintedId') and vk in self.state.setdefault('sold_v', {}):
            return  # 0.3.6: the same Vinted listing already handled under another record id (a relist's temporary link vs Mojonator's record)
        if prev and prev.get('site') == other:
            self.tell('SOLD ON BOTH: ' + rec['title'][:60], 'Sold on eBay and on Vinted. Cancel the Vinted sale.', click=rec['vintedUrl'], key='double:' + rec['id'], high=True)
            self.act('double-sale', rec, rec['ebayItemId'], 'alerted'); return
        if prev: return
        self.state['sold'][rec['id']] = {'site': site, 'at': now(), 'ref': ref}
        if rec.get('vintedId'): self.state.setdefault('sold_v', {})[vk] = now()
        if site == 'ebay': self.hide_on_vinted(rec)
        else: self.zero_on_ebay(rec)

    def hide_on_vinted(self, rec):
        if rec['vintedStatus'] in ('sold', 'removed'):  # 0.4.8: 'hidden' is no longer enough - off sale means deleted
            self.note('  eBay sale: "%s" - Vinted listing already %s, nothing to do' % (rec['title'][:60], rec['vintedStatus']))
            self.ok_note('ebay', rec['title'], 'Sold on eBay. The Vinted listing was already %s. Location %s.' % (rec['vintedStatus'], rec['location'] or '?'), rec['vintedUrl'], rec['id'])
            return
        if rec.get('ebayItemId'):  # 0.3.6: copies still on eBay after this sale -> the Vinted listing is one of them; leave it up
            try: st = self.ebay.item_state(rec['ebayItemId'])
            except Exception: st = None
            if st and st['available'] >= 1:
                self.note('  eBay sale: "%s" - eBay %s still has %d, Vinted listing left up' % (rec['title'][:60], st['id'], st['available']))
                self.act('hide-vinted', rec, rec['ebayItemId'], 'not needed - %d still on eBay' % st['available'])
                if self.live: self.ok_note('ebay', rec['title'], 'Sold on eBay. %d still for sale there, so the Vinted listing stays up. Location %s.' % (st['available'], rec['location'] or '?'), 'https://www.ebay.com/itm/' + st['id'], rec['id'])
                return
        if self.live:
            with lock:
                self.state['queue'].append({'vintedId': rec['vintedId'], 'title': rec['title'], 'url': rec['vintedUrl'], 'location': rec['location'], 'queued': now(), 'done': False, 'alerted': False, 'ebayId': rec['ebayItemId']})
            self.note('  eBay sale: "%s" -> queued Vinted delete (%s)' % (rec['title'][:60], rec['vintedId']))
            self.act('hide-vinted', rec, rec['ebayItemId'], 'queued')
        else:
            self.note('  eBay sale: "%s" -> WOULD delete on Vinted (%s)' % (rec['title'][:60], rec['vintedId']))
            self.act('hide-vinted', rec, rec['ebayItemId'], 'watch-only')
            self.tell('Sold on eBay: ' + rec['title'][:60], 'Watch-only: delete it on Vinted yourself. Location %s.' % (rec['location'] or '?'), click=rec['vintedUrl'], key='w-ebay:' + rec['id'])

    def zero_on_ebay(self, rec):
        if not rec['ebayItemId'] and rec.get('relistTo'):
            return self.relist_twin(rec)
        if not rec['ebayItemId']:
            self.note('  Vinted sale: "%s" - not on eBay, nothing to do' % rec['title'][:60])
            self.seen_note('vinted', rec['title'], 'Sold on Vinted. Mojonator has it as a Vinted-only item, so there was nothing to take off eBay. Location %s.' % (rec.get('location') or '?'), rec['id'], rec.get('vintedUrl'))
            return 'none'
        try: st = self.ebay.item_state(rec['ebayItemId'])
        except Exception as e:
            self.tell('Check eBay: ' + rec['title'][:60], 'Sold on Vinted, but the eBay listing could not be checked (%s). End it on eBay if it is live.' % str(e)[:120],
                      click='https://www.ebay.com/itm/' + rec['ebayItemId'], key='chk:' + rec['id'], high=True); return 'unchecked'
        link = 'https://www.ebay.com/itm/' + st['id']
        if st['available'] < 1:
            self.note('  Vinted sale: "%s" - eBay listing %s not for sale (%s), nothing to do%s' % (rec['title'][:60], st['id'], st['status'], ' (the main PC or you already handled it)' if self.backup else ''))
            self.ok_note('vinted', rec['title'], 'Sold on Vinted. The eBay listing is off sale (%s, 0 available)%s. Location %s.' % (st['status'], ' - checked by the %s' % self.pc if self.backup else '', rec['location'] or '?'), link, rec['id'])
            return 'already'
        if self.backup:  # 0.3.5: the main PC may already have taken ONE copy off a multi-quantity listing (2 -> 1 still looks 'for sale')
            got = self.alerts.recent_titles()
            if got is not None and ('Sold on Vinted, off eBay: ' + (rec['title'] or '')[:45]) in got:
                self.note('  Vinted sale: "%s" - the main PC already took a copy off eBay %s, nothing to do' % (rec['title'][:60], st['id']))
                return 'already'
            if got is None and st['available'] > 1:
                self.tell('Sold on Vinted - check eBay: ' + rec['title'][:45], 'Sold on Vinted. The eBay listing has %d available and the %s cannot tell if the X51 already took a copy off, so nothing was changed. Make sure it shows one less. Location %s.' % (st['available'], self.pc, rec['location'] or '?'), click=link, key='bmulti:' + rec['id'], high=True)
                return 'unchecked'
        if self.live:
            try:
                want = st['available'] - 1
                res = self.ebay.take_one(st['id'], st['available']); after = self.ebay.item_state(st['id'], follow=0)
                if after['available'] > want: raise RuntimeError('still shows %d available (wanted %d)' % (after['available'], want))
                self.note('  Vinted sale: "%s" -> eBay %s: %s (checked)' % (rec['title'][:60], st['id'], res))
                self.act('zero-ebay', rec, st['id'], res)
                if self.backup:
                    self.tell('BACKUP took it off eBay: ' + rec['title'][:50], 'Sold on Vinted. The X51 had not taken it off eBay after %d min, so the %s did (%s). Check the X51.' % (float(self.cfg.get('backup_delay_minutes', 20)), self.pc, res), click=link, key='bzero:' + rec['id'], high=True)
                else:
                    self.ok_note('vinted', rec['title'], ('Sold on Vinted. eBay listing set to out of stock and checked. Location %s.' % (rec['location'] or '?')) if want < 1 else
                                 ('Sold on Vinted. One copy taken off eBay (%s) and checked - %d still for sale there.%s Location %s.' % (res, want, ' A copy goes back up on Vinted shortly.' if self.relist_ok() else '', rec['location'] or '?')), link, rec['id'])
                if want >= 1: self.queue_relist(rec, st['id'])
                return 'zeroed'
            except Exception as e:
                self.act('zero-ebay', rec, st['id'], 'FAILED ' + str(e)[:150])
                self.tell('End on eBay: ' + rec['title'][:60], 'Sold on Vinted. Taking it off eBay FAILED (%s). End the eBay listing yourself.' % str(e)[:120], click=link, key='zero:' + rec['id'], high=True)
                return 'failed'
        else:
            self.note('  Vinted sale: "%s" -> WOULD take one copy off eBay %s (%d available)' % (rec['title'][:60], st['id'], st['available']))
            self.act('zero-ebay', rec, st['id'], 'watch-only')
            self.tell('Sold on Vinted: ' + rec['title'][:60], 'Watch-only: end the eBay listing yourself. Location %s.' % (rec['location'] or '?'), click=link, key='w-vinted:' + rec['id'])
            return 'watch'

    # ---- 0.3.6 (Doug 2026-12-07): "if one of these sells on Vinted, it goes back up on Vinted automatically".
    #      When a Vinted copy sells and the eBay listing still has copies after one is taken off, the browser helper copies the
    #      sold Vinted listing (same title/description/photos/price/condition, eBay SKU at the end of the title) as a new listing,
    #      paired with that eBay listing.  Only the PC that handled the sale queues it, once per sold listing.  Never in watch mode.
    def relist_ok(self): return self.live and bool(self.cfg.get('relist_on_vinted', True))

    def queue_relist(self, rec, ebay_id):
        if not self.relist_ok(): return False
        sold = str(rec['vintedId'])
        with lock:
            rl = self.state.setdefault('relists', {})
            if sold in rl: return False
            sku = self.links.sku_of.get(str(ebay_id), '') or rec.get('location') or ''
            rl[sold] = {'soldId': sold, 'ebayId': str(ebay_id), 'sku': sku, 'title': rec['title'], 'location': rec.get('location') or sku,
                        'queued': now(), 'due': now() + float(self.cfg.get('relist_delay_minutes', 5)) * 60, 'done': False, 'alerted': False, 'newId': ''}
        self.note('  Vinted sale: "%s" -> copy queued to go back up on Vinted (eBay %s still has copies)' % (rec['title'][:60], ebay_id))
        self.act('relist-vinted', rec, ebay_id, 'queued')
        return True

    def relist_twin(self, rec):
        """A Vinted-only copy sold; its spare copies are on eBay listing rec['relistTo'].  eBay is not changed (the sold copy was never
        counted there) - one of the eBay copies goes up on Vinted, paired with that listing."""
        try: st = self.ebay.item_state(rec['relistTo'])
        except Exception as e:
            self.tell('Check Vinted relist: ' + rec['title'][:50], 'Sold on Vinted (a Vinted-only copy). The eBay listing with the spare copies could not be checked (%s), so nothing was relisted.' % str(e)[:100],
                      click='https://www.ebay.com/itm/' + rec['relistTo'], key='rlchk:' + rec['id']); return 'unchecked'
        if st['available'] < 1 or self.backup or not self.relist_ok():
            self.note('  Vinted sale: "%s" - Vinted-only copy; eBay %s has %d available%s' % (rec['title'][:60], st['id'], st['available'], '' if st['available'] < 1 else ', relist left to the main PC' if self.backup else ', relisting is off'))
            self.seen_note('vinted', rec['title'], 'Sold on Vinted (its own copy, not on eBay). eBay listing %s has %d available - nothing changed on eBay.' % (st['id'], st['available']), rec['id'], rec.get('vintedUrl'))
            return 'none'
        self.queue_relist(rec, st['id'])
        self.seen_note('vinted', rec['title'], 'Sold on Vinted (its own copy, not on eBay). eBay listing %s still has %d - one of those goes up on Vinted shortly. Location %s.' % (st['id'], st['available'], rec.get('location') or '?'), rec['id'], rec.get('vintedUrl'))
        return 'relist'

    def relisted(self, body):
        """The browser helper reports a relist."""
        sold = str(body.get('soldId') or ''); good = bool(body.get('ok')); new = str(body.get('newId') or '')
        with lock:
            j = (self.state.get('relists') or {}).get(sold)
            if not j or j['done']: return
            if good and new:
                j['done'] = True; j['newId'] = new
                codes = []
                for u in body.get('photos') or []:
                    m = PHOTO_RE.search(u or '')
                    if m and m.group(1) not in codes: codes.append(m.group(1))
                rec = {'id': 'relist-' + new, 'title': body.get('title') or j['title'], 'location': j['sku'], 'ebayItemId': j['ebayId'], 'vintedId': new,
                       'vintedUrl': 'https://www.vinted.com/items/' + new, 'vintedStatus': 'active', 'crossStatus': 'both', 'status': 'listed', 'account': 'V',
                       'exact': True, 'saleDate': '', 'ebayQty': None, 'relistTo': ''}
                self.state.setdefault('relist_links', {})[new] = {'rec': rec, 'codes': codes, 'at': now()}
                self.want_sync('Vinted relist')  # 0.4.6: Mojonator learns of the new listing on that read
                log('Vinted relist: "%s" sold listing %s -> new listing %s (paired with eBay %s)' % (j['title'][:60], sold, new, j['ebayId']))
                record_action('relist-vinted', j['title'], j['ebayId'], new, 'relisted (from %s)' % sold)
                self.alerts.send('Back up on Vinted: ' + j['title'][:50], 'Sold on Vinted and relisted from the spare copies (eBay %s). Same price. Location %s.' % (j['ebayId'], j['sku'] or '?'),
                                 click='https://www.vinted.com/items/' + new, key='relisted:' + sold)
            else:
                log('Vinted relist of %s FAILED: %s' % (sold, body.get('detail')))
                record_action('relist-vinted', j['title'], j['ebayId'], sold, 'FAILED ' + str(body.get('detail') or '')[:150])
                j['tries'] = j.get('tries', 0) + 1
                if j['tries'] >= 2 or body.get('final'):
                    j['done'] = True
                    self.alerts.send('Relist on Vinted failed: ' + j['title'][:45], 'Sold on Vinted; putting a spare copy back up did not work (%s). List it again yourself if you want it there. eBay %s, location %s.' % (str(body.get('detail') or '')[:100], j['ebayId'], j['sku'] or '?'),
                                     click='https://www.vinted.com/items/' + sold, key='relistfail:' + sold, high=True)
                else: j['due'] = now() + 20 * 60
            self.save()

    # ---- 0.3.0: a sale Mojonator has not linked.  Search the other site's live listings for the same title.
    def wardrobe(self):
        w = load_json(WARD_FILE, None) if not self.dry else None
        return (w or {}).get('items') or []

    def unlinked_vinted_sale(self, title, mid, codes=()):
        """A Vinted sale whose listing is not marked in Mojonator.  NOTHING is ever ended on a title match (0.3.1, Doug 2026-11-17:
        the same title is often a different copy, another condition, or a multi-quantity listing).  The program only says which live
        eBay listing(s) carry that title so Doug can decide.  True = an alert went out or there was nothing to say."""
        if not title:  # the email alt text is missing: use what the browser helper last saw for that photo
            for w in self.wardrobe():
                if set(w.get('codes') or []) & set(codes): title = w.get('title') or ''; break
        if not title or not self.links.items_seen: return False
        pick, exact, near = twins(title, self.links.live)
        name = title[:60]
        if exact:
            self.note('  Vinted sale: "%s" - NOT marked as cross-listed; same title live on eBay: %s - alert only, nothing changed' % (name, ', '.join('%s (%s)' % (e['ebayItemId'], e['sku'] or '?') for e in exact[:6])))
            self.tell('Sold on Vinted - on eBay too? ' + name, 'This Vinted listing is not marked as cross-listed, so nothing was changed. Live eBay listing%s with the same title: %s. End it only if it is the same item.'
                      % ('s' if len(exact) > 1 else '', ', '.join('%s (SKU %s)' % (e['ebayItemId'], e['sku'] or '?') for e in exact[:6])),
                      click='https://www.ebay.com/itm/' + exact[0]['ebayItemId'], key='utwin:' + mid, high=True)
            return True
        if near:
            sc, e = near[0]
            self.tell('Sold on Vinted - on eBay too? ' + name, 'This Vinted listing is not marked as cross-listed, so nothing was changed. The closest live eBay listing is "%s" (item %s, SKU %s). End it only if it is the same item.'
                      % (e['title'][:70], e['ebayItemId'], e['sku'] or '?'), click='https://www.ebay.com/itm/' + e['ebayItemId'], key='unear:' + mid, high=True)
            return True
        self.note('  Vinted sale: "%s" - not marked as cross-listed and no live eBay listing has this title (checked %d), nothing to do' % (name, len(self.links.live)))
        self.seen_note('vinted', title, 'Sold on Vinted. Not marked as cross-listed and no live eBay listing has this title (checked %d), so nothing was changed.' % len(self.links.live), mid)
        return True

    def unlinked_ebay_sale(self, oid, iid, title):
        """An eBay sale of an item not marked as cross-listed.  Alert only (see above): names active Vinted listings with the same title."""
        ward = [w for w in self.wardrobe() if not w.get('closed') and not w.get('hidden')]
        if not ward: return False
        pick, exact, near = twins(title, ward, sku_hint=self.links.sku_of.get(str(iid), ''))
        hit = exact[0] if exact else (near[0][1] if near else None)
        if not hit: return False
        if not self.dry: log('eBay order %s: %s (item %s) - NOT marked as cross-listed; Vinted listing with %s title: %s - alert only, nothing changed' % (oid, title[:60], iid, 'the same' if exact else 'a similar', hit.get('id')))
        self.tell('Sold on eBay - on Vinted too? ' + title[:60], 'eBay order %s. This item is not marked as cross-listed, so nothing was changed. %s: "%s". Delete it only if it is the same item.'
                  % (oid, ('%d active Vinted listings have the same title, e.g.' % len(exact)) if len(exact) > 1 else ('An active Vinted listing has the same title' if exact else 'The closest active Vinted listing is'), (hit.get('title') or '')[:70]),
                  click=hit.get('url') or 'https://www.vinted.com/member/3201332793', key='wtwin:%s:%s' % (oid, iid), high=True)
        return True

    # ---- checks
    def check_ebay(self, baseline=False, days=None):
        last = self.state.get('ebay_checked') or (now() - 86400 * 3)
        since = now() - 86400 * days if days else last - 7200  # 2 h overlap; seen orders are skipped
        orders = self.ebay.orders_since(since)
        new = 0
        for oid, created, lines in orders:
            for iid, title in lines:
                key = oid + ':' + iid
                if key in self.state['orders']: continue
                if not baseline and self.too_fresh('o:' + key): continue
                self.state['orders'][key] = now(); new += 1
                if baseline: continue
                recs = self.links.for_ebay_item(iid)
                if not recs:
                    if self.unlinked_ebay_sale(oid, iid, title): continue
                    if not self.dry: log('eBay order %s: %s (item %s) - not cross-listed, nothing to do' % (oid, title[:60], iid))
                    ward = [w for w in self.wardrobe() if not w.get('closed') and not w.get('hidden')]
                    self.seen_note('ebay', title, 'eBay order %s. Not marked as cross-listed%s, so nothing was changed. SKU %s.'
                                   % (oid, (' and none of the %d active Vinted listings has this title' % len(ward)) if ward else ' (the Vinted listings could not be checked for the same title - no list from the browser helper yet)', self.links.sku_of.get(str(iid), '') or '?'),
                                   key, 'https://www.ebay.com/itm/' + str(iid))
                    continue
                if len(recs) > 1:
                    self.tell('Check sale: ' + title[:60], 'eBay order %s matches %d Mojonator records. Check Vinted by hand.' % (oid, len(recs)), key='amb:' + key, high=True); continue
                self.note('eBay order %s (%s): %s' % (oid, created[:16], title[:70]))
                self.sold_on('ebay', recs[0], oid)
        self.state['ebay_checked'] = now()
        return len(orders), new

    def check_mail(self, baseline=False, days=3):
        raws = self.mail.sale_emails(days=days)
        new = 0
        for raw in raws:
            try: m = parse_vinted_email(raw)
            except Exception as e:
                self.tell('Vinted email unreadable', 'A Vinted email could not be read (%s). Check your Vinted sales.' % str(e)[:100], key='mailparse', high=True); continue
            if m['id'] in self.state['emails']: continue
            if not baseline and m['sold'] and self.too_fresh('m:' + m['id']): continue
            self.state['emails'][m['id']] = now(); new += 1
            if not baseline and not m['sold'] and re.search(r'shipping label', m['subject'], re.I) and not self.backup:
                self.want_sync('Vinted shipping label email')  # 0.4.6: a label lists every item of the order - read the closet once so a bundle's items come off eBay
            if baseline or not m['sold']: continue
            name = (m['titles'][0] if m['titles'] else m['subject'])[:70]
            if not m['codes']:
                self.tell('Check Vinted sale', 'A Vinted sale email had no item photo to match (%s). Check whether the item is on eBay.' % name, key='nocode:' + m['id'], high=True); continue
            self.note('Vinted sale email: %s' % name)
            if not self.backup: self.want_sync('Vinted sale email')  # 0.4.6 (was want_orders): the email may show only the first item of a bundle
            recs = self.links.for_photo_codes(m['codes'])
            unmatched = [c for c in m['codes'] if not self.links.by_photo.get(c)]
            for rec in recs: self.sold_on('vinted', rec, m['id'])
            if unmatched and len(recs) < len(m['codes']):
                # 0.4.8: NO title fallback (Doug 2026-11-17: a matching title is never proof).  The photo was not recognized, so nothing
                # is changed here.  Doug is told which record / live eBay listing carries that title, and the closet read asked for above
                # settles it by the listing's own id: an exact pair then comes off eBay through the backstop.
                have = [r['id'] for r in recs]; have_t = [norm_title(r['title']) for r in recs]
                todo = [t for t in m['titles'] if norm_title(t) not in have_t] or ['']
                for t in todo:
                    hit = [h for h in self.links.by_title.get(norm_title(t), []) if h['id'] not in have and h.get('ebayItemId')] if t else []
                    if hit:
                        self.note('  Vinted sale: "%s" - photo not recognized; same title in Mojonator on eBay %s - alert only, nothing changed' % (t[:60], ', '.join(h['ebayItemId'] for h in hit[:4])))
                        self.tell('Sold on Vinted - on eBay too? ' + t[:45], 'The photo in the sale email was not recognized, so nothing was changed. Mojonator has this title on eBay listing%s %s. If it is a marked pair it comes off eBay by itself after the closet check in a few minutes and you get that alert; otherwise end it only if it is the same item.'
                                  % ('s' if len(hit) > 1 else '', ', '.join('%s (%s)' % (h['ebayItemId'], h['location'] or '?') for h in hit[:4])),
                                  click='https://www.ebay.com/itm/' + hit[0]['ebayItemId'], key='nophoto:' + m['id'], high=True)
                    elif not self.unlinked_vinted_sale(t, m['id'], unmatched):
                        self.tell('Check Vinted sale: ' + name, 'This Vinted listing could not be matched to anything. If the item is also on eBay, end it there.', key='nomatch:' + m['id'], high=True)
        self.state['mail_checked'] = now()
        return len(raws), new

    # ---- 0.3.4 (Doug 2026-11-27): a Vinted BUNDLE sale email shows only its first item, so only that one came off eBay.
    #      Three more ways now catch every item of a Vinted sale, and each acts ONLY on an exact Mojonator pair:
    #        1. the Vinted order itself (all its item ids), read by the browser helper from Vinted's messages,
    #        2. the helper's view of the Vinted profile (listing closed as sold),
    #        3. Mojonator's own "sold on Vinted" mark (backstop, every cycle).
    #      Recent sales only (BACKSTOP_DAYS).  A listing already off eBay is just recorded, quietly.  A listing with more than one
    #      copy left is never zeroed - Doug gets an alert to take one copy off.  More than BACKSTOP_MAX in one cycle = stop and alert.
    BACKSTOP_DAYS = 7
    BACKSTOP_MAX = 40

    def take_orders(self, orders):
        """Store what the helper read; wake the main loop when a sale is new."""
        clean = []
        for o in orders or []:
            ids = [str(i) for i in (o.get('itemIds') or []) if str(i).isdigit()]
            if not ids or not o.get('txId'): continue
            clean.append({'txId': str(o['txId']), 'itemIds': ids, 'side': str(o.get('side') or ''), 'sale': bool(o.get('sale')), 'statusCode': o.get('statusCode'),
                          'date': str(o.get('date') or '')[:25], 'title': str(o.get('title') or '')[:120]})
        if self.dry: return len(clean)
        old = {(o['txId'], o['sale']) for o in self.vinted_orders()}
        keep = {o['txId']: o for o in self.vinted_orders()}
        for o in clean: keep[o['txId']] = o
        cut = time.strftime('%Y-%m-%d', time.gmtime(now() - 86400 * 30))
        save_json(ORDERS_FILE, {'at': iso(), 'orders': [o for o in keep.values() if (o['date'] or '9999')[:10] >= cut]})
        self.state['orders_at'] = now()
        fresh = [o for o in clean if o['sale'] and (o['txId'], True) not in old]
        if fresh:
            log('Vinted orders from the browser helper: %d, new sale(s): %s' % (len(clean), ', '.join('%s (%d item%s)' % (o['txId'], len(o['itemIds']), '' if len(o['itemIds']) == 1 else 's') for o in fresh[:8])))
            wake.set()
        return len(clean)

    def vinted_orders(self):
        o = load_json(ORDERS_FILE, None) if not self.dry else None
        return (o or {}).get('orders') or []

    def vinted_sold_ids(self):
        """{vintedId: why} for items that recent Vinted sales or the Vinted profile say are sold."""
        out, cut = {}, time.strftime('%Y-%m-%d', time.gmtime(now() - 86400 * self.BACKSTOP_DAYS))
        ward = {str(w.get('id')): w for w in self.wardrobe()}
        for o in self.vinted_orders():
            if o.get('side') != 'seller' or not o.get('sale'): continue
            if str(o.get('date') or '9999')[:10] < cut: continue
            ids = [str(i) for i in (o.get('itemIds') or []) if i]
            for vid in ids:
                w = ward.get(vid)
                if w is not None and not w.get('closed'): continue  # the profile shows it for sale again (order cancelled)
                out.setdefault(vid, 'Vinted order %s (%d item%s)' % (o.get('txId'), len(ids), '' if len(ids) == 1 else 's'))
        for vid, w in ward.items():
            if w.get('closed') and w.get('closing', 'sold') in ('sold', '') and vid not in out:
                out[vid] = 'Vinted profile shows it sold'
        return out, cut

    def backstop(self):
        """Every Vinted-sold item with an exact eBay pair must be off eBay."""
        if not self.links.count: return 0, 0
        done = self.state.setdefault('backstop', {})
        for k in [k for k, v in done.items() if now() - v > 45 * 86400]: done.pop(k, None)
        sold, cut = self.vinted_sold_ids()
        cands = {}
        for vid, why in sold.items():
            for rec in self.links.for_vinted(vid):
                if rec['saleDate'] and rec['saleDate'] < cut: continue  # an old sale - not this program's business any more
                cands[rec['id']] = (rec, why)
        for recs in self.links.by_vinted.values():
            for rec in recs:
                if rec['vintedStatus'] == 'sold' and rec['id'] not in cands and (not rec['saleDate'] or rec['saleDate'] >= cut):
                    cands[rec['id']] = (rec, 'Mojonator marks it sold on Vinted')
        checked = acted = 0
        for rid, (rec, why) in cands.items():
            if rid in done or not rec['ebayItemId']: continue
            prev = self.state['sold'].get(rid)
            if prev and prev.get('site') == 'vinted': done[rid] = now(); continue  # already handled (sale email)
            if self.too_fresh('bs:' + rid): continue
            if prev:  # it sold on eBay first and now Vinted shows it sold too
                self.sold_on('vinted', rec, why); done[rid] = now(); continue
            if acted >= self.BACKSTOP_MAX:
                self.tell('Crosslist sync stopped: too many at once', 'More than %d eBay listings would come off eBay in one go because Vinted shows them sold. Nothing more was changed. Check the log on the %s.' % (self.BACKSTOP_MAX, self.pc), key='bsmax', high=True)
                break
            try: st = self.ebay.item_state(rec['ebayItemId'])
            except Exception as e:
                log('backstop: could not check eBay %s for "%s": %s' % (rec['ebayItemId'], rec['title'][:50], e)); continue  # next cycle tries again
            checked += 1
            if st['available'] < 1:
                done[rid] = now(); continue  # already off eBay - nothing to say
            if not rec['exact']:  # an old title-only link: never changed automatically, only an alert
                done[rid] = now()
                self.note('  %s: "%s" - linked to eBay %s by title only, NOT changed - alert' % (why, rec['title'][:60], st['id']))
                self.tell('Sold on Vinted - on eBay too? ' + rec['title'][:45], 'Sold on Vinted (%s). Mojonator links it to live eBay listing %s by title only, so nothing was changed. End it only if it is the same item. Location %s.' % (why, st['id'], rec['location'] or '?'),
                          click='https://www.ebay.com/itm/' + st['id'], key='bstitle:' + rid, high=True)
                continue
            self.note('Vinted sale (%s): %s - still live on eBay %s' % (why, rec['title'][:70], st['id']))
            self.sold_on('vinted', rec, why)
            done[rid] = now(); acted += 1
        return checked, acted

    def check_queue(self):
        """Hides the browser has not confirmed in time -> alert with the link."""
        mins = float(self.cfg.get('hide_alert_minutes', 30))
        with lock:
            for q in self.state['queue']:
                if q['done'] or q.get('alerted') or self.backup: continue  # backup: the 'browser not answering' alert below covers it
                if now() - q['queued'] > mins * 60:
                    q['alerted'] = True
                    self.alerts.send('Delete on Vinted: ' + q['title'][:60], 'Sold on eBay. The automatic delete has not happened in %d min. Delete it on Vinted. Location %s.' % (mins, q.get('location') or '?'), click=q['url'], high=True)
            self.state['queue'] = [q for q in self.state['queue'] if not (q['done'] and now() - q['queued'] > 7 * 86400)]
            rl = self.state.get('relists') or {}
            for k, j in list(rl.items()):
                if not j['done'] and not j.get('alerted') and now() - j['due'] > 45 * 60:
                    j['alerted'] = True
                    self.alerts.send('Relist on Vinted waiting: ' + j['title'][:45], 'Sold on Vinted; the spare copy has not gone back up after 45 min (Chrome helper on the %s?). eBay %s, location %s.' % (self.pc, j['ebayId'], j['sku'] or '?'),
                                     click='https://www.vinted.com/items/' + k, key='relistwait:' + k, high=True)
                if now() - j['queued'] > 14 * 86400: rl.pop(k, None)
            ll = self.state.get('relist_links') or {}
            for k in [k for k, t in ll.items() if now() - t['at'] > 3 * 86400]: ll.pop(k, None)
        seen = self.state.get('browser_seen', 0)
        if self.live and now() - seen > 20 * 60 and now() - self.started > 20 * 60:  # 20 min grace after start-up
            waiting = len([q for q in self.state['queue'] if not q['done']])
            self.alerts.send('Vinted browser on the %s is not answering' % self.pc, 'The Chrome helper on the %s has not checked in for %s. Open Chrome there on vinted.com and make sure you are signed in.%s' % (self.pc, 'over 20 minutes' if seen else 'yet (never seen)', (' %d Vinted listing(s) are waiting to be checked.' % waiting) if waiting else ''),
                             key='browser', high=not self.backup or bool(waiting), repeat_hours=24 if self.backup and not waiting else 6)

    # ---- 0.4.8 (Doug's rule: Mojonator's eBay sync runs every hour).  The sync is scheduled on GitHub at :17 and :47, but GitHub's
    #      scheduler skips most of those runs for this repo (Dec 14-18 2026: 1.7 to 12.7 hours apart, typically about 4; the runs
    #      that do start take 30 s and succeed).  So the main PC, which is always on, asks GitHub to run it: when the last sync is
    #      older than ebay_sync_kick_minutes, once, and only between :13 and :24 - inside the :12-:30 window the Vinted helpers
    #      already keep clear for the sync's commit.  No eBay or Vinted request is made here; it is one call to GitHub.
    #      Needs the GitHub token in config.json to allow Actions (read and write) on the repo; if GitHub refuses, Doug is told
    #      once a week and nothing else changes (GitHub's own schedule keeps running as before).
    def kick_ebay_sync(self, minute=None):
        mins = float(self.cfg.get('ebay_sync_kick_minutes', 50) or 0)
        g = self.cfg.get('github', {})
        if self.dry or self.backup or not self.live or mins <= 0 or not g.get('token') or not g.get('repo') or g.get('local_file'): return 'off'
        if self.links.last_sync is None: return 'unknown'
        age = now() - self.links.last_sync
        if age < mins * 60: return 'fresh'
        minute = time.gmtime().tm_min if minute is None else minute
        if not 13 <= minute <= 24: return 'wait'
        if now() - (self.state.get('sync_kick_at') or 0) < 30 * 60 or now() < (self.state.get('sync_kick_off_until') or 0): return 'recent'
        self.state['sync_kick_at'] = now()
        url = 'https://api.github.com/repos/%s/actions/workflows/%s/dispatches' % (g['repo'], self.cfg.get('ebay_sync_workflow') or 'ebay-sync.yml')
        try:
            http(url, data=json.dumps({'ref': 'main'}).encode(), method='POST', timeout=30,
                 headers={'Authorization': 'Bearer ' + g['token'], 'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json', 'User-Agent': 'mojo-crosslist-sync'})
            log('eBay sync started on GitHub (the last one was %d min ago)' % (age / 60)); return 'kicked'
        except urllib.error.HTTPError as e:
            log('eBay sync could not be started on GitHub: HTTP %s' % e.code)
            if e.code in (401, 403, 404):
                self.state['sync_kick_off_until'] = now() + 24 * 3600  # not allowed: try again tomorrow, not every cycle
                self.alerts.send('eBay sync could not be started from the %s' % self.pc, 'Mojonator\'s last eBay sync was %d min ago and GitHub refused the start request (%s). The GitHub token in config.json needs the Actions permission (read and write) on %s. Until then the sync only runs when GitHub\'s own schedule fires.' % (age / 60, e.code, g['repo']),
                                 key='synckick', repeat_hours=24 * 7)
            return 'refused'
        except Exception as e:
            log('eBay sync could not be started on GitHub: %s' % e); return 'failed'

    def cycle(self):
        ok = True; first = not self.state.get('baselined')
        steps = [('Mojonator links', lambda: (self.links.refresh(), self.new_pairs_check())),
                 ('eBay orders', lambda: self.check_ebay(baseline=first)),
                 ('Vinted sale emails', lambda: self.check_mail(baseline=first)),
                 ('Vinted orders backstop', lambda: None if first else self.backstop())]
        for name, fn in steps:
            try:
                r = fn()
                if name == 'eBay orders': log('eBay: %d order(s) in window, %d new%s' % (r[0], r[1], ' (baseline, not acted on)' if first else ''))
                if name == 'Vinted sale emails': log('mail: %d Vinted sale email(s) in window, %d new%s' % (r[0], r[1], ' (baseline, not acted on)' if first else ''))
                if name == 'Vinted orders backstop' and r and (r[0] or r[1]): log('backstop: %d still-open eBay pair(s) checked, %d taken off eBay' % r)
                self.state.get('fails', {}).pop(name, None)
            except Exception as e:
                ok = False
                log('%s FAILED: %s' % (name, e)); log(traceback.format_exc(limit=3))
                fails = self.state.setdefault('fails', {}); fails[name] = fails.get(name, 0) + 1
                if fails[name] >= 2:  # one blip is retried quietly; two in a row is an alert
                    self.alerts.send('Crosslist sync problem on the %s: %s' % (self.pc, name), '%s failed twice in a row: %s' % (name, str(e)[:200]), key='fail:' + name, high=True)
                if name == 'Mojonator links' and not self.links.count: break
        if ok and first:
            self.state['baselined'] = iso()
            log('baseline done: existing orders and emails recorded; watching for new sales from now on (%d linked Vinted records)' % self.links.count)
        try: self.check_queue()
        except Exception as e: log('queue check failed: %s' % e)
        try: self.kick_ebay_sync()
        except Exception as e: log('eBay sync start check failed: %s' % e)
        self.state['last_cycle'] = now(); self.state['last_ok'] = ok
        self.save()
        url = self.cfg.get('healthcheck_url')
        if url:
            try: http(url.rstrip('/') + ('' if ok else '/fail'), timeout=20)
            except Exception as e: log('watchdog ping failed: %s' % e)
        return ok


# ---------------------------------------------------------------- local endpoint for the Chrome helper
def make_handler(svc):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

        def _ok(self):
            if self.headers.get('Origin'):  # web pages are refused; only the userscript (no Origin) and local tools get in
                self._send(403, {'error': 'forbidden'}); return False
            return True

        def do_GET(self):
            if not self._ok(): return
            if self.path.startswith('/queue'):
                with lock:
                    svc.state['browser_seen'] = now()
                    q = [{'vintedId': x['vintedId'], 'title': x['title']} for x in svc.state['queue'] if not x['done']] if svc.live else []
                    rl = [{'soldId': j['soldId'], 'ebayId': j['ebayId'], 'sku': j['sku'], 'title': j['title']} for j in (svc.state.get('relists') or {}).values()
                          if not j['done'] and now() >= j['due']] if svc.relist_ok() else []
                    ws = svc.state.get('want_sync') or 0
                    want = now() - ws < 6 * 3600 and (svc.state.get('sync_at') or 0) < ws  # 0.4.6
                self._send(200, {'mode': svc.cfg.get('mode'), 'queue': q, 'relist': rl, 'version': VERSION, 'role': 'backup' if svc.backup else 'main',
                                 'want_sync': bool(want), 'want_orders': False})
            elif self.path.startswith('/ghtoken'):  # 0.3.0: the browser helper keeps Mojonator's Vinted links up to date with this
                g = svc.cfg.get('github', {})
                self._send(200, {'token': g.get('token') or '', 'repo': g.get('repo') or '', 'role': 'backup' if svc.backup else 'main', 'version': VERSION})
            elif self.path.startswith('/status'):
                with lock:
                    s = svc.state
                    self._send(200, {'version': VERSION, 'mode': svc.cfg.get('mode'), 'role': 'backup' if svc.backup else 'main', 'last_cycle': iso(s.get('last_cycle')) if s.get('last_cycle') else None,
                                     'last_ok': s.get('last_ok'), 'linked_records': svc.links.count, 'pending_hides': len([x for x in s['queue'] if not x['done']]), 'live_ebay_unlinked': len(svc.links.live),
                                     'vinted_seen': iso(s['wardrobe_at']) if s.get('wardrobe_at') else None,
                                     'browser_seen': iso(s['browser_seen']) if s.get('browser_seen') else None})
            else: self._send(404, {'error': 'not found'})

        def do_POST(self):
            if not self._ok(): return
            if self.path.startswith('/done'):
                try: body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                except Exception: body = {}
                vid = str(body.get('vintedId') or ''); good = bool(body.get('ok')); acted = body.get('acted', True)
                did = 'deleted' if body.get('deleted') else 'hidden'  # 0.4.8: helper 0.5.1 deletes; an older helper still hides and says so here
                with lock:
                    svc.state['browser_seen'] = now()
                    for x in svc.state['queue']:
                        if x['vintedId'] == vid and not x['done']:
                            if good: x['done'] = True
                            if good and acted: svc.want_sync('Vinted listing ' + did)
                            log('Vinted take-down %s: %s %s' % (vid, (('confirmed ' + did) if acted else 'was already off sale, nothing to do -') if good else 'FAILED', body.get('detail') or ''))
                            record_action('hide-vinted', x['title'], x.get('ebayId', ''), vid, ((did + ' (checked)') if acted else 'already off sale') if good else 'FAILED ' + str(body.get('detail') or '')[:150])
                            if good and acted and did == 'hidden' and not x.get('old_helper'):
                                x['old_helper'] = True
                                svc.alerts.send('Vinted helper is out of date on the %s' % svc.pc, 'It HID a sold listing instead of deleting it (%s). Update the Chrome helper to 0.5.1 and delete that listing on Vinted.' % x['title'][:60], click=x['url'], key='oldhelper', high=True, repeat_hours=24)
                            if good and acted and svc.backup:
                                svc.alerts.send('BACKUP %s it on Vinted: ' % ('deleted' if did == 'deleted' else 'hid') + x['title'][:50], 'Sold on eBay. The X51 had not taken it off Vinted, so the %s did (%s). Check the X51.' % (svc.pc, did), click=x['url'], high=True)
                            elif good:
                                svc.ok_note('ebay', x['title'], 'Sold on eBay. Vinted listing %s. Location %s.' % ((did + ' and checked') if acted else 'is off sale (checked by the %s)' % svc.pc, x.get('location') or '?'), x['url'], vid)
                            if not good and not x.get('alerted'):
                                x['alerted'] = True
                                svc.alerts.send('Delete on Vinted: ' + x['title'][:60], 'Sold on eBay. The automatic delete failed (%s). Delete it on Vinted.' % str(body.get('detail') or '')[:100], click=x['url'], high=True)
                    svc.save()
                self._send(200, {'ok': True})
            elif self.path.startswith('/wardrobe'):  # 0.3.0: what the browser helper sees on the Vinted profile right now
                try: body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                except Exception: body = {}
                items = []
                for o in body.get('items') or []:
                    codes = []
                    for u in o.get('photos') or []:
                        m = PHOTO_RE.search(u or '')
                        if m and m.group(1) not in codes: codes.append(m.group(1))
                    items.append({'id': str(o.get('id')), 'title': o.get('title') or '', 'closed': bool(o.get('closed')), 'closing': str(o.get('closing') or ''), 'hidden': bool(o.get('hidden')), 'url': o.get('url') or '', 'codes': codes})
                with lock:
                    svc.state['browser_seen'] = now()
                    if items:
                        save_json(WARD_FILE, {'at': iso(), 'items': items}); svc.state['wardrobe_at'] = now(); svc.state['sync_at'] = now()
                    for u in body.get('unsure') or []:  # Mojonator could not tell which eBay listing a new Vinted listing belongs to
                        opts = ', '.join('%s %s' % (e.get('ebayItemId'), e.get('sku') or '') for e in (u.get('ebay') or [])[:4])
                        svc.alerts.send('Is this cross-listed? ' + str(u.get('title') or '')[:55], 'A Vinted listing has the same title as live eBay listing(s) %s. It is NOT marked as cross-listed and the program will not act on it. If it is the same item, link it in Mojonator (Vinted, Needs confirmation) or tell Claude.' % opts,
                                        click='https://www.vinted.com/items/' + str(u.get('vintedId')), key='unsure:' + str(u.get('vintedId')), repeat_hours=24 * 365)
                    r = body.get('sync')
                    if r: log('Mojonator Vinted sync by the browser helper: %s' % str(r)[:300])
                    if body.get('orders') is not None: svc.take_orders(body.get('orders'))
                    for mk in body.get('marked') or []:
                        log('  marked cross-listed in Mojonator: %s (eBay %s, Vinted %s, %s)' % (str(mk.get('title'))[:60], mk.get('ebayItemId'), mk.get('vintedId'), mk.get('sku')))
                    svc.save()
                self._send(200, {'ok': True, 'count': len(items)})
            elif self.path.startswith('/relisted'):  # 0.3.6
                try: body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                except Exception: body = {}
                with lock: svc.state['browser_seen'] = now()
                svc.relisted(body)
                self._send(200, {'ok': True})
            elif self.path.startswith('/orders'):  # 0.3.4: recent Vinted sales with every item in each (from Vinted's messages)
                try: body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                except Exception: body = {}
                with lock:
                    svc.state['browser_seen'] = now()
                    n = svc.take_orders(body.get('orders') or [])
                    svc.save()
                self._send(200, {'ok': True, 'count': n})
            else: self._send(404, {'error': 'not found'})
    return H


# ---------------------------------------------------------------- entry points
def self_test(cfg):
    print('Mojo Crosslist Sync %s - connection test (changes nothing)\n' % VERSION)
    svc = Service(cfg, dry=True); good = True

    def step(name, fn):
        nonlocal good
        try: print('[ OK ] %s: %s' % (name, fn()))
        except Exception as e: good = False; print('[FAIL] %s: %s' % (name, e))
    step('Mojonator data', lambda: (svc.links.refresh(), '%d Vinted-linked records, %d eBay numbers, %d photo codes' % (svc.links.count, len(svc.links.by_ebay), len(svc.links.by_photo)))[1])
    step('eBay sign-in', lambda: (svc.ebay.token(), 'token issued')[1])

    def ebay_replay():
        n, new = svc.check_ebay(days=7); return '%d order(s) in the last 7 days' % n
    step('eBay orders', ebay_replay)

    def mail_replay():
        n, new = svc.check_mail(days=7); return '%d Vinted sale email(s) in the last 7 days' % n
    step('Gmail (Vinted sale emails)', mail_replay)
    if cfg.get('ntfy_topic'):
        step('Phone alert', lambda: ('sent - check your phone' if Alerts(cfg, {}).send('Crosslist sync test', 'Connection test from the %s.' % svc.pc) else 'NOT sent'))
    if cfg.get('healthcheck_url'):
        step('Watchdog ping', lambda: (http(cfg['healthcheck_url'], timeout=20), 'pinged')[1])
    print('\nReplay of the last 7 days (what it would have done):')
    lines = [l for l in svc.report if l.strip()]
    print('\n'.join(lines) if lines else '  no cross-listed sales found in that window')
    print('\n' + ('ALL CHECKS PASSED' if good else 'SOME CHECKS FAILED - fix the lines marked FAIL'))
    return good


def main():
    cfg = merged_config()
    if cfg is None:
        save_json(CONFIG_FILE, DEFAULT_CONFIG)
        print('Created %s - fill it in, then start again.' % CONFIG_FILE); input('Press Enter to close.'); return 1
    if '--backup' in sys.argv: cfg['role'] = 'backup'   # Start-backup.bat: the main PC's config.json can be copied as it is
    if '--live' in sys.argv: cfg['mode'] = 'live'
    if cfg.get('role') == 'backup':
        cfg['healthcheck_url'] = cfg.get('backup_healthcheck_url') or ''  # never ping the main PC's watchdog: a dead main PC must not look alive
        cfg['pc_name'] = cfg.get('backup_pc_name') or (cfg.get('pc_name') if cfg.get('pc_name') not in ('', 'X51') else 'backup PC')
    if '--test' in sys.argv:
        ok = self_test(cfg)
        if getattr(sys, 'frozen', False): input('\nPress Enter to close.')
        return 0 if ok else 1
    svc = Service(cfg)
    try: server = ThreadingHTTPServer(('127.0.0.1', int(cfg.get('port', 8765))), make_handler(svc))
    except OSError:
        print('Crosslist sync is already running (port %s in use).' % cfg.get('port')); time.sleep(5); return 1
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log('Mojo Crosslist Sync %s started - mode %s, role %s, every %s min' % (VERSION, cfg.get('mode'), 'BACKUP (acts %s min after a sale, only if the main PC has not)' % cfg.get('backup_delay_minutes') if svc.backup else 'main', cfg.get('poll_minutes')))
    if cfg.get('mode') != 'live': log('WATCH-ONLY: nothing on eBay or Vinted will be changed')
    while True:
        try: svc.cycle()
        except Exception as e:
            log('cycle crashed: %s' % e); log(traceback.format_exc(limit=5))
        wake.wait(max(60, float(cfg.get('poll_minutes', 10)) * 60)); wake.clear()  # 0.3.4: a new Vinted order wakes it early
        time.sleep(5)


if __name__ == '__main__':
    sys.exit(main() or 0)
