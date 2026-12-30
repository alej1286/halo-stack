import 'package:flutter/material.dart';

import '../servicios/conexion.dart';

/// Lo que reconoce la camara de los lentes y donde vio tus cosas por ultima vez. Todo se mira y se guarda en la PC.
class ObjetosTarjeta extends StatefulWidget {
  final Conexion c;
  const ObjetosTarjeta(this.c, {super.key});

  @override
  State<ObjetosTarjeta> createState() => _ObjetosTarjetaState();
}

class _ObjetosTarjetaState extends State<ObjetosTarjeta> {
  Map<String, dynamic>? _d;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final d = Map<String, dynamic>.from(await widget.c.get('/objetos') as Map);
      if (mounted) setState(() => (_d = d, _error = null));
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  Future<void> _hacer(Future<dynamic> Function() f) async {
    try {
      await f();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    await _cargar();
  }

  Future<void> _verFoto(Map c) async {
    final b = await widget.c.bytes('/objetos/${c['id']}/foto');
    if (!mounted || b == null) return;
    await showDialog<void>(
        context: context,
        builder: (x) => AlertDialog(
              title: Text('${c['nombre']}'),
              content: Column(mainAxisSize: MainAxisSize.min, children: [
                Image.memory(b),
                const SizedBox(height: 8),
                Text('${c['donde']} · ${c['cuando']}'),
              ]),
              actions: [TextButton(onPressed: () => Navigator.pop(x), child: const Text('Cerrar'))],
            ));
  }

  @override
  Widget build(BuildContext context) {
    final d = _d;
    if (d == null) {
      return _error == null ? const SizedBox.shrink() : Card(child: ListTile(title: Text('Objetos: $_error')));
    }
    final activa = d['activa'] == true;
    final cosas = (d['cosas'] as List? ?? const []).cast<Map>();
    final aviso = '${d['error'] ?? ''}'.isNotEmpty ? 'No funciona ahora: ${d['error']}' : '${d['aviso'] ?? ''}';
    return Card(
      child: Column(children: [
        SwitchListTile(
          secondary: const Icon(Icons.center_focus_strong),
          title: const Text('Reconocer objetos'),
          subtitle: Text(aviso.isNotEmpty
              ? aviso
              : 'Lo que ve la camara de los lentes se reconoce en tu PC. Ninguna imagen sale a internet.'),
          value: activa,
          onChanged: (v) => _hacer(() => widget.c.post('/objetos', {'activa': v})),
        ),
        SwitchListTile(
          title: const Text('Recordar donde quedan mis cosas'),
          subtitle: const Text('Luego preguntas "¿donde estan mis llaves?". A las personas nunca las guarda.'),
          value: d['recordar'] == true,
          onChanged: activa ? (v) => _hacer(() => widget.c.post('/objetos', {'recordar': v})) : null,
        ),
        if (cosas.isNotEmpty)
          ExpansionTile(
            title: Text('Cosas que he visto (${cosas.length})'),
            shape: const Border(),
            onExpansionChanged: (v) {
              if (v) _cargar();
            },
            children: [
              for (final c in cosas)
                ListTile(
                  dense: true,
                  title: Text('${c['nombre']}'),
                  subtitle: Text('${c['donde']} · ${c['cuando']}'),
                  onTap: c['foto'] == true ? () => _verFoto(c) : null,
                  leading: Icon(c['foto'] == true ? Icons.image_outlined : Icons.place_outlined),
                  trailing: IconButton(
                      tooltip: 'Olvidar',
                      icon: const Icon(Icons.delete_outline),
                      onPressed: () => _hacer(() => widget.c.delete('/objetos/${c['id']}'))),
                ),
            ],
          ),
      ]),
    );
  }
}
