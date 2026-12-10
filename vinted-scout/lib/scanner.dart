import 'claude_client.dart';
import 'ebay_client.dart';
import 'models.dart';
import 'net.dart';
import 'settings.dart';
import 'vinted_client.dart';
import 'deal_math.dart';
import 'comps/comp_engine.dart' show SellCosts;

typedef ProgressFn = void Function(String message);

/// The on-demand scan: Vinted pages -> Claude picks candidates -> eBay sold
/// text per candidate -> Claude reads the trend -> verdicts.
class Scanner {
  final AppSettings settings;
  final List<SeenItem> seen;
  final ProgressFn onProgress;
  bool _cancelled = false;

  Scanner({required this.settings, required this.seen, required this.onProgress});

  void cancel() => _cancelled = true;

  Future<ScanResult> run() async {
    final started = DateTime.now();
    final log = <String>[];
    void say(String m) {
      log.add(m);
      onProgress(m);
    }

    final session = BrowserSession();
    final vinted = VintedClient(session);
    final ebay = EbayClient(session);
    final claude = ClaudeClient(session,
        apiKey: settings.apiKey.trim(), model: settings.model.trim());

    final results = <CandidateResult>[];
    var listingsRead = 0;
    var pagesRead = 0;
    String? fatal;

    try {
      if (!settings.hasKey) {
        throw ClaudeException('No Claude API key set. Add it in Settings.');
      }

      // ------------------------------------------------------------ Vinted
      final all = <int, VintedListing>{};
      final searches = settings.searches.where((s) => s.enabled).toList();
      if (searches.isEmpty) throw VintedException('No searches enabled in Settings.');
      for (final s in searches) {
        for (var p = 1; p <= settings.pagesPerSearch; p++) {
          if (_cancelled) throw _Cancelled();
          say('Vinted: ${s.format} "${s.term}" page $p…');
          final items = await vinted.searchPage(
            term: s.term,
            formatLabel: s.format,
            page: p,
            includeVeryGood: settings.includeVeryGood,
          );
          pagesRead++;
          listingsRead += items.length;
          for (final it in items) {
            all.putIfAbsent(it.id, () => it);
          }
          say('  ${items.length} listings (${all.length} unique so far)');
          if (items.isEmpty) break;
        }
      }
      if (all.isEmpty) throw VintedException('Vinted returned no listings.');

      // Pre-filter: cheap items and (optionally) already-reported ones.
      final seenIds = seen.map((e) => e.id).toSet();
      final pool = all.values.where((l) {
        if (l.inclPrice < settings.minVintedPrice) return false;
        if (settings.skipSeen && seenIds.contains(l.id)) return false;
        return true;
      }).toList();
      say('${pool.length} listings pass the price filter; asking Claude to pick candidates…');

      // ------------------------------------------------------- Stage 1
      final picks = await claude.pickCandidates(
        listings: pool,
        maxCandidates: settings.maxCandidates,
        minPrice: settings.minVintedPrice,
        targetProfit: settings.targetProfit,
        extraRules: settings.extraRules,
      );
      final candidates = <Candidate>[];
      for (final p in picks) {
        final id = (p['id'] as num?)?.toInt() ?? int.tryParse('${p['id']}');
        if (id == null || !all.containsKey(id)) continue;
        candidates.add(Candidate(
          listing: all[id]!,
          why: (p['why'] ?? '').toString(),
          ebayQuery: (p['ebay_query'] ?? all[id]!.title).toString(),
          compCondition:
              (p['comp_condition'] ?? 'sealed').toString().toLowerCase() == 'used'
                  ? 'used'
                  : 'sealed',
          seenBefore: seenIds.contains(id),
        ));
        if (candidates.length >= settings.maxCandidates) break;
      }
      say('${candidates.length} candidates to comp.');

      // ------------------------------------------------------- Stage 2
      for (final c in candidates) {
        if (_cancelled) throw _Cancelled();
        final l = c.listing;
        say('Comping: ${l.title}');
        VintedItemDetail? detail;
        try {
          detail = await vinted.itemDetail(l.url);
        } catch (_) {}
        // He doesn't pay Vinted shipping: cost is the incl. price plus tax.
        const shipping = 0.0;
        final landed = DealMath.cost(l.inclPrice);
        final needed = DealMath.levelNeeded(landed, settings.targetProfit);
        final soldUrl =
            EbayClient.soldSearchUri(c.ebayQuery, compCondition: c.compCondition)
                .toString();
        try {
          final text = await ebay.soldSearchText(c.ebayQuery,
              compCondition: c.compCondition);
          say('  eBay sold text: ${text.length} chars, '
              '${EbayClient.soldLine.allMatches(text).length} sold lines');
          final j = await claude.readComps(
            c: c,
            landedCost: landed,
            levelNeeded: needed,
            targetProfit: settings.targetProfit,
            ebayText: text,
            detail: detail,
            extraRules: settings.extraRules,
          );
          final comps = ((j['comps'] as List?) ?? const [])
              .whereType<Map<String, dynamic>>()
              .map(Comp.fromJson)
              .toList();
          final modelLevel = (j['current_level'] is num)
              ? (j['current_level'] as num).toDouble()
              : double.tryParse('${j['current_level']}');
          // Price off the latest sale or two, never above what the model read.
          final latest = CompChecks.latestLevel(comps);
          final level = modelLevel == null
              ? null
              : (latest != null && latest < modelLevel ? latest : modelLevel);
          final minSales = CompChecks.minSales(l.format);
          final recent = CompChecks.recentCount(comps, DateTime.now());
          var verdict = _parseVerdict((j['verdict'] ?? '').toString());
          // Re-apply the hard rules in code so the model can't drift.
          if (level != null) {
            final profit = DealMath.profit(level, landed);
            final clears = profit >= settings.targetProfit;
            final close = profit >= settings.targetProfit - 1;
            if (clears && verdict == Verdict.no) verdict = Verdict.borderline;
            if (!clears && verdict == Verdict.deal) {
              verdict = close ? Verdict.borderline : Verdict.no;
            }
            if (!close && verdict == Verdict.borderline) verdict = Verdict.no;
          } else if (verdict == Verdict.deal) {
            verdict = Verdict.borderline;
          }
          final tooFew = recent < minSales;
          if (tooFew && verdict == Verdict.deal) verdict = Verdict.borderline;
          final caveats = ((j['caveats'] as List?) ?? const [])
              .map((e) => e.toString())
              .toList();
          if (tooFew && verdict != Verdict.no) {
            caveats.add('Only $recent same-edition sales in 90 days (needs $minSales)');
          }
          if (modelLevel != null && level != null && level < modelLevel) {
            caveats.add('Priced off the latest sale${level == latest ? '' : 's'}: '
                '\$${level.toStringAsFixed(2)}');
          }
          if (detail != null && detail.sellerFeedbackCount < 5) {
            caveats.add('Vinted seller has only ${detail.sellerFeedbackCount} reviews');
          }
          if (c.seenBefore) caveats.add('Reported in an earlier scan');
          results.add(CandidateResult(
            candidate: c,
            landedCost: landed,
            shippingAssumed: shipping,
            comps: comps,
            trend: (j['trend'] ?? '').toString(),
            currentLevel: level,
            verdict: verdict,
            reason: (j['reason'] ?? '').toString(),
            caveats: caveats,
            ebaySoldUrl: soldUrl,
            detail: detail,
          ));
          say('  → ${verdict.name.toUpperCase()}'
              '${level == null ? '' : ' (eBay now \$${level.toStringAsFixed(2)}, cost \$${landed.toStringAsFixed(2)}, profit \$${DealMath.profit(level, landed).toStringAsFixed(2)})'}');
        } on EbayException catch (e) {
          say('  eBay problem: $e');
          results.add(_errorResult(c, landed, shipping, soldUrl, detail, e.toString()));
          if (e.toString().contains('bot-check')) {
            say('Stopping comps: eBay is bot-checking. Results so far are kept.');
            break;
          }
          if (EbayClient.isSignInError(e)) {
            say('Stopping comps: eBay wants you signed in (Settings > Sign in to eBay).');
            break;
          }
        } catch (e) {
          say('  Comp failed: $e');
          results.add(_errorResult(c, landed, shipping, soldUrl, detail, e.toString()));
        }
      }
      say('Done. ${results.where((r) => r.verdict == Verdict.deal).length} deal(s), '
          '${results.where((r) => r.verdict == Verdict.borderline).length} borderline.');
    } on _Cancelled {
      fatal = 'Scan cancelled.';
      say(fatal);
    } catch (e) {
      fatal = e.toString();
      say('Scan stopped: $fatal');
    } finally {
      session.close();
    }

    return ScanResult(
      startedAt: started,
      finishedAt: DateTime.now(),
      listingsRead: listingsRead,
      pagesRead: pagesRead,
      results: results,
      log: log,
      fatalError: fatal,
    );
  }

