import 'package:flutter/material.dart';
import 'package:share_plus/share_plus.dart';

const appVersion = '1.2.3';

/// Opens the phone's share sheet with a log or error text, so it can be
/// sent straight to Claude (or anywhere else) in one tap.
Future<void> shareLog(BuildContext context, String what, String text) async {
  final body = 'Vinted Scout $appVersion $what (${DateTime.now()})\n\n$text';
  try {
    await SharePlus.instance.share(
        ShareParams(text: body, subject: 'Vinted Scout $what'));
  } catch (e) {
    if (context.mounted) {
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('Could not open sharing: $e')));
    }
  }
}

/// A red error box with a Share button under the text.
class ErrorCard extends StatelessWidget {
  final String text;
  final String what;
  const ErrorCard(this.text, {super.key, this.what = 'error'});

  @override
  Widget build(BuildContext context) => Card(
        color: Theme.of(context).colorScheme.errorContainer,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SelectableText(text),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  icon: const Icon(Icons.share, size: 18),
                  label: const Text('Share error'),
                  onPressed: () => shareLog(context, what, text),
                ),
              ),
            ],
          ),
        ),
      );
}
