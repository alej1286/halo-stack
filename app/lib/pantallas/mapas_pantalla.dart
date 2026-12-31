import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../main.dart';
import '../servicios/conexion.dart';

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
/// Grafo de conocimiento: quien es quien y como se relaciona (lo exacto). Se puede buscar por nombre, por
/// significado o el camino entre dos nodos; filtrar por tipo, estado y fechas; enfocar un nodo con 1-3 saltos;
/// ver la evidencia de cada relacion, corregirla, combinar duplicados y enlazar lo que quedo suelto.
class GrafoPantalla extends StatefulWidget {
  final Servicios s;
  const GrafoPantalla(this.s, {super.key});

  @override
  State<GrafoPantalla> createState() => _GrafoPantallaState();
}

String _plano(String t) {
  const de = 'áéíóúüñÁÉÍÓÚÜÑ';
  const a = 'aeiouunAEIOUUN';
  final b = StringBuffer();
  for (final ch in t.split('')) {
    final i = de.indexOf(ch);
    b.write(i >= 0 ? a[i] : ch);
  }
  return b.toString().toLowerCase();
}

class _GrafoPantallaState extends State<GrafoPantalla> {
  List<Map<String, dynamic>> _ents = [];
  List<Map<String, dynamic>> _rels = [];
  Map<String, dynamic>? _detalle;
  int? _elegido;
  String? _tipo;
  String? _error;
  String _hoy = '';
  int _porEnlazar = 0;
  bool _cargando = true;
  final _vista = TransformationController();
  Size _ventana = const Size(400, 400);

  // filtros
  final Set<String> _estados = {}; // proximo, pasado, por_confirmar
  DateTimeRange? _rango;
  bool _soloVigentes = false;
  int _saltos = 0; // 0 = todo; 1-3 = solo lo que esta a esa distancia del elegido

  // busqueda
  String _modo = 'nombre'; // nombre | significado | camino
  final _consulta = TextEditingController();
  Set<int> _resaltados = {};
  List<Map<String, dynamic>> _resultados = [];
  Map<String, dynamic>? _desde, _hasta;
  List<Map<String, dynamic>> _pasos = [];
  Set<int> _relsCamino = {};