  // ===================================================== $1 free-ship scan

  /// Cassettes, CDs and Blu-rays listed at [AppSettings.dollarMaxPrice] or
  /// less with free shipping, whose same-edition copies usually sell on eBay
  /// for at least [AppSettings.dollarSellsFor] (item price before shipping).
  /// For every find, the seller's other listings are read and the best
  /// bundle picks comped too.
  Future<ScanResult> runDollar() async {
    final started = DateTime.now();
    final log = <String>[];
    void say(String m) {
      log.add(m);
      onProgress(m);
    }

    final session = BrowserSession();
    final vinted = VintedClient(session);
    final ebay = EbayClient(session);
    final claude = ClaudeClient(session,
        apiKey: settings.apiKey.trim(), model: settings.model.trim());

    final results = <CandidateResult>[];
    var listingsRead = 0;
    var pagesRead = 0;
    String? fatal;
    final maxPrice = settings.dollarMaxPrice;
    final sellsFor = settings.dollarSellsFor;

    try {
      if (!settings.hasKey) {
        throw ClaudeException('No Claude API key set. Add it in Settings.');
      }

      // ------------------------------------------------------------ Vinted
      final all = <int, VintedListing>{};
      for (final s in dollarSearches) {
        for (var p = 1; p <= settings.pagesPerSearch; p++) {
          if (_cancelled) throw _Cancelled();
          say('Vinted: ${s.format} up to \$${maxPrice.toStringAsFixed(2)} page $p…');
          final items = await vinted.searchPage(
            term: s.term,
            formatLabel: s.format,
            page: p,
            includeVeryGood: true,
            statuses: VintedClient.dollarStatusIds,
            priceTo: maxPrice,
          );
          pagesRead++;
          listingsRead += items.length;
          for (final it in items) {
            all.putIfAbsent(it.id, () => it);
          }
          say('  ${items.length} listings (${all.length} unique so far)');
          if (items.isEmpty) break;
        }
      }
      if (all.isEmpty) throw VintedException('Vinted returned no listings.');

      final seenIds = seen.map((e) => e.id).toSet();
      final pool = all.values.where((l) {
        if (l.price > maxPrice + 0.001) return false;
        if (settings.skipSeen && seenIds.contains(l.id)) return false;
        return true;
      }).toList();
      say('${pool.length} listings at \$${maxPrice.toStringAsFixed(2)} or less; '
          'asking Claude which usually sell for \$${sellsFor.toStringAsFixed(2)}+…');

      // ------------------------------------------------------- Stage 1
      // Ask for extra picks: some will fail the free-shipping check.
      final want = settings.maxCandidates;
      final picks = await claude.pickDollarCandidates(
        listings: pool,
        maxCandidates: (want * 2).clamp(1, 24),
        sellsFor: sellsFor,
        extraRules: settings.extraRules,
      );
      final candidates = _toCandidates(picks, all, seenIds);
      say('${candidates.length} picks; checking free shipping and comping up to $want.');

      // ------------------------------------------------------- Stage 2
      var comped = 0;
      var notFree = 0;
      var ebayStopped = false;
      for (final c in candidates) {
        if (_cancelled) throw _Cancelled();
        if (comped >= want) break;
        final l = c.listing;
        VintedItemDetail? detail;
        try {
          detail = await vinted.itemDetail(l.url);
        } catch (_) {}
        if (detail?.freeShipping != true) {
          notFree++;
          say('Skip (${detail == null ? 'item page did not load' : detail.shippingNote ?? 'shipping not free'}): ${l.title}');
          continue;
        }
        comped++;
        say('Comping (free shipping): ${l.title}');
        try {
          final r = await _compOne(
            claude: claude,
            ebay: ebay,
            c: c,
            detail: detail,
            dollarBar: true,
            say: say,
          );
          results.add(r);
        } on _CompEbayError catch (x) {
          results.add(x.result);
          if (_ebayStop(x.error, say)) {
            ebayStopped = true;
            break;
          }
        }
      }
      if (notFree > 0) say('$notFree pick(s) skipped: no free shipping.');

      // ------------------------------------------------------- Bundles
      final finds = results
          .where((r) =>
              (r.verdict == Verdict.deal || r.verdict == Verdict.borderline) &&
              r.detail?.sellerId != null)
          .toList();
      final doneSellers = <int>{};
      if (!ebayStopped && settings.bundlePicks > 0) {
        for (final f in finds) {
          if (_cancelled) throw _Cancelled();
          final sid = f.detail!.sellerId!;
          if (!doneSellers.add(sid)) continue;
          final who = f.detail!.sellerLogin.isEmpty ? 'seller' : f.detail!.sellerLogin;
          say('Bundle check: $who\'s other items…');
          List<VintedListing> theirs;
          try {
            theirs = await vinted.memberItems(sid);
          } catch (e) {
            say('  Could not read $who\'s items: $e');
            continue;
          }
          final taken = results.map((r) => r.listing.id).toSet();
          final others = theirs
              .where((l) =>
                  !taken.contains(l.id) &&
                  !(settings.skipSeen && seenIds.contains(l.id)))
              .toList();
          say('  ${theirs.length} listings, ${others.length} not already covered.');
          if (others.isEmpty) continue;
          final bpicks = await claude.pickBundle(
            listings: others,
            maxPicks: settings.bundlePicks,
            cheapMax: DealMath.cheapInclFor(maxPrice),
            sellsFor: sellsFor,
            targetProfit: settings.targetProfit,
            extraRules: settings.extraRules,
          );
          final byId = {for (final l in others) l.id: l};
          var n = 0;
          for (final p in bpicks) {
            if (_cancelled) throw _Cancelled();
            if (n >= settings.bundlePicks) break;
            final id = (p['id'] as num?)?.toInt() ?? int.tryParse('${p['id']}');
            final base = id == null ? null : byId[id];
            if (base == null) continue;
            n++;
            final format = _formatName((p['format'] ?? '').toString());
            final l = VintedListing(
              id: base.id,
              title: base.title,
              condition: base.condition,
              price: base.price,
              inclPrice: base.inclPrice,
              url: base.url,
              photoUrl: base.photoUrl,
              format: format,
              searchTerm: 'bundle',
            );
            final c = Candidate(
              listing: l,
              why: (p['why'] ?? '').toString(),
              ebayQuery: (p['ebay_query'] ?? l.title).toString(),
              compCondition:
                  (p['comp_condition'] ?? 'used').toString().toLowerCase() == 'sealed'
                      ? 'sealed'
                      : 'used',
              seenBefore: seenIds.contains(l.id),
            );
            VintedItemDetail? d;
            try {
              d = await vinted.itemDetail(l.url);
            } catch (_) {}
            final cheap = l.price <= maxPrice + 0.001;
            say('  Comping bundle pick: ${l.title}');
            try {
              final r = await _compOne(
                claude: claude,
                ebay: ebay,
                c: c,
                detail: d,
                dollarBar: cheap,
                say: say,
                bundleWith: f.listing.title,
                sellerId: sid,
              );
              results.add(r);
            } on _CompEbayError catch (x) {
              results.add(x.result);
              if (_ebayStop(x.error, say)) {
                ebayStopped = true;
                break;
              }
            }
          }
          if (ebayStopped) break;
        }
      }

      final mainDeals = results.where((r) => !r.isBundlePick);
      final bundles = results.where((r) =>
          r.isBundlePick &&
          (r.verdict == Verdict.deal || r.verdict == Verdict.borderline));
      say('Done. ${mainDeals.where((r) => r.verdict == Verdict.deal).length} find(s), '
          '${mainDeals.where((r) => r.verdict == Verdict.borderline).length} borderline, '
          '${bundles.length} bundle pick(s).');
    } on _Cancelled {
      fatal = 'Scan cancelled.';
      say(fatal);
    } catch (e) {
      fatal = e.toString();
      say('Scan stopped: $fatal');
    } finally {
      session.close();
    }

    return ScanResult(
      startedAt: started,
      finishedAt: DateTime.now(),
      listingsRead: listingsRead,
      pagesRead: pagesRead,
      results: results,
      log: log,
      fatalError: fatal,
    );
  }

