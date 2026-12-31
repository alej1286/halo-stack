import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Tus notas de Google Keep, revisadas y ordenadas por tipo (contactos, trámites, dinero, salud, ideas...). Lo
/// confidencial queda en la bóveda: aquí se ve como 🔒. Halo las usa cuando le preguntas algo relacionado.
class NotasKeepPantalla extends StatefulWidget {
  final Servicios s;
  const NotasKeepPantalla(this.s, {super.key});

  @override
  State<NotasKeepPantalla> createState() => _NotasKeepPantallaState();
}

class _NotasKeepPantallaState extends State<NotasKeepPantalla> {
  List<Map<String, dynamic>> _notas = [];
  Map<String, String> _tipos = {};
  Map<String, dynamic> _estado = {};
  String? _filtro;
  bool _cargando = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final r = await widget.s.conexion.get('/keep/notas');
      if (!mounted) return;
      setState(() {
        _notas = ((r['notas'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _tipos = Map<String, dynamic>.from(r['tipos'] as Map? ?? {}).map((k, v) => MapEntry(k, '$v'));
        _estado = Map<String, dynamic>.from(r['estado'] as Map? ?? {});
        _error = null;
      });
      if (_estado['estado'] == 'leyendo' || _estado['estado'] == 'clasificando') {
        Future<void>.delayed(const Duration(seconds: 5), () {
          if (mounted) _cargar();
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _revisar() async {
    try {
      final r = await widget.s.conexion.post('/keep/revisar', {});
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('${r['mensaje']}')));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    _cargar();
  }

  String _sinSecretos(String t) => t.replaceAll(RegExp(r'‹B\d+›'), '🔒');

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    final cuenta = <String, int>{};
    for (final n in _notas) {
      cuenta['${n['tipo']}'] = (cuenta['${n['tipo']}'] ?? 0) + 1;
    }
    final vista = _notas.where((n) => _filtro == null || n['tipo'] == _filtro).toList();
    final trabajando = _estado['estado'] == 'leyendo' || _estado['estado'] == 'clasificando';
    return Scaffold(
      appBar: AppBar(title: const Text('Notas de Keep')),
      floatingActionButton: FloatingActionButton.extended(
        icon: trabajando
            ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
            : const Icon(Icons.sync),
        label: Text(trabajando
            ? 'Revisando ${_estado['hechas'] ?? 0} de ${_estado['total'] ?? '…'}'
            : 'Revisar Keep ahora'),
        onPressed: trabajando ? null : _revisar,
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _cargar,
              child: ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 96), children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(4, 4, 4, 8),
                  child: Text(
                      'Halo lee tus notas, guarda lo confidencial en la bóveda (aquí sale 🔒), las ordena por tipo y '
                      'pasa a tu memoria los datos que duran. Las nuevas o cambiadas se revisan solas cada semana.',
                      style: tema.textTheme.bodySmall),
                ),
                if (_estado['estado'] == 'error')
                  Card(child: ListTile(leading: const Icon(Icons.error_outline), title: Text('${_estado['error']}'))),
                if (_error != null) Text(_error!),
                if (cuenta.isNotEmpty)
                  Wrap(spacing: 6, runSpacing: 6, children: [
                    ChoiceChip(
                      label: Text('Todas (${_notas.length})'),
                      selected: _filtro == null,
                      onSelected: (_) => setState(() => _filtro = null),
                    ),
                    for (final e in cuenta.entries)
                      ChoiceChip(
                        label: Text('${_tipos[e.key] ?? e.key} (${e.value})'),
                        selected: _filtro == e.key,
                        onSelected: (_) => setState(() => _filtro = e.key),
                      ),
                  ]),
                if (_notas.isEmpty && _error == null)
                  const Padding(
                      padding: EdgeInsets.all(24),
                      child: Center(child: Text('Todavía no se han revisado tus notas de Keep.'))),
                for (final n in vista)
                  Card(
                    margin: const EdgeInsets.symmetric(vertical: 6),
                    child: ExpansionTile(
                      leading: Icon(n['vigente'] == 0 ? Icons.history : Icons.sticky_note_2_outlined),
                      title: Text(_sinSecretos('${n['titulo']}')),
                      subtitle: Text([
                        _tipos['${n['tipo']}'] ?? '${n['tipo']}',
                        if (n['vigente'] == 0) 'ya pasó',
                        if ('${n['resumen'] ?? ''}'.isNotEmpty) _sinSecretos('${n['resumen']}'),
                      ].join(' · ')),
                      childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                      children: [SelectableText(_sinSecretos('${n['texto']}'))],
                    ),
                  ),
              ]),
            ),
    );
  }
}
