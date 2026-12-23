import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

import '../main.dart';
import '../servicios/huella.dart';

/// Consulta asistida: la página (por ejemplo la de la corte) se abre aquí, en tu celular. Halo llena tus datos y
/// pulsa consultar; si sale la verificación de «no soy un robot», la haces tú. Luego Halo lee el resultado.
/// Devuelve la pregunta para el chat (con el texto del resultado), o null si se canceló.
Future<String?> abrirConsultaAsistida(BuildContext context, Servicios s, String receta) async {
  final c = s.conexion;
  void aviso(String t) {
    if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  Map<String, dynamic> d;
  try {
    // con tu autorizacion, Halo usa tus datos en consultas sin pedirte la huella cada vez
    d = Map<String, dynamic>.from(await c.post('/consultas/$receta/datos', {}) as Map);
  } catch (e) {
    if (!'$e'.contains('huella')) {
      aviso('$e');
      return null;
    }
    // la pediste: con tu huella
    final h = await Huella.estado();
    if (h['guardada'] != true) {
      aviso('Activa la huella en Memoria > Bóveda > Seguridad.');
      return null;
    }
    try {
      final reto = '${(await c.post('/boveda/reto', {}))['reto']}';
      final firma = await Huella.firmar('consulta|$reto', 'Pon tu huella para que Halo llene la consulta');
      d = Map<String, dynamic>.from(await c.post('/consultas/$receta/datos', {'reto': reto, 'firma': firma}) as Map);
    } catch (e2) {
      aviso(Huella.error(e2));
      return null;
    }
  }
  final valores = Map<String, dynamic>.from(d['valores'] as Map);
  final candidatos = ((d['candidatos'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
  if (!context.mounted) return null;
  if ((valores['a_number'] == null || '${valores['a_number']}'.isEmpty) && candidatos.isNotEmpty) {
    final elegido = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (ctx) => SimpleDialog(
        title: const Text('¿Cuál es tu A-Number?'),
        children: [
          const Padding(
            padding: EdgeInsets.symmetric(horizontal: 24),
            child: Text('En tu bóveda hay más de uno (puede ser el de tu familia). Elige el tuyo; se recuerda.'),
          ),
          for (final x in candidatos)
            SimpleDialogOption(
              onPressed: () => Navigator.pop(ctx, x),
              child: Text('${x['valor']}'.replaceAllMapped(RegExp(r'^(\d{3})(\d{3})(\d{3})$'), (m) => '${m[1]}-${m[2]}-${m[3]}')),
            ),
        ],
      ),
    );
    if (elegido == null) return null;
    valores['a_number'] = elegido['valor'];
    unawaited(c.put('/consultas/ajustes', {'a_number_id': elegido['id']}));
  }
  if ('${valores['nacionalidad'] ?? ''}'.isEmpty && context.mounted) {
    final ctl = TextEditingController();
    final nac = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Tu nacionalidad'),
        content: TextField(
          controller: ctl,
          textCapitalization: TextCapitalization.characters,
          decoration: const InputDecoration(helperText: 'Como sale en la página, por ejemplo CUBA. Se recuerda.'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim().toUpperCase()), child: const Text('Seguir')),
        ],
      ),
    );
    if (nac == null || nac.isEmpty) return null;
    valores['nacionalidad'] = nac;
    unawaited(c.put('/consultas/ajustes', {'nacionalidad': nac}));
  }
  if (!context.mounted) return null;
  final texto = await Navigator.of(context).push<String>(MaterialPageRoute(
      builder: (_) => _ConsultaPantalla(
          url: '${d['url']}',
          llenar: '${d['llenar']}',
          consultar: '${d['consultar']}',
          listoSi: '${d['listo_si'] ?? ''}',
          valores: valores)));
  if (texto == null || texto.trim().isEmpty) return null;
  try {
    // la PC arma la pregunta: solo lo que importa de la pagina y como entenderlo
    return '${(await c.post('/consultas/$receta/pregunta', {'texto': texto}))['pregunta']}';
  } catch (_) {
    return '${d['pregunta']}${texto.trim()}';
  }
}

class _ConsultaPantalla extends StatefulWidget {
  final String url, llenar, consultar, listoSi;
  final Map<String, dynamic> valores;
  const _ConsultaPantalla(
      {required this.url, required this.llenar, required this.consultar, required this.listoSi, required this.valores});

  @override
  State<_ConsultaPantalla> createState() => _ConsultaPantallaState();
}

