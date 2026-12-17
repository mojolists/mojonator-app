"""Garage HQ - the browser dashboard's data, built by Crosslist Sync on the MAIN PC (0.4.0, Doug 2026-12-10).

Every cycle (about 10 minutes) it gathers, read-only:
  eBay   (Trading API, the program's existing sign-in): today's sales, paid-not-shipped orders (to pack), shipped orders,
         Doug's own purchases (OrderRole Buyer), buyer messages (headers), open Best Offers; hourly the active listings
         (watch counts, photos) and, if the eBay sign-in allows it, listing views (Analytics API).
  Gmail  (the mojolists.recycled inbox, IMAP, read-only): Vinted pickup-ready / "should have arrived" / delivered emails ->
         the 2-day report windows on Doug's Vinted purchases; and (0.4.5) his Vinted SALES - sale, shipping-label,
         "on its way to the buyer" and completed emails -> Vinted To pack / Outgoing, so those panels no longer depend on
         Vinted's inbox (its old address started answering 404 on 2026-12-15).
  Vinted (from the browser helper in the always-open Vinted tab, hourly in the daytime): inbox, purchases, offers,
         notifications, favorites and views.
  Mojonator (data.json, already cached by the program): locations and original listed dates.

The result is encrypted (HMAC-SHA256 counter-mode stream + HMAC tag, standard library only) with a random key that never
leaves this PC except inside the unlock link sent once to Doug's phone, and written as hq.enc to a one-commit branch
(hq-data) of the public mojonator-app repo.  The page at mojolists.com/mojonator-app/hq/ downloads it and decrypts it
in the browser - no eBay or GitHub token on any device.

A 2-day window gets a phone alert when it opens, with 24 hours left and with 6 hours left, until Doug taps "Got it" on
the page (sent back over a private ntfy topic that only the encrypted data names).
"""
import base64, calendar, email, email.policy, email.utils, hashlib, hmac, html, imaplib, json, os, re, secrets, ssl, time, urllib.error, zlib

PAGE_URL = 'https://mojolists.com/mojonator-app/hq/'
WINDOW_HOURS = 48
KNOWN_SHOPS = ['Pronto Media', 'Double Phoenix Games', 'Hair Dreams']


# ---------------------------------------------------------------- encryption (the page does the same with Web Crypto)
def _prf(key, msg): return hmac.new(key, msg, hashlib.sha256).digest()


