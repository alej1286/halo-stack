import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:material_ui/material_ui.dart';

import '../main.dart';
import '../servicios/conexion.dart';
import '../servicios/microfono.dart';

/// Entrenar mi voz: lees frases que de verdad dices (tus nombres, tramites, ingles mezclado) y la PC entrena a
/// Whisper con ellas de noche. Solo cambia de Whisper si el entrenado entiende mejor. Todo queda en tu PC.
/// Igual en la app y en la web.
class EntrenarVozPantalla extends StatefulWidget {
  final Servicios s;
  const EntrenarVozPantalla(this.s, {super.key});

  @override
  State<EntrenarVozPantalla> createState() => _EntrenarVozPantallaState();
}

class _EntrenarVozPantallaState extends State<EntrenarVozPantalla> {
  Conexion get _c => widget.s.conexion;
  final _mic = Microfono();
  final _player = AudioPlayer(playerId: 'halo_entreno');
  final BytesBuilder _audio = BytesBuilder(copy: false);
  Map<String, dynamic>? _e;
  String? _error;
  bool _grabando = false;
  bool _subiendo = false;
  Timer? _tope;
  Timer? _vigia;
  Timer? _tic; // cuenta los segundos mientras grabas
  DateTime? _inicio;
  // la frase que acabas de leer y lo que entendio Whisper hoy (para que veas la diferencia)
  Map<String, dynamic>? _ultima;
  String _oido = '';

  @override
  void initState() {
    super.initState();
    unawaited(_leer());
    // cada 3 s mientras entrena (para la barra de progreso); si no, cada 30 s
    var vueltas = 0;
    _vigia = Timer.periodic(const Duration(seconds: 3), (_) {
      vueltas++;
      final entrenando = _e?['entrenando'] == true;
      if (!_grabando && !_subiendo && (entrenando || vueltas % 10 == 0)) unawaited(_leer());
    });
  }

  @override
  void dispose() {
    _tope?.cancel();
    _vigia?.cancel();
    _tic?.cancel();
    unawaited(_mic.liberar());
    unawaited(_player.dispose());
    super.dispose();
  }

