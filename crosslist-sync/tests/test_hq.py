"""Offline tests for the Garage HQ dashboard builder:  python3 tests/test_hq.py [out_dir]
Writes out_dir/hq.enc + out_dir/key.txt (sample data) so the page can be checked in a browser."""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import crosslist as X
import hq as H
from email.message import EmailMessage

out_dir = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
tmp = tempfile.mkdtemp()
for n in ('STATE_FILE', 'LOG_FILE', 'ACTIONS_FILE', 'CACHE_FILE', 'WARD_FILE', 'ORDERS_FILE', 'BASE'): setattr(X, n, os.path.join(tmp, n) if n != 'BASE' else tmp)
sent = []
X.Alerts.send = lambda self, title, body, click=None, key=None, repeat_hours=6, high=False: (False if key and key in self.state.setdefault('alerts', {}) else (self.state['alerts'].__setitem__(key, X.now()) if key else None, sent.append((title, body, click, high)), True)[-1])

# ---- encryption round trip
k = os.urandom(32)
box = H.seal(k, b'{"hello": "world"}' * 50)
assert H.unseal(k, box) == b'{"hello": "world"}' * 50
try: H.unseal(os.urandom(32), box); raise SystemExit('wrong key accepted')
except ValueError: pass
print('crypto ok')

# ---- email classes
def mail(subject, html, frm='Vinted <no-reply@vinted.com>', mid=None, when=None):
    m = EmailMessage(); m['Subject'] = subject; m['From'] = frm; m['To'] = 'x@example.com'; m['Message-ID'] = mid or '<%s@t>' % abs(hash(subject + html))
    m['Date'] = time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime(when or time.time()))
    m.set_content('text'); m.add_alternative('<html><body>%s</body></html>' % html, subtype='html'); return m.as_bytes()

img = lambda t: '<img src="https://images1.vinted.net/t/01_abc_XYZ/150x210/a.jpeg" alt="%s">' % t
c1 = H.classify_mail(mail('SpeedX has delivered your package to your Vinted Go Shop', '<p>Your package is ready to pick up at Pronto Media.</p>' + img('11 cassette lot')))
assert c1['kind'] == 'pickup' and c1['shop'] == 'Pronto Media' and c1['titles'] == ['11 cassette lot'], c1
c2 = H.classify_mail(mail('Has your order arrived?', '<p>Your order should have been delivered. You have 2 days to report an issue.</p>' + img('Horror DVD bundle')))
assert c2['kind'] == 'notice', c2
c5 = H.classify_mail(mail("We'll take it from here! #SPXSAT126916019537", '<p>Thanks for dropping off your package at Pronto Media. SpeedX will take it from here.</p>'))
assert c5['kind'] == 'seller', c5
c6 = H.classify_mail(mail("We're all set for SpeedX to take over #SPXSAT1", '<p>Your Vinted Go drop-off at Pronto Media is complete.</p>'))
assert c6['kind'] == 'seller', c6
c7 = H.classify_mail(mail('New offer for The Fixx Greatest Hits Cassette 1989 MCA - A3', '<p>tapefan offered $4.50 for your item.</p>'))
assert c7['kind'] == 'offer' and c7['titles'][0] == 'The Fixx Greatest Hits Cassette 1989 MCA' and c7['offer'] == '4.50', c7
c8 = H.classify_mail(mail('Your refund for "Horror DVD bundle" is on its way', '<p>x</p>'))
assert c8['kind'] == 'refund' and c8['titles'][0] == 'Horror DVD bundle', c8
c3 = H.classify_mail(mail('Your item was delivered', '<p>The buyer has received the item. Payment released to your balance.</p>'))
assert c3['kind'] == 'seller', c3
c4 = H.classify_mail(mail('You sold an item on Vinted', '<p>x</p>'))
assert c4['kind'] == 'sale', c4
print('mail classes ok')

