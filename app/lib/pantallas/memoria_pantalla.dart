import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../main.dart';
import 'aviso_dialogo.dart';
import '../servicios/conexion.dart';
import 'bitacora_pantalla.dart';
import 'boveda_pantalla.dart';
import 'lecciones_pantalla.dart';
import 'espacio_pantalla.dart';
import 'fichas_pantalla.dart';
import 'notas_keep_pantalla.dart';
import 'mapas_pantalla.dart';
import 'por_confirmar_pantalla.dart';
import 'plazos_pantalla.dart';
import 'contradicciones_pantalla.dart';
import 'salud_pantalla.dart';

class MemoriaPantalla extends StatefulWidget {
  final Servicios s;
  const MemoriaPantalla(this.s, {super.key});

  @override
  State<MemoriaPantalla> createState() => _MemoriaPantallaState();
}

class _MemoriaPantallaState extends State<MemoriaPantalla> {
  final _buscar = TextEditingController();
  List<dynamic> _items = [];
  Map<String, dynamic>? _stats;
  bool _cargando = false;
  String? _error;
  Timer? _espera;

  Conexion get _c => widget.s.conexion;

  StreamSubscription<String>? _sync;

  @override
  void initState() {
    super.initState();
    _c.addListener(_conexionCambio);
    widget.s.insignias.addListener(_refrescar);
    // si guardas o borras una memoria en otro dispositivo, aqui se ve al instante
    _sync = _c.sincronizar.where((q) => q == 'memoria' || q == 'chat').listen((_) {
      if (mounted && !_cargando) _cargar();
    });
    _cargar();
    widget.s.insignias.leer(_c);
  }

  @override
  void dispose() {
    _sync?.cancel();
    _c.removeListener(_conexionCambio);
    widget.s.insignias.removeListener(_refrescar);
    _espera?.cancel();
    super.dispose();
  }

  void _refrescar() {
    if (mounted) setState(() {});
  }

