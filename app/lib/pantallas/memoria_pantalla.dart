import 'dart:async';

import 'package:flutter/material.dart';

import '../main.dart';
import '../servicios/conexion.dart';
import 'bitacora_pantalla.dart';
import 'boveda_pantalla.dart';
import 'lecciones_pantalla.dart';
import 'espacio_pantalla.dart';
import 'fichas_pantalla.dart';
import 'notas_keep_pantalla.dart';
import 'mapas_pantalla.dart';
import 'por_confirmar_pantalla.dart';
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
    // si guardas o borras una memoria en otro dispositivo, aqui se ve al instante
    _sync = _c.sincronizar.where((q) => q == 'memoria' || q == 'chat').listen((_) {
      if (mounted && !_cargando) _cargar();
    });
    _cargar();
  }

  @override
  void dispose() {
    _sync?.cancel();
    _c.removeListener(_conexionCambio);
    _espera?.cancel();
    super.dispose();
  }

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
          // herramientas con nombre (antes eran iconos sueltos y apretados)
          SizedBox(
            height: 48,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              children: [
                for (final (icono, nombre, abrir) in <(IconData, String, Widget Function())>[
                  (Icons.fact_check_outlined, 'Por confirmar', () => PorConfirmarPantalla(widget.s)),
                  (Icons.lock_outline, 'Bóveda', () => BovedaPantalla(widget.s)),
                  (Icons.contact_page_outlined, 'Fichas', () => FichasPantalla(widget.s)),
                  (Icons.sticky_note_2_outlined, 'Notas', () => NotasKeepPantalla(widget.s)),
                  (Icons.school_outlined, 'Lecciones', () => LeccionesPantalla(widget.s)),
                  (Icons.hub_outlined, 'Grafo', () => GrafoPantalla(widget.s)),
                  (Icons.verified_outlined, 'Fiabilidad', () => SaludPantalla(widget.s)),
                  (Icons.history, 'Registro', () => BitacoraPantalla(widget.s)),
                  (Icons.scatter_plot_outlined, 'Vectores', () => VectoresPantalla(widget.s)),
                  (Icons.storage_outlined, 'Espacio', () => EspacioPantalla(widget.s)),
                ])
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ActionChip(
                      avatar: Icon(icono, size: 18),
                      label: Text(nombre),
                      onPressed: () => _abrir(abrir()),
                    ),
                  ),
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
}
