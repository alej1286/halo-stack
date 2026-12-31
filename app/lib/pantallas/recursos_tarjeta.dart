import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../main.dart';
import '../servicios/conexion.dart';

/// Uso de tu PC: memoria RAM, procesador (CPU) y tarjeta de video (GPU). Cada barra dice cuánto usa cada parte de
/// Halo y el resto; tocando una parte se ven sus procesos. Abajo, los modelos cargados ahora. Se pone al día cada
/// 15 segundos mientras la miras, o con el botón de refrescar.
class RecursosTarjeta extends StatefulWidget {
  final Servicios s;
  const RecursosTarjeta(this.s, {super.key});

  @override
  State<RecursosTarjeta> createState() => _RecursosTarjetaState();
}

class _RecursosTarjetaState extends State<RecursosTarjeta> {
  Map<String, dynamic>? _datos;
  String? _error;
  bool _leyendo = false;
  DateTime? _cuando;
  Timer? _reloj;
  final Set<String> _abiertas = {}; // partes con su lista de procesos a la vista

  // un color fijo por parte de Halo (asi se reconoce igual en las tres barras)
  static const _colores = <String, Color>{
    'Cerebro de Halo': Color(0xFF4DB6AC),
    'Modelo grande (Gemma)': Color(0xFF7986CB),
    'Modelo local (Ollama)': Color(0xFF9575CD),
    'Voz y otros procesos de Halo': Color(0xFFFFB74D),
    'Navegador de Halo (WhatsApp, Discord)': Color(0xFF4FC3F7),
  };
  static const _grises = [Color(0xFF9E9E9E), Color(0xFF7E7E7E), Color(0xFF666666), Color(0xFF545454), Color(0xFF444444)];

  @override
  void initState() {
    super.initState();
    unawaited(_leer());
    _reloj = Timer.periodic(const Duration(seconds: 15), (_) => _leer());
  }

  @override
  void dispose() {
    _reloj?.cancel();
    super.dispose();
  }

