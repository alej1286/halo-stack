import 'package:material_ui/material_ui.dart';
import 'package:webview_flutter/webview_flutter.dart';

/// Al abrirlo en el navegador, Halo Stack pasaba al fondo y a los pocos segundos dejaban de salir las imagenes de la
/// camara: el simulador se quedaba parado. Dentro de la app, la camara sigue con la app a la vista.
Future<void> abrirEmulador(BuildContext context, String url) =>
    Navigator.of(context).push<void>(MaterialPageRoute(builder: (_) => EmuladorPantalla(url)));

class EmuladorPantalla extends StatefulWidget {
  final String url;
  const EmuladorPantalla(this.url, {super.key});

  @override
  State<EmuladorPantalla> createState() => _EmuladorPantallaState();
}

class _EmuladorPantallaState extends State<EmuladorPantalla> {
  late final WebViewController _web;
  bool _cargando = true;
  String _error = '';

  @override
  void initState() {
    super.initState();
    _web = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setBackgroundColor(const Color(0xFF0F1218))
      ..setNavigationDelegate(NavigationDelegate(
        onPageFinished: (_) {
          if (mounted) setState(() => _cargando = false);
        },
        onWebResourceError: (e) {
          if (mounted && (e.isForMainFrame ?? true)) {
            setState(() {
              _cargando = false;
              _error = 'No pude abrir el simulador: ${e.description}';
            });
          }
        },
      ));
    _abrir();
  }

  void _abrir() {
    _cargando = true;
    _error = '';
    _web.loadRequest(Uri.parse(widget.url));
  }

  @override
  void dispose() {
    _web.loadRequest(Uri.parse('about:blank')); // corta su conexion y su sonido al salir
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Simulador de los lentes'), actions: [
          IconButton(tooltip: 'Recargar', icon: const Icon(Icons.refresh), onPressed: () => setState(_abrir)),
        ]),
        body: SafeArea(
          child: Stack(children: [
            if (_error.isEmpty)
              WebViewWidget(controller: _web)
            else
              Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_error, textAlign: TextAlign.center))),
            if (_cargando) const LinearProgressIndicator(),
          ]),
        ),
      );
}
