import 'package:flutter_test/flutter_test.dart';
import 'package:vinted_scout/deal_math.dart';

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
}
