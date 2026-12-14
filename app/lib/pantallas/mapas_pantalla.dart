import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../main.dart';

const double _lado = 1200;

Color colorGrupo(int g) => HSVColor.fromAHSV(1, (g * 137.508) % 360, 0.55, 0.95).toColor();

const Map<String, Color> coloresTipo = {
  'persona': Color(0xFF64B5F6),
  'lugar': Color(0xFF81C784),
  'organizacion': Color(0xFFFFB74D),
  'mascota': Color(0xFFF06292),
  'objeto': Color(0xFFA1887F),
  'evento': Color(0xFFBA68C8),
  'tema': Color(0xFF4DD0E1),
  'otro': Color(0xFF90A4AE),
};

const Map<String, String> nombresTipo = {
  'persona': 'Personas',
  'lugar': 'Lugares',
  'organizacion': 'Organizaciones',
  'mascota': 'Mascotas',
  'objeto': 'Objetos',
  'evento': 'Eventos',
  'tema': 'Temas',
  'otro': 'Otros',
};

List<Map<String, dynamic>> _lista(dynamic x) =>
    List<Map<String, dynamic>>.from((x as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)));

int? _masCercano(List<Map<String, dynamic>> nodos, Offset p, {double radio = 30}) {
  int? mejor;
  var dist = radio;
  for (var i = 0; i < nodos.length; i++) {
    final dx = (nodos[i]['x'] as num) * _lado - p.dx;
    final dy = (nodos[i]['y'] as num) * _lado - p.dy;
    final d = math.sqrt(dx * dx + dy * dy);
    if (d < dist) {
      dist = d;
      mejor = i;
    }
  }
  return mejor;
}

Offset _pos(Map<String, dynamic> n) => Offset((n['x'] as num) * _lado, (n['y'] as num) * _lado);

void _texto(Canvas c, String t, Offset centro, {double tam = 13, Color color = Colors.white, bool fondo = false}) {
  final tp = TextPainter(
    text: TextSpan(text: t, style: TextStyle(color: color, fontSize: tam)),
    textDirection: TextDirection.ltr,
    maxLines: 1,
    ellipsis: '…',
  )..layout(maxWidth: 220);
  final o = centro - Offset(tp.width / 2, tp.height / 2);
  if (fondo) {
    c.drawRRect(
      RRect.fromRectAndRadius(Rect.fromLTWH(o.dx - 4, o.dy - 2, tp.width + 8, tp.height + 4), const Radius.circular(4)),
      Paint()..color = const Color(0xCC111111),
    );
  }
  tp.paint(c, o);
}

// ======================================================================= GRAFO
/// Grafo de conocimiento: quien es quien y como se relaciona (lo exacto).
class GrafoPantalla extends StatefulWidget {
  final Servicios s;
  const GrafoPantalla(this.s, {super.key});

  @override
  State<GrafoPantalla> createState() => _GrafoPantallaState();
}

