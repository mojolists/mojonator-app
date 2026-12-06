import 'dart:async';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_inappwebview/flutter_inappwebview.dart';

class WebFetchException implements Exception {
  final String message;
  WebFetchException(this.message);
  @override
  String toString() => message;
}

/// Loads a page in a hidden real browser engine (WebView2 on Windows,
/// Android System WebView on phones) and returns its visible text. Sites
/// that bot-check plain HTTP clients (eBay) accept this.
class WebFetcher {
  static WebViewEnvironment? _env;

  /// The URL the last [pageText] call ended up on (after redirects).
  String? lastUrl;
  static Future<void>? _envInit;

  /// On Windows, WebView2 must be given a writable user-data folder; the
  /// default is next to the exe, which is read-only under Program Files.
  /// The shared WebView2 environment on Windows (null elsewhere). Visible
  /// web views (e.g. the eBay sign-in screen) must use it too so they share
  /// cookies with the hidden ones.
  static Future<WebViewEnvironment?> environment() => _environment();

  static Future<WebViewEnvironment?> _environment() async {
    if (!Platform.isWindows) return null;
    _envInit ??= () async {
      final base = Platform.environment['LOCALAPPDATA'] ??
          Platform.environment['TEMP'] ??
          Directory.systemTemp.path;
      final dir = Directory('$base\\VintedScout\\webview2');
      try {
        await dir.create(recursive: true);
      } catch (_) {}
      _env = await WebViewEnvironment.create(
        settings: WebViewEnvironmentSettings(userDataFolder: dir.path),
      );
    }();
    await _envInit;
    return _env;
  }

  static bool isChallenge(String text) {
    final t = text.toLowerCase();
    return t.contains('pardon our interruption') ||
        t.contains('checking your browser') ||
        t.contains('verify you are a human') ||
        t.contains('access denied') ||
        t.contains('please verify') ||
        t.contains('reference #') && t.length < 1500;
  }

  /// Loads [url] in the hidden browser, keeps polling [readyJs] (a JS
  /// expression) every 2s until it is truthy, then returns the string result
  /// of [resultJs]. Follows script-driven redirects (e.g. Vinted's
  /// /session-refresh hop) because the same page keeps being polled.
  /// Returns null if [readyJs] never became true.
  Future<String?> evalWhenReady(
    String url, {
    required String readyJs,
    required String resultJs,
    Duration loadTimeout = const Duration(seconds: 30),
    int polls = 15,
  }) async {
    final loaded = Completer<void>();
    String? loadError;
    final env = await _environment();
    final headless = HeadlessInAppWebView(
      webViewEnvironment: env,
      initialUrlRequest: URLRequest(url: WebUri(url)),
      initialSize: const Size(1280, 2400),
      initialSettings: InAppWebViewSettings(
        javaScriptEnabled: true,
        useOnLoadResource: false,
        mediaPlaybackRequiresUserGesture: true,
        transparentBackground: true,
      ),
      onLoadStop: (controller, uri) {
        if (uri != null) lastUrl = uri.toString();
        if (!loaded.isCompleted) loaded.complete();
      },
      onReceivedError: (controller, request, error) {
        if (request.isForMainFrame == true) {
          loadError = error.description;
          if (!loaded.isCompleted) loaded.complete();
        }
      },
    );
    try {
      await headless.run();
      try {
        await loaded.future.timeout(loadTimeout);
      } on TimeoutException {
        throw WebFetchException(
            'Page did not finish loading in ${loadTimeout.inSeconds}s: $url');
      }
      if (loadError != null) {
        throw WebFetchException('Page failed to load: $loadError');
      }
      String lastText = '';
      for (var i = 0; i < polls; i++) {
        final c = headless.webViewController;
        if (c == null) break;
        try {
          final ready = await c.evaluateJavascript(source: '!!($readyJs)');
          if (ready == true || ready.toString() == 'true') {
            final r = await c.evaluateJavascript(source: resultJs);
            return r?.toString();
          }
          final t = await c.evaluateJavascript(
              source: 'document.body ? document.body.innerText.slice(0, 3000) : ""');
          lastText = (t ?? '').toString();
        } catch (_) {
          // Page is mid-navigation (redirect); try again next poll.
        }
        await Future<void>.delayed(const Duration(seconds: 2));
      }
      if (isChallenge(lastText)) {
        throw WebFetchException('Site showed a bot-check page that did not clear.');
      }
      return null;
    } finally {
      try {
        await headless.dispose();
      } catch (_) {}
    }
  }

  /// [readyWhen] — keep polling (up to [settlePolls] x 2s) until the page
  /// text matches it; useful for sites that render results after load.
  Future<String> pageText(
    String url, {
    Duration loadTimeout = const Duration(seconds: 30),
    int settlePolls = 10,
    RegExp? readyWhen,
  }) async {
    final loaded = Completer<void>();
    String? loadError;
    final env = await _environment();
    final headless = HeadlessInAppWebView(
      webViewEnvironment: env,
      initialUrlRequest: URLRequest(url: WebUri(url)),
      initialSize: const Size(1280, 2000),
      initialSettings: InAppWebViewSettings(
        javaScriptEnabled: true,
        useOnLoadResource: false,
        mediaPlaybackRequiresUserGesture: true,
        transparentBackground: true,
      ),
      onLoadStop: (controller, uri) {
        if (uri != null) lastUrl = uri.toString();
        if (!loaded.isCompleted) loaded.complete();
      },
      onReceivedError: (controller, request, error) {
        if (request.isForMainFrame == true) {
          loadError = error.description;
          if (!loaded.isCompleted) loaded.complete();
        }
      },
    );
    try {
      await headless.run();
      try {
        await loaded.future.timeout(loadTimeout);
      } on TimeoutException {
        throw WebFetchException('Page did not finish loading in ${loadTimeout.inSeconds}s: $url');
      }
      if (loadError != null) {
        throw WebFetchException('Page failed to load: $loadError');
      }
      String last = '';
      for (var i = 0; i < settlePolls; i++) {
        final c = headless.webViewController;
        if (c == null) break;
        String text = '';
        try {
          final r = await c.evaluateJavascript(
              source: 'document.body ? document.body.innerText : ""');
          text = (r ?? '').toString();
        } catch (_) {
          // Page is mid-navigation (e.g. Vinted's session-refresh hop).
        }
        if (text.trim().isNotEmpty && !isChallenge(text)) {
          if (readyWhen == null || readyWhen.hasMatch(text)) return text;
        }
        last = text;
        // Nudge lazy rendering.
        try {
          await c.evaluateJavascript(source: 'window.scrollTo(0, 1200)');
        } catch (_) {}
        // Challenge pages usually resolve themselves after a moment.
        await Future<void>.delayed(const Duration(seconds: 2));
      }
      if (isChallenge(last)) {
        throw WebFetchException('Site showed a bot-check page that did not clear.');
      }
      return last;
    } finally {
      try {
        await headless.dispose();
      } catch (_) {}
    }
  }
}
