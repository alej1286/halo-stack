import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';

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
    _vigia = Timer.periodic(const Duration(seconds: 30), (_) {
      if (!_grabando && !_subiendo) unawaited(_leer());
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
      if (mounted) setState(() {
        _e = Map<String, dynamic>.from(r as Map);
        _error = null;
      });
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

  Widget _llamadasCard(Map e) {
    final total = (e['llamadas'] ?? 0) as int;
    final corregidas = (e['llamadas_corregidas'] ?? 0) as int;
    return Card(
      child: ListTile(
        leading: const Icon(Icons.call_outlined),
        title: const Text('Frases de tus llamadas'),
        subtitle: Text(e['activo'] == true
            ? '$total guardadas · $corregidas revisadas. Corrige las que Whisper entendió mal.'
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
          Text(entrenando ? 'Entrenando ahora: ${e['fase'] ?? ''}' : ultimo),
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

  @override
  void initState() {
    super.initState();
    unawaited(_leer());
  }

  Future<void> _leer() async {
    try {
      final r = await _c.get('/voz/entreno/llamadas');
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
      appBar: AppBar(title: const Text('Frases de tus llamadas')),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : _frases.isEmpty
              ? const Center(child: Padding(
                  padding: EdgeInsets.all(24),
                  child: Text('Todavía no hay frases. Se guardan cuando hablas con Halo en una llamada.')))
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
