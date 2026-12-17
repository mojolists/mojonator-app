"""0.3.6 offline tests - a Vinted sale with spare copies on eBay goes back up on Vinted.
python3 tests/test_relist.py /path/to/data.json"""
import json, os, sys, tempfile, threading, time, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import crosslist as X
from http.server import ThreadingHTTPServer
from test_crosslist_helpers import FakeEbay, FakeMail, vinted_mail

tmp = tempfile.mkdtemp()
for n in ('STATE_FILE', 'LOG_FILE', 'ACTIONS_FILE', 'CACHE_FILE', 'WARD_FILE', 'ORDERS_FILE'): setattr(X, n, os.path.join(tmp, n))
sent = []
X.Alerts.send = lambda self, title, body, click=None, key=None, repeat_hours=6, high=False: sent.append((title, body, click)) or True
X.Alerts.recent_titles = lambda self, hours=12: set()

data = json.load(open(sys.argv[1])); its = data['items']
for i in its:
    if i.get('vintedStatus') == 'sold': i['saleDate'] = '2026-01-01'
pairs = [i for i in its if i.get('vintedId') and i.get('ebayItemId') and i.get('vintedStatus') == 'active' and i.get('status') == 'listed'
         and i.get('vintedMatch') == 'runner' and i.get('vintedPhotos')]
P, Q = pairs[0], pairs[1]
# a Vinted-only copy whose spares are on an eBay listing
V = {'id': 'vonly1', 'title': 'Test Vinted Only Copy DVD - GBA', 'account': 'V', 'status': 'listed', 'vintedId': '99000000001', 'vintedStatus': 'active',
     'vintedPhotos': ['https://images1.vinted.net/t/07_0abcd_VonlyCodeAAAAAAAAAAAAAAAA/f800/1.jpeg'], 'relistEbayItemId': '366000000777', 'location': 'GBA'}
its.append(V)
tdata = os.path.join(tmp, 'data.json'); json.dump(data, open(tdata, 'w'))
code = lambda r: X.PHOTO_RE.search(r['vintedPhotos'][0]).group(1)

def make(mode='live', role='main'):
    for f in os.listdir(tmp):
        if f != 'data.json': os.remove(os.path.join(tmp, f))
    del sent[:]
    cfg = json.loads(json.dumps(X.DEFAULT_CONFIG)); cfg['mode'] = mode; cfg['role'] = role; cfg['github']['local_file'] = tdata
    cfg['notify_every_sale'] = False; cfg['relist_delay_minutes'] = 0
    s = X.Service(cfg); s.hq.tick = lambda: None; s.ebay = FakeEbay(); s.mail = FakeMail(); s.backstop = lambda: (0, 0)
    assert s.cycle(); s.state['browser_seen'] = time.time(); return s

