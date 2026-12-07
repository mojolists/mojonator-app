"""Shared fakes for the offline tests."""
from email.message import EmailMessage

def vinted_mail(mid, title, code, subject='You sold an item on Vinted', extra=''):
    m = EmailMessage(); m['Subject'] = subject; m['From'] = 'Team Vinted <no-reply@vinted.com>'; m['To'] = 'x@example.com'; m['Message-ID'] = mid
    m.set_content('Hello mojolists,\nbuyer has bought\n%s\n$2.50' % title)
    img = '<img width=48 src="https://images1.vinted.net/t/%s/150x210/26783d13.jpeg?s=abc" alt="%s">' % (code, title) if code else ''
    m.add_alternative('<html><body><p>Hello mojolists,</p><p><b>buyer</b> has bought</p>%s<b>%s</b><b>$2.50</b>%s</body></html>' % (img, title, extra), subtype='html')
    return m.as_bytes()

class FakeEbay:
    def __init__(self): self.orders = []; self.items = {}; self.zeroed = []
    def token(self): return 't'
    def orders_since(self, since):
        for o in self.orders:  # 0.3.6: an eBay sale of a one-copy listing leaves 0 available (unless a test set the listing up itself)
            for iid, t in o[2]: self.items.setdefault(str(iid), {'id': str(iid), 'status': 'Active', 'available': 0, 'title': ''})
        return list(self.orders)
    def item_state(self, item_id, follow=3):
        return dict(self.items.get(str(item_id), {'id': str(item_id), 'status': 'Active', 'available': 1, 'title': ''}))
    def zero(self, item_id): self.zeroed.append(str(item_id)); self.items[str(item_id)] = {'id': str(item_id), 'status': 'Active', 'available': 0, 'title': ''}; return 'quantity set to 0'
    def take_one(self, item_id, available):
        if available > 1:
            self.took = getattr(self, 'took', []) + [(str(item_id), available)]
            self.items[str(item_id)] = {'id': str(item_id), 'status': 'Active', 'available': available - 1, 'title': ''}; return 'quantity %d -> %d' % (available, available - 1)
        return self.zero(item_id)
class FakeMail:
    def __init__(self): self.raws = []
    def sale_emails(self, days=3): return list(self.raws)

