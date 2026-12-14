import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart';

String tamano(num bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  if (bytes < 1024 * 1024 * 1024) return '${(bytes / 1024 / 1024).toStringAsFixed(1)} MB';
  return '${(bytes / 1024 / 1024 / 1024).toStringAsFixed(2)} GB';
}

/// Cuanto ocupa la memoria, que hay dentro, y exportar / importar el archivo completo.
class EspacioPantalla extends StatefulWidget {
  final Servicios s;
  const EspacioPantalla(this.s, {super.key});

  @override
  State<EspacioPantalla> createState() => _EspacioPantallaState();
}

class _EspacioPantallaState extends State<EspacioPantalla> {
  Map<String, dynamic>? _e;
  String? _error;
  bool _ocupado = false;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final e = await widget.s.conexion.get('/memoria/estadisticas');
      if (mounted) setState(() => _e = Map<String, dynamic>.from(e as Map));
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  /// Pide a la PC un enlace de un solo uso y lo abre en el navegador del telefono.
  Future<void> _abrirEnlace(String accion) async {
    setState(() => _ocupado = true);
    try {
      final r = await widget.s.conexion.post('/memoria/enlace?accion=$accion', {});
      final url = Uri.parse('${widget.s.ajustes.servidor}${r['ruta']}');
      await launchUrl(url, mode: LaunchMode.externalApplication);
      if (accion == 'exportar') {
        _aviso('Descargando la memoria completa (.zip) en tu carpeta Descargas');
      }
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _optimizar() async {
    setState(() => _ocupado = true);
    try {
      await widget.s.conexion.post('/mantenimiento', {}, espera: const Duration(minutes: 5));
      await _cargar();
      _aviso('Memoria optimizada');
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  @override
  Widget build(BuildContext context) {
    final e = _e;
    final tema = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Espacio de la memoria')),
      body: e == null
          ? Center(child: _error != null ? Text(_error!) : const CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _cargar,
              child: ListView(padding: const EdgeInsets.all(16), children: [
                if (_ocupado) const LinearProgressIndicator(),
                _Total(e),
                const SizedBox(height: 16),
                Text('Que hay guardado', style: tema.textTheme.titleMedium),
                _fila('Recuerdos', '${e['recuerdos']}', detalle: _tipos(e)),
                _fila('Fijados', '${e['fijos']}'),
                _fila('Conversaciones recientes', '${e['conversaciones']}'),
                _fila('Conversaciones archivadas', '${e['conversaciones_archivadas']}',
                    detalle: '${e['dias_archivados']} dias, texto completo comprimido '
                        '(${tamano((e['bytes'] as Map)['archivo'] as num)})'),
                _fila('Fotos', '${e['fotos']}'),
                if ((e['sin_vector'] as num? ?? 0) > 0)
                  _fila('Pendientes de indexar', '${e['sin_vector']}', detalle: 'se completan solos'),
                const SizedBox(height: 16),
                Text('Velocidad', style: tema.textTheme.titleMedium),
                _fila('Busqueda en memoria',
                    e['ms_busqueda'] == null ? 'aun sin medir' : '${e['ms_busqueda']} ms'),
                _fila('Indice en RAM de la PC', tamano(((e['indice_ram_kb'] as num) * 1024).round())),
                _fila('Ultima optimizacion', _fecha(e['ultimo_mantenimiento'] as String?)),
                const SizedBox(height: 20),
                FilledButton.icon(
                  onPressed: _ocupado ? null : () => _abrirEnlace('exportar'),
                  icon: const Icon(Icons.download),
                  label: const Text('Exportar memoria completa (.zip)'),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: _ocupado ? null : () => _abrirEnlace('importar'),
                  icon: const Icon(Icons.upload),
                  label: const Text('Importar memoria'),
                ),
                const SizedBox(height: 8),
                TextButton.icon(
                  onPressed: _ocupado ? null : _optimizar,
                  icon: const Icon(Icons.auto_fix_high),
                  label: const Text('Optimizar ahora'),
                ),
                const SizedBox(height: 12),
                Text(
                  'El .zip trae la base completa (recuerdos, vectores, conversaciones y archivo) y las fotos. '
                  'Al importar puedes combinar (sin duplicar) o reemplazar; antes de reemplazar se guarda '
                  'una copia de lo actual en la PC.',
                  style: tema.textTheme.bodySmall,
                ),
              ]),
            ),
    );
  }

  String _tipos(Map e) {
    final t = Map<String, dynamic>.from(e['por_tipo'] as Map? ?? {});
    final nombres = {'hecho': 'datos', 'diario': 'resumenes de dia', 'nota': 'notas'};
    return t.entries.map((x) => '${x.value} ${nombres[x.key] ?? x.key}').join(' · ');
  }

  String _fecha(String? iso) {
    if (iso == null) return 'todavia no';
    final d = DateTime.tryParse(iso);
    if (d == null) return iso;
    return '${d.day}/${d.month}/${d.year} ${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';
  }

  Widget _fila(String titulo, String valor, {String? detalle}) => ListTile(
        dense: true,
        contentPadding: EdgeInsets.zero,
        title: Text(titulo),
        subtitle: detalle == null || detalle.isEmpty ? null : Text(detalle),
        trailing: Text(valor, style: const TextStyle(fontWeight: FontWeight.w600)),
      );
}

/// Barra con el total y en que se va el espacio.
class _Total extends StatelessWidget {
  final Map<String, dynamic> e;
  const _Total(this.e);

  @override
  Widget build(BuildContext context) {
    final b = Map<String, dynamic>.from(e['bytes'] as Map);
    final base = (b['base'] as num) + (b['wal'] as num);
    final fotos = b['fotos'] as num;
    final total = math.max(1, base + fotos);
    final esquema = Theme.of(context).colorScheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Ocupa ${tamano(base + fotos)}', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: Row(children: [
              Expanded(flex: math.max(1, (base * 1000 / total).round()),
                  child: Container(height: 12, color: esquema.primary)),
              Expanded(flex: math.max(1, (fotos * 1000 / total).round()),
                  child: Container(height: 12, color: esquema.tertiary)),
            ]),
          ),
          const SizedBox(height: 8),
          Wrap(spacing: 16, children: [
            _leyenda(esquema.primary, 'Base ${tamano(base)}'),
            _leyenda(esquema.tertiary, 'Fotos ${tamano(fotos)}'),
            Text('+ respaldos ${tamano(b['respaldos'] as num)}', style: const TextStyle(fontSize: 12)),
          ]),
        ]),
      ),
    );
  }

  Widget _leyenda(Color c, String t) => Row(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 10, height: 10, color: c),
        const SizedBox(width: 4),
        Text(t, style: const TextStyle(fontSize: 12)),
      ]);
}