# ---- a full pass with fake eBay / GitHub / ntfy
now = X.now()
T = lambda dt: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(now - dt))
SOLD = '''<GetOrdersResponse><Ack>Success</Ack><HasMoreOrders>false</HasMoreOrders><OrderArray>
<Order><OrderID>1-A</OrderID><OrderStatus>Completed</OrderStatus><CreatedTime>%s</CreatedTime><PaidTime>%s</PaidTime><Total currencyID="USD">9.98</Total><BuyerUserID>buyer1</BuyerUserID>
 <TransactionArray><Transaction><QuantityPurchased>1</QuantityPurchased><Item><ItemID>111</ItemID><Title>Rod Stewart Out Of Order Cassette</Title><SKU>A3</SKU></Item></Transaction></TransactionArray></Order>
<Order><OrderID>1-B</OrderID><OrderStatus>Completed</OrderStatus><CreatedTime>%s</CreatedTime><PaidTime>%s</PaidTime><ShippedTime>%s</ShippedTime><Total currencyID="USD">7.50</Total><BuyerUserID>buyer2</BuyerUserID>
 <ShippingDetails><ShipmentTrackingDetails><ShippingCarrierUsed>USPS</ShippingCarrierUsed><ShipmentTrackingNumber>9400111</ShipmentTrackingNumber></ShipmentTrackingDetails></ShippingDetails>
 <TransactionArray><Transaction><QuantityPurchased>1</QuantityPurchased><Item><ItemID>222</ItemID><Title>Queen Cassette</Title></Item></Transaction></TransactionArray></Order>
</OrderArray></GetOrdersResponse>''' % (T(600), T(590), T(90000), T(89000), T(80000))
BOUGHT = '''<GetOrdersResponse><Ack>Success</Ack><HasMoreOrders>false</HasMoreOrders><OrderArray>
<Order><OrderID>9-Z</OrderID><OrderStatus>Completed</OrderStatus><CreatedTime>%s</CreatedTime><PaidTime>%s</PaidTime><Total>45.00</Total><SellerUserID>lotseller</SellerUserID>
 <TransactionArray><Transaction><Item><ItemID>777</ItemID><Title>50 CD lot</Title></Item></Transaction></TransactionArray></Order></OrderArray></GetOrdersResponse>''' % (T(86400), T(86000))
MSGS = '''<GetMyMessagesResponse><Ack>Success</Ack><Messages><Message><Sender>buyer9</Sender><Subject>Is the case original?</Subject><MessageID>55</MessageID><ItemID>333</ItemID><ReceiveDate>%s</ReceiveDate><Read>false</Read></Message>
<Message><Sender>eBay</Sender><Subject>Your invoice</Subject><MessageID>56</MessageID><ReceiveDate>%s</ReceiveDate><Read>false</Read></Message></Messages></GetMyMessagesResponse>''' % (T(3000), T(4000))
OFFERS = '''<GetBestOffersResponse><Ack>Success</Ack><ItemBestOffersArray><ItemBestOffers><Item><ItemID>444</ItemID><Title>Princess Bride Criterion</Title><BuyItNowPrice>24.99</BuyItNowPrice></Item>
<BestOfferArray><BestOffer><BestOfferID>1</BestOfferID><ExpirationTime>%s</ExpirationTime><Buyer><UserID>offerguy</UserID></Buyer><Price>18.00</Price><Status>Pending</Status></BestOffer></BestOfferArray></ItemBestOffers></ItemBestOffersArray></GetBestOffersResponse>''' % time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(now + 20 * 3600))
ACTIVE = '''<GetMyeBaySellingResponse><Ack>Success</Ack><ActiveList><ItemArray>
<Item><ItemID>111</ItemID><Title>Rod Stewart Out Of Order Cassette</Title><WatchCount>4</WatchCount><ListingDetails><StartTime>%s</StartTime></ListingDetails><PictureDetails><GalleryURL>https://i.ebayimg.com/images/g/x/s-l140.jpg</GalleryURL></PictureDetails><SKU>A3</SKU><QuantityAvailable>1</QuantityAvailable></Item>
<Item><ItemID>555</ItemID><Title>Fall Out Boy Videos DVD</Title><WatchCount>7</WatchCount><ListingDetails><StartTime>%s</StartTime></ListingDetails><SKU>GBD</SKU><QuantityAvailable>1</QuantityAvailable></Item>
</ItemArray><PaginationResult><TotalNumberOfPages>1</TotalNumberOfPages></PaginationResult></ActiveList></GetMyeBaySellingResponse>''' % (T(2 * 86400), T(3 * 86400))
calls = []
class FakeEbay:
    c = {'client_id': 'a', 'client_secret': 'b', 'refresh_token': 'c'}
    def call(self, name, inner):
        calls.append(name)
        if name == 'GetOrders': return BOUGHT if '<OrderRole>Buyer' in inner else SOLD
        if name == 'GetItem': return '<GetItemResponse><Item><PictureDetails><GalleryURL>https://i.ebayimg.com/images/g/q/s-l140.jpg</GalleryURL></PictureDetails></Item></GetItemResponse>'
        return {'GetMyMessages': MSGS, 'GetBestOffers': OFFERS, 'GetMyeBaySelling': ACTIVE}[name]

