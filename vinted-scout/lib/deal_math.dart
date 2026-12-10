import 'comps/comp_engine.dart';
import 'models.dart';

/// Doug's deal bar for a Vinted buy he resells: at least
/// [AppSettings.targetProfit] (default $3) left after eBay fees, the Media
/// Mail label and packaging. Vinted shipping is not part of his cost, and
/// reselling on Vinted costs him nothing in fees, so eBay is the stricter
/// test.
class DealMath {
  static const taxRate = 0.0825; // Texas sales tax on the Vinted buy
  static const packaging = 1.00;

  /// What the buy costs him: Vinted price incl. buyer fee, plus tax.
  static double cost(double inclPrice) => inclPrice * (1 + taxRate);

  /// eBay net from a buyer total (price + shipping), after fees, label, packaging.
  static double ebayNet(double buyerTotal) =>
      buyerTotal * (1 - SellCosts.feeRate) -
      SellCosts.feeFixed -
      SellCosts.label -
      packaging;

  static double profit(double buyerTotal, double cost) =>
      ebayNet(buyerTotal) - cost;

  /// Rough Vinted buyer price (incl. fee) for a seller price: $0.70 + 5%.
  static double cheapInclFor(double sellerPrice) =>
      sellerPrice + 0.70 + sellerPrice * 0.05;

  /// $1 scan: the eBay buyer total that matches "sells for [itemPrice]
  /// before shipping", counting his label as the shipping.
  static double dollarBarTotal(double itemPrice) => itemPrice + SellCosts.label;

  /// eBay buyer total needed to clear [target] profit on a buy costing [cost].
  static double levelNeeded(double cost, double target) =>
      (cost + target + SellCosts.feeFixed + SellCosts.label + packaging) /
      (1 - SellCosts.feeRate);
}

/// Comp checks that keep a thin $3 margin honest.
class CompChecks {
  /// Same-edition eBay sales needed in the last 90 days: 6 for cassettes,
  /// 3 for everything else (Doug, Dec 6).
  static int minSales(String format) =>
      format.toLowerCase().contains('cassette') ? 6 : 3;

  static const _months = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
  };

  /// Parses "Oct 29, 2026" / "Sold Oct 29, 2026"; null if unreadable.
  static DateTime? parseDate(String s) {
    final m = RegExp(r'([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})')
        .firstMatch(s);
    if (m == null) return null;
    final mo = _months[m.group(1)!.toLowerCase()];
    if (mo == null) return null;
    return DateTime(int.parse(m.group(3)!), mo, int.parse(m.group(2)!));
  }

  static List<Comp> _same(List<Comp> comps) =>
      comps.where((c) => c.sameEdition && c.total != null).toList();

  /// Same-edition sales dated within the last 90 days of [now].
  static int recentCount(List<Comp> comps, DateTime now) {
    final cutoff = now.subtract(const Duration(days: 90));
    return _same(comps).where((c) {
      final d = parseDate(c.date);
      return d != null && !d.isBefore(cutoff);
    }).length;
  }

  /// A sale's item price before shipping. A free-delivery sale counts as its
  /// total minus his label, so free- and paid-shipping sales compare alike.
  static double? itemPrice(Comp c) {
    final ship = c.shipping ?? 0;
    if (ship <= 0.01) {
      final t = c.total ?? c.price;
      if (t == null) return null;
      final v = t - SellCosts.label;
      return v < 0 ? 0 : v;
    }
    return c.price ?? (c.total == null ? null : c.total! - ship);
  }

  /// [latestLevel] on item prices before shipping ($1 scan bar).
  static double? latestItemLevel(List<Comp> comps) {
    final asItem = <Comp>[];
    for (final c in comps) {
      final v = itemPrice(c);
      if (v == null) continue;
      asItem.add(Comp(
        date: c.date,
        title: c.title,
        price: c.price,
        shipping: c.shipping,
        total: v,
        condition: c.condition,
        sameEdition: c.sameEdition,
      ));
    }
    return latestLevel(asItem);
  }

  /// Price off the latest sale or two: the newest sale if it is lower than
  /// the one before (a slide), otherwise the average of the newest two.
  static double? latestLevel(List<Comp> comps) {
    final same = _same(comps);
    if (same.isEmpty) return null;
    final dated = [...same];
    if (dated.every((c) => parseDate(c.date) != null)) {
      dated.sort((a, b) => parseDate(b.date)!.compareTo(parseDate(a.date)!));
    }
    final a = dated[0].total!;
    if (dated.length == 1) return a;
    final b = dated[1].total!;
    return a < b ? a : (a + b) / 2;
  }
}
