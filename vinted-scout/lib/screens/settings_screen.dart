import 'package:flutter/material.dart';

import '../settings.dart';
import 'ebay_signin_screen.dart';

class SettingsScreen extends StatefulWidget {
  final AppSettings settings;
  final SettingsStore store;
  const SettingsScreen({super.key, required this.settings, required this.store});

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  late final TextEditingController _key;
  late final TextEditingController _model;
  late final TextEditingController _pages;
  late final TextEditingController _max;
  late final TextEditingController _ship;
  late final TextEditingController _minPrice;
  late final TextEditingController _target;
  late final TextEditingController _rules;
  late final TextEditingController _dollarMax;
  late final TextEditingController _dollarSells;
  late final TextEditingController _bundlePicks;
  late final TextEditingController _newFormat;
  late final TextEditingController _newTerm;
  late List<SearchSpec> _searches;
  late bool _veryGood;
  late bool _skipSeen;
  bool _showKey = false;

  @override
  void initState() {
    super.initState();
    final s = widget.settings;
    _key = TextEditingController(text: s.apiKey);
    _model = TextEditingController(text: s.model);
    _pages = TextEditingController(text: '${s.pagesPerSearch}');
    _max = TextEditingController(text: '${s.maxCandidates}');
    _ship = TextEditingController(text: s.shippingAssumption.toStringAsFixed(2));
    _minPrice = TextEditingController(text: s.minVintedPrice.toStringAsFixed(2));
    _target = TextEditingController(text: s.targetProfit.toStringAsFixed(2));
    _rules = TextEditingController(text: s.extraRules);
    _dollarMax = TextEditingController(text: s.dollarMaxPrice.toStringAsFixed(2));
    _dollarSells = TextEditingController(text: s.dollarSellsFor.toStringAsFixed(2));
    _bundlePicks = TextEditingController(text: '${s.bundlePicks}');
    _newFormat = TextEditingController();
    _newTerm = TextEditingController();
    _searches = List.of(s.searches);
    _veryGood = s.includeVeryGood;
    _skipSeen = s.skipSeen;
  }