published = []
def fake_http(url, data=None, headers=None, method=None, timeout=30):
    if 'identity/v1/oauth2/token' in url:
        import urllib.error, io
        raise urllib.error.HTTPError(url, 400, 'invalid_scope', {}, io.BytesIO(b'{"error":"invalid_scope"}'))
    if url.startswith('https://ntfy.sh/') and '/json' in url:
        if 'mojo-hq-' in url: return 200, {}, b''
        return 200, {}, json.dumps({'event': 'message', 'time': int(now - 500), 'title': 'Sold on eBay, not cross-listed: Rod Stewart'}).encode() + b'\n'
    if url.startswith('https://ntfy.sh/mojo-hqd-') and method == 'PUT':
        published.append(__import__('base64').b64encode(data).decode())
        return 200, {}, json.dumps({'attachment': {'url': 'https://ntfy.sh/file/x.txt'}}).encode()
    if 'api.github.com' in url:
        body = json.loads(data) if data else {}
        if url.endswith('git/blobs'): published.append(body['content']); return 201, {}, b'{"sha":"b1"}'
        if url.endswith('git/trees'): return 201, {}, b'{"sha":"t1"}'
        if url.endswith('git/commits'): assert body['parents'] == []; return 201, {}, b'{"sha":"c1"}'
        if '/git/refs' in url: return 200, {}, b'{}'
    raise AssertionError('unexpected http ' + url)
X.http = fake_http

cfg = json.loads(json.dumps(X.DEFAULT_CONFIG)); cfg['mode'] = 'live'; cfg['ntfy_topic'] = 'mojo-crosslist-test'; cfg['github']['token'] = 'ghtok'
cfg['gmail']['app_password'] = 'x'
svc = X.Service(cfg); svc.ebay = FakeEbay()
day = lambda dt: time.strftime('%Y-%m-%d', time.localtime(now - dt))
X.save_json(X.CACHE_FILE, {'items': [
    {'id': 'r1', 'title': 'Rod Stewart Out Of Order Cassette', 'status': 'listed', 'ebayItemId': '111', 'sku': 'A3', 'location': 'A3', 'listedDate': day(2 * 86400)},
    {'id': 'r2', 'title': 'Phil Collins Face Value CD', 'status': 'listed', 'vintedId': '9001', 'sku': 'GBB', 'location': 'GBB', 'listedDate': day(86400)},
    {'id': 'r3', 'title': 'Old one', 'status': 'listed', 'ebayItemId': '888', 'listedDate': '2025-01-01'}]})
X.save_json(X.WARD_FILE, {'items': [{'id': '9001', 'title': 'Phil Collins Face Value CD', 'closed': True, 'favs': 3, 'views': 40, 'created': now - 86400, 'photo': 'https://images1.vinted.net/t/01_x/f800/a.jpeg'},
                                    {'id': '9002', 'title': 'TMNT Blu-ray', 'closed': False, 'favs': 6, 'views': 33, 'created': now - 5 * 86400, 'photo': ''}]})
