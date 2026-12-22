import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../main.dart';
import '../servicios/conexion.dart';

/// Boveda: tus datos confidenciales (notas de Keep, claves, cuentas, numeros de identidad) guardados cifrados
/// en tu PC. Los modelos (Claude o el local) nunca ven el valor: ven un marcador. Aqui solo se ve el titulo;
/// el valor aparece si tu lo pides y confirmas, y no se queda guardado en la app.
class BovedaPantalla extends StatefulWidget {
  final Servicios s;
  const BovedaPantalla(this.s, {super.key});

  @override
  State<BovedaPantalla> createState() => _BovedaPantallaState();
}

class _BovedaPantallaState extends State<BovedaPantalla> {
  List<Map<String, dynamic>> _datos = [];
  Map<String, dynamic> _keep = {};
  bool _disponible = true;
  bool _cargando = true;
  String? _error;
  String _filtro = 'todos';
  Timer? _vigia;

  Conexion get _c => widget.s.conexion;

  static const _categorias = {
    'todos': 'Todos',
    'nota': 'Notas',
    'contrasena': 'Claves',
    'cuenta': 'Cuentas',
    'tarjeta': 'Tarjetas',
    'identidad': 'Identidad',
    'otro': 'Otros',
  };

  static const _iconos = {
    'nota': Icons.sticky_note_2_outlined,
    'contrasena': Icons.key_outlined,
    'cuenta': Icons.account_balance_outlined,
    'tarjeta': Icons.credit_card_outlined,
    'identidad': Icons.badge_outlined,
  };

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  @override
  void dispose() {
    _vigia?.cancel();
    super.dispose();
  }

