import 'comps/comp_engine.dart';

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

  /// eBay buyer total needed to clear [target] profit on a buy costing [cost].
  static double levelNeeded(double cost, double target) =>
      (cost + target + SellCosts.feeFixed + SellCosts.label + packaging) /
      (1 - SellCosts.feeRate);
}
