import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../main.dart';
import 'por_confirmar_pantalla.dart';

/// Fiabilidad de tu memoria: cuanto esta confirmado, la ultima auditoria contra tus reglas, tus reglas y lo que
/// las reglas no dejaron guardar (cuarentena).
class SaludPantalla extends StatefulWidget {
  final Servicios s;
  const SaludPantalla(this.s, {super.key});

  @override
  State<SaludPantalla> createState() => _SaludPantallaState();
}

class _SaludPantallaState extends State<SaludPantalla> {
  Map<String, dynamic>? _d;
  List<Map<String, dynamic>> _problemas = [];
  String? _error;
  Timer? _mirar;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  @override
  void dispose() {
    _mirar?.cancel();
    super.dispose();
  }

  Future<void> _cargar() async {
    try {
      final r = Map<String, dynamic>.from(await widget.s.conexion.get('/memoria/salud') as Map);
      if (!mounted) return;
      setState(() => _d = r);
      try {
        final p = await widget.s.conexion.get('/problemas');
        if (mounted) {
          setState(() => _problemas =
              ((p['problemas'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList());
        }
      } catch (_) {}
      _mirar?.cancel();
      if (r['auditando'] == true) _mirar = Timer(const Duration(seconds: 6), _cargar); // se actualiza sola
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  void _aviso(String t) => ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));

  Future<void> _auditar() async {
    await widget.s.conexion.post('/memoria/auditar', {});
    _aviso('Revisando toda tu memoria contra tus reglas...');
    await _cargar();
  }

  Future<void> _nuevaRegla() async {
    final campo = TextEditingController();
    final regla = await showDialog<String>(
        context: context,
        builder: (c) => AlertDialog(
              title: const Text('Nueva regla para tu memoria'),
              content: TextField(
                  controller: campo,
                  maxLines: 3,
                  autofocus: true,
                  decoration: const InputDecoration(hintText: 'Ej.: Lo que diga un grupo nunca es mio')),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(c, campo.text.trim()), child: const Text('Agregar')),
              ],
            ));
    campo.dispose();
    if (regla == null || regla.isEmpty) return;
    try {
      await widget.s.conexion.post('/memoria/reglas', {'regla': regla});
      _aviso('Regla agregada. Revisando toda tu memoria con ella...');
      await _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _quitarRegla(int i) async {
    await widget.s.conexion.borrar('/memoria/reglas/$i');
    await _cargar();
  }

  Future<void> _descartar(Map c) async {
    await widget.s.conexion.borrar('/memoria/cuarentena/${c['id']}');
    _aviso('Descartado');
    await _cargar();
  }

  Future<void> _rescatar(Map c) async {
    await widget.s.conexion.post('/memoria/cuarentena/${c['id']}/rescatar', {});
    _aviso('Guardado en tu memoria como dicho por ti');
    await _cargar();
  }

  Future<void> _decidir() async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => PorConfirmarPantalla(widget.s)));
    await _cargar();
  }

