import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Lo que Halo aprendió de sus errores: cada vez que te quejas o lo corriges, saca una regla para que no vuelva a
/// pasar. Aquí las ves, las corriges, las borras o escribes las tuyas.
class LeccionesPantalla extends StatefulWidget {
  final Servicios s;
  const LeccionesPantalla(this.s, {super.key});

  @override
  State<LeccionesPantalla> createState() => _LeccionesPantallaState();
}

class _LeccionesPantallaState extends State<LeccionesPantalla> {
  List<Map<String, dynamic>> _lista = [];
  bool _cargando = true;
  bool _revisar = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final r = await widget.s.conexion.get('/lecciones');
      if (!mounted) return;
      setState(() {
        _lista = ((r['lecciones'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _revisar = r['revisar'] != false;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<String?> _pedirRegla(String titulo, [String inicial = '']) async {
    final ctl = TextEditingController(text: inicial);
    final r = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(titulo),
        content: TextField(
          controller: ctl,
          autofocus: true,
          maxLines: 4,
          minLines: 2,
          decoration: const InputDecoration(hintText: 'Ej.: Contesta primero lo que te pregunto.'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    return (r == null || r.isEmpty) ? null : r;
  }

  Future<void> _hacer(Future<void> Function() f) async {
    try {
      await f();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    _cargar();
  }

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Lecciones')),
      floatingActionButton: FloatingActionButton.extended(
        icon: const Icon(Icons.add),
        label: const Text('Escribir una'),
        onPressed: () async {
          final r = await _pedirRegla('Nueva lección');
          if (r != null) await _hacer(() => widget.s.conexion.post('/lecciones', {'regla': r}));
        },
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _cargar,
              child: ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 96), children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(4, 4, 4, 12),
                  child: Text(
                      'Cuando te quejas o corriges a Halo, revisa qué falló y guarda una regla para que no se repita. '
                      'Las cumple en todas las conversaciones.',
                      style: tema.textTheme.bodySmall),
                ),
                SwitchListTile(
                  contentPadding: const EdgeInsets.symmetric(horizontal: 4),
                  title: const Text('Repensar cada respuesta antes de dártela'),
                  subtitle: const Text('Con tus datos (trámites, cuentas, fechas): busca contradicciones, lo que no '
                      'corresponde a tu pregunta o lo que dice que no encontró y sí tiene. Si corrige algo, guarda una '
                      'lección para no repetirlo.'),
                  value: _revisar,
                  onChanged: (v) async {
                    setState(() => _revisar = v);
                    await _hacer(() => widget.s.conexion.put('/lecciones/ajustes', {'revisar': v}));
                  },
                ),
                if (_error != null) Text(_error!),
                if (_lista.isEmpty && _error == null)
                  const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Todavía no hay lecciones.'))),
                for (final x in _lista)
                  Card(
                    margin: const EdgeInsets.symmetric(vertical: 6),
                    child: ListTile(
                      contentPadding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
                      leading: Icon(x['origen'] == 'usuario'
                          ? Icons.edit_note
                          : x['origen'] == 'revision'
                              ? Icons.psychology_alt_outlined
                              : Icons.school_outlined),
                      title: Text('${x['regla']}'),
                      subtitle: Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Text([
                          if ('${x['problema'] ?? ''}'.isNotEmpty) 'Por: ${x['problema']}',
                          'usada ${x['usos'] ?? 0} veces',
                        ].join(' · ')),
                      ),
                      trailing: PopupMenuButton<String>(
                        onSelected: (a) async {
                          if (a == 'editar') {
                            final r = await _pedirRegla('Corregir la lección', '${x['regla']}');
                            if (r != null) {
                              await _hacer(() => widget.s.conexion.put('/lecciones/${x['id']}', {'regla': r}));
                            }
                          } else if (a == 'borrar') {
                            await _hacer(() => widget.s.conexion.delete('/lecciones/${x['id']}'));
                          }
                        },
                        itemBuilder: (_) => const [
                          PopupMenuItem(value: 'editar', child: Text('Corregir')),
                          PopupMenuItem(value: 'borrar', child: Text('Borrar')),
                        ],
                      ),
                    ),
                  ),
              ]),
            ),
    );
  }
}
