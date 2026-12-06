import 'package:flutter_test/flutter_test.dart';
import 'package:vinted_scout/ebay_client.dart';
import 'package:vinted_scout/net.dart';
import 'package:vinted_scout/vinted_client.dart';

void main() {
  test('catalog URL shape', () {
    final u = VintedClient.catalogUri(term: 'blu-ray', page: 2, includeVeryGood: true);
    expect(u.path, '/catalog');
    expect(u.queryParametersAll['status_ids[]'], ['6', '1', '2']);
    expect(u.queryParameters['page'], '2');
    expect(u.queryParameters['order'], 'newest_first');
  });

  test('cards from the rendered page (lower-case "condition:", Dec 2026)', () {
    final items = VintedClient.parseCards([
      {
        'href': '/items/11101870436-halloween-1978-blue-ray?referrer=catalog',
        'label': 'Halloween 1978 blue Ray, condition: Very good, 2.00 \$, 2.80 \$',
        'img': 'https://images.example/x.webp',
      },
      {
        'href': '/items/11101808076-dc-batman-4-film?referrer=catalog',
        'label':
            'DC Batman 4-Film Collection 1989-1997 4K Ultra HD + Blu-ray, condition: New with tags, 40.00 \$, 42.70 \$',
        'img': '',
      },
      // duplicate card for the same item is ignored
      {
        'href': '/items/11101870436-halloween-1978-blue-ray?referrer=catalog',
        'label': 'Halloween 1978 blue Ray, condition: Very good, 2.00 \$, 2.80 \$',
        'img': '',
      },
    ], term: 'blu-ray', formatLabel: 'Blu-ray');
    expect(items.length, 2);
    expect(items[0].id, 11101870436);
    expect(items[0].title, 'Halloween 1978 blue Ray');
    expect(items[0].condition, 'Very good');
    expect(items[0].price, 2.00);
    expect(items[0].inclPrice, 2.80);
    expect(items[0].url, 'https://www.vinted.com/items/11101870436-halloween-1978-blue-ray');
    expect(items[1].condition, 'New with tags');
    expect(items[1].inclPrice, 42.70);
    expect(items[1].photoUrl, isNull);
  });

  test('old upper-case "Condition:" still parses from server HTML', () {
    const html = '<a href="/items/123-x?referrer=catalog" class="o" title="Some Title, Condition: Good, 3.00 \$, 3.85 \$"></a>';
    final items = VintedClient.parseCatalogHtml(html, term: 't', formatLabel: 'CD');
    expect(items.single.title, 'Some Title');
    expect(items.single.condition, 'Good');
  });

  test('session-refresh hop is detected', () {
    final r = HttpResult(200, '<html><title>Session refresh</title></html>',
        Uri.parse('https://www.vinted.com/session-refresh?ref_url=%2Fcatalog'));
    expect(VintedClient.isSessionRefresh(r), isTrue);
  });

  test('eBay sign-in error is recognised and is not "no sold listings"', () {
    final e = EbayException(EbayClient.signInMessage);
    expect(EbayClient.isSignInError(e), isTrue);
    expect(e.message.contains('no sold listings'), isFalse);
  });
}
