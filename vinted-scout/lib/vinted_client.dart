import 'dart:convert';

import 'models.dart';
import 'net.dart';
import 'web_fetcher.dart';

class VintedException implements Exception {
  final String message;
  VintedException(this.message);
  @override
  String toString() => message;
}

/// Reads the public Vinted catalog (Vinted's old JSON catalog endpoint
/// returns 404 now). Each listing card carries an overlay link labelled
/// "Title, condition: Very good, 2.00 $, 2.80 $" — that is all we need.
///
/// Since early Dec 2026 Vinted sends a visitor without a session cookie to
/// /session-refresh, a script page that sets the cookie and bounces back.
/// A plain HTTP client never gets past it, so when the plain fetch lands
/// there (or shows no listings) the catalog is loaded in the hidden real
/// browser (Android System WebView / WebView2) and the cards are read from
/// the rendered page. Once that happens, the rest of the scan stays on the
/// browser path.
class VintedClient {
  static const host = 'https://www.vinted.com';
  final BrowserSession session;
  WebFetcher? _web;
  bool _useBrowser = false;

  VintedClient(this.session, [this._web]);

  WebFetcher get web => _web ??= WebFetcher();

  /// True when the plain fetch ended on Vinted's session-refresh hop.
  static bool isSessionRefresh(HttpResult r) =>
      r.finalUri.path.contains('session-refresh') ||
      r.body.contains('<title>Session refresh');

  // Vinted status_ids: 6 = New with tags, 1 = New without tags, 2 = Very good,
  // 3 = Good, 4 = Satisfactory.
  static List<int> statusIds({required bool includeVeryGood}) =>
      includeVeryGood ? const [6, 1, 2] : const [6, 1];

  /// The $1 scan also takes "Good" (3): most $1 discs are used.
  static const dollarStatusIds = [6, 1, 2, 3];

  static Uri catalogUri({
    required String term,
    required int page,
    required bool includeVeryGood,
    List<int>? statuses,
    double? priceTo,
  }) {
    final qp = <String, List<String>>{
      'search_text': [term],
      'order': ['newest_first'],
      'status_ids[]': (statuses ?? statusIds(includeVeryGood: includeVeryGood))
          .map((e) => '$e')
          .toList(),
      if (priceTo != null) 'price_to': [_priceParam(priceTo)],
      if (page > 1) 'page': ['$page'],
    };
    return Uri.parse('$host/catalog').replace(queryParameters: qp);
  }

  static String _priceParam(double v) =>
      v == v.roundToDouble() ? v.toStringAsFixed(0) : v.toStringAsFixed(2);

  static final _overlay = RegExp(
      r'<a href="(/items/(\d+)[^"]*?)\?referrer=catalog"[^>]*?title="([^"]*)"');
  static final _thumb = RegExp(
      r'<img src="([^"]+)"[^>]*?data-testid="product-item-id-(\d+)--image--img"');
  static final _titleParts = RegExp(
      r'^(.*),\s*condition:\s*([^,]+),\s*([\d.,]+)\s*\$,\s*([\d.,]+)\s*\$\s*$',
      caseSensitive: false);
  static final _itemPath = RegExp(r'(/items/(\d+)[^?#"]*)');

  /// One page of search results.
  Future<List<VintedListing>> searchPage({
    required String term,
    required String formatLabel,
    required int page,
    required bool includeVeryGood,
    List<int>? statuses,
    double? priceTo,
  }) async {
    final uri = catalogUri(
        term: term,
        page: page,
        includeVeryGood: includeVeryGood,
        statuses: statuses,
        priceTo: priceTo);
    if (!_useBrowser) {
      try {
        final r = await session.get(uri);
        if (r.ok && !isSessionRefresh(r)) {
          final items =
              parseCatalogHtml(r.body, term: term, formatLabel: formatLabel);
          if (items.isNotEmpty) return items;
          if (!r.body.contains('product-item-id-') && looksEmpty(r.body)) {
            return items;
          }
        }
      } catch (_) {
        // Fall through to the browser path.
      }
      _useBrowser = true;
    }
    return _browserSearch(uri, term: term, formatLabel: formatLabel, page: page);
  }

