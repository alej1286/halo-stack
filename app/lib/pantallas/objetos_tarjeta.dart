import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';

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
  String _subiendo = '';
  Timer? _reloj;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  @override
  void dispose() {
    _reloj?.cancel();
    super.dispose();
  }

  /// Mientras la PC mira un video, su avance se actualiza solo.
  void _seguir() {
    final trabajando = ((_d?['videos'] as List?) ?? const []).any((v) => v['listo'] != true && '${v['error']}'.isEmpty);
    _reloj?.cancel();
    if (trabajando) _reloj = Timer(const Duration(seconds: 3), _cargar);
  }

  Future<String?> _pedirTexto(String titulo, String pista, String boton, {String valor = '', String ayuda = ''}) {
    final t = TextEditingController(text: valor);
    return showDialog<String>(
        context: context,
        builder: (x) => AlertDialog(
              title: Text(titulo),
              content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                if (ayuda.isNotEmpty) Padding(padding: const EdgeInsets.only(bottom: 10), child: Text(ayuda)),
                TextField(
                    controller: t,
                    autofocus: true,
                    maxLength: 40,
                    decoration: InputDecoration(hintText: pista),
                    onSubmitted: (v) => Navigator.pop(x, v.trim())),
              ]),
              actions: [
                TextButton(onPressed: () => Navigator.pop(x), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(x, t.text.trim()), child: Text(boton)),
              ],
            ));
  }

  Future<void> _corregir(Map c) async {
    final n = await _pedirTexto('¿Qué es?', 'taza, llaves del carro...', 'Guardar', valor: '${c['nombre']}');
    if (n != null && n.isNotEmpty) await _hacer(() => widget.c.post('/objetos/${c['id']}', {'nombre': n}));
  }

  Future<void> _ensenarConVideo() async {
    final r = await FilePicker.platform.pickFiles(type: FileType.media, allowMultiple: true, withReadStream: true);
    if (r == null || r.files.isEmpty || !mounted) return;
    final parte = await _pedirTexto('¿Qué parte de la casa es?', 'cocina, sala... (puede ir vacío)', 'Subir',
        ayuda: 'Si en el video vas diciendo "esta es la cocina", "ahora en la sala", déjalo vacío.');
    if (parte == null) return;
    for (final f in r.files) {
      final datos = f.readStream;
      if (datos == null) continue;
      try {
        await widget.c.subirVideo(f.name, datos, f.size, parte: parte, avance: (p) {
          final t = 'Subiendo ${f.name}: ${(p * 100).round()} %. Deja la app abierta';
          if (mounted && t != _subiendo) setState(() => _subiendo = t);
        });
      } catch (e) {
        if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
      }
    }
    if (mounted) setState(() => _subiendo = '');
    await _cargar();
  }

  Future<void> _limpiar() async {
    final si = await showDialog<bool>(
        context: context,
        builder: (x) => AlertDialog(
              title: const Text('¿Limpiar lo aprendido?'),
              content: const Text('Quita lo que nadie confirmó y solo tiene fotos borrosas o repetidas. Lo que nombraste tú se queda. '
                  'Antes guarda una copia en la PC. Lo que quede lo confirma Claude.'),
              actions: [
                TextButton(onPressed: () => Navigator.pop(x, false), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(x, true), child: const Text('Limpiar')),
              ],
            ));
    if (si == true) {
      await _hacer(() => widget.c.post('/objetos/revisar', {'a_fondo': true}, espera: const Duration(minutes: 3)));
    }
  }

  Future<void> _cargar() async {
    try {
      final d = Map<String, dynamic>.from(await widget.c.get('/objetos') as Map);
      if (mounted) setState(() => (_d = d, _error = null));
      if (mounted) _seguir();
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
    final videos = (d['videos'] as List? ?? const []).cast<Map>();
    final sinConfirmar = cosas.where((c) => c['por_confirmar'] == true).length;
    final rev = Map<String, dynamic>.from(d['revision'] as Map? ?? const {});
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
        ListTile(
          leading: const Icon(Icons.video_library_outlined),
          title: const Text('Enseñarle con un video o fotos'),
          subtitle: Text(_subiendo.isNotEmpty
              ? _subiendo
              : 'Graba tu casa con la cámara, despacio, diciendo "esta es la cocina" y "esto es la cafetera". Claude confirma los nombres.'),
          onTap: _subiendo.isEmpty ? _ensenarConVideo : null,
        ),
        for (final v in videos.take(4))
          ListTile(
            dense: true,
            leading: v['listo'] == true
                ? const Icon(Icons.check_circle_outline)
                : '${v['error']}'.isNotEmpty
                    ? const Icon(Icons.error_outline)
                    : const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2)),
            title: Text('${v['nombre']}', maxLines: 1, overflow: TextOverflow.ellipsis),
            subtitle: Text('${v['error']}'.isNotEmpty ? '${v['error']}' : '${v['estado']}'),
          ),
        ListTile(
          leading: const Icon(Icons.cleaning_services_outlined),
          title: const Text('Limpiar y revisar lo aprendido'),
          subtitle: Text(rev.isEmpty
              ? 'Se revisa solo cada día'
              : 'Se revisa solo cada día. La última vez quitó ${(rev['sin_foto_clara'] ?? 0) + (rev['vistas_ajenas'] ?? 0) + (rev['sitios_quitados'] ?? 0)}. '
                  'Perfiles: ${rev['confirmadas'] ?? 0} confirmados, ${rev['por_verificar'] ?? 0} por confirmar'),
          onTap: _limpiar,
        ),
        if (cosas.isNotEmpty)
          ExpansionTile(
            title: Text('Cosas que he visto (${cosas.length})'),
            subtitle: sinConfirmar > 0 ? Text('$sinConfirmar por confirmar: ✓ si el nombre está bien, lápiz para corregirlo') : null,
            shape: const Border(),
            onExpansionChanged: (v) {
              if (v) _cargar();
            },
            children: [
              for (final c in cosas)
                ListTile(
                  dense: true,
                  title: Text(c['por_confirmar'] == true ? '¿${c['nombre']}?' : '${c['nombre']}'),
                  subtitle: Text('${c['donde']} · ${c['cuando']}${c['por_confirmar'] == true ? ' · por confirmar' : ''}'),
                  onTap: c['foto'] == true ? () => _verFoto(c) : null,
                  leading: Icon(c['foto'] == true ? Icons.image_outlined : Icons.place_outlined),
                  trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                    if (c['por_confirmar'] == true)
                      IconButton(
                          tooltip: 'Está bien',
                          visualDensity: VisualDensity.compact,
                          icon: const Icon(Icons.check),
                          onPressed: () => _hacer(() => widget.c.post('/objetos/${c['id']}', {}))),
                    IconButton(
                        tooltip: 'Corregir el nombre',
                        visualDensity: VisualDensity.compact,
                        icon: const Icon(Icons.edit_outlined),
                        onPressed: () => _corregir(c)),
                    IconButton(
                        tooltip: 'Olvidar',
                        visualDensity: VisualDensity.compact,
                        icon: const Icon(Icons.delete_outline),
                        onPressed: () => _hacer(() => widget.c.delete('/objetos/${c['id']}'))),
                  ]),
                ),
            ],
          ),
      ]),
    );
  }
}