  Future<void> _cargar() async {
    try {
      final r = await _c.get('/boveda');
      if (!mounted) return;
      setState(() {
        _disponible = r['disponible'] == true;
        _datos = ((r['datos'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _keep = Map<String, dynamic>.from((r['keep'] as Map?) ?? {});
        _error = null;
      });
      final corriendo = ['leyendo', 'clasificando'].contains(_keep['estado']);
      _vigia?.cancel();
      if (corriendo) _vigia = Timer(const Duration(seconds: 3), _cargar);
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
      ..showSnackBar(SnackBar(content: Text(t)));
  }

  Future<void> _importar() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Revisar mis notas de Keep'),
        content: const Text(
            'Halo abre tu Google Keep en su navegador de la PC y lee tus notas. Lo confidencial (claves, cuentas, '
            'tarjetas, números de identidad) se guarda cifrado y ningún modelo ve esos valores. Cada nota también '
            'queda cifrada. Solo el modelo local de tu PC clasifica el resto y agrega a tu memoria lo que dice la '
            'nota, sin inventar.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Revisar')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final r = await _c.post('/boveda/importar-keep', {});
      _aviso('${r['mensaje'] ?? 'Empecé'}');
    } catch (e) {
      _aviso('$e');
    }
    _cargar();
  }

  Future<void> _mostrar(Map<String, dynamic> it) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('¿Mostrar el dato?'),
        content: Text('Se va a ver en pantalla: ${it['titulo']}. Asegúrate de que nadie más lo esté viendo.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Mostrar')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    String valor;
    try {
      valor = '${(await _c.get('/boveda/${it['id']}/valor'))['valor']}';
    } catch (e) {
      _aviso('$e');
      return;
    }
    if (!mounted) return;
    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('${it['titulo']}'),
        content: ConstrainedBox(
          constraints: const BoxConstraints(maxHeight: 420),
          child: SingleChildScrollView(child: SelectableText(valor)),
        ),
        actions: [
          TextButton(
            onPressed: () {
              Clipboard.setData(ClipboardData(text: valor));
              Navigator.pop(ctx);
              _aviso('Copiado. Bórralo del portapapeles cuando termines.');
            },
            child: const Text('Copiar'),
          ),
          FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cerrar')),
        ],
      ),
    );
  }

  Future<void> _renombrar(Map<String, dynamic> it) async {
    final ctl = TextEditingController(text: '${it['titulo']}');
    final nuevo = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Cambiar el título'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          decoration: const InputDecoration(helperText: 'Lo ven los modelos: no pongas el dato aquí.'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    if (nuevo == null || nuevo.isEmpty) return;
    try {
      await _c.put('/boveda/${it['id']}', {'titulo': nuevo});
      _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _borrar(Map<String, dynamic> it) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('¿Borrar de la bóveda?'),
        content: Text('Se borra para siempre: ${it['titulo']}. No se puede deshacer.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Borrar')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await _c.delete('/boveda/${it['id']}');
      _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _agregar() async {
    final titulo = TextEditingController();
    final valor = TextEditingController();
    String cat = 'contrasena';
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: const Text('Agregar a la bóveda'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: titulo,
              decoration: const InputDecoration(labelText: 'Título', helperText: 'Ej.: PIN de la tarjeta de Chase'),
            ),
            TextField(
              controller: valor,
              obscureText: true,
              decoration: const InputDecoration(labelText: 'Dato (queda cifrado)'),
            ),
            const SizedBox(height: 8),
            DropdownButton<String>(
              value: cat,
              isExpanded: true,
              items: [
                for (final e in _categorias.entries.where((e) => e.key != 'todos' && e.key != 'nota'))
                  DropdownMenuItem(value: e.key, child: Text(e.value)),
              ],
              onChanged: (v) => setD(() => cat = v ?? cat),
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
      await _c.post('/boveda', {'titulo': titulo.text.trim(), 'valor': valor.text, 'categoria': cat});
      _cargar();
    } catch (e) {
      _aviso('$e');
    } finally {
      valor.clear();
    }
  }

  String _estadoKeep() {
    final e = _keep['estado'];
    if (e == null || e == 'sin empezar') return 'Todavía no se han revisado tus notas de Keep.';
    if (e == 'leyendo') return 'Leyendo tus notas de Keep…';
    if (e == 'clasificando') {
      return 'Clasificando nota ${_keep['hechas'] ?? 0} de ${_keep['total'] ?? 0} '
          '(${_keep['secretos'] ?? 0} datos protegidos, ${_keep['datos'] ?? 0} a tu memoria)…';
    }
    if (e == 'error') return 'No terminó: ${_keep['error'] ?? 'algo falló'}';
    return 'Última revisión: ${_keep['total'] ?? 0} notas, ${_keep['nuevas'] ?? 0} nuevas, '
        '${_keep['secretos'] ?? 0} datos protegidos, ${_keep['datos'] ?? 0} datos a tu memoria.';
  }

  @override
  Widget build(BuildContext context) {
    final lista = _filtro == 'todos' ? _datos : _datos.where((d) => d['categoria'] == _filtro).toList();
    final corriendo = ['leyendo', 'clasificando'].contains(_keep['estado']);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Bóveda'),
        actions: [
          IconButton(tooltip: 'Agregar un dato', icon: const Icon(Icons.add), onPressed: _disponible ? _agregar : null),
          IconButton(tooltip: 'Actualizar', icon: const Icon(Icons.refresh), onPressed: _cargar),
        ],
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              children: [
                if (_error != null) Padding(padding: const EdgeInsets.all(12), child: Text(_error!)),
                if (!_disponible)
                  const Padding(
                    padding: EdgeInsets.all(12),
                    child: Text('La bóveda no está disponible en tu PC (falta actualizar el cerebro).'),
                  ),
                Card(
                  margin: const EdgeInsets.all(12),
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      const Row(children: [
                        Icon(Icons.lock_outline),
                        SizedBox(width: 8),
                        Expanded(child: Text('Cifrado en tu PC · ningún modelo ve los valores')),
                      ]),
                      const SizedBox(height: 8),
                      Text(_estadoKeep(), style: Theme.of(context).textTheme.bodySmall),
                      if (corriendo) const Padding(padding: EdgeInsets.only(top: 8), child: LinearProgressIndicator()),
                      const SizedBox(height: 8),
                      FilledButton.icon(
                        onPressed: _disponible && !corriendo ? _importar : null,
                        icon: const Icon(Icons.sticky_note_2_outlined),
                        label: const Text('Revisar mis notas de Keep'),
                      ),
                    ]),
                  ),
                ),
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Row(children: [
                    for (final e in _categorias.entries)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          label: Text(e.key == 'todos'
                              ? '${e.value} (${_datos.length})'
                              : '${e.value} (${_datos.where((d) => d['categoria'] == e.key).length})'),
                          selected: _filtro == e.key,
                          onSelected: (_) => setState(() => _filtro = e.key),
                        ),
                      ),
                  ]),
                ),
                if (lista.isEmpty)
                  const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Nada guardado aquí todavía.'))),
                for (final it in lista)
                  ListTile(
                    leading: Icon(_iconos[it['categoria']] ?? Icons.lock_outline),
                    title: Text('${it['titulo']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                    subtitle: Text('${_categorias[it['categoria']] ?? it['categoria']} · '
                        '${it['origen'] == 'keep' ? 'de Google Keep' : it['origen'] == 'chat' ? 'dicho en el chat' : it['origen'] == 'documento' ? 'de un documento' : 'agregado por ti'}'),
                    onTap: () => _mostrar(it),
                    trailing: PopupMenuButton<String>(
                      onSelected: (a) {
                        if (a == 'mostrar') _mostrar(it);
                        if (a == 'renombrar') _renombrar(it);
                        if (a == 'borrar') _borrar(it);
                      },
                      itemBuilder: (_) => const [
                        PopupMenuItem(value: 'mostrar', child: Text('Mostrar')),
                        PopupMenuItem(value: 'renombrar', child: Text('Cambiar el título')),
                        PopupMenuItem(value: 'borrar', child: Text('Borrar')),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }
}