  static bool looksEmpty(String text) =>
      RegExp(r'no results|\b0 results', caseSensitive: false).hasMatch(text);

  static const _cardsJs = r'''
JSON.stringify(Array.from(document.querySelectorAll('a[href*="/items/"][href*="referrer=catalog"]')).map(function (a) {
  var box = a.parentElement;
  var img = box ? box.querySelector('img') : null;
  return {
    href: a.getAttribute('href') || '',
    label: a.getAttribute('title') || a.getAttribute('aria-label') || (img ? (img.getAttribute('alt') || '') : ''),
    img: img ? (img.currentSrc || img.getAttribute('src') || '') : ''
  };
}))''';

  static const _cardsReadyJs = r'''
document.querySelector('a[href*="/items/"][href*="referrer=catalog"]') ||
  (location.pathname.indexOf('/catalog') === 0 && document.body &&
   /no results|\b0 results/i.test(document.body.innerText || ''))''';

  Future<List<VintedListing>> _browserSearch(
    Uri uri, {
    required String term,
    required String formatLabel,
    required int page,
  }) async {
    String? json;
    try {
      json = await web.evalWhenReady(uri.toString(),
          readyJs: _cardsReadyJs, resultJs: _cardsJs);
    } on WebFetchException catch (e) {
      throw VintedException('Vinted page failed for "$term" page $page: $e');
    }
    if (json == null) {
      throw VintedException(
          'Vinted showed no listings for "$term" page $page (bot check or layout change). Wait a few minutes and try again.');
    }
    final cards = <Map<String, String>>[];
    try {
      final decoded = jsonDecode(json);
      for (final c in (decoded as List)) {
        if (c is Map) {
          cards.add({
            'href': '${c['href'] ?? ''}',
            'label': '${c['label'] ?? ''}',
            'img': '${c['img'] ?? ''}',
          });
        }
      }
    } catch (_) {
      throw VintedException(
          'Could not read the Vinted page for "$term" page $page.');
    }
    return parseCards(cards, term: term, formatLabel: formatLabel);
  }

  /// Cards read from the rendered page: href, label (the "Title, condition:
  /// X, price $, incl $" text) and thumbnail.
  static List<VintedListing> parseCards(
    List<Map<String, String>> cards, {
    required String term,
    required String formatLabel,
  }) {
    final out = <VintedListing>[];
    final seen = <int>{};
    for (final c in cards) {
      final m = _itemPath.firstMatch(c['href'] ?? '');
      if (m == null) continue;
      final id = int.tryParse(m.group(2)!);
      if (id == null || !seen.add(id)) continue;
      final img = c['img'] ?? '';
      final l = _fromLabel(
        id: id,
        path: m.group(1)!,
        raw: _decode(c['label'] ?? ''),
        photo: img.isEmpty ? null : img,
        term: term,
        formatLabel: formatLabel,
      );
      if (l != null) out.add(l);
    }
    return out;
  }

  /// Cards read from the server-rendered HTML (plain HTTP path).
  static List<VintedListing> parseCatalogHtml(
    String html, {
    required String term,
    required String formatLabel,
  }) {
    final thumbs = <int, String>{};
    for (final m in _thumb.allMatches(html)) {
      final id = int.tryParse(m.group(2)!);
      if (id != null) thumbs[id] = _decode(m.group(1)!);
    }
    final out = <VintedListing>[];
    final seen = <int>{};
    for (final m in _overlay.allMatches(html)) {
      final id = int.tryParse(m.group(2)!);
      if (id == null || !seen.add(id)) continue;
      final l = _fromLabel(
        id: id,
        path: m.group(1)!,
        raw: _decode(m.group(3)!),
        photo: thumbs[id],
        term: term,
        formatLabel: formatLabel,
      );
      if (l != null) out.add(l);
    }
    return out;
  }