X.save_json(X.ORDERS_FILE, {'orders': [{'txId': 'v1', 'itemIds': ['9001'], 'side': 'seller', 'sale': True, 'statusCode': 230, 'status': 'paid', 'price': '6.00',
                                        'date': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(now - 1200)), 'title': 'Phil Collins Face Value CD'}]})
mails = [dict(c1, uid='1', at=int(now - 3600)), dict(c2, uid='2', at=int(now - 40 * 3600)), dict(c7, uid='3', at=int(now - 1800))]
svc.hq.vinted_mail = lambda: mails
X.save_json(svc.hq.vfile, {'at': X.iso(), 'inbox': [{'id': 77, 'unread': True, 'text': 'Can you bundle the two Fastway tapes?', 'at': X.iso(now - 900), 'who': 'tapefan', 'title': 'Fastway tape'}],
                          'buys': [{'conv': 88, 'who': 'cassetteseller', 'title': '11 cassette lot', 'status': 'shipped', 'at': X.iso(now - 2 * 86400)}],
                          'offers': [{'site': 'vinted', 'title': 'Saw DVD', 'offer': '5.0', 'buyer': 'dvdguy', 'expires': None, 'url': 'https://www.vinted.com/inbox/99', 'at': X.iso(now - 600)}],
                          'notes': [], 'notesOk': True})

svc.hq.tick()
assert len(published) == 1, published
key = H.key_bytes(svc.hq.st['key'])
box = json.loads(__import__('base64').b64decode(published[0]))
d = json.loads(H.unseal(key, box))
assert d['sales']['ebay']['count'] == 1 and d['sales']['ebay']['total'] == 9.98, d['sales']
assert d['sales']['vinted']['count'] == 1, d['sales']
locs = [(p['site'], p['loc'], p['title']) for p in d['pack']]
assert ('ebay', 'A3', 'Rod Stewart Out Of Order Cassette') in locs and ('vinted', 'GBB', 'Phil Collins Face Value CD') in locs, locs
assert d['outgoing'][0]['url'].endswith('9400111'), d['outgoing']
# 0.4.6: Vinted purchases come from the emails now (the helper's old inbox file is ignored)
assert set(i['title'] for i in d['incoming']) == {'50 CD lot', '11 cassette lot', 'Horror DVD bundle'}, d['incoming']
assert [i for i in d['incoming'] if i['title'] == '11 cassette lot'][0]['status'] == 'Ready for pickup', d['incoming']
assert d['vintedInbox'] == [], d['vintedInbox']
cas = [i for i in d['incoming'] if i['title'] == '11 cassette lot'][0]
w = {x['id']: x for x in d['windows']}[cas['window']]
assert w['kind'] == 'pickup' and w['shop'] == 'Pronto Media' and abs(w['deadline'] - (now - 3600 + 48 * 3600)) < 5, w
hor = [x for x in d['windows'] if x['title'] == 'Horror DVD bundle'][0]
assert hor['deadline'] - now < 9 * 3600, hor
assert d['ebayUnread'] == 1 and d['ebayMsgs'][0]['from'] == 'buyer9', d['ebayMsgs']
assert {o['title'] for o in d['offers']} == {'Princess Bride Criterion', 'The Fixx Greatest Hits Cassette 1989 MCA'}, d['offers']
assert [o for o in d['offers'] if o['title'].startswith('The Fixx')][0]['offer'] == '4.50'
wk = {c['title']: c for c in d['week']}
assert 'Rod Stewart Out Of Order Cassette' in wk and 'Fall Out Boy Videos DVD' in wk and 'TMNT Blu-ray' in wk and 'Old one' not in wk, list(wk)
assert wk['Rod Stewart Out Of Order Cassette']['watch'] == 4 and wk['Rod Stewart Out Of Order Cassette']['loc'] == 'A3'
assert d['traffic']['ebayViews'] is None and any('eBay views' in i for i in d['issues']), d['issues']
assert d['ticker'][0]['title'].startswith('Sold on eBay'), d['ticker']
titles = [s[0] for s in sent]
assert titles[0] == 'Your Garage HQ dashboard link' and sent[0][2].startswith(H.PAGE_URL + '#k='), sent[0]
hz = [s for s in sent if 'Horror DVD bundle' in s[0]]
assert len(hz) == 1 and hz[0][3] is True and ' left to report' in hz[0][0], hz   # 8 h left -> the 24 h stage, high priority
assert any('11 cassette lot' in s[0] for s in sent)
rs = d['recentSales']
assert [r['site'] for r in rs] == ['vinted', 'ebay'] or set(r['site'] for r in rs) == {'ebay', 'vinted'}, rs
er = [r for r in rs if r['site'] == 'ebay'][0]; vr = [r for r in rs if r['site'] == 'vinted'][0]
assert er['pic'].endswith('s-l140.jpg') and er['count'] == 1 and vr['pic'].startswith('https://images1.vinted.net') and vr['count'] == 1, rs
assert all(p.get('pic') for p in d['pack']), d['pack']
assert d['outgoing'][0]['pic'], d['outgoing']
print('first pass ok:', len(sent), 'alerts')