/// Mapa de recuerdos: cada punto es un recuerdo y las lineas unen los que hablan de lo mismo.
class MapaPantalla extends StatefulWidget {
  final Servicios s;
  const MapaPantalla(this.s, {super.key});

  @override
  State<MapaPantalla> createState() => _MapaPantallaState();
}

class _MapaPantallaState extends State<MapaPantalla> {
  List<Map<String, dynamic>> _nodos = [];
  List<Map<String, dynamic>> _aristas = [];
  List<Map<String, dynamic>> _grupos = [];
  int? _elegido;
  int? _grupoElegido;
  String? _error;
  bool _cargando = true;
  final _vista = TransformationController();

  static const _lado = 1200.0;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final g = await widget.s.conexion.get('/memoria/grafo', {'maximo': '300'});
      if (!mounted) return;
      setState(() {
        _nodos = List<Map<String, dynamic>>.from((g['nodos'] as List).map((x) => Map<String, dynamic>.from(x)));
        _aristas = List<Map<String, dynamic>>.from((g['aristas'] as List).map((x) => Map<String, dynamic>.from(x)));
        _grupos = List<Map<String, dynamic>>.from((g['grupos'] as List).map((x) => Map<String, dynamic>.from(x)));
        _cargando = false;
      });
    } catch (e) {
      if (mounted) setState(() {
        _error = '$e';
        _cargando = false;
      });
    }
  }

  static Color colorGrupo(int g) =>
      HSVColor.fromAHSV(1, (g * 137.508) % 360, 0.55, 0.95).toColor();

  void _tocar(TapUpDetails d) {
    final p = d.localPosition;
    int? mejor;
    double dist = 28;
    for (var i = 0; i < _nodos.length; i++) {
      final n = _nodos[i];
      final dx = (n['x'] as num) * _lado - p.dx;
      final dy = (n['y'] as num) * _lado - p.dy;
      final dd = math.sqrt(dx * dx + dy * dy);
      if (dd < dist) {
        dist = dd;
        mejor = i;
      }
    }
    setState(() => _elegido = mejor);
  }

  @override
  Widget build(BuildContext context) {
    final elegido = _elegido == null ? null : _nodos[_elegido!];
    return Scaffold(
      appBar: AppBar(title: Text('Mapa de recuerdos (${_nodos.length})')),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Text(_error!))
              : _nodos.isEmpty
                  ? const Center(child: Text('Todavia no hay recuerdos para dibujar.'))
                  : Column(children: [
                      SizedBox(
                        height: 44,
                        child: ListView(
                          scrollDirection: Axis.horizontal,
                          padding: const EdgeInsets.symmetric(horizontal: 8),
                          children: [
                            Padding(
                              padding: const EdgeInsets.all(4),
                              child: ChoiceChip(
                                label: const Text('Todos'),
                                selected: _grupoElegido == null,
                                onSelected: (_) => setState(() => _grupoElegido = null),
                              ),
                            ),
                            for (final g in _grupos.where((g) => (g['tamano'] as num) > 1).take(12))
                              Padding(
                                padding: const EdgeInsets.all(4),
                                child: ChoiceChip(
                                  avatar: CircleAvatar(backgroundColor: colorGrupo(g['id'] as int), radius: 6),
                                  label: Text('${g['nombre']} (${g['tamano']})',
                                      overflow: TextOverflow.ellipsis),
                                  selected: _grupoElegido == g['id'],
                                  onSelected: (_) => setState(() => _grupoElegido = g['id'] as int),
                                ),
                              ),
                          ],
                        ),
                      ),
                      Expanded(
                        child: InteractiveViewer(
                          transformationController: _vista,
                          constrained: false,
                          minScale: 0.2,
                          maxScale: 6,
                          boundaryMargin: const EdgeInsets.all(400),
                          child: GestureDetector(
                            onTapUp: _tocar,
                            child: CustomPaint(
                              size: const Size(_lado, _lado),
                              painter: _PintorMapa(_nodos, _aristas, _elegido, _grupoElegido),
                            ),
                          ),
                        ),
                      ),
                      if (elegido != null)
                        Card(
                          margin: const EdgeInsets.all(12),
                          child: ListTile(
                            leading: CircleAvatar(backgroundColor: colorGrupo(elegido['grupo'] as int), radius: 8),
                            title: Text(elegido['texto'] as String),
                            subtitle: Text([
                              if (elegido['tipo'] == 'diario') 'resumen del dia',
                              'confirmado ${elegido['peso']} ${elegido['peso'] == 1 ? 'vez' : 'veces'}',
                              if (elegido['fijo'] == 1) 'fijado',
                            ].join(' · ')),
                            trailing: IconButton(
                                icon: const Icon(Icons.close), onPressed: () => setState(() => _elegido = null)),
                          ),
                        ),
                    ]),
    );
  }
}

