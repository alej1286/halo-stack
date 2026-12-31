import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Registro de tu memoria: cada recuerdo que se creo, actualizo o borro, cuando y por que.
class BitacoraPantalla extends StatefulWidget {
  final Servicios s;
  final double desde; // 0 = todo lo guardado (6 meses)
  const BitacoraPantalla(this.s, {this.desde = 0, super.key});

  @override
  State<BitacoraPantalla> createState() => _BitacoraPantallaState();
}

class _BitacoraPantallaState extends State<BitacoraPantalla> {
  Map<String, dynamic>? _datos;
  String? _error;
  String _filtro = 'todo';

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final r = await widget.s.conexion
          .get('/memoria/bitacora', {'desde': '${widget.desde}', 'limite': '1000'});
      if (mounted) setState(() => _datos = Map<String, dynamic>.from(r as Map));
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  static String fecha(num ts) {
    final d = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round());
    String dos(int n) => n.toString().padLeft(2, '0');
    return '${dos(d.day)}/${dos(d.month)} ${dos(d.hour)}:${dos(d.minute)}';
  }

  @override
  Widget build(BuildContext context) {
    final d = _datos;
    final cambios = ((d?['cambios'] as List?) ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .where((c) => _filtro == 'todo' || c['accion'] == _filtro)
        .toList();
    final estilo = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: Text(widget.desde > 0 ? 'Cambios desde la ultima vez' : 'Registro de tu memoria')),
      body: _error != null
          ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_error!)))
          : d == null
              ? const Center(child: CircularProgressIndicator())
              : Column(children: [
                  Padding(
                    padding: const EdgeInsets.all(12),
                    child: Wrap(spacing: 8, children: [
                      for (final f in const [
                        ['todo', 'Todo'],
                        ['creado', 'Nuevos'],
                        ['actualizado', 'Actualizados'],
                        ['borrado', 'Borrados'],
                      ])
                        ChoiceChip(
                          label: Text(f[0] == 'todo'
                              ? f[1]
                              : '${f[1]} ${d[f[0] == 'creado' ? 'creados' : f[0] == 'actualizado' ? 'actualizados' : 'borrados']}'),
                          selected: _filtro == f[0],
                          onSelected: (_) => setState(() => _filtro = f[0]),
                        ),
                    ]),
                  ),
                  Expanded(
                    child: cambios.isEmpty
                        ? const Center(child: Text('Sin cambios'))
                        : ListView.separated(
                            itemCount: cambios.length,
                            separatorBuilder: (_, __) => const Divider(height: 1),
                            itemBuilder: (_, i) {
                              final c = cambios[i];
                              final accion = c['accion'] as String? ?? '';
                              final icono = accion == 'creado'
                                  ? Icons.add_circle_outline
                                  : accion == 'actualizado'
                                      ? Icons.edit_outlined
                                      : Icons.delete_outline;
                              final ahora = (c['despues'] ?? c['antes'] ?? '') as String;
                              return ListTile(
                                leading: Icon(icono),
                                title: Text(ahora),
                                subtitle: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                  if (accion == 'actualizado' && c['antes'] != null)
                                    Text('Antes: ${c['antes']}',
                                        style: estilo.bodySmall?.copyWith(decoration: TextDecoration.lineThrough)),
                                  Text('${fecha(c['ts'] as num)} · $accion'
                                      '${c['origen'] != null ? ' · de ${c['origen']}' : ''}'
                                      '${c['motivo'] != null ? ' · ${c['motivo']}' : ''}',
                                      style: estilo.labelSmall),
                                ]),
                              );
                            },
                          ),
                  ),
                ]),
    );
  }
}
