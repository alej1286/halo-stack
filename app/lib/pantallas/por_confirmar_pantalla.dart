import 'package:material_ui/material_ui.dart';

import '../main.dart';
import '../servicios/conexion.dart';

/// Lo que el sistema no pudo confirmar (dicho en un grupo, deducido, marcado por la auditoria): tu decides
/// uno por uno. "Es cierto" lo confirma, "Corregir" lo guarda como lo escribes tu, "Dejar por confirmar" lo
/// mantiene como dudoso sin volver a pedirtelo y "Borrar" lo quita de tu memoria.
class PorConfirmarPantalla extends StatefulWidget {
  final Servicios s;
  const PorConfirmarPantalla(this.s, {super.key});

  @override
  State<PorConfirmarPantalla> createState() => _PorConfirmarPantallaState();
}

class _PorConfirmarPantallaState extends State<PorConfirmarPantalla> {
  List<Map<String, dynamic>> _items = [];
  bool _todos = false; // tambien los que ya dejaste por confirmar
  bool _cargando = true;
  String? _error;
  final Set<int> _ocupados = {};

  Conexion get _c => widget.s.conexion;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final r = await _c.get('/memoria/por-confirmar', {if (_todos) 'todos': 'true'});
      if (!mounted) return;
      setState(() => _items = ((r['recuerdos'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList());
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  void _aviso(String t) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(t), duration: const Duration(seconds: 2)));
  }

  /// Hace la accion y saca el dato de la lista (si falla, se queda y te dice por que).
  Future<void> _hacer(Map<String, dynamic> it, Future<void> Function() accion, String hecho,
      {bool sacar = true}) async {
    final id = it['id'] as int;
    setState(() => _ocupados.add(id));
    try {
      await accion();
      if (!mounted) return;
      setState(() {
        if (sacar) {
          _items.remove(it);
        } else {
          it['revisado'] = DateTime.now().millisecondsSinceEpoch / 1000;
        }
      });
      _aviso(hecho);
    } catch (e) {
      _aviso('No se pudo: $e');
    } finally {
      if (mounted) setState(() => _ocupados.remove(id));
    }
  }

  Future<void> _confirmar(Map<String, dynamic> it) =>
      _hacer(it, () => _c.post('/memorias/${it['id']}/confirmar', {}), 'Confirmado: queda como dicho por ti');

  Future<void> _mantener(Map<String, dynamic> it) => _hacer(
      it, () => _c.post('/memorias/${it['id']}/mantener', {}), 'Se queda por confirmar; no te lo vuelvo a pedir',
      sacar: !_todos);

  Future<void> _corregir(Map<String, dynamic> it) async {
    final ctrl = TextEditingController(text: '${it['texto']}');
    final texto = await showDialog<String>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Corregir'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          maxLines: 5,
          minLines: 2,
          decoration: const InputDecoration(helperText: 'Se guarda tal como lo escribas, como dicho por ti'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(c, ctrl.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    ctrl.dispose();
    if (texto == null || texto.isEmpty) return;
    await _hacer(it, () => _c.put('/memorias/${it['id']}', {'texto': texto}), 'Corregido y confirmado');
  }

  Future<void> _borrar(Map<String, dynamic> it) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('¿Borrar de tu memoria?'),
        content: Text('${it['texto']}'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Borrar')),
        ],
      ),
    );
    if (ok != true) return;
    await _hacer(it, () => _c.borrar('/memorias/${it['id']}'), 'Borrado');
  }

  String _fecha(dynamic ts) {
    if (ts is! num) return '';
    final d = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round());
    return '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';
  }

  Widget _tarjeta(Map<String, dynamic> it) {
    final ocupado = _ocupados.contains(it['id']);
    final dejado = it['revisado'] != null;
    final motivo = '${it['motivo'] ?? ''}'.trim();
    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 8, 4),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('${it['texto']}', style: const TextStyle(fontSize: 15)),
          const SizedBox(height: 6),
          Text(
            [
              'De: ${it['de'] ?? '?'}',
              _fecha(it['creado']),
              if (motivo.isNotEmpty) motivo,
              if ('${it['ref'] ?? ''}'.isNotEmpty) '${it['ref']}',
              if (dejado) 'ya lo dejaste por confirmar',
            ].where((x) => x.isNotEmpty).join(' · '),
            style: const TextStyle(fontSize: 11, color: Colors.white60),
          ),
          if (ocupado)
            const Padding(padding: EdgeInsets.symmetric(vertical: 14), child: LinearProgressIndicator())
          else
            Wrap(spacing: 4, children: [
              FilledButton.icon(
                  onPressed: () => _confirmar(it), icon: const Icon(Icons.check), label: const Text('Es cierto')),
              OutlinedButton.icon(
                  onPressed: () => _corregir(it), icon: const Icon(Icons.edit), label: const Text('Corregir')),
              if (!dejado)
                TextButton.icon(
                    onPressed: () => _mantener(it),
                    icon: const Icon(Icons.help_outline),
                    label: const Text('Dejar por confirmar')),
              TextButton.icon(
                  onPressed: () => _borrar(it),
                  icon: const Icon(Icons.delete_outline, color: Colors.redAccent),
                  label: const Text('Borrar', style: TextStyle(color: Colors.redAccent))),
            ]),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Por confirmar')),
      body: RefreshIndicator(
        onRefresh: _cargar,
        child: ListView(padding: const EdgeInsets.all(12), children: [
          const Text(
            'Esto no lo pudo confirmar el sistema (lo dijeron en un grupo o lo dedujo). Decide tu: si es cierto, '
            'corrigelo, dejalo como dudoso o borralo. Halo siempre avisa cuando usa un dato por confirmar.',
            style: TextStyle(fontSize: 12, color: Colors.white70),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Ver tambien los que deje por confirmar'),
            value: _todos,
            onChanged: (v) {
              setState(() => _todos = v);
              _cargar();
            },
          ),
          if (_cargando)
            const Padding(padding: EdgeInsets.all(32), child: Center(child: CircularProgressIndicator()))
          else if (_error != null)
            Padding(padding: const EdgeInsets.all(16), child: Text(_error!))
          else if (_items.isEmpty)
            const Padding(
              padding: EdgeInsets.all(32),
              child: Center(child: Text('Nada pendiente. Todo lo de tu memoria esta decidido.')),
            )
          else
            for (final it in _items) _tarjeta(it),
        ]),
      ),
    );
  }
}