def serve(s):
    srv = ThreadingHTTPServer(('127.0.0.1', 0), X.make_handler(s)); threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    def call(path, body=None):
        r = urllib.request.Request('http://127.0.0.1:%d%s' % (port, path), data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
        return json.loads(urllib.request.urlopen(r, timeout=5).read())
    return srv, call

eP = str(P['ebayItemId'])
# 1. Vinted sale, 3 on eBay -> one off eBay (3 -> 2) and a relist queued, handed to the helper, confirmed
s = make(); s.ebay.items[eP] = {'id': eP, 'status': 'Active', 'available': 3, 'title': ''}
s.mail.raws = [vinted_mail('<r1@v>', P['title'], code(P))]; s.cycle()
assert s.ebay.items[eP]['available'] == 2 and str(P['vintedId']) in s.state['relists'], s.state.get('relists')
assert any(t[0].startswith('Sold on Vinted, off eBay') and 'goes back up on Vinted' in t[1] for t in sent), sent
srv, call = serve(s)
q = call('/queue'); assert [r['soldId'] for r in q['relist']] == [str(P['vintedId'])] and q['relist'][0]['ebayId'] == eP, q
new = '11200000001'; newcode = '08_0beef_NewRelistCodeBBBBBBBBBBBBBBB'
call('/relisted', {'soldId': str(P['vintedId']), 'ok': True, 'newId': new, 'title': P['title'], 'photos': ['https://images1.vinted.net/t/%s/f800/1.jpeg' % newcode]})
assert call('/queue')['relist'] == [] and any(t[0].startswith('Back up on Vinted') for t in sent), sent
# 2. the relisted copy sells before Mojonator knows it -> the temporary link catches it: 2 -> 1, relisted again
s.cycle(); assert s.links.for_vinted(new), 'temporary link'
s.mail.raws.append(vinted_mail('<r2@v>', P['title'], newcode)); s.cycle()
assert s.ebay.items[eP]['available'] == 1 and new in s.state['relists'], s.state['relists'].keys()
call('/relisted', {'soldId': new, 'ok': True, 'newId': '11200000002', 'photos': ['https://images1.vinted.net/t/09_0cafe_SecondRelistCCCCCCCCCCCCCC/f800/1.jpeg']})
# 3. the last copy sells on Vinted -> eBay to 0, nothing relisted
s.mail.raws.append(vinted_mail('<r3@v>', P['title'], '09_0cafe_SecondRelistCCCCCCCCCCCCCC')); s.cycle()
assert s.ebay.items[eP]['available'] == 0 and '11200000002' not in s.state['relists'], s.state['relists'].keys()
# 4. the same Vinted sale seen again under Mojonator's own record (after its sync linked the relist) -> not taken twice
before = len(s.ebay.took)
s.sold_on('vinted', dict(s.links.for_vinted(new)[0], id='mojo-real-record'), 'backstop')
assert len(s.ebay.took) == before, 'double take'
srv.shutdown()
print('relist chain ok')

# 5. watch mode: nothing queued; relisting switched off: nothing queued
s = make('watch'); s.ebay.items[eP] = {'id': eP, 'status': 'Active', 'available': 3, 'title': ''}
s.mail.raws = [vinted_mail('<w1@v>', P['title'], code(P))]; s.cycle(); assert not s.state.get('relists'), s.state.get('relists')
s = make(); s.cfg['relist_on_vinted'] = False; s.ebay.items[eP] = {'id': eP, 'status': 'Active', 'available': 3, 'title': ''}
s.mail.raws = [vinted_mail('<w2@v>', P['title'], code(P))]; s.cycle(); assert not s.state.get('relists') and s.ebay.items[eP]['available'] == 2
print('watch/off ok')

# 6. a Vinted-only copy with spares on eBay -> eBay untouched, a spare goes up on Vinted
s = make(); s.ebay.items['366000000777'] = {'id': '366000000777', 'status': 'Active', 'available': 2, 'title': ''}
s.mail.raws = [vinted_mail('<v1@v>', V['title'], code(V))]; s.cycle()
assert s.ebay.items['366000000777']['available'] == 2 and not getattr(s.ebay, 'took', []) and not s.ebay.zeroed, s.ebay.items
j = s.state['relists'][V['vintedId']]; assert j['ebayId'] == '366000000777', j
# ... no spares left -> nothing
s = make(); s.ebay.items['366000000777'] = {'id': '366000000777', 'status': 'Active', 'available': 0, 'title': ''}
s.mail.raws = [vinted_mail('<v2@v>', V['title'], code(V))]; s.cycle(); assert not s.state.get('relists')
# ... the backup PC never relists a Vinted-only copy
b = make(role='backup'); b.cfg['backup_delay_minutes'] = 0; b.ebay.items['366000000777'] = {'id': '366000000777', 'status': 'Active', 'available': 2, 'title': ''}
b.mail.raws = [vinted_mail('<v3@v>', V['title'], code(V))]; b.cycle(); b.cycle(); assert not b.state.get('relists'), b.state.get('relists')
print('vinted-only twin ok')

# 7. eBay sale of a cross-listed item with copies left -> the Vinted listing stays up; last copy -> hidden as before
eQ = str(Q['ebayItemId'])
s = make(); s.ebay.items[eQ] = {'id': eQ, 'status': 'Active', 'available': 1, 'title': ''}
s.ebay.orders = [('77-1', '2026-12-07T10:00:00.000Z', [(eQ, Q['title'])])]; s.cycle()
assert not s.state['queue'] and any('stays up' in t[1] for t in sent), (s.state['queue'], sent)
s = make(); s.ebay.orders = [('77-2', '2026-12-07T10:00:00.000Z', [(eQ, Q['title'])])]; s.cycle()
assert [x['vintedId'] for x in s.state['queue']] == [str(Q['vintedId'])], s.state['queue']
print('ebay side ok')

# 8. relist fails twice -> high alert, no more tries; never handed out after that
s = make(); s.ebay.items[eP] = {'id': eP, 'status': 'Active', 'available': 3, 'title': ''}
s.mail.raws = [vinted_mail('<f1@v>', P['title'], code(P))]; s.cycle()
srv, call = serve(s)
call('/relisted', {'soldId': str(P['vintedId']), 'ok': False, 'detail': 'Vinted 500'})
assert call('/queue')['relist'] == [], 'waits 20 min before the retry'
s.state['relists'][str(P['vintedId'])]['due'] = 0
assert len(call('/queue')['relist']) == 1
call('/relisted', {'soldId': str(P['vintedId']), 'ok': False, 'detail': 'Vinted 500'})
assert call('/queue')['relist'] == [] and any(t[0].startswith('Relist on Vinted failed') for t in sent), sent
srv.shutdown()
print('failure ok')
print('0.3.6 ALL PASS')