  static const dollarSearches = [
    SearchSpec('Cassette', 'cassette tape'),
    SearchSpec('CD', 'cd'),
    SearchSpec('Blu-ray', 'blu-ray'),
  ];

  static String _formatName(String f) {
    final t = f.toLowerCase();
    if (t.contains('cass')) return 'Cassette';
    if (t.contains('blu') || t.contains('4k')) return 'Blu-ray';
    if (t.contains('cd')) return 'CD';
    return f.isEmpty ? 'Other' : f;
  }

  static List<Candidate> _toCandidates(List<Map<String, dynamic>> picks,
      Map<int, VintedListing> all, Set<int> seenIds) {
    final out = <Candidate>[];
    final used = <int>{};
    for (final p in picks) {
      final id = (p['id'] as num?)?.toInt() ?? int.tryParse('${p['id']}');
      if (id == null || !all.containsKey(id) || !used.add(id)) continue;
      out.add(Candidate(
        listing: all[id]!,
        why: (p['why'] ?? '').toString(),
        ebayQuery: (p['ebay_query'] ?? all[id]!.title).toString(),
        compCondition:
            (p['comp_condition'] ?? 'used').toString().toLowerCase() == 'sealed'
                ? 'sealed'
                : 'used',
        seenBefore: seenIds.contains(id),
      ));
    }
    return out;
  }