class _GrafoPantallaState extends State<GrafoPantalla> {
  List<Map<String, dynamic>> _ents = [];
  List<Map<String, dynamic>> _rels = [];
  Map<String, dynamic>? _stats;
  Map<String, dynamic>? _detalle;
  int? _elegido;
  String? _tipo;
  String? _error;
  bool _cargando = true;
  final _vista = TransformationController();

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    setState(() => _cargando = true);
    try {
      final c = widget.s.conexion;
      final g = await c.get('/memoria/conocimiento', {'maximo': '150'});
      final e = await c.get('/memoria/estadisticas');
      if (!mounted) return;
      setState(() {
        _ents = _lista(g['entidades']);
        _rels = _lista(g['relaciones']);
        _stats = (e as Map)['grafo'] == null ? null : Map<String, dynamic>.from(e['grafo'] as Map);
        _cargando = false;
        _error = null;
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = '$e';
          _cargando = false;
        });
      }
    }
  }

  Future<void> _elegir(int? i) async {
    setState(() {
      _elegido = i;
      _detalle = null;
    });
    if (i == null) return;
    try {
      final d = await widget.s.conexion.get('/memoria/entidad/${_ents[i]['id']}');
      if (mounted && _elegido == i) setState(() => _detalle = Map<String, dynamic>.from(d as Map));
    } catch (_) {}
  }

  void _irA(int entidadId) {
    final i = _ents.indexWhere((e) => e['id'] == entidadId);
    if (i >= 0) _elegir(i);
  }

  Future<void> _enlazarYa() async {
    try {
      await widget.s.conexion.post('/memoria/enlazar', {});
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text('Enlazando en segundo plano. Desliza hacia abajo en un momento para ver el resultado.')));
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final tipos = <String>{for (final e in _ents) e['tipo'] as String};
    final st = _stats;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Grafo de conocimiento'),
        actions: [IconButton(onPressed: _cargar, icon: const Icon(Icons.refresh))],
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Text(_error!))
              : Column(children: [
                  if (st != null)
                    Padding(
                      padding: const EdgeInsets.fromLTRB(16, 8, 8, 0),
                      child: Row(children: [
                        Expanded(
                          child: Text(
                            '${st['entidades']} entidades · ${st['relaciones']} relaciones'
                            '${(st['por_enlazar'] as num? ?? 0) > 0 ? ' · ${st['por_enlazar']} recuerdos por enlazar' : ''}',
                            style: Theme.of(context).textTheme.bodySmall,
                          ),
                        ),
                        if ((st['por_enlazar'] as num? ?? 0) > 0)
                          TextButton(onPressed: _enlazarYa, child: const Text('Enlazar ya')),
                      ]),
                    ),
                  SizedBox(
                    height: 44,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                      children: [
                        Padding(
                          padding: const EdgeInsets.all(4),
                          child: ChoiceChip(
                              label: const Text('Todo'),
                              selected: _tipo == null,
                              onSelected: (_) => setState(() => _tipo = null)),
                        ),
                        for (final t in tipos)
                          Padding(
                            padding: const EdgeInsets.all(4),
                            child: ChoiceChip(
                              avatar: CircleAvatar(backgroundColor: coloresTipo[t] ?? Colors.grey, radius: 6),
                              label: Text(nombresTipo[t] ?? t),
                              selected: _tipo == t,
                              onSelected: (_) => setState(() => _tipo = t),
                            ),
                          ),
                      ],
                    ),
                  ),
                  Expanded(
                    child: _ents.length <= 1
                        ? const Padding(
                            padding: EdgeInsets.all(24),
                            child: Center(
                              child: Text(
                                'Todavia no hay relaciones. Cuando cuentes cosas tuyas ("mi esposa se llama...", '
                                '"trabajo en..."), el asistente las enlaza aqui solo, en sus ratos libres.',
                                textAlign: TextAlign.center,
                              ),
                            ),
                          )
                        : InteractiveViewer(
                            transformationController: _vista,
                            constrained: false,
                            minScale: 0.2,
                            maxScale: 6,
                            boundaryMargin: const EdgeInsets.all(400),
                            child: GestureDetector(
                              onTapUp: (d) => _elegir(_masCercano(_ents, d.localPosition, radio: 36)),
                              child: CustomPaint(
                                size: const Size(_lado, _lado),
                                painter: _PintorGrafo(_ents, _rels, _elegido, _tipo),
                              ),
                            ),
                          ),
                  ),
                  if (_elegido != null) _panel(context),
                ]),
    );
  }

  Widget _panel(BuildContext context) {
    final e = _ents[_elegido!];
    final d = _detalle;
    return Card(
      margin: const EdgeInsets.all(10),
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.of(context).size.height * 0.38),
        child: ListView(padding: const EdgeInsets.all(12), shrinkWrap: true, children: [
          Row(children: [
            CircleAvatar(backgroundColor: coloresTipo[e['tipo']] ?? Colors.grey, radius: 8),
            const SizedBox(width: 8),
            Expanded(child: Text('${e['nombre']}', style: Theme.of(context).textTheme.titleMedium)),
            Text(nombresTipo[e['tipo']] ?? '${e['tipo']}', style: Theme.of(context).textTheme.bodySmall),
            IconButton(icon: const Icon(Icons.close), onPressed: () => _elegir(null)),
          ]),
          if (d == null) const LinearProgressIndicator(),
          if (d != null) ...[
            for (final r in _lista(d['relaciones']))
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                leading: const Icon(Icons.arrow_right_alt, size: 18),
                title: Text('${r['de']}  ${(r['tipo'] as String).replaceAll('_', ' ')}  ${r['a']}'),
                trailing: (r['n'] as num) > 1 ? Text('x${r['n']}') : null,
                onTap: () => _irA((r['origen'] == e['id'] ? r['destino'] : r['origen']) as int),
              ),
            if (_lista(d['recuerdos']).isNotEmpty) ...[
              const Divider(),
              Text('Recuerdos que lo mencionan', style: Theme.of(context).textTheme.labelLarge),
              for (final r in _lista(d['recuerdos']))
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Text('• ${r['texto']}'),
                ),
            ],
          ],
        ]),
      ),
    );
  }
}