  /// Al abrir sale al instante la ultima medicion de la PC (y la PC la renueva detras); el boton Refrescar mide ya.
  Future<void> _leer({bool fresco = false}) async {
    if (_leyendo || widget.s.conexion.estado != EstadoConexion.conectado) return;
    setState(() => _leyendo = true);
    try {
      final d = Map<String, dynamic>.from(
          await widget.s.conexion.get('/pc/recursos', fresco ? {'fresco': '1'} : null) as Map);
      if (mounted) {
        setState(() {
          _datos = d;
          _error = null;
          final medido = (d['medido'] as num?)?.toDouble();
          _cuando = medido == null
              ? DateTime.now()
              : DateTime.fromMillisecondsSinceEpoch((medido * 1000).round());
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = 'No pude leer el uso de la PC');
    } finally {
      if (mounted) setState(() => _leyendo = false);
    }
  }

  static double _n(dynamic v) => (v as num?)?.toDouble() ?? 0;
  static String _gb(dynamic v) => '${_n(v).toStringAsFixed(1)} GB';

  List<Color> _coloresDe(List<Map<String, dynamic>> partes) {
    var g = 0;
    return [
      for (final p in partes)
        p['halo'] == true ? (_colores[p['nombre']] ?? Colors.tealAccent) : _grises[g++ % _grises.length]
    ];
  }

  /// Una barra apilada: cada parte con su ancho; lo que sobra es lo libre.
  Widget _barra(List<double> valores, List<Color> colores, double total, {String? Function(int)? ayuda}) {
    final tema = Theme.of(context);
    final suma = valores.fold<double>(0, (a, b) => a + b);
    final escala = suma > total ? suma : total; // lo que suma cada programa puede pasar un poco del total
    return ClipRRect(
      borderRadius: BorderRadius.circular(6),
      child: SizedBox(
        height: 22,
        child: LayoutBuilder(builder: (_, c) {
          final ancho = c.maxWidth - 1;
          return Row(children: [
            for (var i = 0; i < valores.length; i++)
              Tooltip(
                message: ayuda?.call(i) ?? '',
                child: Container(
                    width: escala <= 0 ? 0 : (ancho * valores[i] / escala).clamp(0, ancho).toDouble(),
                    color: colores[i]),
              ),
            Expanded(child: Container(color: tema.colorScheme.surfaceContainerHighest)),
          ]);
        }),
      ),
    );
  }

  Widget _titulo(String t, String derecha) {
    final tema = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Row(children: [
        Expanded(child: Text(t, style: tema.textTheme.titleSmall)),
        Text(derecha, style: tema.textTheme.bodySmall),
      ]),
    );
  }

  /// Una parte en la lista: color, nombre, cuánto usa; tocándola se ven sus procesos.
  Widget _parte(String clave, Map<String, dynamic> p, Color color, String valor, String Function(Map) deProceso) {
    final tema = Theme.of(context);
    final procesos = [for (final x in (p['procesos'] as List? ?? [])) Map<String, dynamic>.from(x as Map)];
    final abierta = _abiertas.contains(clave);
    final n = (p['n'] as num?)?.toInt();
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      InkWell(
        onTap: procesos.isEmpty ? null : () => setState(() => abierta ? _abiertas.remove(clave) : _abiertas.add(clave)),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Row(children: [
            Container(width: 10, height: 10, decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
            const SizedBox(width: 8),
            Expanded(
              child: Text(n != null && n > 1 ? '${p['nombre']} ($n procesos)' : '${p['nombre']}',
                  style: tema.textTheme.bodyMedium),
            ),
            Text(valor, style: tema.textTheme.bodyMedium),
            if (procesos.isNotEmpty) Icon(abierta ? Icons.expand_less : Icons.expand_more, size: 18),
          ]),
        ),
      ),
      if (abierta)
        for (final x in procesos)
          Padding(
            padding: const EdgeInsets.only(left: 18, bottom: 2),
            child: Text('${x['nombre']} · pid ${x['pid']} · ${deProceso(x)}', style: tema.textTheme.bodySmall),
          ),
    ]);
  }

  Widget _ram(Map<String, dynamic> m) {
    final partes = [for (final p in (m['partes'] as List)) Map<String, dynamic>.from(p as Map)];
    final colores = _coloresDe(partes);
    final halo = partes.where((p) => p['halo'] == true).fold<double>(0, (a, p) => a + _n(p['gb']));
    final tema = Theme.of(context);
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _titulo('Memoria RAM', '${_gb(m['usado_gb'])} de ${_n(m['total_gb']).toStringAsFixed(0)} GB'),
      _barra([for (final p in partes) _n(p['gb'])], colores, _n(m['total_gb']),
          ayuda: (i) => '${partes[i]['nombre']}: ${_gb(partes[i]['gb'])}'),
      const SizedBox(height: 4),
      Text('Halo usa ${halo.toStringAsFixed(1)} GB · libre ${_gb(m['libre_gb'])} · '
          'archivo de paginación ${_gb(m['paginacion_gb'])}', style: tema.textTheme.bodySmall),
      const SizedBox(height: 4),
      for (var i = 0; i < partes.length; i++)
        _parte('ram-${partes[i]['nombre']}', partes[i], colores[i],
            '${_gb(partes[i]['gb'])}${_n(partes[i]['cpu']) >= 0.5 ? ' · CPU ${_n(partes[i]['cpu']).toStringAsFixed(0)}%' : ''}',
            (x) => '${x['mb']} MB${_n(x['cpu']) >= 0.5 ? ' · CPU ${_n(x['cpu']).toStringAsFixed(1)}%' : ''}'),
    ]);
  }

  Widget _cpu(Map<String, dynamic> c) {
    final partes = [for (final p in (c['partes'] as List)) Map<String, dynamic>.from(p as Map)];
    final colores = _coloresDe(partes);
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _titulo('Procesador (CPU)', '${_n(c['uso_pct']).toStringAsFixed(0)}% de ${c['nucleos']} núcleos'),
      _barra([for (final p in partes) _n(p['pct'])], colores, 100,
          ayuda: (i) => '${partes[i]['nombre']}: ${_n(partes[i]['pct']).toStringAsFixed(1)}%'),
      const SizedBox(height: 4),
      Text('Halo usa ${_n(c['halo_pct']).toStringAsFixed(1)}%', style: Theme.of(context).textTheme.bodySmall),
      for (var i = 0; i < partes.length; i++)
        _parte('cpu-${partes[i]['nombre']}', partes[i], colores[i], '${_n(partes[i]['pct']).toStringAsFixed(1)}%',
            (_) => ''),
    ]);
  }

  Widget _gpu(Map<String, dynamic> g) {
    final partes = [for (final p in (g['partes'] as List)) Map<String, dynamic>.from(p as Map)];
    final colores = _coloresDe(partes);
    final extra = [
      if (g['uso_pct'] != null) 'uso ${_n(g['uso_pct']).toStringAsFixed(0)}%',
      if (g['temp_c'] != null) '${_n(g['temp_c']).toStringAsFixed(0)} °C',
      if (g['watts'] != null) '${_n(g['watts']).toStringAsFixed(0)} W',
      'libre ${_gb(g['libre_gb'])}',
    ];
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _titulo('Tarjeta de video (${g['nombre']})', '${_gb(g['usado_gb'])} de ${_n(g['total_gb']).toStringAsFixed(0)} GB'),
      _barra([for (final p in partes) _n(p['gb'])], colores, _n(g['total_gb']),
          ayuda: (i) => '${partes[i]['nombre']}: ${_gb(partes[i]['gb'])}'),
      const SizedBox(height: 4),
      Text(extra.join(' · '), style: Theme.of(context).textTheme.bodySmall),
      for (var i = 0; i < partes.length; i++)
        _parte('gpu-${partes[i]['nombre']}', partes[i], colores[i], _gb(partes[i]['gb']), (x) => '${x['vram_mb']} MB'),
    ]);
  }

  Widget _modelos(List modelos) {
    final tema = Theme.of(context);
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _titulo('Modelos cargados ahora', '${modelos.length}'),
      if (modelos.isEmpty) Text('Ninguno: se cargan cuando hablas con Halo.', style: tema.textTheme.bodySmall),
      for (final m in modelos.map((x) => Map<String, dynamic>.from(x as Map)))
        Padding(
          padding: const EdgeInsets.only(bottom: 6),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${m['nombre']}', style: tema.textTheme.bodyMedium),
            Text(
                [
                  if (m['vram_gb'] != null) 'tarjeta ${_gb(m['vram_gb'])}',
                  if (m['ram_gb'] != null) 'RAM ${_gb(m['ram_gb'])}',
                  if ((m['detalle'] ?? '').toString().isNotEmpty) '${m['detalle']}',
                ].join(' · '),
                style: tema.textTheme.bodySmall),
          ]),
        ),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final d = _datos;
    final tema = Theme.of(context);
    final hace = _cuando == null ? null : DateTime.now().difference(_cuando!).inSeconds.clamp(0, 86400);
    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 4, 4, 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Expanded(
              child: Text(
                  _leyendo
                      ? 'Midiendo...'
                      : hace == null
                          ? (_error ?? '')
                          : 'Medido hace $hace s${d?['tardo_s'] != null ? ' (tardó ${d!['tardo_s']} s)' : ''}',
                  style: tema.textTheme.bodySmall),
            ),
            IconButton(
              tooltip: 'Refrescar',
              onPressed: _leyendo ? null : () => _leer(fresco: true),
              icon: _leyendo
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.refresh),
            ),
          ]),
          Padding(
            padding: const EdgeInsets.only(right: 8),
            child: d == null
                ? Text(_error ?? 'Leyendo el uso de la PC...')
                : Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                    _ram(Map<String, dynamic>.from(d['ram'] as Map)),
                    const Divider(height: 24),
                    if (d['cpu'] != null) ...[
                      _cpu(Map<String, dynamic>.from(d['cpu'] as Map)),
                      const Divider(height: 24),
                    ],
                    if (d['gpu'] != null) ...[
                      _gpu(Map<String, dynamic>.from(d['gpu'] as Map)),
                      if ((d['gpu'] as Map)['por_programa'] != true)
                        Text('Windows no dio la memoria de video por programa esta vez.',
                            style: tema.textTheme.bodySmall),
                    ] else
                      const Text('No pude leer la tarjeta de video'),
                    const Divider(height: 24),
                    _modelos(d['modelos'] as List? ?? []),
                    if (_error != null) Text(_error!, style: tema.textTheme.bodySmall),
                  ]),
          ),
        ]),
      ),
    );
  }
}