  Widget _cifra(String n, String t, Color color) => Expanded(
        child: Column(children: [
          Text(n, style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold, color: color)),
          Text(t, textAlign: TextAlign.center, style: const TextStyle(fontSize: 11, color: Colors.white70)),
        ]),
      );

  @override
  Widget build(BuildContext context) {
    final d = _d;
    final s = (d?['salud'] as Map?) ?? {};
    final a = (d?['auditoria'] as Map?) ?? {};
    final reglas = ((d?['reglas'] as List?) ?? []).cast<String>();
    final cuarentena = ((d?['cuarentena'] as List?) ?? []).cast<Map>();
    final titulo = Theme.of(context).textTheme.titleMedium;
    return Scaffold(
      appBar: AppBar(title: const Text('Fiabilidad de tu memoria')),
      body: _error != null
          ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_error!)))
          : d == null
              ? const Center(child: CircularProgressIndicator())
              : RefreshIndicator(
                  onRefresh: _cargar,
                  child: ListView(padding: const EdgeInsets.all(12), children: [
                    if (_problemas.isNotEmpty)
                      Card(
                        child: ExpansionTile(
                          leading: const Icon(Icons.build_circle_outlined),
                          title: Text('Lo que falló esta semana (${_problemas.length})'),
                          subtitle: const Text('Halo se da cuenta solo: arregla lo seguro y te avisa si necesita '
                              'un paso tuyo'),
                          children: [
                            for (final x in _problemas.take(20))
                              ListTile(
                                dense: true,
                                leading: Icon(
                                    x['estado'] == 'arreglado_solo'
                                        ? Icons.check_circle_outline
                                        : x['estado'] == 'avisado'
                                            ? Icons.notifications_active_outlined
                                            : Icons.error_outline,
                                    size: 20),
                                title: Text('${x['ejemplo']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                                subtitle: Text([
                                  '${x['veces']} veces',
                                  if ('${x['accion'] ?? ''}'.isNotEmpty) '${x['accion']}',
                                ].join(' · ')),
                              ),
                          ],
                        ),
                      ),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.symmetric(vertical: 14),
                        child: Row(children: [
                          _cifra('${s['confirmados'] ?? 0}', 'confirmados', Colors.greenAccent),
                          _cifra('${s['por_confirmar'] ?? 0}', 'por confirmar', Colors.amber),
                          _cifra('${s['corregidos'] ?? 0}', 'corregidos', Colors.lightBlueAccent),
                          _cifra('${s['en_cuarentena'] ?? 0}', 'no guardados\npor tus reglas', Colors.redAccent),
                        ]),
                      ),
                    ),
                    Card(
                      child: ListTile(
                        leading: const Icon(Icons.fact_check_outlined, color: Colors.amber),
                        title: Text((s['pendientes'] ?? 0) == 0
                            ? 'Nada por decidir'
                            : '${s['pendientes']} datos esperan tu decision'),
                        subtitle: const Text('Lo que el sistema no pudo confirmar: confirmalo, corrigelo, '
                            'dejalo por confirmar o borralo'),
                        trailing: const Icon(Icons.chevron_right),
                        onTap: _decidir,
                      ),
                    ),
                    const SizedBox(height: 8),
                    Text('Ultima auditoria', style: titulo),
                    Card(
                      child: ListTile(
                        title: Text(d['auditando'] == true
                            ? 'Revisando tu memoria ahora...'
                            : a.isEmpty
                                ? 'Todavia no se hizo'
                                : '${a['cuando']}: ${a['revisados']} revisados, '
                                    '${(a['editados'] as List?)?.length ?? 0} corregidos, '
                                    '${(a['borrados'] as List?)?.length ?? 0} borrados'),
                        subtitle: const Text('Se revisa sola cada dia; con una regla nueva, toda la memoria'),
                        trailing: d['auditando'] == true
                            ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                            : TextButton(onPressed: _auditar, child: const Text('Revisar ya')),
                      ),
                    ),
                    for (final e in [...((a['editados'] as List?) ?? []), ...((a['borrados'] as List?) ?? [])])
                      Padding(
                        padding: const EdgeInsets.fromLTRB(12, 2, 12, 2),
                        child: Text('• $e', style: const TextStyle(fontSize: 12, color: Colors.white70)),
                      ),
                    for (final p in ((a['problemas'] as List?) ?? []))
                      Padding(
                        padding: const EdgeInsets.fromLTRB(12, 2, 12, 2),
                        child: Text('⚠ $p', style: const TextStyle(fontSize: 12, color: Colors.amber)),
                      ),
                    const SizedBox(height: 12),
                    Row(children: [
                      Expanded(child: Text('Tus reglas', style: titulo)),
                      TextButton.icon(onPressed: _nuevaRegla, icon: const Icon(Icons.add), label: const Text('Agregar')),
                    ]),
                    const Card(
                      child: Padding(
                        padding: EdgeInsets.all(12),
                        child: Text(
                            'Siempre activas: lo que cuenta otra persona en un grupo no es tuyo · nada de chismes ni '
                            'publicidad · nada de claves, tarjetas ni seguro social · tus nombres como los escribes '
                            'tu · lo de grupos o deducido queda "por confirmar" · sin repetidos ni contradicciones.',
                            style: TextStyle(fontSize: 12)),
                      ),
                    ),
                    for (var i = 0; i < reglas.length; i++)
                      Card(
                        child: ListTile(
                          dense: true,
                          title: Text(reglas[i]),
                          trailing: IconButton(
                              tooltip: 'Quitar', icon: const Icon(Icons.close), onPressed: () => _quitarRegla(i)),
                        ),
                      ),
                    const SizedBox(height: 12),
                    Text('No guardados por tus reglas', style: titulo),
                    if (cuarentena.isEmpty)
                      const Padding(padding: EdgeInsets.all(8), child: Text('Nada')),
                    for (final c in cuarentena)
                      Card(
                        child: ListTile(
                          dense: true,
                          title: Text('${c['texto']}', maxLines: 3, overflow: TextOverflow.ellipsis),
                          subtitle: Text('${c['motivo']}', style: const TextStyle(fontSize: 11)),
                          trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                            TextButton(onPressed: () => _rescatar(c), child: const Text('Si vale')),
                            IconButton(
                                tooltip: 'Descartar',
                                icon: const Icon(Icons.close, size: 18),
                                onPressed: () => _descartar(c)),
                          ]),
                        ),
                      ),
                  ]),
                ),
    );
  }
}