class _PintorGrafo extends CustomPainter {
  final List<Map<String, dynamic>> ents;
  final List<Map<String, dynamic>> rels;
  final int? elegido;
  final String? tipo;
  _PintorGrafo(this.ents, this.rels, this.elegido, this.tipo);

  @override
  void paint(Canvas canvas, Size size) {
    final indice = {for (var i = 0; i < ents.length; i++) ents[i]['id'] as int: i};
    bool visible(int i) => tipo == null || ents[i]['tipo'] == tipo || ents[i]['es_usuario'] == true;
    double radio(int i) =>
        ents[i]['es_usuario'] == true ? 16.0 : 7.0 + math.min(9.0, math.sqrt((ents[i]['grado'] as num).toDouble()) * 2.5);

    final pocas = rels.length <= 40;
    final linea = Paint()..strokeWidth = 1.2;
    for (final r in rels) {
      final a = indice[r['a']], b = indice[r['b']];
      if (a == null || b == null) continue;
      final marcada = elegido != null && (a == elegido || b == elegido);
      final apagada = !visible(a) || !visible(b) || (elegido != null && !marcada);
      linea
        ..color = Colors.white.withValues(alpha: apagada ? 0.07 : (marcada ? 0.9 : 0.35))
        ..strokeWidth = marcada ? 2.2 : 1.2;
      final pa = _pos(ents[a]), pb = _pos(ents[b]);
      final dir = pb - pa;
      final largo = dir.distance;
      if (largo < 1) continue;
      final u = dir / largo;
      final fin = pb - u * (radio(b) + 3);
      canvas.drawLine(pa + u * radio(a), fin, linea);
      // punta de flecha: la relacion va de "a" hacia "b"
      final n = Offset(-u.dy, u.dx);
      final punta = Path()
        ..moveTo(fin.dx, fin.dy)
        ..lineTo((fin - u * 8 + n * 4).dx, (fin - u * 8 + n * 4).dy)
        ..lineTo((fin - u * 8 - n * 4).dx, (fin - u * 8 - n * 4).dy)
        ..close();
      canvas.drawPath(punta, Paint()..color = linea.color);
      if (marcada || (pocas && !apagada && elegido == null)) {
        _texto(canvas, (r['tipo'] as String).replaceAll('_', ' '), (pa + pb) / 2,
            tam: 11, color: Colors.white70, fondo: true);
      }
    }
    for (var i = 0; i < ents.length; i++) {
      final e = ents[i];
      final p = _pos(e);
      final vis = visible(i) && (elegido == null || i == elegido || _vecino(i, indice));
      final color = coloresTipo[e['tipo']] ?? Colors.grey;
      canvas.drawCircle(p, radio(i), Paint()..color = color.withValues(alpha: vis ? 1 : 0.18));
      if (i == elegido) {
        canvas.drawCircle(p, radio(i) + 5, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.5
          ..color = Colors.white);
      }
      if (vis) {
        _texto(canvas, '${e['nombre']}', p + Offset(0, radio(i) + 10),
            tam: e['es_usuario'] == true ? 15 : 12.5, fondo: true);
      }
    }
  }

  bool _vecino(int i, Map<int, int> indice) {
    for (final r in rels) {
      final a = indice[r['a']], b = indice[r['b']];
      if ((a == elegido && b == i) || (b == elegido && a == i)) return true;
    }
    return false;
  }

  @override
  bool shouldRepaint(_PintorGrafo old) =>
      old.elegido != elegido || old.tipo != tipo || old.ents != ents || old.rels != rels;
}

// ======================================================================= VECTORES
/// Mapa de vectores: la proyeccion real del significado de cada recuerdo (lo parecido).
class VectoresPantalla extends StatefulWidget {
  final Servicios s;
  const VectoresPantalla(this.s, {super.key});

  @override
  State<VectoresPantalla> createState() => _VectoresPantallaState();
}