class _ConsultaPantallaState extends State<_ConsultaPantalla> {
  late final WebViewController _web;
  String _estado = 'Abriendo la página…';
  bool _lleno = false;

  @override
  void initState() {
    super.initState();
    _web = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..addJavaScriptChannel('HaloCanal', onMessageReceived: (m) => _mensaje(m.message))
      ..setNavigationDelegate(NavigationDelegate(onPageFinished: (_) {
        if (!_lleno) Future<void>.delayed(const Duration(milliseconds: 1500), _llenar);
      }))
      ..loadRequest(Uri.parse(widget.url));
  }

  String _envolver(String cuerpo, String etiqueta) => '(async () => { try { const __r = await (async () => {'
      '${cuerpo.replaceAll('VALORES', jsonEncode(widget.valores))}'
      '})(); HaloCanal.postMessage("$etiqueta|" + __r); } catch (e) { HaloCanal.postMessage("$etiqueta|error " + e); } })();';

  Future<void> _llenar() async {
    _lleno = true;
    setState(() => _estado = 'Halo está llenando tus datos…');
    await _web.runJavaScript(_envolver(widget.llenar, 'llenar'));
  }

  void _mensaje(String m) {
    final partes = m.split('|');
    final que = partes.first;
    final r = partes.skip(1).join('|');
    if (!mounted) return;
    if (que == 'llenar') {
      if (r.startsWith('listo')) {
        setState(() => _estado = 'Datos puestos. Consultando…');
        _web.runJavaScript(_envolver(widget.consultar, 'consultar'));
      } else {
        setState(() => _estado = 'No pude llenarlo solo ($r). Complétalo tú y pulsa consultar.');
      }
    } else if (que == 'consultar') {
      setState(() => _estado = 'Consultando… Halo lee el resultado solo en cuanto salga.');
      _vigilar();
    }
  }

  /// Espera el resultado y lo lee solo. Si la pagina pide "no soy un robot", te avisa: esa la haces tu.
  Future<void> _vigilar() async {
    final listo = widget.listoSi.isEmpty ? null : RegExp(widget.listoSi, caseSensitive: false);
    for (var i = 0; i < 150 && mounted; i++) {
      await Future<void>.delayed(const Duration(seconds: 1));
      if (!mounted || _leyendo) return;
      final texto = await _textoPagina();
      if (listo != null && listo.hasMatch(texto)) {
        await Future<void>.delayed(const Duration(milliseconds: 800));
        return _leer();
      }
      final reto = await _web.runJavaScriptReturningResult('[...document.querySelectorAll("iframe")].some(f => '
          '/captcha|challenge/i.test(f.src || f.title || "") && f.getBoundingClientRect().width > 200 && '
          'f.getBoundingClientRect().height > 60)');
      if ('$reto' == 'true' && mounted) {
        setState(() => _estado = 'La página pide la verificación de «no soy un robot»: hazla tú. Después Halo '
            'sigue solo.');
      }
    }
    if (mounted) setState(() => _estado = 'No vi el resultado. Si ya salió, toca «Que Halo lo lea».');
  }

  Future<String> _textoPagina() async {
    final r = await _web.runJavaScriptReturningResult('document.body.innerText');
    var texto = '$r';
    if (texto.startsWith('"')) {
      try {
        texto = jsonDecode(texto) as String;
      } catch (_) {}
    }
    return texto;
  }

  bool _leyendo = false;

  Future<void> _leer() async {
    if (_leyendo) return;
    _leyendo = true;
    final texto = await _textoPagina();
    if (mounted) Navigator.pop(context, texto.length > 6000 ? texto.substring(0, 6000) : texto);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Consulta con Halo'),
        actions: [
          IconButton(tooltip: 'Llenar otra vez', icon: const Icon(Icons.refresh), onPressed: _llenar),
        ],
      ),
      body: Column(children: [
        Material(
          color: Theme.of(context).colorScheme.secondaryContainer,
          child: Padding(
            padding: const EdgeInsets.all(10),
            child: Row(children: [
              const Icon(Icons.info_outline),
              const SizedBox(width: 8),
              Expanded(child: Text(_estado)),
            ]),
          ),
        ),
        Expanded(child: WebViewWidget(controller: _web)),
      ]),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _leer,
        icon: const Icon(Icons.auto_awesome),
        label: const Text('Que Halo lo lea'),
      ),
    );
  }
}