def _stream_xor(ek, nonce, data):
    out = bytearray(len(data))
    for i in range(0, len(data), 32):
        ks = _prf(ek, nonce + (i // 32).to_bytes(4, 'big'))
        chunk = data[i:i + 32]
        out[i:i + len(chunk)] = bytes(a ^ b for a, b in zip(chunk, ks))
    return bytes(out)


def seal(key, plain):
    """bytes -> {'v','n','c','t'} (base64).  Compress, encrypt, then MAC nonce+ciphertext."""
    ek, mk = _prf(key, b'mojo-hq enc'), _prf(key, b'mojo-hq mac')
    nonce = secrets.token_bytes(16)
    ct = _stream_xor(ek, nonce, zlib.compress(plain, 9))
    tag = _prf(mk, nonce + ct)
    b = lambda x: base64.b64encode(x).decode()
    return {'v': 1, 'n': b(nonce), 'c': b(ct), 't': b(tag)}


def unseal(key, box):
    ek, mk = _prf(key, b'mojo-hq enc'), _prf(key, b'mojo-hq mac')
    nonce, ct, tag = (base64.b64decode(box[k]) for k in ('n', 'c', 't'))
    if not hmac.compare_digest(_prf(mk, nonce + ct), tag): raise ValueError('wrong key or damaged data')
    return zlib.decompress(_stream_xor(ek, nonce, ct))


def key_bytes(k): return base64.urlsafe_b64decode(k + '=' * (-len(k) % 4))


# ---------------------------------------------------------------- small parsers
def norm(s): return re.sub(r'[^a-z0-9]+', ' ', html.unescape(str(s or '')).lower()).strip()


def strip_tags(s):
    s = re.sub(r'(?is)<(script|style).*?</\1>', ' ', s or '')
    s = re.sub(r'(?i)<br\s*/?>|</p>|</div>|</tr>', '\n', s)
    return html.unescape(re.sub(r'<[^>]+>', ' ', s))


def ebay_ts(s):
    """'2026-12-10T15:04:05.000Z' -> epoch seconds (0 if blank)."""
    if not s: return 0
    try: return calendar.timegm(time.strptime(s[:19], '%Y-%m-%dT%H:%M:%S'))
    except Exception: return 0


def local_day(ts): return time.strftime('%Y-%m-%d', time.localtime(ts)) if ts else ''


def track_url(carrier, number):
    c = (carrier or '').upper(); n = urllib_quote(number)
    if not number: return ''
    if 'UPS' in c: return 'https://www.ups.com/track?tracknum=' + n
    if 'FEDEX' in c: return 'https://www.fedex.com/fedextrack/?trknbr=' + n
    return 'https://tools.usps.com/go/TrackConfirmAction?tLabels=' + n


def urllib_quote(s):
    import urllib.parse
    return urllib.parse.quote(str(s or ''))


def parse_orders_full(x, c):
    """GetOrders XML -> list of dicts with what the dashboard needs."""
    out = []
    for o in re.findall(r'<Order>(.*?)</Order>', x, re.S):
        status = c.xval(o, 'OrderStatus')
        if status in ('Cancelled', 'CancelPending', 'Inactive'): continue
        lines = []
        for t in re.findall(r'<Transaction>(.*?)</Transaction>', o, re.S):
            item = c.xval(t, 'Item')
            lines.append({'itemId': c.xval(item, 'ItemID'), 'title': html.unescape(c.xval(item, 'Title')), 'sku': html.unescape(c.xval(item, 'SKU')),
                          'qty': int(c.xval(t, 'QuantityPurchased') or 1)})
        trk = re.search(r'<ShipmentTrackingDetails>(.*?)</ShipmentTrackingDetails>', o, re.S)
        carrier = c.xval(trk.group(1), 'ShippingCarrierUsed') if trk else ''
        number = c.xval(trk.group(1), 'ShipmentTrackingNumber') if trk else ''
        out.append({'id': c.xval(o, 'OrderID'), 'created': ebay_ts(c.xval(o, 'CreatedTime')), 'paid': ebay_ts(c.xval(o, 'PaidTime')),
                    'shipped': ebay_ts(c.xval(o, 'ShippedTime')), 'total': float(c.xval(o, 'Total') or 0),
                    'buyer': c.xval(o, 'BuyerUserID'), 'seller': c.xval(o, 'SellerUserID'), 'status': status,
                    'carrier': carrier, 'tracking': number, 'lines': lines})
    return out


def parse_messages(x, c):
    out = []
    for m in re.findall(r'<Message>(.*?)</Message>', x, re.S):
        out.append({'id': c.xval(m, 'MessageID'), 'from': html.unescape(c.xval(m, 'Sender')), 'subject': html.unescape(c.xval(m, 'Subject')),
                    'itemId': c.xval(m, 'ItemID'), 'at': ebay_ts(c.xval(m, 'ReceiveDate')), 'read': c.xval(m, 'Read') == 'true',
                    'ext': c.xval(m, 'ExternalMessageID')})
    return out


def parse_best_offers(x, c):
    out = []
    for blk in re.findall(r'<ItemBestOffers>(.*?)</ItemBestOffers>', x, re.S):
        item = c.xval(blk, 'Item')
        iid, title = c.xval(item, 'ItemID'), html.unescape(c.xval(item, 'Title'))
        bin_ = c.xval(item, 'BuyItNowPrice')
        for bo in re.findall(r'<BestOffer>(.*?)</BestOffer>', blk, re.S):
            if c.xval(bo, 'Status') not in ('', 'Pending', 'Active'): continue
            out.append({'site': 'ebay', 'itemId': iid, 'title': title, 'offer': c.xval(bo, 'Price'), 'price': bin_,
                        'buyer': c.xval(c.xval(bo, 'Buyer'), 'UserID'), 'expires': ebay_ts(c.xval(bo, 'ExpirationTime')),
                        'url': 'https://www.ebay.com/itm/' + iid})
    return out


def parse_active(x, c):
    out = []
    for it in re.findall(r'<Item>(.*?)</Item>', x, re.S):
        iid = c.xval(it, 'ItemID')
        if not iid: continue
        pic = c.xval(it, 'GalleryURL') or (re.findall(r'<PictureURL>(.*?)</PictureURL>', it) or [''])[0]
        out.append({'id': iid, 'title': html.unescape(c.xval(it, 'Title')), 'watch': int(c.xval(it, 'WatchCount') or 0),
                    'start': ebay_ts(c.xval(it, 'StartTime')), 'pic': html.unescape(pic), 'sku': html.unescape(c.xval(it, 'SKU')),
                    'qty': int(c.xval(it, 'QuantityAvailable') or 0), 'price': c.xval(it, 'CurrentPrice')})
    return out


# ---------------------------------------------------------------- Vinted emails
NOTICE_RE = re.compile(r"should have (?:been )?(?:arrived|delivered)|seems? (?:to be )?lost|(?:has|did) your (?:order|parcel|package|item)s? arrived?"
                       r"|is everything ok|everything ok with your order|confirm (?:that )?everything|2 days to (?:report|let us know)", re.I)
PICKUP_RE = re.compile(r"delivered your (?:package|parcel)|(?:is|are) (?:now )?ready (?:for|to be|to) (?:pick ?up|collect)|ready for (?:pick ?up|collection)|waiting for you at", re.I)
# Seller side, and SpeedX drop-off notices ("We'll take it from here!", "We're all set for SpeedX to take over") are NOT purchase windows (2026-12-10)
BOUGHT_RE = re.compile(r"your purchase|you bought|thanks for (?:your )?(?:buying|purchase|order)|order confirm|receipt for|you(?:'ve| have) paid", re.I)
SELLER_SIDE_RE = re.compile(r"you sold|the buyer|your balance|payment (?:has been )?(?:released|transferred)|money (?:has been )?(?:added|transferred)|ship (?:it|your item)|shipping label"
                            r"|take it from here|to take over|dropped off|drop[- ]off|on (?:its|the) way to the buyer", re.I)


def classify_mail(raw):
    """-> {'id','at','subject','kind','titles','shop','text'}.  kind: pickup | notice | delivered | sale | seller | other"""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    subject = str(msg.get('Subject') or '')
    mid = str(msg.get('Message-ID') or '').strip() or ('no-id:' + subject + str(msg.get('Date')))
    try: at = int(email.utils.parsedate_to_datetime(str(msg.get('Date'))).timestamp())
    except Exception: at = 0
    body_html, body_text = '', ''
    for part in msg.walk():
        ct = part.get_content_type()
        try: payload = part.get_content()
        except Exception: payload = (part.get_payload(decode=True) or b'').decode('utf-8', 'replace')
        if ct == 'text/html' and not body_html: body_html = payload
        elif ct == 'text/plain' and not body_text: body_text = payload
    text = re.sub(r'\s+', ' ', (body_text or '') + ' ' + strip_tags(body_html)).strip()
    titles = []
    for m in re.finditer(r'<img[^>]+(?:src="[^"]*vinted\.net/t[^"]*"[^>]*alt="([^"]*)"|alt="([^"]*)"[^>]+src="[^"]*vinted\.net/t[^"]*")', body_html or ''):
        t = html.unescape(m.group(1) or m.group(2) or '').strip()
        if t and t not in titles: titles.append(t)
    s = subject + ' ' + text[:4000]
    shop = ''
    for k in KNOWN_SHOPS:
        if k.lower() in s.lower(): shop = k; break
    if not shop:
        m = re.search(r"(?:pick(?:ed)? ?up (?:at|from)|Vinted Go (?:Shop|shop|location|point)\s*[:-])\s*([A-Z][A-Za-z0-9&' -]{2,40}?)(?=[.,!\n]|$| is | has )", s)
        if m: shop = m.group(1).strip()
    offer, extra = None, {}
    ml = re.match(r'\s*(.+?)\s+shipping label\b', subject, re.I) if re.search(r'Transaction ID', text) else None
    mu = re.match(r'\s*Order update for (.+?)\s*$', subject, re.I)
    mo = re.match(r'\s*New offer for (.+?)\s*$', subject, re.I)
    mr = re.search(r'refund for ["\u201c](.+?)["\u201d]', subject, re.I) or re.search(r'return (?:for|of) ["\u201c](.+?)["\u201d]', subject, re.I)
    ml2 = re.search(r"after ([A-Z][a-z]{2,8}\.? \d{1,2})(?:,? (\d{4}))?.{0,120}?2 days to report a lost (?:package|parcel|order)", text.replace('\u2019', "'"), re.I)
    if ml2: extra['lost'] = ml2.group(1).replace('.', '') + (' ' + ml2.group(2) if ml2.group(2) else '')
    if re.search(r'\bmessages?\b', subject, re.I) and not re.search(r'\b(?:sold|offer|shipping label)\b', subject, re.I) and not mo:
        # 0.4.6: Vinted's "new message" email - the dashboard's Vinted inbox now comes from these, not from the helper
        kind = 'message'
        mw = re.search(r'(?:from|by)\s+@?([A-Za-z0-9_.-]{2,40})', subject) or re.search(r'^\s*@?([A-Za-z0-9_.-]{2,40})\s+(?:sent|wrote|replied|has sent)', subject, re.I)
        extra['who'] = mw.group(1) if mw else ''
    elif mo:  # 0.4.2: someone offered on one of Doug's Vinted listings
        kind = 'offer'; titles = [re.sub(r'\s+-\s+[A-Z0-9 ]{1,12}$', '', mo.group(1)).strip()] + titles
        am = re.search(r'\$\s?(\d+(?:\.\d{2})?)', text); offer = am.group(1) if am else None
    elif mr:  # 0.4.2: a refund/return closes that order's report window
        kind = 'refund'; titles = [mr.group(1).strip()] + titles
    elif re.search(r'sold an item', subject, re.I):
        kind = 'sale'
        mb = re.search(r'has bought\.?\s+(.+?)\.?\s+\$\s?(\d+(?:\.\d{2})?)', text)
        if mb: titles = [mb.group(1).strip()] + [t for t in titles if t != mb.group(1).strip()]; extra['price'] = mb.group(2)
    elif ml:  # 0.4.5: Doug's shipping label for a Vinted sale - lists EVERY item of the order, plus its transaction id
        kind = 'vlabel'; titles = split_titles(ml.group(1))
        mt = re.search(r'Transaction ID:?\s*(\d{6,})', text); mk = re.search(r'Tracking code:?\s*([A-Z0-9]{8,})', text)
        extra.update({'tx': mt.group(1) if mt else '', 'tracking': mk.group(1) if mk else ''})
    elif mu and re.search(r'on (?:its|the) way to the buyer', text, re.I):  # 0.4.5: the buyer's package was scanned
        kind = 'vshipped'; titles = [mu.group(1).strip()]
    elif mu and re.search(r'has received their order', text, re.I):
        kind = 'vreceived'; titles = [mu.group(1).strip()]
    elif re.search(r'order is completed', subject, re.I) and re.search(r'your sale of (.+?) is complete', text, re.I):
        kind = 'vcompleted'; titles = [re.search(r'your sale of (.+?) is complete', text, re.I).group(1).strip()]
    elif SELLER_SIDE_RE.search(s): kind = 'seller'
    elif PICKUP_RE.search(s): kind = 'pickup'
    elif NOTICE_RE.search(s): kind = 'notice'
    elif re.search(r'\bdelivered\b', s, re.I): kind = 'delivered'
    # 0.4.6: Doug's own Vinted PURCHASES from their emails (the dashboard's Incoming used to come from the helper's inbox reads)
    elif BOUGHT_RE.search(s):
        kind = 'vbought'; mt = re.search(r'(?:purchase of|you bought|order for|receipt for)\s+["\u201c]?(.+?)["\u201d]?(?:\s+(?:is|has|was|for|from)\b|[.!]|$)', subject, re.I)
        if mt: titles = [mt.group(1).strip()] + [t for t in titles if t != mt.group(1).strip()]
    elif mu and re.search(r'(?:has been|was) (?:shipped|sent)|is on (?:its|the) way|on its way to you', text, re.I):
        kind = 'vbshipped'; titles = [mu.group(1).strip()] + titles
    else: kind = 'other'
    if mu and not titles: titles = [mu.group(1).strip()]  # 0.4.6: "Order update for <title>" names the item even when the body has no picture
    return dict({'id': mid, 'at': at, 'subject': subject[:140], 'kind': kind, 'titles': titles[:12], 'shop': shop, 'text': text[:240], 'offer': offer}, **extra)


def vinted_email_vin(mails, now):
    """0.4.6 (Doug 2026-12-17, no more Vinted reads on a clock): the dashboard's Vinted inbox, Doug's Vinted purchases and
    their lost-package dates, from his Vinted emails instead of the browser helper's hourly inbox reads.
    -> {'inbox': [...], 'buys': [...], 'offers': [], 'notes': []} in the shape the helper used to send."""
    inbox, buys = [], {}
    for m in sorted(mails, key=lambda m: -(m.get('at') or 0)):
        k = m.get('kind')
        if k == 'message' and len(inbox) < 12:
            inbox.append({'id': '', 'unread': now - (m.get('at') or 0) < 6 * 3600, 'text': (m.get('text') or '')[:160], 'at': m.get('at') or 0,
                          'who': m.get('who') or '', 'title': (m.get('titles') or [''])[0][:100]})
    for m in sorted(mails, key=lambda m: m.get('at') or 0):
        k, t = m.get('kind'), (m.get('titles') or [''])[0]
        if k not in ('vbought', 'vbshipped', 'notice', 'pickup', 'delivered', 'refund') and not m.get('lost'): continue
        key = 'mail:' + (norm(t) if t else m['id'])
        b = buys.get(key)
        if b is None:
            if k in ('refund',): continue
            b = buys[key] = {'conv': key, 'url': 'https://www.vinted.com/inbox', 'who': '', 'title': t or m.get('subject') or 'Vinted order', 'status': 'paid', 'lost': None, 'at': m.get('at') or 0}
        b['at'] = m.get('at') or b['at']
        if k in ('vbshipped', 'notice'): b['status'] = 'shipped'
        elif k == 'pickup': b['status'] = 'pickup'
        elif k == 'delivered': b['status'] = 'delivered'
        elif k == 'refund': b['status'] = 'canceled'
        if m.get('lost'): b['lost'] = m['lost']
    keep = [b for b in buys.values() if b['status'] != 'delivered' or b['lost']]
    return {'inbox': inbox, 'buys': keep, 'offers': [], 'notes': []}


def split_titles(s):
    """'A - A3, B - GBC' -> ['A - A3', 'B - GBC'].  Doug's titles end in a location code, so split only after one;
    with no codes, split on ', '."""
    pieces = [p.strip() for p in (s or '').split(', ') if p.strip()]
    if not any(LOC_END_RE.search(p) for p in pieces): return pieces
    out, cur = [], ''
    for p in pieces:
        cur = (cur + ', ' + p) if cur else p
        if LOC_END_RE.search(cur): out.append(cur); cur = ''
    if cur: out.append(cur)
    return out


LOC_END_RE = re.compile(r'\s-\s[A-Z0-9][A-Za-z0-9]*(?: [A-Za-z0-9]+){0,2}$')


def vinted_email_orders(mails):
    """0.4.5 (Doug 2026-12-16): Doug's Vinted SALES as his email shows them, so To pack / Outgoing don't depend on
    Vinted's inbox (its old address stopped answering on 2026-12-15).
      "You sold an item on Vinted"   -> sold (Vinted skips this email for many sales, so it is never the only source)
      "<titles> shipping label"      -> every item of the order + its transaction id and tracking code
      "Order update for <title>" ... "on its way to the buyer"  -> shipped (names only the FIRST item of a bundle)
      "... has received their order" / "This order is completed" -> done
    -> [{'key','tx','titles','sold','label','shipped','done','price','tracking'}] (times are unix seconds, 0 = not seen)"""
    orders = []

    def find(title, want=lambda o: True):
        n = norm_title(title)
        if not n: return None
        for o in sorted(orders, key=lambda o: -(o['label'] or o['sold'] or o['shipped'] or 0)):
            if want(o) and any(norm_title(t) == n for t in o['titles']): return o
        return None

    def new(key, titles):
        o = {'key': key, 'tx': '', 'titles': list(titles), 'sold': 0, 'label': 0, 'shipped': 0, 'done': 0, 'price': '', 'tracking': ''}
        orders.append(o); return o

    for m in sorted(mails, key=lambda m: m.get('at') or 0):
        k, at, ts = m.get('kind'), m.get('at') or 0, [t for t in (m.get('titles') or []) if t]
        if not ts: continue
        if k == 'sale':
            o = find(ts[0], lambda o: not o['sold'] and not o['shipped']) or new('sale:' + m['id'], ts[:1])
            o['sold'] = at; o['price'] = m.get('price') or o['price']
        elif k == 'vlabel':
            tx = m.get('tx') or ''
            o = next((o for o in orders if tx and o['tx'] == tx), None)
            if o is None:  # the label for an order whose sale email already came in
                o = next((o for t in ts for o in [find(t, lambda o: not o['tx'] and not o['shipped'])] if o), None) or new('tx:' + (tx or m['id']), ts)
            o['tx'] = tx or o['tx']; o['key'] = 'tx:' + o['tx'] if o['tx'] else o['key']
            o['titles'] = ts if len(ts) >= len(o['titles']) else o['titles']
            o['label'] = o['label'] or at; o['tracking'] = m.get('tracking') or o['tracking']
        elif k == 'vshipped':
            o = find(ts[0], lambda o: not o['shipped']) or new('ship:' + m['id'], ts[:1])
            o['shipped'] = at
        elif k in ('vreceived', 'vcompleted'):
            o = find(ts[0], lambda o: not o['done'])
            if o: o['done'] = at; o['shipped'] = o['shipped'] or at
    return orders


def norm_title(t):
    """For matching one email's title to another's: no location code, no punctuation, lower case."""
    t = LOC_END_RE.sub('', (t or '').strip())
    return re.sub(r'[^a-z0-9]+', ' ', html.unescape(t).lower()).strip()


# ---------------------------------------------------------------- the builder
class HQ:
    def __init__(self, svc, ctx):
        self.svc, self.c = svc, ctx
        self.cfg = dict({'enabled': True, 'repo': 'mojolists/mojonator-app', 'branch': 'hq-data', 'token': ''}, **(svc.cfg.get('hq') or {}))
        self.st = svc.state.setdefault('hq', {})
        self.file = os.path.join(ctx.BASE, 'hq-cache.json')
        self.vfile = os.path.join(ctx.BASE, 'hq-vinted.json')
        self.cache = ctx.load_json(self.file, {})

    # ---- keys and the unlock link
    def ensure_key(self):
        if not self.st.get('key'):
            self.st['key'] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('=')
            self.st['topic'] = 'mojo-hq-' + secrets.token_hex(10)
            self.st['link_sent'] = 0
        if not self.st.get('link_sent'):
            if self.svc.alerts.send('Your Garage HQ dashboard link', 'Open this once on each phone, tablet or PC you want the dashboard on. It unlocks it there for good. Keep the link private.', click=self.link()):
                self.st['link_sent'] = self.c.now()
        return key_bytes(self.st['key'])

    def link(self): return PAGE_URL + '#k=' + self.st.get('key', '')

    def data_topic(self):
        """Private ntfy topic the encrypted data goes to; the page works it out from the same key."""
        return 'mojo-hqd-' + hmac.new(key_bytes(self.st['key']), b'mojo-hq data topic', hashlib.sha256).hexdigest()[:24]

    # ---- one pass
    def tick(self):
        if not self.cfg.get('enabled', True) or self.svc.backup or self.svc.dry: return
        if self.c.now() - self.st.get('tick_at', 0) < 7 * 60: return
        self.st['tick_at'] = self.c.now()
        key = self.ensure_key()
        issues, src = [], {}
        data = {'v': 1, 'at': self.c.iso(), 'pc': 'X512' if self.svc.pc == 'X51' else self.svc.pc, 'version': self.c.VERSION, 'topic': self.st.get('topic'),
                'ntfy': self.svc.cfg.get('ntfy_topic') or ''}

        def part(name, fn):
            try:
                r = fn(); src[name] = self.c.iso(); return r
            except Exception as e:
                self.c.log('HQ %s failed: %s' % (name, e)); issues.append('%s: %s' % (name, str(e)[:160])); return None

        heavy = self.c.now() - self.cache.get('heavy_at', 0) > 55 * 60
        sold = part('eBay sales', lambda: self.ebay_orders('Seller', 14)) or self.cache.get('sold', [])
        bought = part('eBay purchases', lambda: self.ebay_orders('Buyer', 30))
        if bought is None: bought = self.cache.get('bought', [])
        msgs = part('eBay messages', self.ebay_messages)
        if msgs is None: msgs = self.cache.get('msgs', [])
        offers = part('eBay offers', self.ebay_offers)
        if offers is None: offers = self.cache.get('offers', [])
        if heavy:
            act = part('eBay listings', self.ebay_active)
            if act is not None:
                self.cache['active'] = act
                pics = self.cache.setdefault('pics', {})
                for a in act:
                    if a.get('pic'): pics[a['id']] = a['pic']
            views = self.ebay_views(issues)
            if views is not None: self.cache['views'] = views
            self.cache['heavy_at'] = self.c.now()
        mails = part('Vinted emails', self.vinted_mail)
        if mails is None: mails = self.cache.get('mails', [])
        self.cache.update({'sold': sold, 'bought': bought, 'msgs': msgs, 'offers': offers, 'mails': mails})
        part('Got it taps', self.read_gotit)
        vin = vinted_email_vin(mails, self.c.now())  # 0.4.6: Vinted inbox, purchases and lost-package dates from email, no helper reads

        items = self.mojonator_items()
        ward = {str(w.get('id')): w for w in self.svc.wardrobe()}
        data.update(self.assemble(sold, bought, msgs, offers, mails, vin, items, ward))
        data['sources'] = src; data['issues'] = issues
        self.c.save_json(self.file, self.cache)
        self.alert_windows(data['windows'])
        if part('publish', lambda: self.publish(json.dumps(seal(key, json.dumps(data, separators=(',', ':')).encode())).encode()) or True) is None:
            self.svc.alerts.send('Garage HQ: dashboard could not update', issues[-1][:200] if issues else 'publish failed', key='hq:publish', repeat_hours=24)
        self.svc.save()

    # ---- eBay
    def ebay_orders(self, role, days):
        c, e = self.c, self.svc.ebay
        out, page = [], 1
        while True:
            inner = ('<CreateTimeFrom>%s</CreateTimeFrom><CreateTimeTo>%s</CreateTimeTo><OrderRole>%s</OrderRole><OrderStatus>All</OrderStatus>'
                     '<Pagination><EntriesPerPage>100</EntriesPerPage><PageNumber>%d</PageNumber></Pagination>'
                     % (c.ebay_time(c.now() - days * 86400), c.ebay_time(c.now()), role, page))
            x = e.call('GetOrders', inner)
            out.extend(parse_orders_full(x, c))
            if c.xval(x, 'HasMoreOrders') != 'true' or page >= 10: break
            page += 1
        return out

    def ebay_messages(self):
        c = self.c
        x = self.svc.ebay.call('GetMyMessages', '<DetailLevel>ReturnHeaders</DetailLevel><FolderID>0</FolderID><StartTime>%s</StartTime><EndTime>%s</EndTime>'
                                '<Pagination><EntriesPerPage>50</EntriesPerPage><PageNumber>1</PageNumber></Pagination>' % (c.ebay_time(c.now() - 7 * 86400), c.ebay_time(c.now())))
        return sorted(parse_messages(x, c), key=lambda m: -m['at'])

    def ebay_offers(self):
        x = self.svc.ebay.call('GetBestOffers', '<BestOfferStatus>Active</BestOfferStatus><DetailLevel>ReturnAll</DetailLevel>')
        return parse_best_offers(x, self.c)

    def ebay_active(self):
        out = []
        for page in range(1, 16):
            x = self.svc.ebay.call('GetMyeBaySelling', '<ActiveList><Include>true</Include><IncludeWatchCount>true</IncludeWatchCount><Sort>StartTimeDescending</Sort>'
                                    '<Pagination><EntriesPerPage>200</EntriesPerPage><PageNumber>%d</PageNumber></Pagination></ActiveList>' % page)
            got = parse_active(x, self.c); out.extend(got)
            pages = int(self.c.xval(self.c.xval(x, 'PaginationResult'), 'TotalNumberOfPages') or 1)
            if page >= pages or not got: break
        return out

    def ebay_views(self, issues):
        """Views need the Analytics scope on the eBay sign-in.  Without it: one note, tried again a day later."""
        c = self.c
        if c.now() - self.cache.get('views_denied', 0) < 86400:
            issues.append('eBay views: the eBay sign-in does not include traffic reports (needs a one-time re-authorize)'); return None
        e = self.svc.ebay.c
        b = base64.b64encode(('%s:%s' % (e['client_id'], e['client_secret'])).encode()).decode()
        import urllib.parse
        body = urllib.parse.urlencode({'grant_type': 'refresh_token', 'refresh_token': e['refresh_token'], 'scope': 'https://api.ebay.com/oauth/api_scope/sell.analytics.readonly'}).encode()
        try:
            st, hd, raw = c.http('https://api.ebay.com/identity/v1/oauth2/token', data=body, headers={'Authorization': 'Basic ' + b, 'Content-Type': 'application/x-www-form-urlencoded'})
            tok = json.loads(raw)['access_token']
        except Exception as ex:
            self.cache['views_denied'] = c.now()
            issues.append('eBay views: the eBay sign-in does not include traffic reports (needs a one-time re-authorize)'); return None
        h = {'Authorization': 'Bearer ' + tok, 'Accept': 'application/json'}
        day = time.strftime('%Y%m%d', time.localtime())
        out = {'day': local_day(c.now()), 'today': None, 'listing': {}}
        try:
            q = 'dimension=DAY&metric=LISTING_VIEWS_TOTAL&filter=' + urllib.parse.quote('marketplace_ids:{EBAY_US},date_range:[%s..%s]' % (day, day))
            st, hd, raw = c.http('https://api.ebay.com/sell/analytics/v1/traffic_report?' + q, headers=h, timeout=60)
            recs = json.loads(raw).get('records') or []
            out['today'] = sum(int((r.get('metricValues') or [{}])[0].get('value') or 0) for r in recs)
            week = [a['id'] for a in (self.cache.get('active') or []) if a.get('start') and c.now() - a['start'] < 8 * 86400][:200]
            if week:
                d0 = time.strftime('%Y%m%d', time.localtime(c.now() - 7 * 86400))
                q = 'dimension=LISTING&metric=LISTING_VIEWS_TOTAL&filter=' + urllib.parse.quote('marketplace_ids:{EBAY_US},date_range:[%s..%s],listing_ids:{%s}' % (d0, day, '|'.join(week)))
                st, hd, raw = c.http('https://api.ebay.com/sell/analytics/v1/traffic_report?' + q, headers=h, timeout=60)
                for r in json.loads(raw).get('records') or []:
                    lid = str(((r.get('dimensionValues') or [{}])[0]).get('value') or '')
                    if lid: out['listing'][lid] = int((r.get('metricValues') or [{}])[0].get('value') or 0)
        except Exception as ex:
            issues.append('eBay views: %s' % str(ex)[:120])
        return out

    # ---- photos (0.4.3): eBay from the hourly listings pass, else one GetItem per sold listing (remembered)
    def ebay_pic(self, iid, budget):
        pics = self.cache.setdefault('pics', {})
        if not iid: return ''
        if iid in pics: return pics[iid]
        if budget[0] <= 0: return ''
        budget[0] -= 1
        try:
            x = self.svc.ebay.call('GetItem', '<ItemID>%s</ItemID><OutputSelector>Item.PictureDetails</OutputSelector>' % iid)
            pic = html.unescape(self.c.xval(x, 'GalleryURL') or (re.findall(r'<PictureURL>(.*?)</PictureURL>', x) or [''])[0])
        except Exception: pic = ''
        pics[iid] = pic
        if len(pics) > 6000:
            for k in list(pics)[:1000]: pics.pop(k, None)
        return pic

    # ---- Gmail: Vinted purchase notices
    def vinted_mail(self):
        """Vinted emails from the last 10 days, in All Mail AND Trash (Doug trashes mail as it comes in - 2026-12-10).
        An email seen once is kept for 10 days even after it moves or is deleted, so a window never disappears."""
        g = self.svc.cfg.get('gmail') or {}
        if not g.get('app_password'): raise RuntimeError('no Gmail app password in config.json')
        cut = self.c.now() - 10 * 86400
        if self.cache.get('mail_cv') != 5:  # classifier changed (0.4.6): read every email again
            self.cache['mails'] = []; self.cache['mail_uids'] = {}; self.cache['mail_cv'] = 5
        kept = {m['id']: m for m in self.cache.get('mails', []) if m.get('id') and (m.get('at') or 0) > cut}
        M = imaplib.IMAP4_SSL('imap.gmail.com', 993, ssl_context=ssl.create_default_context(), timeout=60)
        try:
            M.login(g['user'], g['app_password'].replace(' ', ''))
            boxes = {}
            typ, lst = M.list()
            for b in lst or []:
                s = b.decode('utf-8', 'replace')
                m = re.search(r'"([^"]+)"\s*$', s) or re.search(r'(\S+)\s*$', s)
                if not m: continue
                if '\\All' in s: boxes['all'] = m.group(1)
                if '\\Trash' in s: boxes['trash'] = m.group(1)
            # 0.4.5: sale emails included (they feed To pack); favorites notices skipped - they are most of Vinted's mail
            q = '(from:vinted.com OR "Vinted Go") newer_than:10d -"added your item to their favorites"'
            for which in ('all', 'trash'):
                box = boxes.get(which) or ('INBOX' if which == 'all' else None)
                if not box: continue
                typ, _ = M.select('"%s"' % box, readonly=True)
                if typ != 'OK': continue
                typ, d = M.uid('SEARCH', None, 'X-GM-RAW', '"%s"' % q.replace('"', '\\"'))
                if typ != 'OK': continue
                seen_uids = self.cache.setdefault('mail_uids', {}).setdefault(which, {})
                for uid in [u.decode() for u in (d[0] or b'').split()][-400:]:
                    if uid in seen_uids and seen_uids[uid] in kept: continue
                    typ, dd = M.uid('FETCH', uid, '(BODY.PEEK[])')
                    if typ == 'OK' and dd and isinstance(dd[0], tuple):
                        m = classify_mail(dd[0][1]); seen_uids[uid] = m['id']
                        if m['id'] not in kept: kept[m['id']] = m
                for u in [u for u, i in seen_uids.items() if i not in kept]: seen_uids.pop(u, None)
            return sorted(kept.values(), key=lambda m: m.get('at') or 0)
        finally:
            try: M.logout()
            except Exception: pass

    # ---- "Got it" taps from the page
    def read_gotit(self):
        topic = self.st.get('topic')
        if not topic: return
        got = self.st.setdefault('gotit', {})
        st, hd, raw = self.c.http('https://ntfy.sh/%s/json?poll=1&since=%s' % (topic, self.st.get('gotit_since') or '72h'), timeout=20)
        for line in raw.decode('utf-8', 'replace').splitlines():
            try: j = json.loads(line)
            except Exception: continue
            if j.get('event') != 'message': continue
            self.st['gotit_since'] = j.get('id') or self.st.get('gotit_since')
            m = re.match(r'(gotit|undo) (\S{1,80})$', (j.get('message') or '').strip())
            if not m: continue
            if m.group(1) == 'gotit': got[m.group(2)] = self.c.now()
            else: got.pop(m.group(2), None)
        for k in [k for k, v in got.items() if self.c.now() - v > 30 * 86400]: got.pop(k, None)

    # ---- Mojonator
    def mojonator_items(self):
        d = self.c.load_json(self.c.CACHE_FILE, {}) or {}
        return d.get('items') or []

    # ---- put it together
    def assemble(self, sold, bought, msgs, offers, mails, vin, items, ward):
        c, now = self.c, self.c.now()
        today = local_day(now)
        by_ebay, by_vinted = {}, {}
        for it in items:
            if it.get('ebayItemId'): by_ebay[str(it['ebayItemId'])] = it
            for p in ((it.get('relist') or {}).get('prevIds') or []): by_ebay.setdefault(str(p), it)
            if it.get('vintedId'): by_vinted[str(it['vintedId'])] = it
        loc = lambda rec, fallback='': (rec or {}).get('location') or (rec or {}).get('sku') or fallback

        # sales today
        e_today = [o for o in sold if local_day(o['created']) == today]
        v_orders = [o for o in self.svc.vinted_orders() if o.get('side') == 'seller' and o.get('sale')]

        # 0.4.5: Vinted sales as the emails show them, matched to the helper's orders (same transaction id, else same title)
        e_orders = vinted_email_orders(mails)
        v_titles = lambda o: [((by_vinted.get(str(i)) or {}).get('title') or (ward.get(str(i)) or {}).get('title') or '') for i in (o.get('itemIds') or [])] or [o.get('title') or '']
        def email_twin(o):
            tx = str(o.get('txId') or '')
            hit = next((e for e in e_orders if tx and e['tx'] == tx), None)
            if hit: return hit
            ns = {norm_title(t) for t in v_titles(o) if t}
            return next((e for e in e_orders if ns & {norm_title(t) for t in e['titles']}), None)
        twins, used = {}, set()
        for o in v_orders:
            e = email_twin(o)
            if e: twins[id(o)] = e; used.add(e['key'])
        e_only = [e for e in e_orders if e['key'] not in used]
        by_title = {}
        for it in items:
            n = norm_title(it.get('title'))
            if n and (it.get('vintedId') or n not in by_title): by_title[n] = it
        ward_title = {}
        for w in ward.values():
            n = norm_title(w.get('title'))
            if n: ward_title.setdefault(n, w)
        def e_loc(t):
            rec = by_title.get(norm_title(t)); m = LOC_END_RE.search(t or '')
            return loc(rec) or (m.group(0).replace(' - ', '', 1).strip() if m else '')

        v_today = [o for o in v_orders if local_day(_iso_ts(o.get('date'))) == today]
        ve_today = [e for e in e_only if e['sold'] and local_day(e['sold']) == today]
        sales = {'ebay': {'count': len(e_today), 'total': round(sum(o['total'] for o in e_today), 2)},
                 'vinted': {'count': len(v_today) + len(ve_today),
                            'total': round(sum(float(o.get('price') or 0) for o in v_today) + sum(float(e['price'] or 0) for e in ve_today), 2)}}

        budget = [12]
        epic = lambda iid: self.ebay_pic(iid, budget)
        vpic = lambda vid: ((ward.get(str(vid)) or {}).get('photo') or '')

        # sales in the last 24 h, with the item photo and how many items were in the order (0.4.3)
        recent = []
        for o in sold:
            if now - o['created'] > 86400 or not o['lines']: continue
            first = o['lines'][0]
            recent.append({'site': 'ebay', 'at': o['created'], 'title': first['title'], 'count': sum(l['qty'] for l in o['lines']),
                           'pic': epic(first['itemId']), 'total': o['total'], 'url': 'https://www.ebay.com/sh/ord/details?orderid=' + o['id']})
        for o in v_orders:
            t = _iso_ts(o.get('date'))
            if not t or now - t > 86400: continue
            ids = [str(i) for i in (o.get('itemIds') or [])]
            rec = by_vinted.get(ids[0]) if ids else None
            title = o.get('title') or (rec or {}).get('title') or (ward.get(ids[0]) or {}).get('title') if ids else o.get('title')
            recent.append({'site': 'vinted', 'at': t, 'title': title or 'Vinted sale', 'count': max(1, len(ids)), 'pic': vpic(ids[0]) if ids else '',
                           'total': float(o.get('price') or 0), 'url': 'https://www.vinted.com/inbox'})
        recent.sort(key=lambda r: -r['at'])

        # to pack
        pack = []
        for o in sold:
            if o['paid'] and not o['shipped'] and o['status'] in ('Completed', 'Active', ''):
                for ln in o['lines']:
                    pack.append({'site': 'ebay', 'title': ln['title'], 'qty': ln['qty'], 'loc': loc(by_ebay.get(ln['itemId']), ln['sku']), 'at': o['paid'], 'pic': epic(ln['itemId']),
                                 'buyer': o['buyer'], 'url': 'https://www.ebay.com/sh/ord/details?orderid=' + o['id']})
        for o in v_orders:
            if o.get('status') != 'paid': continue
            e = twins.get(id(o))
            if e and (e['shipped'] or e['done']): continue        # 0.4.5: the email says it is on its way
            if now - _iso_ts(o.get('date')) > 10 * 86400: continue   # Vinted cancels an order not sent in time
            for vid in o.get('itemIds') or []:
                rec = by_vinted.get(str(vid)); w = ward.get(str(vid)) or {}
                pack.append({'site': 'vinted', 'title': (rec or {}).get('title') or w.get('title') or o.get('title') or '', 'qty': 1, 'loc': loc(rec), 'pic': w.get('photo') or '',
                             'at': _iso_ts(o.get('date')), 'url': 'https://www.vinted.com/inbox'})
        for e in e_only:  # 0.4.5: sold or labelled per the emails, not seen by the helper, not shipped yet
            if e['shipped'] or e['done'] or not (e['sold'] or e['label']): continue
            for t in e['titles']:
                pack.append({'site': 'vinted', 'title': t, 'qty': 1, 'loc': e_loc(t), 'pic': (ward_title.get(norm_title(t)) or {}).get('photo') or '',
                             'at': e['sold'] or e['label'], 'url': 'https://www.vinted.com/inbox'})
        pack.sort(key=lambda p: (p['loc'] or '~', p['title'].lower()))

        # outgoing
        out = []
        for o in sold:
            if o['shipped'] and now - o['shipped'] < 10 * 86400:
                out.append({'site': 'ebay', 'title': ' + '.join(l['title'] for l in o['lines'])[:120], 'who': o['buyer'], 'shipped': o['shipped'],
                            'pic': epic(o['lines'][0]['itemId']) if o['lines'] else '', 'count': sum(l['qty'] for l in o['lines']),
                            'carrier': o['carrier'], 'tracking': o['tracking'], 'url': track_url(o['carrier'], o['tracking'])})
        for e in e_orders:  # 0.4.5: shipped per the emails, with the real ship time (the email's) and the label's tracking code
            if not e['shipped'] or now - e['shipped'] > 10 * 86400: continue
            tr = e['tracking']; carrier = 'SpeedX' if tr.startswith('SPX') else ('USPS' if tr else '')
            out.append({'site': 'vinted', 'title': ' + '.join(e['titles'])[:120], 'who': '', 'shipped': e['shipped'], 'carrier': carrier, 'tracking': tr,
                        'url': track_url(carrier, tr) if carrier == 'USPS' else 'https://www.vinted.com/inbox', 'delivered': bool(e['done']),
                        'pic': (ward_title.get(norm_title(e['titles'][0])) or {}).get('photo') or '', 'count': len(e['titles'])})
        for o in v_orders:
            if o.get('status') == 'shipped' and not (twins.get(id(o)) or {}).get('shipped'):
                ids = [str(i) for i in (o.get('itemIds') or [])]
                out.append({'site': 'vinted', 'title': o.get('title') or '', 'who': '', 'shipped': _iso_ts(o.get('date')), 'carrier': '', 'tracking': '', 'url': 'https://www.vinted.com/inbox',
                            'pic': vpic(ids[0]) if ids else '', 'count': max(1, len(ids))})
        out.sort(key=lambda o: -o['shipped'])

        # 2-day report windows (Doug's Vinted purchases): Vinted's "should have arrived" notice, a pickup-ready email or a delivered email
        got = self.st.get('gotit', {})
        wins = {}
        events = [m for m in mails if m.get('kind') in ('pickup', 'notice', 'delivered')]
        for n in vin.get('notes') or []:
            t = str(n.get('text') or '')
            if SELLER_SIDE_RE.search(t): continue
            if NOTICE_RE.search(t) or PICKUP_RE.search(t):
                events.append({'id': 'vn:' + str(n.get('id')), 'at': _iso_ts(n.get('at')), 'kind': 'pickup' if PICKUP_RE.search(t) else 'notice',
                               'titles': [n.get('title')] if n.get('title') else [], 'shop': '', 'subject': t[:140]})
        for ev in sorted(events, key=lambda e: e.get('at') or 0):
            if not ev.get('at'): continue
            title = (ev.get('titles') or [''])[0]
            k = 't:' + norm(title) if title else 'm:' + hashlib.sha1(ev['id'].encode()).hexdigest()[:12]
            wid = hashlib.sha1(k.encode()).hexdigest()[:12]
            w = wins.get(k)
            if w and ev['at'] - w['start'] < 5 * 86400:
                if ev.get('shop') and not w['shop']: w['shop'] = ev['shop']
                if ev['kind'] == 'pickup': w['kind'] = 'pickup'
                continue
            wins[k] = {'id': wid, 'title': title or ev.get('subject') or 'Vinted order', 'kind': ev['kind'], 'shop': ev.get('shop') or '',
                       'start': ev['at'], 'deadline': ev['at'] + WINDOW_HOURS * 3600, 'gotit': wid in got}
        for m in mails:  # 0.4.2: a refund or return for the same title closes the window (no more alerts)
            if m.get('kind') != 'refund' or not m.get('titles'): continue
            for w in wins.values():
                if norm(w['title']) and (norm(w['title']) in norm(m['titles'][0]) or norm(m['titles'][0]) in norm(w['title'])) and (m.get('at') or 0) >= w['start'] - 3 * 86400:
                    w['done'] = 'Refund / return'; w['gotit'] = True
        # 0.4.4: the lost-package window on a late Vinted purchase (the date Vinted gives in the order conversation)
        lost_by_conv = {}
        for b in vin.get('buys') or []:
            if not b.get('lost') or b.get('status') in ('completed', 'canceled'): continue
            lw = lost_window(b['lost'], now)
            if not lw: continue
            wid = hashlib.sha1(('lost:%s' % b.get('conv')).encode()).hexdigest()[:12]
            wins['lost:%s' % b.get('conv')] = {'id': wid, 'title': b.get('title') or 'Vinted order', 'kind': 'lost', 'shop': '', 'start': lw[0], 'deadline': lw[1],
                                               'gotit': wid in got, 'said': 'after %s' % b['lost']}
            lost_by_conv[str(b.get('conv'))] = wid
        windows = [w for w in wins.values() if now - w['deadline'] < 86400]
        windows.sort(key=lambda w: w['deadline'])

        # incoming
        inc = []
        for o in bought:
            if o['shipped'] and now - o['shipped'] > 21 * 86400: continue
            inc.append({'site': 'ebay', 'title': ' + '.join(l['title'] for l in o['lines'])[:120], 'who': o['seller'],
                        'status': ('Shipped ' + time.strftime('%a %b %d', time.localtime(o['shipped']))) if o['shipped'] else 'Paid, not shipped yet',
                        'url': track_url(o['carrier'], o['tracking']) or 'https://www.ebay.com/mye/myebay/purchase', 'at': o['created']})
        for b in vin.get('buys') or []:
            if b.get('status') in ('completed', 'canceled'): continue
            w = next((x for x in windows if x['id'] == lost_by_conv.get(str(b.get('conv')))), None) or \
                next((x for x in windows if b.get('title') and norm(b['title']) == norm(x['title'])), None)
            inc.append({'site': 'vinted', 'title': b.get('title') or '', 'who': b.get('who') or '', 'status': {'paid': 'Paid, not shipped yet', 'shipped': 'Shipped', 'offer': 'Offer', 'delivered': 'Delivered', 'pickup': 'Ready for pickup'}.get(b.get('status'), b.get('status') or ''),
                        'url': b.get('url') or 'https://www.vinted.com/inbox/' + str(b.get('conv') or ''), 'at': _iso_ts(b.get('at')), 'window': w['id'] if w else '',
                        'stale': b.get('status') == 'shipped' and now - _iso_ts(b.get('at')) > 6 * 86400})
        inc.sort(key=lambda i: -(i['at'] or 0))

        # messages and offers
        e_msgs = [m for m in msgs if m['from'].lower() != 'ebay'][:12]
        v_inbox = (vin.get('inbox') or [])[:12]
        v_offers, seen_o = [], set()   # 0.4.2: Vinted "New offer for ..." emails from the last 2 days, newest per title
        for m in sorted(mails, key=lambda m: -(m.get('at') or 0)):
            if m.get('kind') != 'offer' or not m.get('titles') or now - (m.get('at') or 0) > 2 * 86400: continue
            k = norm(m['titles'][0])
            if k in seen_o: continue
            seen_o.add(k)
            v_offers.append({'site': 'vinted', 'title': m['titles'][0], 'offer': m.get('offer'), 'buyer': '', 'expires': None, 'url': 'https://www.vinted.com/inbox', 'at': m.get('at')})
        for o in vin.get('offers') or []:
            if norm(o.get('title')) not in seen_o: v_offers.append(o)
        all_offers = sorted(list(offers), key=lambda o: o.get('expires') or 9e9) + sorted(v_offers, key=lambda o: -_iso_ts(o.get('at')))

        # listings: last 7 days (Mojonator's original listed date) + views / watchers / favorites
        act = {a['id']: a for a in (self.cache.get('active') or [])}
        views = (self.cache.get('views') or {})
        lv = views.get('listing') or {}
        week, cut = [], time.strftime('%Y-%m-%d', time.localtime(now - 7 * 86400))
        seen_e, seen_v = set(), set()
        for it in items:
            if it.get('status') != 'listed': continue
            ld = str(it.get('listedDate') or '')[:10]
            if not ld or ld < cut: continue
            eid, vid = str(it.get('ebayItemId') or ''), str(it.get('vintedId') or '')
            a, w = act.get(eid) or {}, ward.get(vid) or {}
            if eid: seen_e.add(eid)
            if vid: seen_v.add(vid)
            week.append(self._card(it.get('title') or a.get('title') or w.get('title'), ld, a, w, lv.get(eid), eid, vid, loc(it)))
        for a in act.values():   # listed on eBay this week but not in Mojonator yet
            if a['id'] in seen_e or not a.get('start') or local_day(a['start']) < cut or by_ebay.get(a['id']): continue
            week.append(self._card(a['title'], local_day(a['start']), a, {}, lv.get(a['id']), a['id'], '', a.get('sku')))
        for w in ward.values():
            if str(w.get('id')) in seen_v or w.get('closed') or not w.get('created') or local_day(int(w['created'])) < cut or by_vinted.get(str(w.get('id'))): continue
            week.append(self._card(w.get('title'), local_day(int(w['created'])), {}, w, None, '', str(w.get('id')), ''))
        week.sort(key=lambda x: -(x['score']))

        interest = sorted([self._card(a['title'], local_day(a['start']), a, {}, None, a['id'], '', a.get('sku')) for a in act.values() if a.get('watch')]
                          + [self._card(w.get('title'), '', {}, w, None, '', str(w.get('id')), '') for w in ward.values() if not w.get('closed') and w.get('favs')],
                          key=lambda x: -x['score'])[:10]

        # counters since midnight (first look of the day is the baseline)
        tot = {'watch': sum(a.get('watch', 0) for a in act.values()), 'favs': sum(int(w.get('favs') or 0) for w in ward.values()),
               'vviews': sum(int(w.get('views') or 0) for w in ward.values())}
        base = self.st.get('base') or {}
        if base.get('day') != today: base = dict(tot, day=today); self.st['base'] = base
        traffic = {'ebayViews': views.get('today') if views.get('day') == today else None,
                   'vintedViews': max(0, tot['vviews'] - base.get('vviews', tot['vviews'])) if ward else None,
                   'newWatchers': max(0, tot['watch'] - base.get('watch', tot['watch'])) if act else None,
                   'newFavs': max(0, tot['favs'] - base.get('favs', tot['favs'])) if ward else None}

        return {'sales': sales, 'traffic': traffic, 'pack': pack[:60], 'outgoing': out[:30], 'incoming': inc[:30], 'windows': windows,
                'ebayMsgs': e_msgs, 'ebayUnread': len([m for m in msgs if not m['read'] and m['from'].lower() != 'ebay']),
                'vintedInbox': v_inbox, 'vintedUnread': len([m for m in v_inbox if m.get('unread')]),
                'offers': all_offers[:20], 'week': week[:40], 'interest': interest, 'ticker': self.ticker(), 'recentSales': recent[:30],
                'mailKinds': [{'subject': m['subject'], 'kind': m['kind']} for m in sorted(mails, key=lambda m: -(m.get('at') or 0))[:15]]}

    def _card(self, title, listed, a, w, views, eid, vid, location):
        sites = ('eBay' if eid else '') + (' + ' if eid and vid else '') + ('Vinted' if vid else '')
        watch, favs = int(a.get('watch') or 0), int(w.get('favs') or 0)
        v = (views or 0) + int(w.get('views') or 0)
        return {'title': html.unescape(title or ''), 'listed': listed, 'sites': sites, 'pic': a.get('pic') or w.get('photo') or '',
                'views': v if (views is not None or w.get('views') is not None) else None, 'watch': watch, 'favs': favs, 'loc': location or '',
                'url': ('https://www.ebay.com/itm/' + eid) if eid else ('https://www.vinted.com/items/' + vid if vid else ''),
                'score': watch * 3 + favs * 3 + (v or 0) / 10.0}

    def ticker(self):
        topic = self.svc.cfg.get('ntfy_topic')
        if not topic: return []
        try:
            st, hd, raw = self.c.http('https://ntfy.sh/%s/json?poll=1&since=24h' % topic, timeout=20)
            out = []
            for line in raw.decode('utf-8', 'replace').splitlines():
                try: j = json.loads(line)
                except Exception: continue
                if j.get('event') == 'message' and j.get('title') and 'dashboard link' not in j['title']: out.append({'at': j.get('time'), 'title': j['title']})
            return sorted(out, key=lambda x: -(x['at'] or 0))[:15]
        except Exception: return []

    # ---- phone alerts for the 2-day windows
    def alert_windows(self, windows):
        now = self.c.now()
        for w in windows:
            if w['gotit'] or w['deadline'] <= now: continue
            if w['start'] > now:   # lost-package window not open yet: one heads-up with the dates, then the normal alerts once it opens
                o = time.strftime('%a %b %d', time.localtime(w['start'])).replace(' 0', ' ')
                cl = time.strftime('%a %b %d %I:%M %p', time.localtime(w['deadline'] - 60)).replace(' 0', ' ')
                self.svc.alerts.send('Vinted lost-package window: %s - %s' % (o, w['title'][:45]),
                                     'If it has not arrived, report it as lost from %s until %s for a full refund. The dashboard reminds you when it opens.' % (o, cl),
                                     click=PAGE_URL, key='hqwin:%s:noted' % w['id'], repeat_hours=24 * 60)
                continue
            left = (w['deadline'] - now) / 3600.0
            when = time.strftime('%a %I:%M %p', time.localtime(w['deadline'])).replace(' 0', ' ')
            where = (' at ' + w['shop']) if w['shop'] else ''
            if left <= 6: stage, hi = '6h', True
            elif left <= 24: stage, hi = '24h', True
            else: stage, hi = 'open', False
            for s in ('open', '24h', '6h'):  # one alert per stage; a later stage marks the earlier ones as sent
                if s == stage: break
                self.svc.state.setdefault('alerts', {}).setdefault('hqwin:%s:%s' % (w['id'], s), now)
            lost = w.get('kind') == 'lost'
            self.svc.alerts.send(('Vinted: report lost package now, %d h left - %s' if lost else 'Vinted: %d h left to report - %s') % (int(left), w['title'][:45]),
                                 ('Still not here? Report it as lost in the Vinted order by %s for a full refund. Tap "Got it" on the dashboard if it arrived.' % when) if lost else
                                 'Vinted order%s. Report any problem by %s or the seller gets paid. Tap "Got it" on the dashboard once you have it.' % (where, when),
                                 click=PAGE_URL, key='hqwin:%s:%s' % (w['id'], stage), repeat_hours=24 * 30, high=hi)

    # ---- publish: hq.enc as a file on the private ntfy data topic (no token needed; ntfy keeps files ~3 h and it is
    #      replaced every 10 min).  If "hq": {"token": ...} is set, also to the hq-data branch of mojonator-app.
    def publish(self, body):
        c = self.c
        st, hd, raw = c.http('https://ntfy.sh/' + self.data_topic(), data=body, headers={'Filename': 'hq.enc', 'Cache': 'yes'}, method='PUT', timeout=60)
        j = json.loads(raw or b'{}')
        if not (j.get('attachment') or {}).get('url'): raise RuntimeError('ntfy did not keep the data file: %s' % str(raw)[:160])
        self.st['published'] = c.now()
        if self.cfg.get('token'): self.publish_github(body)

    def publish_github(self, body):
        c = self.c
        tok, repo, br = self.cfg['token'], self.cfg['repo'], self.cfg['branch']
        h = {'Authorization': 'Bearer ' + tok, 'Accept': 'application/vnd.github+json', 'User-Agent': 'mojo-hq', 'Content-Type': 'application/json'}

        def gh(method, path, obj=None):
            st, hd, raw = c.http('https://api.github.com/repos/%s/%s' % (repo, path), data=json.dumps(obj).encode() if obj is not None else None, headers=h, method=method, timeout=60)
            return json.loads(raw or b'{}')
        blob = gh('POST', 'git/blobs', {'content': base64.b64encode(body).decode(), 'encoding': 'base64'})
        tree = gh('POST', 'git/trees', {'tree': [{'path': 'hq.enc', 'mode': '100644', 'type': 'blob', 'sha': blob['sha']}]})
        commit = gh('POST', 'git/commits', {'message': 'Garage HQ data', 'tree': tree['sha'], 'parents': []})
        try: gh('PATCH', 'git/refs/heads/' + br, {'sha': commit['sha'], 'force': True})
        except urllib.error.HTTPError as e:
            if e.code not in (404, 422): raise
            gh('POST', 'git/refs', {'ref': 'refs/heads/' + br, 'sha': commit['sha']})


def lost_window(text, now):
    """'Jan 01' (Vinted: "after Jan 01 you'll have 2 days to report a lost package") -> (opens, closes) epoch seconds.
    Opens at the start of the day after that date; closes 48 h later.  Year: the nearest such date to now."""
    import datetime
    t = str(text or '').strip().replace('.', '')
    for fmt in ('%b %d %Y', '%B %d %Y'):
        for y in ((None,) if re.search(r'\d{4}$', t) else (0, 1, -1)):
            try:
                if y is None: d = datetime.datetime.strptime(t, fmt)
                else: d = datetime.datetime.strptime('%s %d' % (t, datetime.date.fromtimestamp(now).year + y), fmt)
            except ValueError: continue
            opens = int(time.mktime((d + datetime.timedelta(days=1)).timetuple()))
            if y is None or -60 * 86400 < opens - now < 300 * 86400: return opens, opens + WINDOW_HOURS * 3600
    return None


def _iso_ts(s):
    """ISO time or epoch -> epoch seconds."""
    if not s: return 0
    if isinstance(s, (int, float)): return int(s / 1000 if s > 1e11 else s)
    s = str(s)
    if s.isdigit(): return int(s)
    try:
        import datetime
        return int(datetime.datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp())
    except Exception:
        try: return int(time.mktime(time.strptime(s[:10], '%Y-%m-%d')))
        except Exception: return 0