class _VectoresPantallaState extends State<VectoresPantalla> {
  List<Map<String, dynamic>> _puntos = [];
  List<Map<String, dynamic>> _vecinos = [];
  List<Map<String, dynamic>> _grupos = [];
  Map<String, dynamic>? _consulta;
  double _explicado = 0;
  int? _elegido;
  bool _lineas = true;
  bool _cargando = true;
  String? _error;
  final _buscar = TextEditingController();
  final _vista = TransformationController();

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    setState(() => _cargando = true);
    try {
      final q = _buscar.text.trim();
      final v = await widget.s.conexion.get('/memoria/vectores', {'maximo': '400', if (q.isNotEmpty) 'q': q});
      if (!mounted) return;
      setState(() {
        _puntos = _lista(v['puntos']);
        _vecinos = _lista(v['vecinos']);
        _grupos = _lista(v['grupos']);
        _consulta = v['consulta'] == null ? null : Map<String, dynamic>.from(v['consulta'] as Map);
        _explicado = (v['explicado'] as num? ?? 0).toDouble();
        _elegido = null;
        _cargando = false;
        _error = null;
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = '$e';
          _cargando = false;
        });
      }
    }
  }

  List<MapEntry<int, double>> _vecinosDe(int i) {
    final out = <MapEntry<int, double>>[];
    for (final v in _vecinos) {
      if (v['a'] == i) out.add(MapEntry(v['b'] as int, (v['s'] as num).toDouble()));
      if (v['b'] == i) out.add(MapEntry(v['a'] as int, (v['s'] as num).toDouble()));
    }
    out.sort((x, y) => y.value.compareTo(x.value));
    return out;
  }

  @override
  Widget build(BuildContext context) {
    final el = _elegido == null ? null : _puntos[_elegido!];
    return Scaffold(
      appBar: AppBar(title: Text('Mapa de vectores (${_puntos.length})')),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: TextField(
            controller: _buscar,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => _cargar(),
            decoration: InputDecoration(
              prefixIcon: const Icon(Icons.my_location),
              hintText: 'Escribe algo para ver donde cae',
              isDense: true,
              suffixIcon: _buscar.text.isEmpty
                  ? null
                  : IconButton(
                      icon: const Icon(Icons.clear),
                      onPressed: () {
                        _buscar.clear();
                        _cargar();
                      }),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(24)),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 8, 0),
          child: Row(children: [
            Expanded(
              child: Text(
                _puntos.isEmpty
                    ? ''
                    : 'Cada punto es un recuerdo; cerca = parecido en significado. '
                        'Vista 2D de 384 dimensiones (${(_explicado * 100).round()}% de la variacion).',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
            FilterChip(
              label: const Text('Lineas'),
              selected: _lineas,
              onSelected: (v) => setState(() => _lineas = v),
            ),
          ]),
        ),
        if (_grupos.where((g) => (g['tamano'] as num) > 1).isNotEmpty)
          SizedBox(
            height: 36,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 12),
              children: [
                for (final g in _grupos.where((g) => (g['tamano'] as num) > 1).take(10))
                  Padding(
                    padding: const EdgeInsets.only(right: 12),
                    child: Row(children: [
                      CircleAvatar(backgroundColor: colorGrupo(g['id'] as int), radius: 5),
                      const SizedBox(width: 4),
                      ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 160),
                        child: Text('${g['nombre']} (${g['tamano']})',
                            overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12)),
                      ),
                    ]),
                  ),
              ],
            ),
          ),
        Expanded(
          child: _cargando
              ? const Center(child: CircularProgressIndicator())
              : _error != null
                  ? Center(child: Text(_error!))
                  : _puntos.isEmpty
                      ? const Center(child: Text('Todavia no hay recuerdos con vector.'))
                      : InteractiveViewer(
                          transformationController: _vista,
                          constrained: false,
                          minScale: 0.2,
                          maxScale: 8,
                          boundaryMargin: const EdgeInsets.all(400),
                          child: GestureDetector(
                            onTapUp: (d) => setState(() => _elegido = _masCercano(_puntos, d.localPosition)),
                            child: CustomPaint(
                              size: const Size(_lado, _lado),
                              painter: _PintorVectores(_puntos, _vecinos, _consulta, _elegido, _lineas),
                            ),
                          ),
                        ),
        ),
        if (el != null)
          Card(
            margin: const EdgeInsets.all(10),
            child: ConstrainedBox(
              constraints: BoxConstraints(maxHeight: MediaQuery.of(context).size.height * 0.33),
              child: ListView(padding: const EdgeInsets.all(12), shrinkWrap: true, children: [
                Row(children: [
                  CircleAvatar(backgroundColor: colorGrupo(el['grupo'] as int), radius: 7),
                  const SizedBox(width: 8),
                  Expanded(child: Text('${el['texto']}', style: Theme.of(context).textTheme.titleSmall)),
                  IconButton(icon: const Icon(Icons.close), onPressed: () => setState(() => _elegido = null)),
                ]),
                if (_vecinosDe(_elegido!).isNotEmpty)
                  Text('Mas parecidos', style: Theme.of(context).textTheme.labelLarge),
                for (final v in _vecinosDe(_elegido!))
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    leading: Text('${(v.value * 100).round()}%'),
                    title: Text('${_puntos[v.key]['texto']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                    onTap: () => setState(() => _elegido = v.key),
                  ),
              ]),
            ),
          )
        else if (_consulta != null)
          Card(
            margin: const EdgeInsets.all(10),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Lo mas cercano a "${_consulta!['texto']}"', style: Theme.of(context).textTheme.labelLarge),
                for (final c in _lista(_consulta!['cercanos']).take(3))
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text('${((c['s'] as num) * 100).round()}%  ${_puntos[c['i'] as int]['texto']}',
                        maxLines: 2, overflow: TextOverflow.ellipsis),
                  ),
              ]),
            ),
          ),
      ]),
    );
  }
}

