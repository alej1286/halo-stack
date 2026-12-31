import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:webview_flutter/webview_flutter.dart';

import '../main.dart';
import '../servicios/conexion.dart';
import '../servicios/huella.dart';

/// Consulta oficial en vivo (corte de inmigración, USCIS) hecha por tu celular: la página se abre aquí, Halo llena
/// tus datos, consulta, lee el resultado y se lo pasa a Halo para que te lo explique. Si la página pide la
/// verificación de «no soy un robot», la haces tú (Halo nunca la resuelve).
/// Devuelve la pregunta para el chat (con los resultados), o null si no se pudo.
Future<String?> abrirConsultaAsistida(BuildContext context, Servicios s, List<String> recetas) async {
  final c = s.conexion;
  void aviso(String t) {
    if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  final trabajos = <_Trabajo>[];
  for (final receta in recetas) {
    Map<String, dynamic> d;
    try {
      d = await _datos(c, receta);
    } catch (e) {
      aviso(Huella.error(e));
      continue;
    }
    final valores = Map<String, dynamic>.from(d['valores'] as Map);
    final candidatos = ((d['candidatos'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    var pasos = ((d['pasos'] as List?) ?? [
      {'valores': valores, 'etiqueta': receta}
    ])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    if (receta == 'acis') {
      if (!context.mounted) return null;
      final completos = await _completarAcis(context, c, valores, candidatos);
      if (completos == null) continue;
      pasos = [
        {'valores': completos, 'etiqueta': pasos.first['etiqueta']}
      ];
    }
    for (final p in pasos) {
      trabajos.add(_Trabajo(receta, '${d['url']}', '${d['llenar']}', '${d['consultar']}', '${d['listo_si'] ?? ''}',
          Map<String, dynamic>.from(p['valores'] as Map), '${p['etiqueta']}'));
    }
  }
  if (trabajos.isEmpty || !context.mounted) return null;
  final resultados = await Navigator.of(context)
      .push<List<Map<String, String>>>(MaterialPageRoute(builder: (_) => _ConsultaPantalla(trabajos)));
  if (resultados == null || resultados.isEmpty) return null;
  try {
    // la PC arma la pregunta: lo que importa de cada pagina y como entenderlo
    return '${(await c.post('/consultas/pregunta', {'resultados': resultados}))['pregunta']}';
  } catch (_) {
    return 'Resultado de la consulta en vivo:\n${resultados.map((r) => '${r['etiqueta']}: ${r['texto']}').join('\n\n')}';
  }
}

const _canalFondo = MethodChannel('halo/consulta');

String _envolverJs(String cuerpo, String etiqueta, Map<String, dynamic> valores) =>
    '(async () => { try { const __r = await (async () => {'
    '${cuerpo.replaceAll('VALORES', jsonEncode(valores))}'
    '})(); HaloCanal.postMessage("$etiqueta|" + __r); } catch (e) { HaloCanal.postMessage("$etiqueta|error " + e); } })();';

/// La consulta sin mostrar nada (mientras hablas o manejas): la pagina se abre detras de la pantalla de Halo.
/// Devuelve (pregunta para Halo, problema). Si una pagina pide "no soy un robot", no se resuelve: vuelve en problema.
Future<(String?, String?)> consultaEnFondo(Servicios s, List<String> recetas) async {
  final c = s.conexion;
  final (resultados, problemas) = await consultarResultados(s, recetas);
  if (resultados.isEmpty) return (null, problemas.isEmpty ? 'no salió ningún resultado' : problemas.join('; '));
  try {
    final q = '${(await c.post('/consultas/pregunta', {'resultados': resultados}))['pregunta']}';
    return (problemas.isEmpty ? q : '$q\n\nNo se pudo consultar: ${problemas.join('; ')}', null);
  } catch (e) {
    return (null, '$e');
  }
}

bool _revisando = false;

/// Revision automatica (la pide la PC una vez al dia, o al abrir la app si toca): consulta sin mostrar nada y le
/// manda los resultados a la PC, que solo te avisa si algo cambio.
Future<void> revisionAutomatica(Servicios s) async {
  if (_revisando) return;
  _revisando = true;
  try {
    final p = await s.conexion.get('/consultas/pendiente');
    final recetas = ((p['recetas'] as List?) ?? const []).map((e) => '$e').toList();
    if (recetas.isEmpty) return;
    final (resultados, problemas) = await consultarResultados(s, recetas);
    await s.conexion.post('/consultas/automatica', {'resultados': resultados, 'problemas': problemas});
  } catch (_) {
    // sin conexion: la PC lo vuelve a pedir mas tarde
  } finally {
    _revisando = false;
  }
}

/// Hace las consultas detras de la pantalla y devuelve (resultados, problemas).
Future<(List<Map<String, String>>, List<String>)> consultarResultados(Servicios s, List<String> recetas) async {
  final c = s.conexion;
  final resultados = <Map<String, String>>[];
  final problemas = <String>[];
  for (final receta in recetas) {
    Map<String, dynamic> d;
    try {
      d = await _datos(c, receta);
    } catch (e) {
      problemas.add(Huella.error(e));
      continue;
    }
    final pasos = ((d['pasos'] as List?) ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    for (final p in pasos) {
      final valores = Map<String, dynamic>.from(p['valores'] as Map);
      if (receta == 'acis' && ('${valores['a_number'] ?? ''}'.isEmpty || '${valores['nacionalidad'] ?? ''}'.isEmpty)) {
        problemas.add('para la corte falta elegir una vez tu A-Number y tu nacionalidad (abre la consulta en el chat)');
        continue;
      }
      try {
        final r = Map<String, dynamic>.from(await _canalFondo.invokeMethod<Map<dynamic, dynamic>>('hacer', {
              'url': '${d['url']}',
              'llenar': _envolverJs('${d['llenar']}', 'llenar', valores),
              'consultar': _envolverJs('${d['consultar']}', 'consultar', valores),
              'listo_si': '${d['listo_si'] ?? ''}',
            }) ??
            const {});
        final texto = '${r['texto'] ?? ''}';
        if (r['estado'] == 'listo') {
          resultados.add({'id': receta, 'etiqueta': '${p['etiqueta']}', 'texto': texto.length > 6000 ? texto.substring(0, 6000) : texto});
        } else if (r['estado'] == 'robot') {
          problemas.add('${p['etiqueta']}: la página pidió la verificación de «no soy un robot» (la haces tú cuando puedas)');
        } else {
          problemas.add('${p['etiqueta']}: $texto');
        }
      } catch (e) {
        problemas.add('${p['etiqueta']}: $e');
      }
    }
  }
  return (resultados, problemas);
}

Future<Map<String, dynamic>> _datos(Conexion c, String receta) async {
  try {
    // con tu autorizacion, Halo usa tus datos en consultas sin pedirte la huella cada vez
    return Map<String, dynamic>.from(await c.post('/consultas/$receta/datos', <String, dynamic>{}) as Map);
  } catch (e) {
    if (!'$e'.contains('huella')) rethrow;
    final h = await Huella.estado();
    if (h['guardada'] != true) throw 'Activa la huella en Memoria > Bóveda > Seguridad.';
    final reto = '${(await c.post('/boveda/reto', <String, dynamic>{}))['reto']}';
    final firma = await Huella.firmar('consulta|$reto', 'Pon tu huella para que Halo haga la consulta');
    return Map<String, dynamic>.from(await c.post('/consultas/$receta/datos', {'reto': reto, 'firma': firma}) as Map);
  }
}

/// Solo la primera vez: cual es tu A-Number (si en la boveda hay mas de uno) y tu nacionalidad.
Future<Map<String, dynamic>?> _completarAcis(
    BuildContext context, Conexion c, Map<String, dynamic> valores, List<Map<String, dynamic>> candidatos) async {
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
              child: Text('${x['valor']}'
                  .replaceAllMapped(RegExp(r'^(\d{3})(\d{3})(\d{3})$'), (m) => '${m[1]}-${m[2]}-${m[3]}')),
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
  return valores;
}

class _Trabajo {
  final String receta, url, llenar, consultar, listoSi, etiqueta;
  final Map<String, dynamic> valores;
  _Trabajo(this.receta, this.url, this.llenar, this.consultar, this.listoSi, this.valores, this.etiqueta);
}

class _ConsultaPantalla extends StatefulWidget {
  final List<_Trabajo> trabajos;
  const _ConsultaPantalla(this.trabajos);

  @override
  State<_ConsultaPantalla> createState() => _ConsultaPantallaState();
}

class _ConsultaPantallaState extends State<_ConsultaPantalla> {
  late final WebViewController _web;
  final _resultados = <Map<String, String>>[];
  int _i = 0;
  int _intentos = 0;
  bool _llenando = false, _consultado = false, _leyendo = false;
  String _estado = 'Abriendo la página…';
  Timer? _reintento;

  _Trabajo get _t => widget.trabajos[_i];

  @override
  void initState() {
    super.initState();
    _web = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..addJavaScriptChannel('HaloCanal', onMessageReceived: (m) => _mensaje(m.message))
      ..setNavigationDelegate(NavigationDelegate(onPageFinished: (_) {
        if (!_consultado) _programarLlenado(const Duration(milliseconds: 1200));
      }));
    _abrir();
  }

  @override
  void dispose() {
    _reintento?.cancel();
    super.dispose();
  }

  void _abrir() {
    _llenando = false;
    _consultado = false;
    _leyendo = false;
    _intentos = 0;
    setState(() => _estado = '(${_i + 1}/${widget.trabajos.length}) ${_t.etiqueta}: abriendo…');
    _web.loadRequest(Uri.parse(_t.url));
  }

  void _programarLlenado(Duration espera) {
    _reintento?.cancel();
    _reintento = Timer(espera, _llenar);
  }

  String _envolver(String cuerpo, String etiqueta) => '(async () => { try { const __r = await (async () => {'
      '${cuerpo.replaceAll('VALORES', jsonEncode(_t.valores))}'
      '})(); HaloCanal.postMessage("$etiqueta|" + __r); } catch (e) { HaloCanal.postMessage("$etiqueta|error " + e); } })();';

  Future<void> _llenar() async {
    if (!mounted || _llenando || _consultado) return;
    _llenando = true;
    setState(() => _estado = '(${_i + 1}/${widget.trabajos.length}) ${_t.etiqueta}: Halo está llenando tus datos…');
    await _web.runJavaScript(_envolver(_t.llenar, 'llenar'));
  }

  void _mensaje(String m) {
    final partes = m.split('|');
    final que = partes.first;
    final r = partes.skip(1).join('|');
    if (!mounted) return;
    if (que == 'llenar') {
      _llenando = false;
      if (r.startsWith('listo')) {
        _consultado = true;
        setState(() => _estado = '(${_i + 1}/${widget.trabajos.length}) ${_t.etiqueta}: consultando…');
        _web.runJavaScript(_envolver(_t.consultar, 'consultar'));
      } else if (_intentos++ < 20) {
        // la pagina todavia carga (o hace su chequeo de seguridad): se reintenta solo
        if (r != 'esperando') setState(() => _estado = 'Esperando la página… ($r)');
        _programarLlenado(const Duration(seconds: 2));
      } else {
        setState(() => _estado = 'No pude llenarlo solo ($r). Complétalo tú y consulta; Halo lee el resultado.');
        _consultado = true;
        _vigilar();
      }
    } else if (que == 'consultar') {
      _vigilar();
    }
  }

  /// Espera el resultado y lo lee solo. Si la pagina pide "no soy un robot", te avisa: esa la haces tu.
  Future<void> _vigilar() async {
    final listo = _t.listoSi.isEmpty ? null : RegExp(_t.listoSi, caseSensitive: false);
    final yo = _i;
    for (var n = 0; n < 150 && mounted && yo == _i; n++) {
      await Future<void>.delayed(const Duration(seconds: 1));
      if (!mounted || _leyendo || yo != _i) return;
      final texto = await _textoPagina();
      if (listo != null && listo.hasMatch(texto)) {
        await Future<void>.delayed(const Duration(milliseconds: 800));
        return _leer();
      }
      final reto = await _web.runJavaScriptReturningResult('[...document.querySelectorAll("iframe")].some(f => '
          '/captcha|challenge|turnstile/i.test(f.src || f.title || "") && f.getBoundingClientRect().width > 200 && '
          'f.getBoundingClientRect().height > 60)');
      if ('$reto' == 'true' && mounted) {
        setState(() => _estado = 'La página pide la verificación de «no soy un robot»: hazla tú. Después Halo sigue '
            'solo.');
      }
    }
    if (mounted && yo == _i) {
      setState(() => _estado = 'No vi el resultado. Si ya salió, toca «Que Halo lo lea».');
    }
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

  Future<void> _leer() async {
    if (_leyendo) return;
    _leyendo = true;
    final texto = await _textoPagina();
    _resultados.add({
      'id': _t.receta,
      'etiqueta': _t.etiqueta,
      'texto': texto.length > 6000 ? texto.substring(0, 6000) : texto,
    });
    if (!mounted) return;
    if (_i + 1 < widget.trabajos.length) {
      _i++;
      _abrir();
    } else {
      Navigator.pop(context, _resultados);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Consulta en vivo'),
        actions: [
          IconButton(
              tooltip: 'Llenar otra vez',
              icon: const Icon(Icons.refresh),
              onPressed: () {
                _consultado = false;
                _intentos = 0;
                _llenar();
              }),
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
