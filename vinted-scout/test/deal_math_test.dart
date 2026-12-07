import 'package:flutter_test/flutter_test.dart';
import 'package:vinted_scout/deal_math.dart';
import 'package:vinted_scout/models.dart';

void main() {
  test('cost is incl price plus tax, no shipping', () {
    expect(DealMath.cost(5), closeTo(5.41, 0.01));
  });
  test('level needed leaves the target profit', () {
    final cost = DealMath.cost(5);
    final need = DealMath.levelNeeded(cost, 3);
    expect(need, closeTo(16.44, 0.02));
    expect(DealMath.profit(need, cost), closeTo(3, 0.001));
  });
  comps();
}

Comp _c(String date, double total, {bool same = true}) => Comp(
    date: date, title: 't', price: total, shipping: 0, total: total,
    condition: 'Brand New', sameEdition: same);

void comps() {
  test('cassettes need 6 sales, others 3', () {
    expect(CompChecks.minSales('Cassette'), 6);
    expect(CompChecks.minSales('Blu-ray'), 3);
  });
  test('recent count only counts same edition in 90 days', () {
    final now = DateTime(2026, 12, 6);
    final list = [
      _c('Dec 1, 2026', 20), _c('Nov 2, 2026', 22),
      _c('Aug 1, 2026', 25), _c('Nov 20, 2026', 30, same: false),
    ];
    expect(CompChecks.recentCount(list, now), 2);
  });
  test('latest level catches a slide', () {
    expect(CompChecks.latestLevel([_c('Dec 1, 2026', 18), _c('Nov 1, 2026', 30)]), 18);
    expect(CompChecks.latestLevel([_c('Dec 1, 2026', 30), _c('Nov 1, 2026', 20)]), 25);
  });
}