class _PintorVectores extends CustomPainter {
  final List<Map<String, dynamic>> puntos;
  final List<Map<String, dynamic>> vecinos;
  final Map<String, dynamic>? consulta;
  final int? elegido;
  final bool lineas;
  _PintorVectores(this.puntos, this.vecinos, this.consulta, this.elegido, this.lineas);

  @override
  void paint(Canvas canvas, Size size) {
    final linea = Paint();
    if (lineas || elegido != null) {
      for (final v in vecinos) {
        final a = v['a'] as int, b = v['b'] as int;
        final marcada = elegido != null && (a == elegido || b == elegido);
        if (!lineas && !marcada) continue;
        final s = (v['s'] as num).toDouble();
        linea
          ..strokeWidth = marcada ? 2 : 1
          ..color = Colors.white.withValues(
              alpha: marcada ? 0.85 : (elegido != null ? 0.05 : (0.08 + (s - 0.5) * 0.7).clamp(0.06, 0.4).toDouble()));
        canvas.drawLine(_pos(puntos[a]), _pos(puntos[b]), linea);
      }
    }
    final q = consulta;
    final cercanos = <int>{};
    if (q != null) {
      final pq = Offset((q['x'] as num) * size.width, (q['y'] as num) * size.height);
      for (final c in _lista(q['cercanos'])) {
        final i = c['i'] as int;
        cercanos.add(i);
        canvas.drawLine(pq, _pos(puntos[i]), Paint()
          ..strokeWidth = 1.6
          ..color = Colors.amber.withValues(alpha: 0.8));
        _texto(canvas, '${((c['s'] as num) * 100).round()}%', (pq + _pos(puntos[i])) / 2,
            tam: 11, color: Colors.amber, fondo: true);
      }
    }
    for (var i = 0; i < puntos.length; i++) {
      final p = puntos[i];
      final r = 4.0 + math.min(8.0, math.sqrt((p['peso'] as num).toDouble()) * 2) + (p['fijo'] == 1 ? 2 : 0);
      final apagado = elegido != null && i != elegido;
      canvas.drawCircle(_pos(p), r, Paint()..color = colorGrupo(p['grupo'] as int).withValues(alpha: apagado ? 0.35 : 1));
      if (p['tipo'] == 'diario') {
        canvas.drawCircle(_pos(p), r + 2.5, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.2
          ..color = Colors.white60);
      }
      if (i == elegido || cercanos.contains(i)) {
        canvas.drawCircle(_pos(p), r + 5, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.2
          ..color = i == elegido ? Colors.white : Colors.amber);
      }
    }
    if (q != null) {
      final pq = Offset((q['x'] as num) * size.width, (q['y'] as num) * size.height);
      final estrella = Path();
      for (var k = 0; k < 10; k++) {
        final ang = -math.pi / 2 + k * math.pi / 5;
        final rr = k.isEven ? 14.0 : 6.0;
        final pt = pq + Offset(math.cos(ang) * rr, math.sin(ang) * rr);
        if (k == 0) {
          estrella.moveTo(pt.dx, pt.dy);
        } else {
          estrella.lineTo(pt.dx, pt.dy);
        }
      }
      estrella.close();
      canvas.drawPath(estrella, Paint()..color = Colors.amber);
      _texto(canvas, '${q['texto']}', pq + const Offset(0, 24), tam: 13, color: Colors.amber, fondo: true);
    }
  }

  @override
  bool shouldRepaint(_PintorVectores old) =>
      old.elegido != elegido ||
      old.lineas != lineas ||
      old.puntos != puntos ||
      old.vecinos != vecinos ||
      old.consulta != consulta;
}