  Conexion get _c => widget.s.conexion;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  Future<void> _cargar() async {
    setState(() => _cargando = true);
    try {
      final g = await _c.get('/grafo/explorar', {'maximo': '400'});
      if (!mounted) return;
      setState(() {
        _ents = _lista(g['entidades']);
        _rels = _lista(g['relaciones']);
        _hoy = '${g['hoy'] ?? ''}';
        _porEnlazar = (g['por_enlazar'] as num? ?? 0).toInt();
        _cargando = false;
        _error = null;
        if (_elegido != null && _elegido! >= _ents.length) _elegido = null;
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

  int _indice(int id) => _ents.indexWhere((e) => e['id'] == id);

  Future<void> _elegir(int? i, {bool centrar = false}) async {
    setState(() {
      _elegido = i;
      _detalle = null;
    });
    if (i == null) return;
    if (centrar) _centrar(i);
    try {
      final d = await _c.get('/grafo/entidad/${_ents[i]['id']}');
      if (mounted && _elegido == i) setState(() => _detalle = Map<String, dynamic>.from(d as Map));
    } catch (_) {}
  }

  void _irA(int entidadId) {
    final i = _indice(entidadId);
    if (i >= 0) _elegir(i, centrar: true);
  }

  void _centrar(int i) {
    final p = _pos(_ents[i]);
    const escala = 1.4;
    _vista.value = Matrix4.identity()
      // arriba del centro: abajo se abre la ficha del nodo y lo taparia
      ..translateByDouble(_ventana.width / 2 - p.dx * escala, _ventana.height * 0.3 - p.dy * escala, 0, 1)
      ..scaleByDouble(escala, escala, 1, 1);
  }

  // ---------------------------------------------------------------- que se ve
  bool _pasaFiltros(Map<String, dynamic> e) {
    if (e['es_usuario'] == true) return true;
    if (_tipo != null && e['tipo'] != _tipo) return false;
    final fechas = List<String>.from(e['fechas'] as List? ?? []);
    if (_estados.contains('proximo') && !fechas.any((f) => f.compareTo(_hoy) >= 0)) return false;
    if (_estados.contains('pasado') && (fechas.isEmpty || fechas.any((f) => f.compareTo(_hoy) >= 0))) return false;
    if (_estados.contains('por_confirmar') && e['por_confirmar'] != true) return false;
    if (_rango != null) {
      final a = _rango!.start.toIso8601String().substring(0, 10), b = _rango!.end.toIso8601String().substring(0, 10);
      if (!fechas.any((f) => f.compareTo(a) >= 0 && f.compareTo(b) <= 0)) return false;
    }
    return true;
  }

  Set<int>? _visibles() {
    final filtros = _tipo != null || _estados.isNotEmpty || _rango != null;
    Set<int>? vis = filtros ? {for (final e in _ents) if (_pasaFiltros(e)) e['id'] as int} : null;
    if (_saltos > 0 && _elegido != null) {
      final ady = <int, Set<int>>{};
      for (final r in _rels) {
        if (_soloVigentes && r['vigente'] == 0) continue;
        ady.putIfAbsent(r['a'] as int, () => {}).add(r['b'] as int);
        ady.putIfAbsent(r['b'] as int, () => {}).add(r['a'] as int);
      }
      final inicio = _ents[_elegido!]['id'] as int;
      final cerca = <int>{inicio};
      var frontera = {inicio};
      for (var k = 0; k < _saltos; k++) {
        final nueva = <int>{};
        for (final x in frontera) {
          for (final y in ady[x] ?? <int>{}) {
            if (cerca.add(y)) nueva.add(y);
          }
        }
        frontera = nueva;
      }
      vis = vis == null ? cerca : vis.intersection(cerca)..add(inicio);
    }
    return vis;
  }

  // ---------------------------------------------------------------- busquedas
  Iterable<Map<String, dynamic>> _opciones(TextEditingValue v) {
    final q = _plano(v.text.trim());
    if (q.isEmpty) return const [];
    final empieza = _ents.where((e) => _plano('${e['nombre']}').startsWith(q));
    final contiene = _ents.where((e) => !_plano('${e['nombre']}').startsWith(q) && _plano('${e['nombre']}').contains(q));
    return [...empieza, ...contiene].take(12);
  }

  Widget _autocompletar(String etiqueta, void Function(Map<String, dynamic>) elegir) => Autocomplete<Map<String, dynamic>>(
        optionsBuilder: _opciones,
        displayStringForOption: (e) => '${e['nombre']}',
        onSelected: elegir,
        fieldViewBuilder: (ctx, ctrl, foco, enviar) => TextField(
          controller: ctrl,
          focusNode: foco,
          decoration: InputDecoration(isDense: true, hintText: etiqueta, prefixIcon: const Icon(Icons.search)),
        ),
      );

  Future<void> _buscarSignificado() async {
    final q = _consulta.text.trim();
    if (q.isEmpty) return;
    try {
      final r = await _c.get('/grafo/significado', {'q': q});
      final lista = _lista(r['entidades']);
      setState(() {
        _resultados = lista;
        _resaltados = {for (final e in lista) e['id'] as int};
      });
      if (lista.isEmpty) _aviso('No encontré nada parecido en tu memoria.');
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _buscarCamino() async {
    if (_desde == null || _hasta == null) {
      _aviso('Elige el nodo de origen y el de destino.');
      return;
    }
    try {
      final r = await _c.get('/grafo/camino', {'a': '${_desde!['id']}', 'b': '${_hasta!['id']}'});
      final pasos = _lista(r['pasos']);
      setState(() {
        _pasos = pasos;
        _relsCamino = {for (final p in pasos) p['id'] as int};
        _resaltados = {for (final p in pasos) ...[p['origen'] as int, p['destino'] as int]};
      });
      if (pasos.isEmpty) _aviso('No hay camino entre esos dos nodos.');
    } catch (e) {
      _aviso('$e');
    }
  }

  void _limpiarBusqueda() => setState(() {
        _resaltados = {};
        _resultados = [];
        _pasos = [];
        _relsCamino = {};
        _consulta.clear();
      });

  // ---------------------------------------------------------------- edicion
  Future<String?> _pedirTexto(String titulo, {String inicial = '', String etiqueta = ''}) async {
    final ctrl = TextEditingController(text: inicial);
    final r = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(titulo),
        content: TextField(controller: ctrl, autofocus: true, decoration: InputDecoration(labelText: etiqueta)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    return (r == null || r.isEmpty) ? null : r;
  }

  Future<void> _editarEntidad(Map<String, dynamic> e) async {
    String tipo = '${e['tipo']}';
    final nombre = TextEditingController(text: '${e['nombre']}');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, set) => AlertDialog(
          title: const Text('Corregir nodo'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
                controller: nombre,
                enabled: e['es_usuario'] != true,
                decoration: const InputDecoration(labelText: 'Nombre')),
            DropdownButtonFormField<String>(
              initialValue: nombresTipo.containsKey(tipo) ? tipo : 'otro',
              decoration: const InputDecoration(labelText: 'Tipo'),
              items: [for (final t in nombresTipo.keys) DropdownMenuItem(value: t, child: Text(nombresTipo[t]!))],
              onChanged: (v) => set(() => tipo = v ?? tipo),
            ),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Guardar')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      await _c.put('/grafo/entidad/${e['id']}', {
        if (e['es_usuario'] != true && nombre.text.trim() != '${e['nombre']}') 'nombre': nombre.text.trim(),
        'tipo': tipo,
      });
      await _cargar();
      _irA(e['id'] as int);
    } catch (err) {
      _aviso('$err');
    }
  }

  Future<void> _combinar(Map<String, dynamic> queda) async {
    Map<String, dynamic>? otra;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, set) => AlertDialog(
          title: Text('Combinar con «${queda['nombre']}»'),
          content: SizedBox(
            width: 360,
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Text('Elige el nodo duplicado. Sus relaciones y recuerdos pasan a este y el duplicado se quita.'),
              const SizedBox(height: 8),
              _autocompletar('Nodo duplicado', (e) => set(() => otra = e)),
              if (otra != null) Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text('Se combina «${otra!['nombre']}» dentro de «${queda['nombre']}».'),
              ),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
            FilledButton(
                onPressed: otra == null || otra!['id'] == queda['id'] ? null : () => Navigator.pop(ctx, true),
                child: const Text('Combinar')),
          ],
        ),
      ),
    );
    if (ok != true || otra == null) return;
    try {
      await _c.post('/grafo/unir', {'queda': queda['id'], 'otras': [otra!['id']]});
      await _cargar();
      _irA(queda['id'] as int);
      _aviso('Combinados.');
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _accionRelacion(Map<String, dynamic> r, String accion) async {
    try {
      if (accion == 'tipo') {
        final t = await _pedirTexto('Cambiar la relación', inicial: '${r['tipo']}', etiqueta: 'por ejemplo pediatra_de');
        if (t == null) return;
        await _c.put('/grafo/relacion/${r['id']}', {'tipo': t});
      } else if (accion == 'vigencia') {
        final hoy = DateTime.now().toIso8601String().substring(0, 10);
        await _c.put('/grafo/relacion/${r['id']}',
            r['vigente'] == 0 ? {'vigente': true, 'hasta': ''} : {'vigente': false, 'hasta': hoy});
      } else if (accion == 'borrar') {
        final ok = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: const Text('Borrar relación'),
            content: Text('¿Borrar «${r['de']} ${'${r['tipo']}'.replaceAll('_', ' ')} ${r['a']}»? El recuerdo no se borra.'),
            actions: [
              TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
              FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Borrar')),
            ],
          ),
        );
        if (ok != true) return;
        await _c.delete('/grafo/relacion/${r['id']}');
      }
      final id = _elegido == null ? null : _ents[_elegido!]['id'] as int;
      await _cargar();
      if (id != null) _irA(id);
    } catch (e) {
      _aviso('$e');
    }
  }