  static VintedListing? _fromLabel({
    required int id,
    required String path,
    required String raw,
    required String? photo,
    required String term,
    required String formatLabel,
  }) {
    final p = _titleParts.firstMatch(raw);
    String title;
    String condition;
    double? price;
    double? incl;
    if (p != null) {
      title = p.group(1)!.trim();
      condition = p.group(2)!.trim();
      price = _money(p.group(3)!);
      incl = _money(p.group(4)!);
    } else {
      // Fallback (member pages and newer cards): "Title, brand: X,
      // condition: Very good, $1.00, $1.75 includes Vinted fee". Take the
      // last two dollar amounts, written "$1.00" or "1.00 $".
      final amounts = _amount.allMatches(raw).toList();
      if (amounts.length < 2) return null;
      String amt(RegExpMatch m) => m.group(1) ?? m.group(2)!;
      price = _money(amt(amounts[amounts.length - 2]));
      incl = _money(amt(amounts.last));
      final c = RegExp(r'condition:\s*([^,]+)', caseSensitive: false)
          .firstMatch(raw);
      condition = c?.group(1)?.trim() ?? '';
      title = titleFromLabel(raw);
    }
    if (price == null || incl == null) return null;
    return VintedListing(
      id: id,
      title: title,
      condition: condition,
      price: price,
      inclPrice: incl,
      url: '$host$path',
      photoUrl: photo,
      format: formatLabel,
      searchTerm: term,
    );
  }

  static final _amount =
      RegExp(r'\$\s*(\d[\d.,]*)|(\d[\d.,]*)\s*\$');

  /// The title part of a card label: everything before the first
  /// ", brand:", ", size:" or ", condition:" segment.
  static String titleFromLabel(String raw) {
    final m = RegExp(r',\s*(brand|size|condition):', caseSensitive: false)
        .firstMatch(raw);
    return (m != null && m.start > 0 ? raw.substring(0, m.start) : raw).trim();
  }

  // ------------------------------------------------------- member pages

  static Uri memberUri(int sellerId) => Uri.parse('$host/member/$sellerId');

  /// Scrolls the member page until the item count stops growing (or hits
  /// [cap]), then reports ready. State lives in window.__vsScroll.
  static String memberReadyJs(int cap) => '''
(function () {
  var n = document.querySelectorAll('a[href*="/items/"]').length;
  window.scrollTo(0, document.body ? document.body.scrollHeight : 0);
  var w = window.__vsScroll || (window.__vsScroll = {last: -1, same: 0, polls: 0});
  w.polls++;
  if (n === w.last) { w.same++; } else { w.same = 0; w.last = n; }
  if (n >= $cap) return true;
  if (n > 0 && w.same >= 3) return true;
  return w.polls >= 6 && !!document.body && /no items|hasn.t listed/i.test(document.body.innerText || '');
})()''';

  static const _memberCardsJs = '''
JSON.stringify(Array.from(document.querySelectorAll('a[href*="/items/"]')).map(function (a) {
  var box = a.parentElement;
  var img = box ? box.querySelector('img') : null;
  return {
    href: a.getAttribute('href') || '',
    label: a.getAttribute('title') || a.getAttribute('aria-label') || (img ? (img.getAttribute('alt') || '') : ''),
    img: img ? (img.currentSrc || img.getAttribute('src') || '') : ''
  };
}))''';

  /// The seller's other listings, read from their public member page in the
  /// hidden browser. Up to [cap] cards.
  Future<List<VintedListing>> memberItems(int sellerId, {int cap = 240}) async {
    String? json;
    try {
      json = await web.evalWhenReady(memberUri(sellerId).toString(),
          readyJs: memberReadyJs(cap), resultJs: _memberCardsJs, polls: 30);
    } on WebFetchException catch (e) {
      throw VintedException('Seller page failed: $e');
    }
    if (json == null) return const [];
    final cards = <Map<String, String>>[];
    try {
      for (final c in (jsonDecode(json) as List)) {
        if (c is Map) {
          cards.add({
            'href': '${c['href'] ?? ''}',
            'label': '${c['label'] ?? ''}',
            'img': '${c['img'] ?? ''}',
          });
        }
      }
    } catch (_) {
      throw VintedException('Could not read the seller page.');
    }
    return parseCards(cards, term: 'seller', formatLabel: 'Other')
        .take(cap)
        .toList();
  }

