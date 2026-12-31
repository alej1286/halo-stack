import 'package:flutter/widgets.dart';
import 'package:url_launcher/url_launcher.dart';

Future<void> abrirEmulador(BuildContext context, String url) =>
    launchUrl(Uri.parse(url), webOnlyWindowName: 'halo-emulador').then((_) {});