  // ---------------------------------------------------------------- bandeja "por enlazar"
  Future<void> _bandeja() async {
    List<Map<String, dynamic>> pend = [];
    try {
      pend = _lista((await _c.get('/grafo/por-enlazar'))['recuerdos']);
    } catch (e) {
      _aviso('$e');
      return;
    }
    if (!mounted) return;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => StatefulBuilder(builder: (ctx, set) {
        Future<void> resolver(Map<String, dynamic> r, Map<String, dynamic> datos) async {
          try {
            await _c.post('/grafo/por-enlazar/${r['id']}', datos);
            set(() => pend.remove(r));
          } catch (e) {
            _aviso('$e');
          }
        }

        return SafeArea(
          child: SizedBox(
            height: MediaQuery.of(ctx).size.height * 0.75,
            child: pend.isEmpty
                ? const Center(child: Text('No hay recuerdos por enlazar.'))
                : ListView(padding: const EdgeInsets.all(12), children: [
                    Text('Recuerdos por enlazar', style: Theme.of(ctx).textTheme.titleMedium),
                    for (final r in List<Map<String, dynamic>>.from(pend))
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(10),
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text('${r['texto']}'),
                            const SizedBox(height: 6),
                            Wrap(spacing: 6, runSpacing: 4, children: [
                              for (final s in _lista(r['sugerencias']))
                                ActionChip(
                                  avatar: const Icon(Icons.link, size: 16),
                                  label: Text('Enlazar a ${s['nombre']}'),
                                  onPressed: () => resolver(r, {'accion': 'enlazar', 'entidad': s['id']}),
                                ),
                              ActionChip(
                                avatar: const Icon(Icons.add, size: 16),
                                label: const Text('Crear nodo nuevo'),
                                onPressed: () async {
                                  final n = await _pedirTexto('Nombre del nodo nuevo', etiqueta: 'Nombre');
                                  if (n != null) await resolver(r, {'accion': 'nuevo', 'nombre': n, 'tipo': 'otro'});
                                },
                              ),
                              ActionChip(
                                avatar: const Icon(Icons.delete_outline, size: 16),
                                label: const Text('Descartar (ruido)'),
                                onPressed: () async {
                                  final ok = await showDialog<bool>(
                                    context: ctx,
                                    builder: (c2) => AlertDialog(
                                      title: const Text('Descartar recuerdo'),
                                      content: const Text('Se borra este recuerdo de tu memoria (queda en la bitácora).'),
                                      actions: [
                                        TextButton(onPressed: () => Navigator.pop(c2, false), child: const Text('Cancelar')),
                                        FilledButton(onPressed: () => Navigator.pop(c2, true), child: const Text('Descartar')),
                                      ],
                                    ),
                                  );
                                  if (ok == true) await resolver(r, {'accion': 'descartar'});
                                },
                              ),
                            ]),
                          ]),
                        ),
                      ),
                  ]),
          ),
        );
      }),
    );
    await _cargar();
  }

  // ---------------------------------------------------------------- pantalla
  @override
  Widget build(BuildContext context) {
    final tipos = <String>{for (final e in _ents) e['tipo'] as String};
    final vis = _visibles();
    final rels = _soloVigentes ? _rels.where((r) => r['vigente'] != 0).toList() : _rels;
    final relsVistas = vis == null ? rels.length : rels.where((r) => vis.contains(r['a']) && vis.contains(r['b'])).length;
    final chicos = Theme.of(context).textTheme.bodySmall;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Grafo de conocimiento'),
        actions: [
          IconButton(
            tooltip: 'Recuerdos por enlazar',
            onPressed: _bandeja,
            icon: Badge(
              isLabelVisible: _porEnlazar > 0,
              label: Text('$_porEnlazar'),
              child: const Icon(Icons.inbox_outlined),
            ),
          ),
          IconButton(onPressed: _cargar, icon: const Icon(Icons.refresh)),
        ],
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Text(_error!))
              : Column(children: [
                  // buscador: por nombre, por significado o camino entre dos nodos
                  Padding(
                    padding: const EdgeInsets.fromLTRB(10, 6, 10, 0),
                    child: Row(children: [
                      SegmentedButton<String>(
                        showSelectedIcon: false,
                        segments: const [
                          ButtonSegment(value: 'nombre', label: Text('Nombre')),
                          ButtonSegment(value: 'significado', label: Text('Significado')),
                          ButtonSegment(value: 'camino', label: Text('Camino')),
                        ],
                        selected: {_modo},
                        onSelectionChanged: (v) => setState(() {
                          _modo = v.first;
                          _limpiarBusqueda();
                        }),
                      ),
                      if (_resaltados.isNotEmpty)
                        IconButton(tooltip: 'Quitar resaltado', onPressed: _limpiarBusqueda, icon: const Icon(Icons.clear)),
                    ]),
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(10, 4, 10, 0),
                    child: switch (_modo) {
                      'significado' => TextField(
                          controller: _consulta,
                          textInputAction: TextInputAction.search,
                          onSubmitted: (_) => _buscarSignificado(),
                          decoration: InputDecoration(
                            isDense: true,
                            hintText: 'Ej.: pruebas médicas o de salud',
                            prefixIcon: const Icon(Icons.auto_awesome),
                            suffixIcon: IconButton(onPressed: _buscarSignificado, icon: const Icon(Icons.search)),
                          ),
                        ),
                      'camino' => Row(children: [
                          Expanded(child: _autocompletar('Origen', (e) => setState(() => _desde = e))),
                          const Icon(Icons.arrow_forward, size: 18),
                          Expanded(child: _autocompletar('Destino', (e) => setState(() => _hasta = e))),
                          IconButton(onPressed: _buscarCamino, icon: const Icon(Icons.route)),
                        ]),
                      _ => _autocompletar('Buscar un nodo (ej. I-485)', (e) => _irA(e['id'] as int)),
                    },
                  ),
                  if (_resultados.isNotEmpty)
                    SizedBox(
                      height: 40,
                      child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 8), children: [
                        for (final r in _resultados)
                          Padding(
                            padding: const EdgeInsets.all(3),
                            child: ActionChip(label: Text('${r['nombre']}'), onPressed: () => _irA(r['id'] as int)),
                          ),
                      ]),
                    ),
                  // filtros: tipo, estado, fechas, vigencia
                  SizedBox(
                    height: 44,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                      children: [
                        Padding(
                          padding: const EdgeInsets.all(4),
                          child: ChoiceChip(label: const Text('Todo'), selected: _tipo == null,
                              onSelected: (_) => setState(() => _tipo = null)),
                        ),
                        for (final t in tipos)
                          Padding(
                            padding: const EdgeInsets.all(4),
                            child: ChoiceChip(
                              avatar: CircleAvatar(backgroundColor: coloresTipo[t] ?? Colors.grey, radius: 6),
                              label: Text(nombresTipo[t] ?? t),
                              selected: _tipo == t,
                              onSelected: (_) => setState(() => _tipo = _tipo == t ? null : t),
                            ),
                          ),
                      ],
                    ),
                  ),
                  SizedBox(
                    height: 44,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                      children: [
                        for (final f in const [('proximo', 'Fecha próxima'), ('pasado', 'Fecha pasada'), ('por_confirmar', 'Por confirmar')])
                          Padding(
                            padding: const EdgeInsets.all(4),
                            child: FilterChip(
                              label: Text(f.$2),
                              selected: _estados.contains(f.$1),
                              onSelected: (v) => setState(() {
                                v ? _estados.add(f.$1) : _estados.remove(f.$1);
                                if (f.$1 == 'proximo' && v) _estados.remove('pasado');
                                if (f.$1 == 'pasado' && v) _estados.remove('proximo');
                              }),
                            ),
                          ),
                        Padding(
                          padding: const EdgeInsets.all(4),
                          child: FilterChip(
                            avatar: const Icon(Icons.date_range, size: 16),
                            label: Text(_rango == null
                                ? 'Fechas'
                                : '${_rango!.start.toIso8601String().substring(0, 10)} → ${_rango!.end.toIso8601String().substring(0, 10)}'),
                            selected: _rango != null,
                            onSelected: (_) async {
                              if (_rango != null) {
                                setState(() => _rango = null);
                                return;
                              }
                              final r = await showDateRangePicker(
                                  context: context, firstDate: DateTime(2000), lastDate: DateTime(2040));
                              if (r != null) setState(() => _rango = r);
                            },
                          ),
                        ),
                        Padding(
                          padding: const EdgeInsets.all(4),
                          child: FilterChip(
                            label: const Text('Solo lo vigente'),
                            selected: _soloVigentes,
                            onSelected: (v) => setState(() => _soloVigentes = v),
                          ),
                        ),
                      ],
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 0, 16, 2),
                    child: Text(
                      '${vis?.length ?? _ents.length} de ${_ents.length} nodos · $relsVistas relaciones'
                      '${_porEnlazar > 0 ? ' · $_porEnlazar por enlazar' : ''}',
                      style: chicos,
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
                        : LayoutBuilder(builder: (ctx, caja) {
                            _ventana = Size(caja.maxWidth, caja.maxHeight);
                            return InteractiveViewer(
                              transformationController: _vista,
                              constrained: false,
                              minScale: 0.2,
                              maxScale: 6,
                              boundaryMargin: const EdgeInsets.all(400),
                              child: GestureDetector(
                                onTapUp: (d) => _elegir(_masCercano(_ents, d.localPosition, radio: 36)),
                                child: CustomPaint(
                                  size: const Size(_lado, _lado),
                                  painter: _PintorGrafo(_ents, rels, _elegido, vis, _resaltados, _relsCamino),
                                ),
                              ),
                            );
                          }),
                  ),
                  if (_pasos.isNotEmpty) _panelCamino(context),
                  if (_elegido != null) _panel(context),
                ]),
    );
  }

  Widget _panelCamino(BuildContext context) => Card(
        margin: const EdgeInsets.fromLTRB(10, 4, 10, 0),
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.of(context).size.height * 0.25),
          child: ListView(padding: const EdgeInsets.all(10), shrinkWrap: true, children: [
            Text('Camino (${_pasos.length} ${_pasos.length == 1 ? 'paso' : 'pasos'})',
                style: Theme.of(context).textTheme.labelLarge),
            for (final p in _pasos)
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: Text('${p['de']}  ${'${p['tipo']}'.replaceAll('_', ' ')}  ${p['a']}'),
                subtitle: Text('Evidencia: ${p['evidencia']}', maxLines: 3, overflow: TextOverflow.ellipsis),
              ),
          ]),
        ),
      );

  Widget _panel(BuildContext context) {
    final e = _ents[_elegido!];
    final d = _detalle;
    final fechas = d == null ? const [] : List<String>.from((d['entidad'] as Map)['fechas'] as List? ?? []);
    return Card(
      margin: const EdgeInsets.all(10),
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.of(context).size.height * 0.42),
        child: ListView(padding: const EdgeInsets.all(12), shrinkWrap: true, children: [
          Row(children: [
            CircleAvatar(backgroundColor: coloresTipo[e['tipo']] ?? Colors.grey, radius: 8),
            const SizedBox(width: 8),
            Expanded(child: Text('${e['nombre']}', style: Theme.of(context).textTheme.titleMedium)),
            IconButton(tooltip: 'Corregir', icon: const Icon(Icons.edit_outlined), onPressed: () => _editarEntidad(e)),
            if (e['es_usuario'] != true)
              IconButton(tooltip: 'Combinar con…', icon: const Icon(Icons.merge_type), onPressed: () => _combinar(e)),
            IconButton(icon: const Icon(Icons.close), onPressed: () => _elegir(null)),
          ]),
          // foco: solo lo que esta a 1, 2 o 3 saltos de este nodo
          Wrap(spacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Text('Foco:', style: Theme.of(context).textTheme.bodySmall),
            for (final n in const [0, 1, 2, 3])
              ChoiceChip(
                label: Text(n == 0 ? 'Todo' : '$n ${n == 1 ? 'salto' : 'saltos'}'),
                selected: _saltos == n,
                onSelected: (_) {
                  setState(() => _saltos = n);
                  _centrar(_elegido!);
                },
              ),
          ]),
          if (fechas.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('Fechas: ${fechas.join(', ')}', style: Theme.of(context).textTheme.bodySmall),
            ),
          if (d == null) const LinearProgressIndicator(),
          if (d != null) ...[
            for (final r in _lista(d['relaciones']))
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                leading: Icon(r['vigente'] == 0 ? Icons.history : Icons.arrow_right_alt, size: 18),
                title: Text('${r['de']}  ${'${r['tipo']}'.replaceAll('_', ' ')}  ${r['a']}'
                    '${r['vigente'] == 0 ? '  (ya no${(r['hasta'] ?? '').toString().isNotEmpty ? ' desde ${r['hasta']}' : ''})' : ''}'),
                subtitle: Text('Evidencia: ${r['evidencia']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                onTap: () => _irA((r['origen'] == e['id'] ? r['destino'] : r['origen']) as int),
                trailing: PopupMenuButton<String>(
                  onSelected: (a) => _accionRelacion(r, a),
                  itemBuilder: (_) => [
                    const PopupMenuItem(value: 'tipo', child: Text('Cambiar la relación')),
                    PopupMenuItem(value: 'vigencia', child: Text(r['vigente'] == 0 ? 'Marcar como vigente' : 'Ya no es vigente')),
                    const PopupMenuItem(value: 'borrar', child: Text('Borrar relación')),
                  ],
                ),
              ),
            if (_lista(d['recuerdos']).isNotEmpty) ...[
              const Divider(),
              Text('Recuerdos que lo mencionan (evidencia)', style: Theme.of(context).textTheme.labelLarge),
              for (final r in _lista(d['recuerdos']))
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Text('• ${r['texto']}${r['confianza'] == 'por_confirmar' ? '  (por confirmar)' : ''}'),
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
  final Set<int>? visibles; // null = todos
  final Set<int> resaltados;
  final Set<int> relsCamino;
  _PintorGrafo(this.ents, this.rels, this.elegido, this.visibles, this.resaltados, this.relsCamino);

  @override
  void paint(Canvas canvas, Size size) {
    final indice = {for (var i = 0; i < ents.length; i++) ents[i]['id'] as int: i};
    bool visible(int i) => visibles == null || visibles!.contains(ents[i]['id']);
    bool resaltado(int i) => resaltados.contains(ents[i]['id']);
    final hayResaltado = resaltados.isNotEmpty;
    double radio(int i) =>
        ents[i]['es_usuario'] == true ? 16.0 : 7.0 + math.min(9.0, math.sqrt((ents[i]['grado'] as num).toDouble()) * 2.5);

    final pocas = rels.length <= 40;
    final linea = Paint()..strokeWidth = 1.2;
    for (final r in rels) {
      final a = indice[r['a']], b = indice[r['b']];
      if (a == null || b == null) continue;
      if (!visible(a) || !visible(b)) continue;
      final enCamino = relsCamino.contains(r['id']);
      final marcada = enCamino || (elegido != null && (a == elegido || b == elegido));
      final apagada = (elegido != null && !marcada) || (hayResaltado && !enCamino && !(resaltado(a) && resaltado(b)));
      final historia = r['vigente'] == 0;
      linea
        ..color = (enCamino ? Colors.amberAccent : Colors.white)
            .withValues(alpha: apagada ? 0.07 : (marcada ? 0.95 : (historia ? 0.18 : 0.35)))
        ..strokeWidth = enCamino ? 3.5 : (marcada ? 2.2 : 1.2);
      final pa = _pos(ents[a]), pb = _pos(ents[b]);
      final dir = pb - pa;
      final largo = dir.distance;
      if (largo < 1) continue;
      final u = dir / largo;
      final fin = pb - u * (radio(b) + 3);
      canvas.drawLine(pa + u * radio(a), fin, linea);
      final n = Offset(-u.dy, u.dx);
      final punta = Path()
        ..moveTo(fin.dx, fin.dy)
        ..lineTo((fin - u * 8 + n * 4).dx, (fin - u * 8 + n * 4).dy)
        ..lineTo((fin - u * 8 - n * 4).dx, (fin - u * 8 - n * 4).dy)
        ..close();
      canvas.drawPath(punta, Paint()..color = linea.color);
      if (marcada || (pocas && !apagada && elegido == null)) {
        _texto(canvas, '${r['tipo']}'.replaceAll('_', ' ') + (historia ? ' (antes)' : ''), (pa + pb) / 2,
            tam: 11, color: Colors.white70, fondo: true);
      }
    }
    for (var i = 0; i < ents.length; i++) {
      if (!visible(i)) continue;
      final e = ents[i];
      final p = _pos(e);
      final cerca = elegido == null || i == elegido || _vecino(i, indice);
      final vivo = cerca && (!hayResaltado || resaltado(i) || e['es_usuario'] == true);
      final color = coloresTipo[e['tipo']] ?? Colors.grey;
      canvas.drawCircle(p, radio(i), Paint()..color = color.withValues(alpha: vivo ? 1 : 0.18));
      if (resaltado(i)) {
        canvas.drawCircle(p, radio(i) + 4, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2
          ..color = Colors.amberAccent);
      }
      if (i == elegido) {
        canvas.drawCircle(p, radio(i) + 6, Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.5
          ..color = Colors.white);
      }
      if (vivo) {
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
  bool shouldRepaint(_PintorGrafo old) => true;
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