class _PintorMapa extends CustomPainter {
  final List<Map<String, dynamic>> nodos;
  final List<Map<String, dynamic>> aristas;
  final int? elegido;
  final int? grupo;
  _PintorMapa(this.nodos, this.aristas, this.elegido, this.grupo);

  @override
  void paint(Canvas canvas, Size size) {
    Offset pos(int i) => Offset((nodos[i]['x'] as num) * size.width, (nodos[i]['y'] as num) * size.height);
    bool visible(int i) => grupo == null || nodos[i]['grupo'] == grupo;

    final linea = Paint()..strokeWidth = 1.2;
    for (final a in aristas) {
      final i = a['a'] as int, j = a['b'] as int;
      final resaltada = elegido != null && (i == elegido || j == elegido);
      final apagada = !visible(i) || !visible(j);
      final s = (a['s'] as num).toDouble();
      linea.color = (resaltada ? Colors.white : Colors.white54)
          .withValues(alpha: apagada ? 0.04 : (resaltada ? 0.9 : (0.10 + (s - 0.5) * 0.8).clamp(0.08, 0.5).toDouble()));
      linea.strokeWidth = resaltada ? 2.2 : 1.0;
      canvas.drawLine(pos(i), pos(j), linea);
    }
    final punto = Paint();
    for (var i = 0; i < nodos.length; i++) {
      final n = nodos[i];
      final r = 5.0 + math.min(10, math.sqrt((n['peso'] as num).toDouble()) * 2.5) + (n['fijo'] == 1 ? 3 : 0);
      punto.color = _MapaPantallaState.colorGrupo(n['grupo'] as int).withValues(alpha: visible(i) ? 1 : 0.15);
      canvas.drawCircle(pos(i), r, punto);
      if (n['tipo'] == 'diario') {
        canvas.drawCircle(pos(i), r + 2.5, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.2
          ..color = Colors.white70.withValues(alpha: visible(i) ? 0.8 : 0.1));
      }
      if (i == elegido) {
        canvas.drawCircle(pos(i), r + 5, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.5
          ..color = Colors.white);
      }
    }
  }

  @override
  bool shouldRepaint(_PintorMapa old) =>
      old.elegido != elegido || old.grupo != grupo || old.nodos != nodos || old.aristas != aristas;
}
