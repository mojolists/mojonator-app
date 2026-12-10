import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../comps/share_bridge.dart';

import '../models.dart';
import '../scanner.dart';
import '../settings.dart';
import '../share_log.dart';
import 'comps_screen.dart';
import 'ebay_signin_screen.dart';
import 'history_screen.dart';
import 'result_card.dart';
import 'settings_screen.dart';
import 'shelf_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final _store = SettingsStore();
  AppSettings? _settings;
  List<SeenItem> _seen = [];
  Scanner? _running;
  ScanResult? _result;
  bool _dollarMode = false;
  final List<String> _log = [];
  final _logCtl = ScrollController();
  bool _showLog = true;
  bool _showRejected = false;
  StreamSubscription<String>? _shareSub;

  @override
  void initState() {
    super.initState();
    ShareBridge.init();
    _shareSub = ShareBridge.shares.listen(_openComps);
    _load();
  }

  @override
  void dispose() {
    _shareSub?.cancel();
    super.dispose();
  }

  Future<void> _openComps([String? text]) async {
    final s = _settings ?? await _store.load();
    if (!mounted) return;
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => CompsScreen(settings: s, initialText: text)),
    );
  }

  Future<void> _openShelf() async {
    final s = _settings ?? await _store.load();
    if (!mounted) return;
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => ShelfScreen(settings: s)),
    );
  }

  Future<void> _load() async {
    final s = await _store.load();
    final seen = await _store.loadSeen();
    if (!mounted) return;
    setState(() {
      _settings = s;
      _seen = seen;
    });
    if (!s.hasKey) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _openSettings());
      return;
    }
    final shared = await ShareBridge.takeInitial();
    if (shared != null && mounted) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _openComps(shared));
    }
  }

  Future<void> _openEbaySignIn() async {
    final ok = await Navigator.of(context).push<bool>(
        MaterialPageRoute(builder: (_) => const EbaySignInScreen()));
    if (ok == true && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('eBay sign-in saved. Run the scan again.')));
    }
  }

  Future<void> _openSettings() async {
    final s = _settings;
    if (s == null) return;
    final changed = await Navigator.of(context).push<bool>(
      MaterialPageRoute(builder: (_) => SettingsScreen(settings: s, store: _store)),
    );
    if (changed == true) await _load();
  }

  Future<void> _openHistory() async {
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => HistoryScreen(store: _store)),
    );
    final seen = await _store.loadSeen();
    if (mounted) setState(() => _seen = seen);
  }

  Future<void> _scan({bool dollar = false}) async {
    final s = _settings;
    if (s == null || _running != null) return;
    if (!s.hasKey) {
      await _openSettings();
      return;
    }
    setState(() {
      _log.clear();
      _result = null;
      _showLog = true;
      _dollarMode = dollar;
    });
    final scanner = Scanner(
      settings: s,
      seen: _seen,
      onProgress: (m) {
        if (!mounted) return;
        setState(() => _log.add(m));
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_logCtl.hasClients) {
            _logCtl.jumpTo(_logCtl.position.maxScrollExtent);
          }
        });
      },
    );
    setState(() => _running = scanner);
    final result = dollar ? await scanner.runDollar() : await scanner.run();
    // Record deals and borderline items so the next scan can skip them.
    final now = DateTime.now();
    final additions = result.results
        .where((r) => r.verdict == Verdict.deal || r.verdict == Verdict.borderline)
        .map((r) => SeenItem(
              id: r.listing.id,
              title: r.listing.title,
              when: now,
              verdict: r.verdict.name,
              landedCost: r.landedCost,
              currentLevel: r.currentLevel,
              url: r.listing.url,
            ))
        .toList();
    if (additions.isNotEmpty) {
      final ids = additions.map((e) => e.id).toSet();
      final merged = [
        ...additions,
        ..._seen.where((e) => !ids.contains(e.id)),
      ];
      await _store.saveSeen(merged);
      _seen = await _store.loadSeen();
    }
    if (!mounted) return;
    setState(() {
      _running = null;
      _result = result;
      _showLog = result.fatalError != null || result.results.isEmpty;
    });
  }

  @override
  Widget build(BuildContext context) {
    final s = _settings;
    final running = _running != null;
    final r = _result;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Vinted Scout'),
        actions: [
          IconButton(
            tooltip: 'Shelf check: photo of a shelf, box or lot',
            icon: const Icon(Icons.photo_camera),
            onPressed: _openShelf,
          ),
          IconButton(
            tooltip: 'Price check a listing (Mojo Comps)',
            icon: const Icon(Icons.price_check),
            onPressed: () => _openComps(),
          ),
          IconButton(
            tooltip: 'History of reported items',
            icon: const Icon(Icons.history),
            onPressed: _openHistory,
          ),
          IconButton(
            tooltip: 'Settings',
            icon: const Icon(Icons.settings),
            onPressed: _openSettings,
          ),
        ],
      ),
      body: s == null
          ? const Center(child: CircularProgressIndicator())
          : Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
                  child: Row(
                    children: [
                      Expanded(
                        child: FilledButton.icon(
                          onPressed: running ? null : () => _scan(),
                          icon: running && !_dollarMode
                              ? const SizedBox(
                                  width: 18,
                                  height: 18,
                                  child: CircularProgressIndicator(strokeWidth: 2))
                              : const Icon(Icons.search),
                          label: Text(running && !_dollarMode ? 'Scanning…' : 'Scan Vinted now'),
                          style: FilledButton.styleFrom(
                              padding: const EdgeInsets.symmetric(vertical: 16)),
                        ),
                      ),
                      if (running) ...[
                        const SizedBox(width: 8),
                        OutlinedButton(
                          onPressed: () => _running?.cancel(),
                          child: const Text('Stop'),
                        ),
                      ],
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 4, 16, 0),
                  child: SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: running ? null : () => _scan(dollar: true),
                      icon: running && _dollarMode
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.attach_money),
                      label: Text(running && _dollarMode
                          ? 'Scanning \$${s.dollarMaxPrice.toStringAsFixed(0)} items…'
                          : '\$${s.dollarMaxPrice.toStringAsFixed(0)} free-ship scan + seller bundles'),
                      style: OutlinedButton.styleFrom(
                          padding: const EdgeInsets.symmetric(vertical: 12)),
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: TextButton.icon(
                      icon: const Icon(Icons.login, size: 18),
                      label: const Text('Sign in to eBay (for comps)'),
                      onPressed: running ? null : _openEbaySignIn,
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Text(
                    _summaryLine(s),
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ),
                const SizedBox(height: 6),
                Expanded(
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(12, 0, 12, 24),
                    children: [
                      if (r != null) ..._resultSection(context, r),
                      if (_log.isNotEmpty) _logPanel(context),
                      if (r == null && _log.isEmpty) _idleHint(context),
                    ],
                  ),
                ),
              ],
            ),
    );
  }

  String _summaryLine(AppSettings s) {
    final on = s.searches.where((e) => e.enabled).map((e) => e.format).join(', ');
    return '$on · ${s.pagesPerSearch} page(s) each · newest first · '
        '${s.includeVeryGood ? 'NWT / NWOT / Very good' : 'NWT / NWOT'} · '
        'up to ${s.maxCandidates} comps · ${s.model}';
  }

  Widget _idleHint(BuildContext context) => Padding(
        padding: const EdgeInsets.all(24),
        child: Text(
          'Tap Scan. The app reads the newest Vinted listings for each format, '
          'has Claude pick the candidates worth comping, pulls the real eBay '
          'Sold Items results for each, and reads the price trend. A deal means '
          'at least \$3 profit after eBay fees, label and packaging, '
          'counting the Vinted price with fee and tax (no Vinted shipping), priced off '
          'the latest sale or two, with at least 3 sales of that edition in 90 days '
          '(6 for cassettes).',
          style: Theme.of(context).textTheme.bodyMedium,
        ),
      );

  List<Widget> _resultSection(BuildContext context, ScanResult r) {
    final deals = r.deals.where((e) => !e.isBundlePick).toList();
    final border = r.borderline.where((e) => !e.isBundlePick).toList();
    final bundle = r.results
        .where((e) =>
            e.isBundlePick &&
            (e.verdict == Verdict.deal || e.verdict == Verdict.borderline))
        .toList();
    final rejected = r.rejected;
    final errors = r.errors;
    final mins = r.finishedAt.difference(r.startedAt).inSeconds;
    return [
      Padding(
        padding: const EdgeInsets.fromLTRB(4, 8, 4, 4),
        child: Text(
          r.fatalError != null
              ? 'Scan stopped: ${r.fatalError}'
              : '${r.listingsRead} listings on ${r.pagesRead} pages · '
                  '${r.results.length} comped · ${mins}s',
          style: Theme.of(context).textTheme.bodySmall,
        ),
      ),
      if (r.log.any((l) => l.contains('wants you signed in')))
        Card(
          color: Theme.of(context).colorScheme.errorContainer,
          child: ListTile(
            leading: const Icon(Icons.login),
            title: const Text('eBay wants you signed in before it shows sold prices.'),
            trailing: FilledButton(
              onPressed: _openEbaySignIn,
              child: const Text('Sign in'),
            ),
          ),
        ),
      if (r.fatalError != null || errors.isNotEmpty)
        Align(
          alignment: Alignment.centerLeft,
          child: FilledButton.tonalIcon(
            icon: const Icon(Icons.share, size: 18),
            label: const Text('Share log'),
            onPressed: () => shareLog(context, 'scan log', _log.join('\n')),
          ),
        ),
      if (deals.isEmpty && border.isEmpty && r.fatalError == null)
        const Card(
          child: ListTile(
            leading: Icon(Icons.check_circle_outline),
            title: Text('No qualifying deals this run.'),
          ),
        ),
      if (deals.isNotEmpty) _header(context, 'Deals (${deals.length})', Colors.green),
      ...deals.map((e) => ResultCard(result: e)),
      if (border.isNotEmpty)
        _header(context, 'Borderline (${border.length})', Colors.orange),
      ...border.map((e) => ResultCard(result: e)),
      ..._bundleSection(context, r, bundle),
      if (rejected.isNotEmpty || errors.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: TextButton.icon(
            onPressed: () => setState(() => _showRejected = !_showRejected),
            icon: Icon(_showRejected ? Icons.expand_less : Icons.expand_more),
            label: Text(
                '${_showRejected ? 'Hide' : 'Show'} comped-and-rejected (${rejected.length})'
                '${errors.isEmpty ? '' : ' and errors (${errors.length})'}'),
          ),
        ),
      if (_showRejected) ...[
        ...rejected.map((e) => ResultCard(result: e, compact: true)),
        ...errors.map((e) => ResultCard(result: e, compact: true)),
      ],
    ];
  }

  /// Bundle picks grouped under the $1 find from the same seller, with the
  /// order's total cost (find + picks, each with fee and tax).
  List<Widget> _bundleSection(
      BuildContext context, ScanResult r, List<CandidateResult> picks) {
    if (picks.isEmpty) return const [];
    final out = <Widget>[
      _header(context, 'Seller bundles (${picks.length} pick${picks.length == 1 ? '' : 's'})',
          Colors.blue),
    ];
    final bySeller = <int?, List<CandidateResult>>{};
    for (final p in picks) {
      bySeller.putIfAbsent(p.sellerId, () => []).add(p);
    }
    for (final entry in bySeller.entries) {
      final find = r.results.firstWhere(
          (e) => !e.isBundlePick && e.sellerId == entry.key,
          orElse: () => entry.value.first);
      final total = entry.value.fold<double>(0, (a, e) => a + e.landedCost) +
          (find.isBundlePick ? 0 : find.landedCost);
      final who = find.detail?.sellerLogin ?? '';
      out.add(Padding(
        padding: const EdgeInsets.fromLTRB(4, 6, 4, 2),
        child: Text(
          'With "${entry.value.first.bundleWith}"'
          '${who.isEmpty ? '' : ' from $who'}: '
          '${entry.value.length + (find.isBundlePick ? 0 : 1)} items, '
          '\$${total.toStringAsFixed(2)} with fees and tax',
          style: Theme.of(context).textTheme.bodyMedium,
        ),
      ));
      out.addAll(entry.value.map((e) => ResultCard(result: e)));
    }
    return out;
  }

  Widget _header(BuildContext context, String text, Color color) => Padding(
        padding: const EdgeInsets.fromLTRB(4, 14, 4, 4),
        child: Text(text,
            style: Theme.of(context)
                .textTheme
                .titleMedium
                ?.copyWith(color: color, fontWeight: FontWeight.bold)),
      );

  Widget _logPanel(BuildContext context) {
    return Card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ListTile(
            dense: true,
            title: const Text('Scan log'),
            trailing: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                IconButton(
                  tooltip: 'Share log',
                  icon: const Icon(Icons.share, size: 18),
                  onPressed: () => shareLog(context, 'scan log', _log.join('\n')),
                ),
                IconButton(
                  tooltip: 'Copy log',
                  icon: const Icon(Icons.copy, size: 18),
                  onPressed: () async {
                    await Clipboard.setData(ClipboardData(text: _log.join('\n')));
                    if (context.mounted) {
                      ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('Log copied')));
                    }
                  },
                ),
                Icon(_showLog ? Icons.expand_less : Icons.expand_more),
              ],
            ),
            onTap: () => setState(() => _showLog = !_showLog),
          ),
          if (_showLog)
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 220),
              child: Scrollbar(
                controller: _logCtl,
                child: ListView.builder(
                  controller: _logCtl,
                  shrinkWrap: true,
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                  itemCount: _log.length,
                  itemBuilder: (_, i) => SelectableText(
                    _log[i],
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}