# a second pass soon after sends nothing new; "Got it" silences a window
n = len(sent); svc.hq.st['tick_at'] = 0
svc.hq.tick(); assert len(sent) == n, sent[n:]
svc.hq.st['gotit'] = {hor['id']: now}; svc.hq.st['tick_at'] = 0
svc.state['alerts'] = {k: v for k, v in svc.state['alerts'].items() if hor['id'] not in k}
svc.hq.tick(); assert len(sent) == n, sent[n:]
d2 = json.loads(H.unseal(key, json.loads(__import__('base64').b64decode(published[-1]))))
assert [x for x in d2['windows'] if x['id'] == hor['id']][0]['gotit'] is True
print('repeat / got-it ok')

# a refund email closes the window
mails.append(dict(c8, uid='4', at=int(now - 600))); svc.hq.st['tick_at'] = 0; svc.hq.tick()
d3 = json.loads(H.unseal(key, json.loads(__import__('base64').b64decode(published[-1]))))
assert [x for x in d3['windows'] if x['title'] == 'Horror DVD bundle'][0].get('done') == 'Refund / return'
print('offers + refund ok')

# backup PC never builds or publishes
cfg2 = dict(cfg, role='backup'); svc2 = X.Service(cfg2); svc2.ebay = FakeEbay(); m = len(published); svc2.hq.tick(); assert len(published) == m
print('backup skip ok')

# lost-package window: "after Jan 01 you'll have 2 days to report a lost package"
import datetime
lw = H.lost_window('Jan 01', int(time.mktime(datetime.datetime(2026, 12, 10, 17, 0).timetuple())))
assert time.localtime(lw[0])[:4] == (2027, 1, 2, 0) and lw[1] - lw[0] == 48 * 3600, lw
fut = time.strftime('%b %d', time.localtime(now + 10 * 86400))
# 0.4.6: the date now comes from Vinted's email about the late order, not from the helper reading the conversation
cl = H.classify_mail(mail('Order update for Doctor Who Eve of the Daleks Blu-ray', "<p>No problem, your order should arrive soon. In case it doesn\u2019t, after %s you\u2019ll have 2 days to report a lost package and receive a full refund.</p>" % fut))
assert cl['lost'] == fut, cl
mails.append(dict(cl, uid='9', at=int(now - 9 * 86400 + 100)))
cm = H.classify_mail(mail('You have a new message from tapefan', '<p>Can you bundle the two Fastway tapes?</p>'))
assert cm['kind'] == 'message' and cm['who'] == 'tapefan', cm
mails.append(dict(cm, uid='10', at=int(now - 900)))
n = len(sent); svc.hq.st['tick_at'] = 0; svc.hq.tick()
d4 = json.loads(H.unseal(key, json.loads(__import__('base64').b64decode(published[-1]))))
lw4 = [x for x in d4['windows'] if x['kind'] == 'lost'][0]
assert lw4['start'] > now and [i for i in d4['incoming'] if i['title'].startswith('Doctor Who')][0]['window'] == lw4['id'], d4['incoming']
new = sent[n:]; assert len(new) == 1 and new[0][0].startswith('Vinted lost-package window'), new
assert d4['vintedInbox'][0]['who'] == 'tapefan' and d4['vintedUnread'] == 1, d4['vintedInbox']
print('lost-package window ok:', new[0][0])