  /// Lo nuevo de tu memoria: arriba, chico, y sigue ahi hasta que lo abras (o lo quites). Igual en la web.
  Widget _novedades() {
    final ins = widget.s.insignias;
    final chocan = ins.contradicciones;
    final det = ins.cambiosDetalle;
    final avisos = ins.deMemoria;
    if (ins.cambios == 0 && avisos.isEmpty && chocan == 0 && ins.boveda == 0 && ins.notas == 0 && ins.plazos == 0) {
      return const SizedBox.shrink();
    }
    final partes = [
      if ((det['creados'] ?? 0) > 0) '${det['creados']} nuevos',
      if ((det['actualizados'] ?? 0) > 0) '${det['actualizados']} actualizados',
      if ((det['borrados'] ?? 0) > 0) '${det['borrados']} borrados',
    ];
    Widget fila(IconData icono, String titulo, String sub, int n, VoidCallback abrir, {Color? color}) => ListTile(
          dense: true,
          leading: Badge(label: Text('$n'), child: Icon(icono, color: color)),
          title: Text(titulo),
          subtitle: Text(sub),
          onTap: abrir,
          trailing: const Icon(Icons.chevron_right),
        );
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 6, 12, 2),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        if (chocan > 0)
          fila(Icons.compare_arrows, chocan == 1 ? '1 pareja de datos chocan' : '$chocan parejas de datos chocan',
              'Toca para elegir cuál es el bueno', chocan, () => _abrir(ContradiccionesPantalla(widget.s)),
              color: Colors.orange),
        if (ins.boveda > 0)
          fila(Icons.lock_outline, ins.boveda == 1 ? '1 dato nuevo en la bóveda' : '${ins.boveda} datos nuevos en la bóveda',
              'Marcados como nuevos hasta que los abras', ins.boveda, () => _abrir(BovedaPantalla(widget.s))),
        if (ins.cambios > 0)
          fila(Icons.history, 'Cambios desde la última vez', partes.join(' · '), ins.cambios, _abrirCambios),
        if (ins.notas > 0)
          fila(Icons.sticky_note_2_outlined, ins.notas == 1 ? '1 nota nueva de Keep' : '${ins.notas} notas nuevas de Keep',
              'Toca para verlas', ins.notas, _abrirNotas),
        if (ins.plazos > 0)
          fila(Icons.event_note_outlined, ins.plazos == 1 ? '1 plazo en los próximos 7 días' : '${ins.plazos} plazos en los próximos 7 días',
              'Toca para verlos', ins.plazos, _abrirPlazos),
        for (final a in avisos.take(3))
          ListTile(
            dense: true,
            leading: const Badge(smallSize: 8, child: Icon(Icons.notifications_none)),
            title: Text('${a['titulo'] ?? 'Aviso'}', maxLines: 1, overflow: TextOverflow.ellipsis),
            subtitle: Text('${a['texto'] ?? ''}'.split('\n').first, maxLines: 2, overflow: TextOverflow.ellipsis),
            onTap: () => verAviso(context, widget.s, a),
            trailing: IconButton(
                tooltip: 'Ya lo vi', icon: const Icon(Icons.close), onPressed: () => ins.quitar(_c, avisos, a)),
          ),
        if (avisos.length > 3)
          TextButton(onPressed: () => ins.quitar(_c, avisos), child: Text('Ya vi los ${avisos.length} avisos')),
      ]),
    );
  }

  // abrir lo nuevo es verlo: el numerito se va al entrar (no antes)
  void _abrirCambios() {
    final desde = widget.s.insignias.cambios > 0 ? widget.s.insignias.cambiosDesde : 0.0;
    unawaited(widget.s.insignias.visto(_c, 'cambios'));
    _abrir(BitacoraPantalla(widget.s, desde: desde));
  }

  void _abrirNotas() {
    unawaited(widget.s.insignias.visto(_c, 'notas'));
    _abrir(NotasKeepPantalla(widget.s));
  }

  void _abrirPlazos() {
    unawaited(widget.s.insignias.visto(_c, 'plazos'));
    _abrir(PlazosPantalla(widget.s));
  }

  /// Todas las herramientas de la memoria, con lo que hace cada una (las menos usadas viven aqui).
  void _mas() {
    final ins = widget.s.insignias;
    final herramientas = <(IconData, String, String, Widget Function())>[
      (Icons.event_note_outlined, 'Plazos y pagos', 'Fechas límite, citas y pagos que salen de tu memoria', () {
        unawaited(ins.visto(_c, 'plazos'));
        return PlazosPantalla(widget.s);
      }),
      (Icons.compare_arrows, 'Datos que chocan', 'Dos datos que no pueden ser verdad a la vez: eliges el bueno',
          () => ContradiccionesPantalla(widget.s)),
      (Icons.contact_page_outlined, 'Fichas', 'Lo que Halo sabe de cada persona y lugar', () => FichasPantalla(widget.s)),
      (Icons.school_outlined, 'Lecciones', 'Reglas que Halo aprendió de sus errores', () => LeccionesPantalla(widget.s)),
      (Icons.hub_outlined, 'Grafo', 'Cómo se conectan personas, lugares y cosas', () => GrafoPantalla(widget.s)),
      (Icons.verified_outlined, 'Fiabilidad', 'Qué tan seguido Halo acierta y de dónde saca los datos',
          () => SaludPantalla(widget.s)),
      (Icons.scatter_plot_outlined, 'Vectores', 'El mapa de tus recuerdos por tema', () => VectoresPantalla(widget.s)),
      (Icons.storage_outlined, 'Espacio', 'Cuánto ocupa tu memoria y sus copias', () => EspacioPantalla(widget.s)),
    ];
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: ListView(shrinkWrap: true, children: [
          for (final (icono, nombre, que, abrir) in herramientas)
            ListTile(
              leading: Badge(
                  isLabelVisible: _numeroDe(nombre) > 0, label: Text('${_numeroDe(nombre)}'), child: Icon(icono)),
              title: Text(nombre),
              subtitle: Text(que),
              onTap: () {
                Navigator.pop(ctx);
                _abrir(abrir());
              },
            ),
        ]),
      ),
    );
  }

  int _numeroDe(String herramienta) => switch (herramienta) {
        'Plazos y pagos' => widget.s.insignias.plazos,
        'Datos que chocan' => widget.s.insignias.contradicciones,
        _ => 0,
      };

  void _conexionCambio() {
    if (_c.estado == EstadoConexion.conectado && _items.isEmpty && !_cargando) _cargar();
  }

  Future<void> _cargar() async {
    if (_c.estado != EstadoConexion.conectado) return;
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final q = _buscar.text.trim();
      final r = await _c.get('/memorias', {if (q.isNotEmpty) 'q': q, 'limite': '200'});
      Map<String, dynamic>? e;
      if (q.isEmpty) {
        try {
          e = Map<String, dynamic>.from(await _c.get('/memoria/estadisticas') as Map);
        } catch (_) {
          e = Map<String, dynamic>.from((await _c.get('/estado'))['memoria'] as Map);
        }
      }
      if (!mounted) return;
      setState(() {
        _items = r['memorias'] as List;
        if (e != null) _stats = e;
      });
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _editar({Map<String, dynamic>? item}) async {
    final ctrl = TextEditingController(text: item?['texto'] as String? ?? '');
    final texto = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(item == null ? 'Nuevo recuerdo' : 'Editar recuerdo'),
        content: TextField(controller: ctrl, autofocus: true, maxLines: 4, minLines: 1),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    if (texto == null || texto.isEmpty) return;
    try {
      if (item == null) {
        await _c.post('/memorias', {'texto': texto});
      } else {
        await _c.put('/memorias/${item['id']}', {'texto': texto});
      }
      await _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  /// Un dato "por confirmar" (de un grupo o deducido) que tu confirmas: pasa a confirmado y dicho por ti.
  Future<void> _confirmar(Map<String, dynamic> item) async {
    final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
              title: const Text('¿Es cierto?'),
              content: Text('${item['texto']}'),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
                FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Si, confirmar')),
              ],
            ));
    if (ok != true) return;
    await _c.post('/memorias/${item['id']}/confirmar', {});
    setState(() {
      item['confianza'] = 'confirmado';
      item['origen'] = 'usuario';
    });
  }

  Future<void> _borrar(Map<String, dynamic> item) async {
    try {
      await _c.borrar('/memorias/${item['id']}');
      setState(() => _items.remove(item));
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _fijar(Map<String, dynamic> item) async {
    final nuevo = !((item['fijo'] ?? 0) == 1 || item['fijo'] == true);
    try {
      await _c.put('/memorias/${item['id']}', {'fijo': nuevo});
      setState(() => item['fijo'] = nuevo ? 1 : 0);
    } catch (e) {
      _aviso('$e');
    }
  }

  String _ocupa(Map<String, dynamic> st) {
    final b = st['bytes'];
    if (b is Map) return 'ocupa ${tamano((b['total'] as num?) ?? 0)}';
    return '${st['mb_base']} MB base · ${st['mb_fotos']} MB fotos';
  }

  Future<void> _abrir(Widget pantalla) async {
    await Navigator.push(context, MaterialPageRoute(builder: (_) => pantalla));
    _cargar();
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  /// La fuente del dato y el pedazo que lo dice (lo guarda la memoria desde el 25/12).
  void _deDonde(Map it) {
    final ref = (it['ref'] ?? '').toString();
    final cita = (it['cita'] ?? '').toString();
    showDialog<void>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('¿De dónde sale?'),
        content: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
            Text(ref.isEmpty ? 'Este dato es de antes de que Halo guardara la fuente de cada dato.' : ref,
                style: const TextStyle(fontWeight: FontWeight.bold)),
            if (cita.isNotEmpty && cita != it['texto']) ...[
              const SizedBox(height: 10),
              Text('«$cita»', style: const TextStyle(fontStyle: FontStyle.italic)),
            ],
            if (it['confianza'] == 'por_confirmar') ...[
              const SizedBox(height: 10),
              const Text('Por confirmar: no encontré este dato en ninguna fuente que pueda leer. Si es cierto, '
                  'mantén presionado para confirmarlo; si no, deslízalo para borrarlo.'),
            ],
          ]),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cerrar'))],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final st = _stats;
    return Scaffold(
      floatingActionButton: FloatingActionButton(
        onPressed: _c.estado == EstadoConexion.conectado ? () => _editar() : null,
        child: const Icon(Icons.add),
      ),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
          child: TextField(
            controller: _buscar,
            onChanged: (_) {
              _espera?.cancel();
              _espera = Timer(const Duration(milliseconds: 350), _cargar);
            },
            decoration: InputDecoration(
              prefixIcon: const Icon(Icons.search),
              hintText: 'Buscar en tu memoria',
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(24)),
            ),
          ),
        ),
        if (_buscar.text.isEmpty) _novedades(),
        if (st != null && _buscar.text.isEmpty) ...[
          // cuanto hay: una linea limpia arriba
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 2),
            child: InkWell(
              onTap: () => _abrir(EspacioPantalla(widget.s)),
              child: Text(
                '${st['recuerdos']} recuerdos · ${_ocupa(st)}'
                '${st['ms_busqueda'] != null ? ' · busca en ${st['ms_busqueda']} ms' : ''}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          ),
          // las 4 que mas se usan a la vista; el resto en "Más" con lo que hace cada una
          SizedBox(
            height: 48,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              children: [
                for (final (icono, nombre, n, abrir) in <(IconData, String, int, VoidCallback)>[
                  (Icons.fact_check_outlined, 'Por confirmar', (st['por_confirmar'] as num?)?.toInt() ?? 0,
                      () => _abrir(PorConfirmarPantalla(widget.s))),
                  (Icons.lock_outline, 'Bóveda', widget.s.insignias.boveda, () => _abrir(BovedaPantalla(widget.s))),
                  (Icons.sticky_note_2_outlined, 'Notas', widget.s.insignias.notas, _abrirNotas),
                  (Icons.history, 'Cambios', widget.s.insignias.cambios, _abrirCambios),
                ])
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ActionChip(
                      avatar: Badge(isLabelVisible: n > 0, label: Text('$n'), child: Icon(icono, size: 18)),
                      label: Text(nombre),
                      onPressed: abrir,
                    ),
                  ),
                ActionChip(
                    avatar: Badge(
                        isLabelVisible: widget.s.insignias.mas > 0,
                        label: Text('${widget.s.insignias.mas}'),
                        child: const Icon(Icons.more_horiz, size: 18)),
                    label: const Text('Más'),
                    onPressed: _mas),
              ],
            ),
          ),
          const Divider(height: 1),
        ],
        if (_cargando) const LinearProgressIndicator(),
        if (_error != null) Padding(padding: const EdgeInsets.all(12), child: Text(_error!)),
        Expanded(
          child: RefreshIndicator(
            onRefresh: _cargar,
            child: ListView.builder(
              itemCount: _items.length,
              itemBuilder: (_, i) {
                final it = _items[i] as Map<String, dynamic>;
                final fijo = it['fijo'] == 1 || it['fijo'] == true;
                final diario = it['tipo'] == 'diario';
                return Dismissible(
                  key: ValueKey(it['id']),
                  direction: DismissDirection.endToStart,
                  background: Container(
                    color: Colors.red.shade900,
                    alignment: Alignment.centerRight,
                    padding: const EdgeInsets.only(right: 20),
                    child: const Icon(Icons.delete),
                  ),
                  confirmDismiss: (_) async => await showDialog<bool>(
                    context: context,
                    builder: (ctx) => AlertDialog(
                      title: const Text('¿Borrar este recuerdo?'),
                      content: Text(it['texto'] as String),
                      actions: [
                        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
                        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Borrar')),
                      ],
                    ),
                  ),
                  onDismissed: (_) => _borrar(it),
                  child: ListTile(
                    contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                    leading: Icon(diario ? Icons.calendar_today : Icons.lightbulb_outline, size: 20),
                    title: Text(it['texto'] as String),
                    subtitle: Text([
                      if (diario) 'resumen del dia',
                      if ((it['ref'] ?? '').toString().isNotEmpty)
                        'De: ${it['ref']}'
                      else if (it['origen'] == 'usuario')
                        'lo dijiste tu'
                      else
                        'aprendido',
                      if (it['confianza'] == 'por_confirmar') '⚠ por confirmar (toca y mantén para confirmarlo)',
                      if (it['vigente_hasta'] != null) 'ya no vigente (${_fechaCorta(it['vigente_hasta'])}): queda como historia',
                    ].join(' · ')),
                    onLongPress: it['confianza'] == 'por_confirmar' ? () => _confirmar(it) : null,
                    trailing: Wrap(children: [
                      IconButton(
                        icon: const Icon(Icons.manage_search, size: 20),
                        tooltip: '¿De dónde sale este dato?',
                        onPressed: () => _deDonde(it),
                      ),
                      IconButton(
                        icon: Icon(fijo ? Icons.push_pin : Icons.push_pin_outlined),
                        tooltip: 'Fijar (siempre a mano y arriba)',
                        onPressed: () => _fijar(it),
                      ),
                    ]),
                    onTap: () => _editar(item: it),
                  ),
                );
              },
            ),
          ),
        ),
      ]),
    );
  }

  String _fechaCorta(dynamic ts) {
    final n = ts is num ? ts : num.tryParse('$ts');
    if (n == null) return '';
    final d = DateTime.fromMillisecondsSinceEpoch((n * 1000).round());
    return '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';
  }
}