  Future<void> _leer() async {
    try {
      final r = await _c.get('/voz/entreno');
      if (mounted) {
        setState(() {
          _e = Map<String, dynamic>.from(r as Map);
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  void _aviso(String t) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  Future<void> _post(String ruta, [Map<String, dynamic> datos = const {}]) async {
    try {
      final r = await _c.post(ruta, datos, espera: const Duration(minutes: 2));
      if (r is Map && r.containsKey('total') && mounted) setState(() => _e = Map<String, dynamic>.from(r));
      if (r is Map && r['detalle'] != null) _aviso(r['detalle'].toString());
    } catch (e) {
      _aviso('$e'.replaceFirst('Exception: ', ''));
    }
    await _leer();
  }

  // ------------------------------------------------------------------ grabar
  Future<void> _empezarGrabar() async {
    if (_grabando || _subiendo) return;
    if (!await _mic.permiso()) {
      _aviso('Hace falta el permiso del micrófono');
      return;
    }
    _audio.clear();
    try {
      await _mic.abrir((b) => _audio.add(b));
    } catch (e) {
      _aviso('No pude abrir el micrófono: $e');
      return;
    }
    setState(() {
      _grabando = true;
      _inicio = DateTime.now();
    });
    _tope?.cancel();
    _tope = Timer(const Duration(seconds: 30), _terminarGrabar);
    _tic?.cancel();
    _tic = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() {});
    });
  }

  Future<void> _terminarGrabar() async {
    if (!_grabando) return;
    _tope?.cancel();
    _tic?.cancel();
    await _mic.cerrar();
    final frase = _e?['siguiente'];
    setState(() {
      _grabando = false;
      _subiendo = true;
    });
    final pcm = _audio.takeBytes();
    try {
      if (frase is! Map) throw Exception('No hay frase');
      final r = await _c.post('/voz/entreno/grabar', {'id': frase['id'], 'audio': base64Encode(pcm)},
          espera: const Duration(minutes: 1));
      if (mounted && r is Map) {
        setState(() {
          _ultima = Map<String, dynamic>.from(frase);
          _oido = (r['oido'] ?? '').toString();
          if (r['estado'] is Map) _e = Map<String, dynamic>.from(r['estado'] as Map);
        });
      }
    } catch (e) {
      _aviso('$e'.replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _subiendo = false);
    }
  }

  Future<void> _escuchar(String tipo, String nombre) async {
    try {
      final r = await _c.get('/voz/entreno/audio', {'tipo': tipo, 'nombre': nombre});
      final datos = base64Decode((r as Map)['wav'] as String);
      await _player.stop();
      await _player.play(BytesSource(datos, mimeType: 'audio/wav'));
    } catch (e) {
      _aviso('No pude reproducirla: $e');
    }
  }

  // ------------------------------------------------------------------ pantalla
  @override
  Widget build(BuildContext context) {
    final e = _e;
    return Scaffold(
      appBar: AppBar(title: const Text('Entrenar mi voz')),
      body: e == null
          ? Center(
              child: _error != null
                  ? Padding(padding: const EdgeInsets.all(24), child: Text(_error!))
                  : const CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _leer,
              child: ListView(padding: const EdgeInsets.all(16), children: [
                if (e['activo'] != true || (e['total'] ?? 0) == 0) _inicioCard() else ...[
                  _progreso(e),
                  const SizedBox(height: 12),
                  _frase(e),
                  if (_ultima != null) _resultadoUltima(),
                  const SizedBox(height: 16),
                  _malasCard(e),
                  const SizedBox(height: 12),
                  _llamadasCard(e),
                  const SizedBox(height: 12),
                  _entrenamientoCard(e),
                ],
              ]),
            ),
    );
  }

  Widget _inicioCard() => Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Enséñale tu voz a Halo', style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 8),
            const Text('Vas a leer unas 250 frases cortas que tú dices de verdad: nombres de tu familia, '
                'trámites (USCIS, I-589…), frases mezcladas con inglés y preguntas que le has hecho a Halo. '
                'Son unos 30 minutos y puedes hacerlo en varios ratos.\n\n'
                'Desde que empieces, las frases de tus llamadas también se guardan para que corrijas las que '
                'Whisper entienda mal.\n\n'
                'De noche la PC entrena a Whisper con tu voz y solo lo cambia si entiende mejor. '
                'Las grabaciones se quedan en tu PC: no van a internet.'),
            const SizedBox(height: 16),
            FilledButton.icon(
              icon: const Icon(Icons.mic),
              label: const Text('Empezar'),
              onPressed: () => _post('/voz/entreno/empezar'),
            ),
          ]),
        ),
      );

  Widget _progreso(Map e) {
    final hechas = (e['hechas'] ?? 0) as int;
    final total = (e['total'] ?? 0) as int;
    final listas = (e['listas_para_entrenar'] ?? 0) as int;
    final minimo = (e['minimo'] ?? 150) as int;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('$hechas de $total frases leídas'
          '${(e['saltadas'] ?? 0) > 0 ? ' · ${e['saltadas']} saltadas' : ''}'),
      const SizedBox(height: 6),
      LinearProgressIndicator(value: total == 0 ? 0 : hechas / total),
      const SizedBox(height: 6),
      Text(listas >= minimo
          ? 'Ya hay $listas grabaciones: alcanza para entrenar.'
          : 'Para el primer entrenamiento hacen falta $minimo (llevas $listas).',
          style: Theme.of(context).textTheme.bodySmall),
    ]);
  }

  Widget _frase(Map e) {
    final f = e['siguiente'];
    if (f is! Map) {
      return const Card(child: Padding(padding: EdgeInsets.all(16), child: Text('¡Leíste todas las frases!')));
    }
    final segundos = _inicio == null ? 0 : DateTime.now().difference(_inicio!).inSeconds;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(children: [
          Text('Lee en voz alta, como hablas normalmente:', style: Theme.of(context).textTheme.bodySmall),
          const SizedBox(height: 12),
          Text(f['texto'].toString(), textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: 20),
          SizedBox(
            width: 96,
            height: 96,
            child: FilledButton(
              style: FilledButton.styleFrom(
                shape: const CircleBorder(),
                backgroundColor: _grabando ? Colors.red : null,
              ),
              onPressed: _subiendo ? null : (_grabando ? _terminarGrabar : _empezarGrabar),
              child: _subiendo
                  ? const CircularProgressIndicator()
                  : Icon(_grabando ? Icons.stop : Icons.mic, size: 44),
            ),
          ),
          const SizedBox(height: 8),
          Text(_grabando
              ? 'Grabando… toca para terminar ($segundos s)'
              : (_subiendo ? 'Guardando…' : 'Toca para grabar')),
          const SizedBox(height: 8),
          TextButton(
            onPressed: _grabando || _subiendo ? null : () => _post('/voz/entreno/saltar', {'id': f['id']}),
            child: const Text('Saltar esta frase'),
          ),
        ]),
      ),
    );
  }

  Widget _resultadoUltima() {
    final u = _ultima!;
    return Card(
      child: ListTile(
        leading: const Icon(Icons.check_circle_outline, color: Colors.green),
        title: Text('Guardada: «${u['texto']}»'),
        subtitle: Text(_oido.isEmpty ? 'Whisper hoy no entendió nada' : 'Whisper hoy entiende: «$_oido»'),
        trailing: Wrap(children: [
          IconButton(
            tooltip: 'Escucharla',
            icon: const Icon(Icons.play_arrow),
            onPressed: () => _escuchar('guion', u['id'].toString()),
          ),
          IconButton(
            tooltip: 'Grabarla otra vez',
            icon: const Icon(Icons.replay),
            onPressed: () async {
              await _post('/voz/entreno/repetir', {'id': u['id']});
              if (mounted) setState(() => _ultima = null);
            },
          ),
        ]),
      ),
    );
  }

  Widget _malasCard(Map e) {
    final malas = (e['malas'] ?? 0) as int;
    final revisado = (e['revisado'] ?? 0) as num;
    return Card(
      child: ListTile(
        leading: Icon(Icons.rule, color: malas > 0 ? Colors.orange : null),
        title: const Text('Frases que salen mal'),
        subtitle: Text(revisado == 0
            ? 'Toca para revisar todas tus grabaciones con el Whisper de ahora (1 a 2 minutos).'
            : malas == 0
                ? 'Ninguna: el Whisper de ahora entiende bien todas tus grabaciones.'
                : '$malas que todavía entiende mal. Arréglalas: escúchalas, grábalas otra vez o corrige el texto.'),
        trailing: const Icon(Icons.chevron_right),
        onTap: () async {
          await Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => _MalasPantalla(widget.s, _escuchar, revisar: revisado == 0)));
          await _leer();
        },
      ),
    );
  }

  Widget _llamadasCard(Map e) {
    final total = (e['llamadas'] ?? 0) as int;
    final corregidas = (e['llamadas_corregidas'] ?? 0) as int;
    final dudosas = (e['llamadas_dudosas'] ?? 0) as int;
    return Card(
      child: ListTile(
        leading: Icon(Icons.call_outlined, color: dudosas > 0 ? Colors.orange : null),
        title: const Text('Frases de tus llamadas'),
        subtitle: Text(e['activo'] == true
            ? '$total guardadas · $corregidas revisadas'
                '${dudosas > 0 ? ' · $dudosas que pudieron salir mal' : ''}.'
            : 'En pausa: no se están guardando.'),
        trailing: const Icon(Icons.chevron_right),
        onTap: () async {
          await Navigator.of(context)
              .push(MaterialPageRoute(builder: (_) => _LlamadasPantalla(widget.s, _escuchar)));
          await _leer();
        },
      ),
    );
  }

  /// Barra de progreso del entrenamiento: que esta haciendo, porcentaje y cuanto falta mas o menos.
  List<Widget> _barra(dynamic p) {
    final fr = p is Map ? ((p['fraccion'] ?? 0) as num).toDouble() : 0.0;
    final texto = p is Map ? (p['texto'] ?? '').toString() : 'empezando';
    final falta = p is Map ? p['falta_s'] as num? : null;
    String resto = '';
    if (falta != null) {
      final min = (falta / 60).ceil();
      resto = min <= 1 ? ' · falta menos de 1 min' : ' · faltan unos $min min';
    }
    return [
      Text('Entrenando: $texto'),
      const SizedBox(height: 8),
      LinearProgressIndicator(value: fr <= 0 ? null : fr, minHeight: 8),
      const SizedBox(height: 6),
      Text('${(fr * 100).round()}%$resto', style: Theme.of(context).textTheme.bodySmall),
    ];
  }

  Widget _entrenamientoCard(Map e) {
    final r = e['resultado'];
    final listas = (e['listas_para_entrenar'] ?? 0) as int;
    final minimo = (e['minimo'] ?? 150) as int;
    final entrenando = e['entrenando'] == true;
    String ultimo = 'Todavía no se ha entrenado.';
    if (r is Map) {
      if (r['error'] != null) {
        ultimo = 'Último intento: no terminó (${r['error']}).';
      } else if (r['wer_actual'] != null) {
        ultimo = 'Último: error ${r['wer_actual']}% → ${r['wer_nuevo']}% '
            '${r['cambiado'] == true ? '(se cambió)' : '(no mejoró lo suficiente, sigue el de antes)'}.';
      }
    }
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Entrenamiento', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 6),
          if (entrenando) ..._barra(e['progreso']) else Text(ultimo),
          if (e['usando_entrenado'] == true)
            const Padding(
                padding: EdgeInsets.only(top: 6), child: Text('Halo está usando tu Whisper entrenado.')),
          const SizedBox(height: 8),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Entrenar esta noche'),
            subtitle: Text(listas >= minimo
                ? 'Entre 2 y 5 am, sin llamadas. Aparta el modelo grande mientras tanto.'
                : 'Se puede cuando haya $minimo grabaciones.'),
            value: e['pedido'] == true,
            onChanged: entrenando || listas < minimo
                ? null
                : (v) => _post('/voz/entreno/entrenar', {'cancelar': !v}),
          ),
          Wrap(spacing: 8, runSpacing: 8, children: [
            OutlinedButton(
              onPressed: entrenando || listas < minimo
                  ? null
                  : () async {
                      final ok = await showDialog<bool>(
                        context: context,
                        builder: (c) => AlertDialog(
                          title: const Text('¿Entrenar ahora?'),
                          content: const Text('Tarda unos 15 a 30 minutos. Mientras tanto contesta el modelo de '
                              'respaldo y no conviene llamar a Halo.'),
                          actions: [
                            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
                            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Sí')),
                          ],
                        ),
                      );
                      if (ok == true) await _post('/voz/entreno/entrenar', {'ahora': true});
                    },
              child: const Text('Entrenar ahora'),
            ),
            if (e['usando_entrenado'] == true)
              OutlinedButton(
                onPressed: () => _post('/voz/entreno/volver'),
                child: const Text('Volver al Whisper original'),
              ),
            TextButton(
              onPressed: () => _post(e['activo'] == true ? '/voz/entreno/pausar' : '/voz/entreno/empezar'),
              child: Text(e['activo'] == true ? 'Pausar (no guardar llamadas)' : 'Reanudar'),
            ),
          ]),
        ]),
      ),
    );
  }
}