# ---- 0.4.5: Vinted To pack / Outgoing from Doug's emails (wording copied from his real Dec 11-15 emails)
VIN = 'Vinted <no-reply@vinted.com>'
LAB = 'Labyrinth DVD 1986 David Bowie Jennifer Connelly Jim Henson Fantasy Goblin King - A4'
ASIA = "Asia 2 Cassette Lot Alpha + Astra 1983 1985 Geffen Don't Cry Go Prog Rock 80s - A3"
JEFF = 'Jefferson Starship Spitfire Cassette 1976 Grunt With Your Love St Charles Rock - A3'
PETS = 'The Secret Life of Pets Blu-ray DVD 2016 Illumination Universal Animated - GBC'
NES = 'The NeverEnding Story II The Next Chapter Blu-ray Warner Bros 1990 Fantasy - GBA'
SHAN = 'Shanice Inner Child Cassette 1991 Motown I Love Your Smile Silent Prayer R&B 90s - A3'
TEX = 'Texas Austin 10 CD Lot Gary Clark Jr Black Joe Lewis - GBB'
def label(titles, tx, trk, ago):
    return dict(H.classify_mail(mail('%s shipping label – use by 12/21/2026 02:00 AM' % ', '.join(titles),
        '<p>Hello mojolists, Your shipping label is attached to this message. Shipping information Item: %s Package size: Under 1000.0 g '
        'Tracking code: %s Shipping deadline: 12/21/2026 02:00 AM Transaction ID: %s Team Vinted</p>' % (' '.join(titles), trk, tx), frm=VIN, mid='<l%s@t>' % tx)), at=int(now - ago))
def update(title, body, ago, n):
    return dict(H.classify_mail(mail('Order update for ' + title, '<p>Hi, %s Go to conversation</p>' % body, frm=VIN, mid='<u%d@t>' % n)), at=int(now - ago))
sale_shan = dict(H.classify_mail(mail('You sold an item on Vinted', '<p>Hello mojolists, kiromi27 has bought %s $3.50 We will transfer the buyer\'s payment to your Vinted Wallet once the order is completed.</p>%s'
                                      % (SHAN.replace('&', '&amp;'), img(SHAN.replace('&', '&amp;'))), frm=VIN, mid='<s1@t>')), at=int(now - 3 * 3600))
lab_sale = dict(H.classify_mail(mail('You sold an item on Vinted', '<p>Hello mojolists, luckylizfindz has bought %s $4.00 We will transfer</p>' % LAB, frm=VIN, mid='<s2@t>')), at=int(now - 4 * 86400))
assert sale_shan['kind'] == 'sale' and sale_shan['titles'][0] == SHAN and sale_shan['price'] == '3.50', sale_shan
l_lot = label([ASIA, JEFF], '25200419877', '9434636208000361368914', 2 * 86400)
assert l_lot['kind'] == 'vlabel' and l_lot['titles'] == [ASIA, JEFF] and l_lot['tx'] == '25200419877' and l_lot['tracking'] == '9434636208000361368914', l_lot
shipped_lab = update(LAB, 'Your package is on its way to the buyer! Estimated delivery is Dec 17 - Dec 22 for %s.' % LAB, 30 * 3600, 1)
assert shipped_lab['kind'] == 'vshipped' and shipped_lab['titles'] == [LAB], shipped_lab
bought_risky = update('Risky Business DVD', 'Your order is on its way! Estimated delivery is Dec 18 - Dec 22.', 8 * 3600, 9)
assert bought_risky['kind'] != 'vshipped', bought_risky   # Doug's own purchase, not a sale
recvd = update('Into the Night DVD 1985 Jeff Goldblum - GBA', 'crystal6554 has received their order.', 5 * 86400, 7)
assert recvd['kind'] == 'vreceived', recvd
done = dict(H.classify_mail(mail('This order is completed', '<p>mojolists, your sale is complete. Your sale of %s is complete.</p>' % TEX, frm=VIN, mid='<c1@t>')), at=int(now - 3 * 86400))
assert done['kind'] == 'vcompleted' and done['titles'] == [TEX], done
assert H.split_titles(ASIA + ', ' + JEFF) == [ASIA, JEFF] and H.split_titles('A, B') == ['A', 'B']
assert H.split_titles('Live, Loud and Free Cassette - A3, Queen CD - GBC') == ['Live, Loud and Free Cassette - A3', 'Queen CD - GBC']

