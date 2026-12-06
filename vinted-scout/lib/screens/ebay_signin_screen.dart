import 'package:flutter/material.dart';
import 'package:flutter_inappwebview/flutter_inappwebview.dart';

import '../web_fetcher.dart';

/// A visible eBay page where the user signs in to their own eBay account.
/// The session cookie lands in the same web view store the hidden comp
/// lookups use, so eBay stops sending those to its sign-in page.
class EbaySignInScreen extends StatefulWidget {
  const EbaySignInScreen({super.key});

  static const startUrl = 'https://signin.ebay.com/ws/eBayISAPI.dll?SignIn'
      '&ru=https%3A%2F%2Fwww.ebay.com%2F';

  @override
  State<EbaySignInScreen> createState() => _EbaySignInScreenState();
}

class _EbaySignInScreenState extends State<EbaySignInScreen> {
  WebViewEnvironment? _env;
  bool _ready = false;
  bool _signedIn = false;
  double _progress = 0;

  @override
  void initState() {
    super.initState();
    WebFetcher.environment().then((e) {
      if (!mounted) return;
      setState(() {
        _env = e;
        _ready = true;
      });
    });
  }

  void _onUrl(WebUri? uri) {
    final u = uri?.toString() ?? '';
    final onEbay = u.contains('ebay.com') && !u.contains('signin.ebay.');
    if (onEbay && !_signedIn) {
      setState(() => _signedIn = true);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Sign in to eBay'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(_signedIn),
            child: Text(_signedIn ? 'Done' : 'Close'),
          ),
        ],
        bottom: _progress < 1
            ? PreferredSize(
                preferredSize: const Size.fromHeight(3),
                child: LinearProgressIndicator(value: _progress, minHeight: 3),
              )
            : null,
      ),
      body: Column(
        children: [
          if (_signedIn)
            MaterialBanner(
              content: const Text(
                  'Signed in. Tap Done; comps will use this eBay session.'),
              actions: [
                TextButton(
                  onPressed: () => Navigator.of(context).pop(true),
                  child: const Text('Done'),
                ),
              ],
            ),
          Expanded(
            child: !_ready
                ? const Center(child: CircularProgressIndicator())
                : InAppWebView(
                    webViewEnvironment: _env,
                    initialUrlRequest:
                        URLRequest(url: WebUri(EbaySignInScreen.startUrl)),
                    initialSettings: InAppWebViewSettings(
                      javaScriptEnabled: true,
                      thirdPartyCookiesEnabled: true,
                    ),
                    onProgressChanged: (c, p) =>
                        setState(() => _progress = p / 100),
                    onLoadStop: (c, uri) => _onUrl(uri),
                    onUpdateVisitedHistory: (c, uri, _) => _onUrl(uri),
                  ),
          ),
        ],
      ),
    );
  }
}