/// Lista de frases de tus llamadas: escuchas, y marcas si Whisper la entendió bien, la corriges o la descartas.
class _LlamadasPantalla extends StatefulWidget {
  final Servicios s;
  final Future<void> Function(String tipo, String nombre) escuchar;
  const _LlamadasPantalla(this.s, this.escuchar);

  @override
  State<_LlamadasPantalla> createState() => _LlamadasPantallaState();
}

class _LlamadasPantallaState extends State<_LlamadasPantalla> {
  Conexion get _c => widget.s.conexion;
  List<Map<String, dynamic>> _frases = [];
  bool _cargando = true;
  bool _soloDudosas = true; // por defecto solo las que pudieron salir mal

  @override
  void initState() {
    super.initState();
    unawaited(_leer());
  }

  Future<void> _leer() async {
    try {
      final r = await _c.get('/voz/entreno/llamadas', {if (_soloDudosas) 'solo_dudosas': 'true'});
      if (mounted) {
        final lista = (r as Map)['frases'] as List;
        setState(() => _frases = [for (final x in lista) Map<String, dynamic>.from(x as Map)]);
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _corregir(Map f, {String? texto, bool descartar = false, bool bien = false}) async {
    try {
      await _c.post('/voz/entreno/corregir',
          {'archivo': f['archivo'], 'texto': texto ?? '', 'descartar': descartar, 'bien': bien});
      await _leer();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  Future<void> _editar(Map f) async {
    final previo = (f['texto'] ?? '').toString();
    final ctl = TextEditingController(text: previo.isNotEmpty ? previo : (f['whisper'] ?? '').toString());
    final t = await showDialog<String>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('¿Qué dijiste?'),
        content: TextField(controller: ctl, maxLines: 3, autofocus: true),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(c, ctl.text), child: const Text('Guardar')),
        ],
      ),
    );
    if (t != null && t.trim().isNotEmpty) await _corregir(f, texto: t.trim());
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Frases de tus llamadas'), actions: [
        Row(children: [
          const Text('Solo dudosas'),
          Switch(
            value: _soloDudosas,
            onChanged: (v) {
              setState(() {
                _soloDudosas = v;
                _cargando = true;
              });
              unawaited(_leer());
            },
          ),
        ]),
      ]),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : _frases.isEmpty
              ? Center(child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(_soloDudosas
                      ? 'No hay frases dudosas: Whisper estuvo seguro de todo lo que entendió.'
                      : 'Todavía no hay frases. Se guardan cuando hablas con Halo en una llamada.')))
              : ListView.separated(
                  itemCount: _frases.length,
                  separatorBuilder: (_, __) => const Divider(height: 1),
                  itemBuilder: (_, i) {
                    final f = _frases[i];
                    final hecha = (f['texto'] ?? '').toString().isNotEmpty;
                    final descartada = f['descartada'] == true;
                    return ListTile(
                      leading: IconButton(
                        icon: const Icon(Icons.play_arrow),
                        tooltip: 'Escuchar',
                        onPressed: () => widget.escuchar('llamada', f['archivo'].toString()),
                      ),
                      title: Text(hecha ? f['texto'].toString() : (f['whisper'] ?? '').toString(),
                          style: descartada ? const TextStyle(decoration: TextDecoration.lineThrough) : null),
                      subtitle: Text([
                        f['cuando'] ?? '',
                        if (hecha && f['texto'] != f['whisper']) 'Whisper: ${f['whisper']}',
                        if (hecha) 'revisada' else if (descartada) 'descartada' else 'sin revisar',
                      ].where((x) => x.toString().isNotEmpty).join(' · ')),
                      trailing: Wrap(children: [
                        IconButton(
                          tooltip: 'Está bien',
                          icon: const Icon(Icons.check),
                          onPressed: () => _corregir(f, bien: true),
                        ),
                        IconButton(tooltip: 'Corregir', icon: const Icon(Icons.edit), onPressed: () => _editar(f)),
                        IconButton(
                          tooltip: 'Descartar (ruido u otra persona)',
                          icon: const Icon(Icons.delete_outline),
                          onPressed: () => _corregir(f, descartar: true),
                        ),
                      ]),
                    );
                  },
                ),
    );
  }
}