mails[:] = [lab_sale, label([LAB], '25172440683', '9400136208000401289313', 2 * 86400 + 600), shipped_lab,
            l_lot, update(ASIA, 'Your package is on its way to the buyer! Estimated delivery is Dec 17 - Dec 22.', 30 * 3600, 2),
            label([PETS, NES], '25196004909', '9434636208000361360000', 2 * 86400 + 300),
            update(PETS, 'Your package is on its way to the buyer! Estimated delivery is Dec 17 - Dec 22.', 30 * 3600, 3),
            sale_shan, label([SHAN], '25300000001', '9400100000000000000001', 2 * 3600),
            label([TEX], '25034392312', '9400100000000000000002', 5 * 86400), done, bought_risky]
# The helper's orders froze on Dec 15 (Vinted's inbox address went away): it still thinks these are unsent
items = X.load_json(X.CACHE_FILE, {})['items']
items += [{'id': 'v-lab', 'title': LAB, 'status': 'sold', 'vintedId': '11170072321', 'location': 'A4'},
          {'id': 'v-asia', 'title': ASIA, 'status': 'sold', 'vintedId': '501', 'location': 'A3'},
          {'id': 'v-jeff', 'title': JEFF, 'status': 'sold', 'vintedId': '502', 'location': 'A3'},
          {'id': 'v-shan', 'title': SHAN, 'status': 'sold', 'vintedId': '503', 'location': 'A3'}]
X.save_json(X.CACHE_FILE, {'items': items})
frozen = lambda tx, ids, title, ago: {'txId': tx, 'itemIds': ids, 'side': 'seller', 'sale': True, 'statusCode': 230, 'status': 'paid', 'price': '4.00',
                                      'date': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(now - ago)), 'title': title}
X.save_json(X.ORDERS_FILE, {'orders': [frozen('25172440683', ['11170072321'], LAB, 4 * 86400),
                                       frozen('25200419877', ['501', '502'], '2 items', 4 * 86400),
                                       frozen('25196004909', ['601', '602'], '2 items', 4 * 86400)]})
svc.hq.st['tick_at'] = 0; svc.hq.tick()
d5 = json.loads(H.unseal(key, json.loads(__import__('base64').b64decode(published[-1]))))
vp = [(p['title'], p['loc']) for p in d5['pack'] if p['site'] == 'vinted']
assert vp == [(SHAN, 'A3')], vp   # Labyrinth, both lots and the completed Texas lot are gone; Shanice is labelled, not shipped
vo = {o['title']: o for o in d5['outgoing'] if o['site'] == 'vinted'}
assert set(vo) == {t[:120] for t in (LAB, ASIA + ' + ' + JEFF, PETS + ' + ' + NES, TEX)}, list(vo)
assert vo[LAB]['tracking'] == '9400136208000401289313' and vo[LAB]['url'].endswith('9400136208000401289313') and abs(vo[LAB]['shipped'] - (now - 30 * 3600)) < 5, vo[LAB]
assert vo[(ASIA + ' + ' + JEFF)[:120]]['count'] == 2 and vo[TEX]['delivered'] is True, vo
assert not any('Risky' in o['title'] for o in d5['outgoing']), d5['outgoing']
print('Vinted To pack / Outgoing from emails ok')

os.makedirs(out_dir, exist_ok=True)
open(os.path.join(out_dir, 'hq.enc'), 'w').write(__import__('base64').b64decode(published[0]).decode())
open(os.path.join(out_dir, 'key.txt'), 'w').write(svc.hq.st['key'])
print('ALL HQ TESTS PASSED ->', out_dir)