  static final _metaDesc =
      RegExp(r'<meta name="description" content="([^"]*)"');
  static final _feedback = RegExp(r'feedback_count\\*"\s*:\s*(\d+)');
  static final _sellerName = RegExp(r'\\*"name\\*"\s*:\s*\\*"([^"\\]+)');

  static const _itemReadyJs = r'''
document.querySelector('[data-testid="item-shipping-banner"]') ||
  (document.body && /Shop and sell safely/.test(document.body.innerText || ''))''';

  /// Item details for a candidate, scraped from the item page.
  Future<VintedItemDetail?> itemDetail(String itemUrl) async {
    String? html;
    if (!_useBrowser) {
      try {
        final r = await session.get(Uri.parse(itemUrl));
        if (r.ok && !isSessionRefresh(r)) html = r.body;
      } catch (_) {}
    }
    if (html == null) {
      try {
        html = await web.evalWhenReady(itemUrl,
            readyJs: _itemReadyJs,
            resultJs: 'document.documentElement.outerHTML',
            polls: 8);
      } catch (_) {}
    }
    if (html == null) return null;
    return parseItemHtml(html);
  }

  static VintedItemDetail parseItemHtml(String html) {
    final desc = _decode(_metaDesc.firstMatch(html)?.group(1) ?? '');

    // Seller block: the seller_badges_info JSON holds feedback_count + name.
    var login = '';
    var fb = 0;
    final badgeIdx = html.indexOf('seller_badges_info');
    final slice = badgeIdx >= 0
        ? html.substring(badgeIdx, (badgeIdx + 4000).clamp(0, html.length))
        : html;
    final f = _feedback.firstMatch(slice) ?? _feedback.firstMatch(html);
    if (f != null) fb = int.tryParse(f.group(1)!) ?? 0;
    final n = _sellerName.firstMatch(slice);
    if (n != null) login = n.group(1)!;

    // Seller id: the profile link next to the seller name ("/member/123").
    final sid = RegExp(r'href="/member/(\d+)"').firstMatch(html);
    final sellerId = sid == null ? null : int.tryParse(sid.group(1)!);

    // Shipping banner: "Free shipping" or "Shipping from $X.XX".
    bool? free;
    String? note;
    final b = html.indexOf('data-testid="item-shipping-banner"');
    if (b >= 0) {
      final text =
          htmlToText(html.substring(b, (b + 3000).clamp(0, html.length)));
      if (text.contains('Free shipping')) {
        free = true;
      } else {
        final m = RegExp(r'from \$([\d.]+)').firstMatch(text);
        if (m != null) {
          note = 'Shipping from \$${m.group(1)}';
          free = m.group(1) == '0.00' ? null : false;
        }
      }
    }
    if (free == null) {
      // Layout without the banner test id: a plain "Free shipping" heading.
      if (RegExp(r'>\s*Free shipping\s*<').hasMatch(html)) {
        free = true;
      } else {
        final m = RegExp(r'>\s*Shipping from\s*\$([\d.]+)').firstMatch(html);
        if (m != null && m.group(1) != '0.00') {
          free = false;
          note ??= 'Shipping from \$${m.group(1)}';
        }
      }
    }
    return VintedItemDetail(
      description: desc,
      sellerLogin: login,
      sellerId: sellerId,
      sellerFeedbackCount: fb,
      freeShipping: free,
      shippingNote: note,
    );
  }

  static double? _money(String s) =>
      double.tryParse(s.replaceAll(',', '').trim());

  static String _decode(String s) => s
      .replaceAll('&amp;', '&')
      .replaceAll('&quot;', '"')
      .replaceAll('&#39;', "'")
      .replaceAll('&#x27;', "'")
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>');
}