/// Solo tus grabaciones del guion que el Whisper de ahora entiende mal. Para cada una: escucharla, grabarla otra
/// vez (si se oyo mal), decir lo que de verdad dijiste (si leiste otra cosa) o marcarla bien.
class _MalasPantalla extends StatefulWidget {
  final Servicios s;
  final Future<void> Function(String tipo, String nombre) escuchar;
  final bool revisar;
  const _MalasPantalla(this.s, this.escuchar, {this.revisar = false});

  @override
  State<_MalasPantalla> createState() => _MalasPantallaState();
}

class _MalasPantallaState extends State<_MalasPantalla> {
  Conexion get _c => widget.s.conexion;
  final _mic = Microfono();
  final BytesBuilder _audio = BytesBuilder(copy: false);
  List<Map<String, dynamic>> _frases = [];
  bool _cargando = true;
  bool _revisando = false;
  String? _grabando; // id de la frase que se esta grabando
  String? _subiendo;
  Timer? _tope;

  @override
  void initState() {
    super.initState();
    unawaited(widget.revisar ? _revisar() : _leer());
  }

  @override
  void dispose() {
    _tope?.cancel();
    unawaited(_mic.liberar());
    super.dispose();
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  void _poner(dynamic r) {
    final lista = (r as Map)['frases'] as List;
    setState(() => _frases = [for (final x in lista) Map<String, dynamic>.from(x as Map)]);
  }

  Future<void> _leer() async {
    try {
      final r = await _c.get('/voz/entreno/malas');
      if (mounted) _poner(r);
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _revisar() async {
    setState(() => _revisando = true);
    try {
      final r = await _c.post('/voz/entreno/revisar', {}, espera: const Duration(minutes: 6));
      if (r is Map && r['ok'] == false) _aviso((r['detalle'] ?? '').toString());
    } catch (e) {
      _aviso('$e');
    }
    if (mounted) setState(() => _revisando = false);
    await _leer();
  }

  Future<void> _grabar(Map f) async {
    final id = f['id'].toString();
    if (_grabando == id) {
      _tope?.cancel();
      await _mic.cerrar();
      setState(() {
        _grabando = null;
        _subiendo = id;
      });
      try {
        final r = await _c.post('/voz/entreno/grabar', {'id': id, 'audio': base64Encode(_audio.takeBytes())},
            espera: const Duration(minutes: 1));
        final oido = (r is Map ? r['oido'] : '') ?? '';
        _aviso(oido.toString().isEmpty ? 'Guardada' : 'Guardada. Whisper ahora entiende: «$oido»');
      } catch (e) {
        _aviso('$e'.replaceFirst('Exception: ', ''));
      }
      if (mounted) setState(() => _subiendo = null);
      await _leer();
      return;
    }
    if (_grabando != null || _subiendo != null) return;
    if (!await _mic.permiso()) {
      _aviso('Hace falta el permiso del micrófono');
      return;
    }
    _audio.clear();
    try {
      await _mic.abrir((b) => _audio.add(b));
    } catch (e) {
      _aviso('No pude abrir el micrófono: $e');
      return;
    }
    setState(() => _grabando = id);
    _tope?.cancel();
    _tope = Timer(const Duration(seconds: 30), () => _grabar(f));
  }

  Future<void> _otroTexto(Map f) async {
    final ctl = TextEditingController(text: f['texto'].toString());
    final t = await showDialog<String>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('¿Qué dijiste de verdad?'),
        content: TextField(controller: ctl, maxLines: 3, autofocus: true),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(c, ctl.text), child: const Text('Guardar')),
        ],
      ),
    );
    if (t == null || t.trim().isEmpty) return;
    try {
      _poner(await _c.post('/voz/entreno/texto', {'id': f['id'], 'texto': t.trim()}));
    } catch (e) {
      _aviso('$e');
    }
  }

  bool _practicando = false;

  /// Una sola frase repetida no le alcanza a Whisper para aprender una palabra: frases nuevas con esa palabra.
  Future<void> _practicar() async {
    setState(() => _practicando = true);
    try {
      final r = await _c.post('/voz/entreno/refuerzo', {}, espera: const Duration(minutes: 3));
      if (r is Map && r['ok'] == true) {
        final pals = [for (final p in (r['palabras'] as List)) '«${(p as Map)['palabra']}»'].join(', ');
        if (mounted) {
          await showDialog<void>(
            context: context,
            builder: (c) => AlertDialog(
              title: const Text('Frases para practicar'),
              content: Text('Agregué ${r['agregadas']} frases nuevas con $pals al principio de tu guion. '
                  'Léelas en la pantalla de Entrenar mi voz y después entrena otra vez.'),
              actions: [FilledButton(onPressed: () => Navigator.pop(c), child: const Text('Ir a leerlas'))],
            ),
          );
          if (mounted) Navigator.pop(context);
        }
      } else {
        _aviso(((r is Map ? r['detalle'] : null) ?? 'No pude crear frases ahora').toString());
      }
    } catch (e) {
      _aviso('$e');
    }
    if (mounted) setState(() => _practicando = false);
  }

  Future<void> _bien(Map f) async {
    try {
      _poner(await _c.post('/voz/entreno/bien', {'id': f['id']}));
    } catch (e) {
      _aviso('$e');
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Frases que salen mal'), actions: [
        IconButton(
          tooltip: 'Revisar todo otra vez',
          icon: const Icon(Icons.refresh),
          onPressed: _revisando ? null : _revisar,
        ),
      ]),
      body: _revisando
          ? const Center(
              child: Padding(
                padding: EdgeInsets.all(24),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  CircularProgressIndicator(),
                  SizedBox(height: 16),
                  Text('Pasando todas tus grabaciones por el Whisper de ahora… (1 a 2 minutos)',
                      textAlign: TextAlign.center),
                ]),
              ))
          : _cargando
              ? const Center(child: CircularProgressIndicator())
              : _frases.isEmpty
                  ? const Center(
                      child: Padding(
                          padding: EdgeInsets.all(24),
                          child: Text('Ninguna frase sale mal. Si quieres, toca ⟳ para revisar otra vez.',
                              textAlign: TextAlign.center)))
                  : ListView.separated(
                      padding: const EdgeInsets.only(bottom: 24),
                      itemCount: _frases.length + 1,
                      separatorBuilder: (_, __) => const Divider(height: 1),
                      itemBuilder: (_, i) {
                        if (i == 0) {
                          return Padding(
                            padding: const EdgeInsets.all(16),
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              const Text('Si se oye mal, grábala otra vez. Si leíste otra cosa, toca el lápiz y '
                                  'escribe lo que dijiste. Si dice lo mismo con otras palabras (por ejemplo "10" '
                                  'por "diez"), márcala bien. Lo arreglado se usa en el próximo entrenamiento.'),
                              const SizedBox(height: 10),
                              const Text('¿Una palabra sigue saliendo mal aunque la repitas? Practícala con frases '
                                  'nuevas: con varias frases distintas Whisper sí la aprende.'),
                              const SizedBox(height: 8),
                              FilledButton.tonalIcon(
                                icon: _practicando
                                    ? const SizedBox(
                                        width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                                    : const Icon(Icons.fitness_center),
                                label: const Text('Practicar las palabras que salen mal'),
                                onPressed: _practicando ? null : _practicar,
                              ),
                            ]),
                          );
                        }
                        final f = _frases[i - 1];
                        final id = f['id'].toString();
                        final grabando = _grabando == id;
                        return ListTile(
                          title: Text(f['texto'].toString()),
                          subtitle: Text('Entiende: «${f['oido']}» · ${f['wer']}% mal',
                              style: const TextStyle(color: Colors.orange)),
                          isThreeLine: true,
                          trailing: Wrap(children: [
                            IconButton(
                              tooltip: 'Escuchar tu grabación',
                              icon: const Icon(Icons.play_arrow),
                              onPressed: () => widget.escuchar('guion', id),
                            ),
                            IconButton(
                              tooltip: grabando ? 'Terminar' : 'Grabar otra vez',
                              icon: _subiendo == id
                                  ? const SizedBox(
                                      width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                                  : Icon(grabando ? Icons.stop : Icons.mic, color: grabando ? Colors.red : null),
                              onPressed: _subiendo != null ? null : () => _grabar(f),
                            ),
                            IconButton(
                              tooltip: 'Dije otra cosa',
                              icon: const Icon(Icons.edit),
                              onPressed: () => _otroTexto(f),
                            ),
                            IconButton(
                              tooltip: 'Está bien',
                              icon: const Icon(Icons.check),
                              onPressed: () => _bien(f),
                            ),
                          ]),
                        );
                      },
                    ),
    );
  }
}
