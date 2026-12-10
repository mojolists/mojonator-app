import 'package:flutter_test/flutter_test.dart';
import 'package:vinted_scout/deal_math.dart';
import 'package:vinted_scout/models.dart';
import 'package:vinted_scout/vinted_client.dart';

Comp _c(String date, double price, double ship) => Comp(
      date: date,
      title: 't',
      price: price,
      shipping: ship,
      total: price + ship,
      condition: 'Pre-Owned',
      sameEdition: true,
    );

void main() {
  test('\$1 catalog URL: price_to and Good condition', () {
    final u = VintedClient.catalogUri(
        term: 'cd',
        page: 1,
        includeVeryGood: true,
        statuses: VintedClient.dollarStatusIds,
        priceTo: 1);
    expect(u.queryParameters['price_to'], '1');
    expect(u.queryParametersAll['status_ids[]'], ['6', '1', '2', '3']);
  });

  test('member page cards: "\$1.00" amounts and brand segment', () {
    final items = VintedClient.parseCards([
      {
        'href': '/items/11156152933',
        'label':
            'Easton Corbin cd all over the road, condition: Very good, \$1.00, \$1.75 includes Vinted fee',
        'img': '',
      },
      {
        'href': '/items/10965719396',
        'label':
            'Can koozie hard side samuel adams, brand: unbranded, condition: Very good, \$1.25, \$2.01 includes Vinted fee',
        'img': '',
      },
    ], term: 'seller', formatLabel: 'Other');
    expect(items.length, 2);
    expect(items[0].title, 'Easton Corbin cd all over the road');
    expect(items[0].price, 1.00);
    expect(items[0].inclPrice, 1.75);
    expect(items[0].url, 'https://www.vinted.com/items/11156152933');
    expect(items[1].title, 'Can koozie hard side samuel adams');
    expect(items[1].condition, 'Very good');
    expect(items[1].inclPrice, 2.01);
  });

  test('item page: seller id and free-shipping heading without banner id', () {
    const html = '<html><meta name="description" content="Clean disc">'
        '<h2 class="x">Free shipping</h2>'
        '<a href="/member/signup/select_type">Sign up</a>'
        '<a href="/member/3158132813">gregc144</a></html>';
    final d = VintedClient.parseItemHtml(html);
    expect(d.freeShipping, true);
    expect(d.sellerId, 3158132813);
  });

  test('item page: paid shipping is not free', () {
    const html = '<div data-testid="item-shipping-banner">'
        '<span>Shipping from \$4.99</span></div>';
    final d = VintedClient.parseItemHtml(html);
    expect(d.freeShipping, false);
  });

  test('item price before shipping: free delivery minus label', () {
    expect(CompChecks.itemPrice(_c('Dec 1, 2026', 8.39, 0)), closeTo(4.00, 0.001));
    expect(CompChecks.itemPrice(_c('Dec 1, 2026', 3.50, 4.25)), 3.50);
  });

  test('latest item level prices off the newest sales', () {
    final comps = [
      _c('Dec 5, 2026', 3.99, 4.50),
      _c('Nov 20, 2026', 9.39, 0), // 5.00 before shipping
      _c('Oct 1, 2026', 12.00, 0),
    ];
    // newest 3.99 is lower than 5.00 -> a slide, so 3.99
    expect(CompChecks.latestItemLevel(comps), closeTo(3.99, 0.001));
  });

  test('dollar bar as a buyer total', () {
    expect(DealMath.dollarBarTotal(3), closeTo(7.39, 0.001));
    expect(DealMath.cheapInclFor(1), closeTo(1.75, 0.001));
  });
}