  @override
  void dispose() {
    for (final c in [_key, _model, _pages, _max, _ship, _minPrice, _target, _rules, _newFormat, _newTerm, _dollarMax, _dollarSells, _bundlePicks]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _save() async {
    final s = widget.settings;
    s.apiKey = _key.text.trim();
    s.model = _model.text.trim().isEmpty ? 'claude-sonnet-5-5' : _model.text.trim();
    s.pagesPerSearch = (int.tryParse(_pages.text) ?? 2).clamp(1, 5);
    s.maxCandidates = (int.tryParse(_max.text) ?? 8).clamp(1, 20);
    s.shippingAssumption = (double.tryParse(_ship.text) ?? 5.0).clamp(0, 50);
    s.minVintedPrice = (double.tryParse(_minPrice.text) ?? 0.0).clamp(0, 500);
    s.targetProfit = (double.tryParse(_target.text) ?? 3.0).clamp(0, 500);
    s.includeVeryGood = _veryGood;
    s.skipSeen = _skipSeen;
    s.extraRules = _rules.text;
    s.dollarMaxPrice = (double.tryParse(_dollarMax.text) ?? 1.0).clamp(0.5, 20);
    s.dollarSellsFor = (double.tryParse(_dollarSells.text) ?? 3.0).clamp(0, 500);
    s.bundlePicks = (int.tryParse(_bundlePicks.text) ?? 5).clamp(0, 15);
    s.searches = _searches;
    await widget.store.save(s);
    if (mounted) Navigator.of(context).pop(true);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Settings'),
        actions: [
          TextButton(onPressed: _save, child: const Text('Save')),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          OutlinedButton.icon(
            icon: const Icon(Icons.login),
            label: const Text('Sign in to eBay'),
            onPressed: () async {
              final ok = await Navigator.of(context).push<bool>(
                  MaterialPageRoute(builder: (_) => const EbaySignInScreen()));
              if (ok == true && context.mounted) {
                ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
                    content: Text('eBay sign-in saved for comps.')));
              }
            },
          ),
          Text(
            'If comps say eBay asked to sign in, sign in here once with any eBay account.',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 20),
          Text('Claude', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          TextField(
            controller: _key,
            obscureText: !_showKey,
            decoration: InputDecoration(
              labelText: 'Anthropic API key',
              helperText: 'Stored on this device only (secure storage). Needed for candidate picking and comp reading.',
              border: const OutlineInputBorder(),
              suffixIcon: IconButton(
                icon: Icon(_showKey ? Icons.visibility_off : Icons.visibility),
                onPressed: () => setState(() => _showKey = !_showKey),
              ),
            ),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _model,
            decoration: const InputDecoration(
              labelText: 'Model',
              helperText: 'e.g. claude-sonnet-5-5 (cheaper) or claude-opus-5-5 (sharper)',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 24),
          Text('Vinted searches', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 4),
          Text('Each search is read newest-first for the number of pages below.',
              style: Theme.of(context).textTheme.bodySmall),
          ..._searches.asMap().entries.map((e) => SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(e.value.format),
                subtitle: Text('search: "${e.value.term}"'),
                value: e.value.enabled,
                onChanged: (v) => setState(
                    () => _searches[e.key] = e.value.copyWith(enabled: v)),
                secondary: IconButton(
                  icon: const Icon(Icons.delete_outline),
                  onPressed: () => setState(() => _searches.removeAt(e.key)),
                ),
              )),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _newFormat,
                  decoration: const InputDecoration(
                      labelText: 'Label', hintText: 'e.g. 4K'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _newTerm,
                  decoration: const InputDecoration(
                      labelText: 'Vinted search text', hintText: 'e.g. 4k steelbook'),
                ),
              ),
              IconButton(
                icon: const Icon(Icons.add_circle_outline),
                onPressed: () {
                  final f = _newFormat.text.trim();
                  final t = _newTerm.text.trim();
                  if (t.isEmpty) return;
                  setState(() {
                    _searches.add(SearchSpec(f.isEmpty ? t : f, t));
                    _newFormat.clear();
                    _newTerm.clear();
                  });
                },
              ),
            ],
          ),
          TextButton(
            onPressed: () =>
                setState(() => _searches = AppSettings.defaultSearches()),
            child: const Text('Reset to Blu-ray / CD / Cassette'),
          ),
          const SizedBox(height: 16),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _pages,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                      labelText: 'Pages per search', border: OutlineInputBorder()),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: TextField(
                  controller: _max,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                      labelText: 'Max candidates to comp',
                      border: OutlineInputBorder()),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Include "Very good" (used) listings'),
            subtitle: const Text('Off = New with tags / New without tags only'),
            value: _veryGood,
            onChanged: (v) => setState(() => _veryGood = v),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Skip items already reported'),
            subtitle: const Text('Uses the History list; clear it there to re-check everything'),
            value: _skipSeen,
            onChanged: (v) => setState(() => _skipSeen = v),
          ),
          const SizedBox(height: 16),
          Text('Money rules', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _target,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  decoration: const InputDecoration(
                      labelText: 'Profit needed (\$)',
                      helperText: 'After eBay fees, label, packaging',
                      border: OutlineInputBorder()),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: TextField(
                  controller: _minPrice,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  decoration: const InputDecoration(
                      labelText: 'Skip Vinted under (\$)',
                      helperText: '0 = comp items at any price',
                      border: OutlineInputBorder()),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            'Deal test: Vinted price with fee + 8.25% tax (no Vinted shipping) vs the newest same-edition eBay sold comps '
            'including their shipping, after 13.6% + \$0.40 fees, \$4.39 label and \$1 packaging. Priced off the latest sale or two; '
            'needs 3 same-edition sales in 90 days (6 for cassettes).',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 20),
          Text('\$1 free-ship scan', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _dollarMax,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  decoration: const InputDecoration(
                      labelText: 'Vinted price up to (\$)',
                      helperText: 'Seller price, before fee',
                      border: OutlineInputBorder()),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: TextField(
                  controller: _dollarSells,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  decoration: const InputDecoration(
                      labelText: 'eBay sells for at least (\$)',
                      helperText: 'Sold price before shipping',
                      border: OutlineInputBorder()),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _bundlePicks,
            keyboardType: TextInputType.number,
            decoration: const InputDecoration(
                labelText: 'Bundle picks to comp per seller',
                helperText: '0 = skip the seller check',
                border: OutlineInputBorder()),
          ),
          const SizedBox(height: 8),
          Text(
            'Cassettes, CDs and Blu-rays at or under that price, any condition from New to Good, free shipping only. '
            'A free-shipping eBay sale counts as its price minus the \$4.39 label. Same sales-count rule as above. '
            'For each find, the seller\'s other items are read and the best bundle picks comped: '
            'cheap picks against this bar, pricier ones against your profit bar.',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 20),
          TextField(
            controller: _rules,
            maxLines: 5,
            decoration: const InputDecoration(
              labelText: 'Extra rules for Claude (optional)',
              hintText: 'e.g. "Always comp Criterion even under \$8" or "Skip anime"',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 24),
          FilledButton(onPressed: _save, child: const Text('Save')),
        ],
      ),
    );
  }
}