  /// True when the scan should stop comping (eBay bot check or sign-in).
  static bool _ebayStop(EbayException e, ProgressFn say) {
    say('  eBay problem: $e');
    if (e.toString().contains('bot-check')) {
      say('Stopping comps: eBay is bot-checking. Results so far are kept.');
      return true;
    }
    if (EbayClient.isSignInError(e)) {
      say('Stopping comps: eBay wants you signed in (Settings > Sign in to eBay).');
      return true;
    }
    return false;
  }

  /// Comps one candidate. [dollarBar] judges it on "usually sells for
  /// dollarSellsFor+ before shipping"; otherwise on the profit bar. Rethrows
  /// [EbayException] so the caller can stop on a bot check or sign-in; other
  /// failures come back as an error result.
  Future<CandidateResult> _compOne({
    required ClaudeClient claude,
    required EbayClient ebay,
    required Candidate c,
    required VintedItemDetail? detail,
    required bool dollarBar,
    required ProgressFn say,
    String? bundleWith,
    int? sellerId,
  }) async {
    final l = c.listing;
    final landed = DealMath.cost(l.inclPrice);
    final sellsFor = settings.dollarSellsFor;
    final needed = dollarBar
        ? DealMath.dollarBarTotal(sellsFor)
        : DealMath.levelNeeded(landed, settings.targetProfit);
    final barText = dollarBar
        ? 'sells for \$${sellsFor.toStringAsFixed(2)}+'
        : '\$${settings.targetProfit.toStringAsFixed(2)} profit';
    final soldUrl =
        EbayClient.soldSearchUri(c.ebayQuery, compCondition: c.compCondition)
            .toString();
    final sid = sellerId ?? detail?.sellerId;
    try {
      final text =
          await ebay.soldSearchText(c.ebayQuery, compCondition: c.compCondition);
      final j = await claude.readComps(
        c: c,
        landedCost: landed,
        levelNeeded: needed,
        targetProfit: settings.targetProfit,
        ebayText: text,
        detail: detail,
        extraRules: settings.extraRules,
        barLine: dollarBar
            ? 'Bar for this item: same-edition copies must usually sell on eBay for at least '
                '\$${sellsFor.toStringAsFixed(2)} item price before shipping. A free-delivery sale '
                'counts as its price minus \$${SellCosts.label.toStringAsFixed(2)} (the label). '
                'So the eBay level needed (buyer total) is \$${needed.toStringAsFixed(2)}.'
            : null,
      );
      final comps = ((j['comps'] as List?) ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(Comp.fromJson)
          .toList();
      final modelLevel = (j['current_level'] is num)
          ? (j['current_level'] as num).toDouble()
          : double.tryParse('${j['current_level']}');
      final latest = CompChecks.latestLevel(comps);
      final level = modelLevel == null
          ? latest
          : (latest != null && latest < modelLevel ? latest : modelLevel);
      final itemLevel = CompChecks.latestItemLevel(comps);
      final minSales = CompChecks.minSales(l.format);
      final recent = CompChecks.recentCount(comps, DateTime.now());
      final tooFew = recent < minSales;
      final caveats = ((j['caveats'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList();

      Verdict verdict;
      if (dollarBar) {
        if (itemLevel == null) {
          verdict = Verdict.no;
        } else if (itemLevel >= sellsFor) {
          verdict = Verdict.deal;
        } else if (itemLevel >= sellsFor - 0.50) {
          verdict = Verdict.borderline;
        } else {
          verdict = Verdict.no;
        }
      } else {
        verdict = _parseVerdict((j['verdict'] ?? '').toString());
        if (level != null) {
          final profit = DealMath.profit(level, landed);
          final clears = profit >= settings.targetProfit;
          final close = profit >= settings.targetProfit - 1;
          if (clears && verdict == Verdict.no) verdict = Verdict.borderline;
          if (!clears && verdict == Verdict.deal) {
            verdict = close ? Verdict.borderline : Verdict.no;
          }
          if (!close && verdict == Verdict.borderline) verdict = Verdict.no;
        } else if (verdict == Verdict.deal) {
          verdict = Verdict.borderline;
        }
      }
      if (tooFew && verdict == Verdict.deal) verdict = Verdict.borderline;
      if (tooFew && verdict != Verdict.no) {
        caveats.add('Only $recent same-edition sales in 90 days (needs $minSales)');
      }
      if (detail != null && detail.sellerFeedbackCount < 5) {
        caveats.add('Vinted seller has only ${detail.sellerFeedbackCount} reviews');
      }
      if (bundleWith != null && detail?.freeShipping == false) {
        caveats.add('On its own: ${detail!.shippingNote ?? 'shipping not free'}');
      }
      if (c.seenBefore) caveats.add('Reported in an earlier scan');
      say('  → ${verdict.name.toUpperCase()}'
          '${itemLevel == null ? '' : ' (eBay sells for \$${itemLevel.toStringAsFixed(2)} before shipping)'}'
          '${level == null ? '' : ', buyer total \$${level.toStringAsFixed(2)}, cost \$${landed.toStringAsFixed(2)}'}');
      return CandidateResult(
        candidate: c,
        landedCost: landed,
        shippingAssumed: 0,
        comps: comps,
        trend: (j['trend'] ?? '').toString(),
        currentLevel: level,
        verdict: verdict,
        reason: (j['reason'] ?? '').toString(),
        caveats: caveats,
        ebaySoldUrl: soldUrl,
        detail: detail,
        itemLevel: itemLevel,
        bar: barText,
        bundleWith: bundleWith,
        sellerId: sid,
      );
    } on EbayException catch (e) {
      throw _CompEbayError(
          e, _errorResult(c, landed, 0, soldUrl, detail, e.toString()));
    } catch (e) {
      say('  Comp failed: $e');
      return CandidateResult(
        candidate: c,
        landedCost: landed,
        shippingAssumed: 0,
        comps: const [],
        trend: '',
        currentLevel: null,
        verdict: Verdict.error,
        reason: e.toString(),
        caveats: const [],
        ebaySoldUrl: soldUrl,
        detail: detail,
        error: e.toString(),
        bar: barText,
        bundleWith: bundleWith,
        sellerId: sid,
      );
    }
  }

  static CandidateResult _errorResult(Candidate c, double landed, double shipping,
          String soldUrl, VintedItemDetail? detail, String err) =>
      CandidateResult(
        candidate: c,
        landedCost: landed,
        shippingAssumed: shipping,
        comps: const [],
        trend: '',
        currentLevel: null,
        verdict: Verdict.error,
        reason: err,
        caveats: const [],
        ebaySoldUrl: soldUrl,
        detail: detail,
        error: err,
      );

  static Verdict _parseVerdict(String v) {
    switch (v.toLowerCase().trim()) {
      case 'deal':
        return Verdict.deal;
      case 'borderline':
        return Verdict.borderline;
      default:
        return Verdict.no;
    }
  }
}

class _Cancelled implements Exception {}

class _CompEbayError implements Exception {
  final EbayException error;
  final CandidateResult result;
  _CompEbayError(this.error, this.result);
}
