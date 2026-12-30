import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../servicios/conexion.dart';

/// Las apps instaladas para los lentes Halo. Viven en la PC (carpeta HaloStack/apps), asi que la web y el celular ven
/// lo mismo. Son Lua del SDK oficial: lo que otros hicieron entra tal cual, y lo tuyo se exporta para cualquiera.
class AppsLentesPantalla extends StatefulWidget {
  final Conexion c;
  final String enlaceEmulador;
  const AppsLentesPantalla(this.c, {super.key, required this.enlaceEmulador});

  @override
  State<AppsLentesPantalla> createState() => _AppsLentesState();
}

class _AppsLentesState extends State<AppsLentesPantalla> {
  Map<String, dynamic>? _d;
  String? _error;
  bool _ocupado = false;

  Conexion get _c => widget.c;

  @override
  void initState() {
    super.initState();
    unawaited(_cargar());
  }

  Future<void> _cargar() async {
    try {
      final d = Map<String, dynamic>.from(await _c.get('/lentes/apps') as Map);
      if (mounted) setState(() => (_d = d, _error = null));
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  /// Hace algo en la PC mostrando que trabaja; si falla, dice por que. Devuelve null si fallo.
  Future<T?> _hacer<T>(Future<T> Function() f) async {
    if (_ocupado) return null;
    setState(() => _ocupado = true);
    T? r;
    try {
      r = await f();
    } catch (e) {
      _aviso('$e'.replaceFirst('Exception: ', ''));
    }
    if (mounted) setState(() => _ocupado = false);
    await _cargar();
    return r;
  }

  Future<String?> _pedirTexto(String titulo, String etiqueta, String boton, {String ayuda = '', String valor = ''}) async {
    final campo = TextEditingController(text: valor);
    return showDialog<String>(
        context: context,
        builder: (x) => AlertDialog(
              title: Text(titulo),
              content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                if (ayuda.isNotEmpty) Text(ayuda, style: const TextStyle(fontSize: 13)),
                TextField(
                    controller: campo, autofocus: true, decoration: InputDecoration(labelText: etiqueta),
                    onSubmitted: (v) => Navigator.pop(x, v.trim())),
              ]),
              actions: [
                TextButton(onPressed: () => Navigator.pop(x), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(x, campo.text.trim()), child: Text(boton)),
              ],
            ));
  }

  // ------------------------------------------------------------------ agregar
  Future<void> _agregar() async {
    final que = await showModalBottomSheet<String>(
        context: context,
        showDragHandle: true,
        builder: (x) => SafeArea(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                ListTile(
                    leading: const Icon(Icons.link),
                    title: const Text('Desde GitHub'),
                    subtitle: const Text('Pega el enlace de la app que hizo otra persona'),
                    onTap: () => Navigator.pop(x, 'github')),
                ListTile(
                    leading: const Icon(Icons.upload_file),
                    title: const Text('Desde un archivo'),
                    subtitle: const Text('Un .haloapp, un .zip o un .lua'),
                    onTap: () => Navigator.pop(x, 'archivo')),
                ListTile(
                    leading: const Icon(Icons.code),
                    title: const Text('Programar una nueva'),
                    subtitle: const Text('Empieza con un ejemplo que ya corre'),
                    onTap: () => Navigator.pop(x, 'nueva')),
                const Padding(
                    padding: EdgeInsets.fromLTRB(20, 4, 20, 16),
                    child: Text('Tambien a mano: deja la carpeta o el archivo en HaloStack\\apps de la PC y sale aqui sola.',
                        style: TextStyle(fontSize: 12, color: Colors.white70))),
              ]),
            ));
    if (!mounted || que == null) return;
    if (que == 'nueva') {
      final n = await _pedirTexto('App nueva', 'Nombre', 'Crear');
      if (n == null || n.isEmpty) return;
      final r = await _hacer(() => _c.post('/lentes/apps/nueva', {'nombre': n}));
      if (r is Map) await _editar(Map<String, dynamic>.from(r));
    } else if (que == 'github') {
      final u = await _pedirTexto('Desde GitHub', 'https://github.com/autor/proyecto', 'Buscar',
          ayuda: 'Sirve el proyecto, una carpeta o un archivo .lua. Entra apagada: antes de activarla ves sus permisos.');
      if (u == null || u.isEmpty) return;
      await _instalar((ruta) async => Map<String, dynamic>.from(
          await _c.post('/lentes/apps/github', {'url': u, 'ruta': ruta}, espera: const Duration(minutes: 3)) as Map));
    } else {
      final r = await FilePicker.platform.pickFiles(type: FileType.any, withData: true);
      final f = r?.files.first;
      final datos = f?.bytes;
      if (f == null || datos == null) return;
      await _instalar((ruta) => _c.subirAppLentes(f.name, datos, ruta: ruta));
    }
  }

  /// Instala; si el paquete trae varias apps, pregunta cual y repite con esa.
  Future<void> _instalar(Future<Map<String, dynamic>> Function(String ruta) f) async {
    var r = await _hacer(() => f(''));
    final varias = (r?['elegir'] as List?)?.cast<Map>();
    if (varias != null) {
      if (!mounted) return;
      final ruta = await showDialog<String>(
          context: context,
          builder: (x) => SimpleDialog(title: Text('Trae ${varias.length} apps: ¿cual quieres?'), children: [
                for (final v in varias)
                  SimpleDialogOption(
                    onPressed: () => Navigator.pop(x, '${v['ruta']}'),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text('${v['nombre']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                      Text('${v['ruta']}', style: const TextStyle(fontSize: 11, color: Colors.white60)),
                    ]),
                  ),
              ]));
      if (ruta == null) return;
      r = await _hacer(() => f(ruta));
    }
    if (r != null && r['id'] != null) _aviso('${r['nombre']} agregada. Esta apagada hasta que la actives.');
  }

  // ------------------------------------------------------------------ gestionar
  Future<void> _activar(Map<String, dynamic> a, bool si) async {
    final permisos = (a['permisos'] as List).cast<Map>();
    if (si) {
      final ok = await showDialog<bool>(
          context: context,
          builder: (x) => AlertDialog(
                title: Text('¿Activar ${a['nombre']}?'),
                content: SingleChildScrollView(
                  child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(permisos.isEmpty ? 'Solo usa la pantalla y el boton.' : 'Su codigo usa esto de los lentes:'),
                    for (final p in permisos)
                      Padding(
                          padding: const EdgeInsets.only(top: 6),
                          child: Text('•  ${p['texto']}${a['cambio_permisos'] == true && p['nuevo'] == true ? '  (nuevo)' : ''}')),
                    if (a['disimula'] == true)
                      const Padding(
                          padding: EdgeInsets.only(top: 10),
                          child: Text('Ojo: su codigo no deja ver con certeza que usa, por eso salen todos.',
                              style: TextStyle(color: Colors.orangeAccent))),
                    const Padding(
                        padding: EdgeInsets.only(top: 10),
                        child: Text('Corre aislada: no ve tu memoria, tus cuentas ni tus archivos.',
                            style: TextStyle(fontSize: 12, color: Colors.white70))),
                  ]),
                ),
                actions: [
                  TextButton(onPressed: () => Navigator.pop(x, false), child: const Text('Cancelar')),
                  FilledButton(onPressed: () => Navigator.pop(x, true), child: const Text('Activar')),
                ],
              ));
      if (ok != true) return;
    }
    await _hacer(() => _c.post('/lentes/apps/${a['id']}', {'activa': si}));
  }

  Future<void> _probar(Map<String, dynamic> a) async {
    final r = await _hacer(() => _c.post('/lentes/apps/${a['id']}/correr', {}));
    if (r == null || widget.enlaceEmulador.isEmpty) return;
    await launchUrl(Uri.parse(widget.enlaceEmulador),
        mode: LaunchMode.externalApplication, webOnlyWindowName: 'halo-emulador');
  }

  Future<void> _exportar(Map<String, dynamic> a) =>
      launchUrl(Uri.parse(_c.urlAppLentes('${a['id']}')), mode: LaunchMode.externalApplication).then((_) {});

  Future<void> _quitar(Map<String, dynamic> a) async {
    final r = await _hacer(() => _c.delete('/lentes/apps/${a['id']}'));
    if (r is! Map || !mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('${a['nombre']} quitada'),
        action: SnackBarAction(
            label: 'Deshacer', onPressed: () => _hacer(() => _c.post('/lentes/apps/recuperar', {'id': r['quitada']})))));
  }

  Future<void> _datos(Map<String, dynamic> a) async {
    const campos = [('nombre', 'Nombre'), ('version', 'Version'), ('autor', 'Autor'), ('licencia', 'Licencia (MIT, Apache-2.0...)'), ('descripcion', 'Que hace')];
    final t = {for (final (k, _) in campos) k: TextEditingController(text: '${a[k] ?? ''}')};
    final ok = await showDialog<bool>(
        context: context,
        builder: (x) => AlertDialog(
              title: const Text('Datos de la app'),
              content: SingleChildScrollView(
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  const Text('Esto viaja dentro del paquete cuando la compartes.', style: TextStyle(fontSize: 13)),
                  for (final (k, n) in campos) TextField(controller: t[k], decoration: InputDecoration(labelText: n)),
                ]),
              ),
              actions: [
                TextButton(onPressed: () => Navigator.pop(x, false), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(x, true), child: const Text('Guardar')),
              ],
            ));
    if (ok == true) await _hacer(() => _c.post('/lentes/apps/${a['id']}', {for (final e in t.entries) e.key: e.value.text}));
  }

  Future<void> _editar(Map<String, dynamic> a) async {
    await Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => _EditorApp(_c, a, _probar)));
    await _cargar();
  }

  // ------------------------------------------------------------------ pantalla
  Widget _tarjeta(Map<String, dynamic> a) {
    final activa = a['activa'] == true, corre = a['corriendo'] == true, error = '${a['error'] ?? ''}';
    final permisos = (a['permisos'] as List).cast<Map>();
    final notas = [
      if (error.isNotEmpty) error,
      if ((a['faltan'] as List).isNotEmpty) 'Le faltan archivos: ${(a['faltan'] as List).join(', ')}',
      if (a['cambio_permisos'] == true) 'Su codigo cambio y pide mas permisos: activala otra vez si estas de acuerdo',
      if (a['espera_programa'] == true) 'Espera datos de su programa de celular o PC: sola puede no mostrar mucho',
      if (a['cabe'] == false) 'Es mas grande de lo que cabe en los lentes (unos 120 KB)',
    ];
    final datos = [
      'v${a['version']}',
      if ('${a['autor']}'.isNotEmpty) 'de ${a['autor']}',
      if ('${a['licencia']}'.isNotEmpty) '${a['licencia']}',
    ].join(' · ');
    return Card(
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 4),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SwitchListTile(
            secondary: Icon(corre ? Icons.play_circle : Icons.extension, color: activa ? Colors.greenAccent : null),
            title: Text('${a['nombre']}'),
            subtitle: Text(corre ? '$datos\nCorriendo en el emulador' : datos),
            value: activa,
            onChanged: _ocupado || error.isNotEmpty ? null : (v) => _activar(a, v),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              if ('${a['descripcion']}'.isNotEmpty) Text('${a['descripcion']}'),
              Text(permisos.isEmpty ? 'Usa: pantalla y boton' : 'Usa: ${permisos.map((p) => p['id']).join(', ')}',
                  style: const TextStyle(fontSize: 12, color: Colors.white70)),
              for (final n in notas) Text(n, style: const TextStyle(fontSize: 12, color: Colors.orangeAccent)),
            ]),
          ),
          OverflowBar(alignment: MainAxisAlignment.end, children: [
            if (corre)
              TextButton.icon(
                  onPressed: () => _hacer(() => _c.post('/lentes/apps/parar', {})),
                  icon: const Icon(Icons.stop), label: const Text('Parar'))
            else
              TextButton.icon(
                  onPressed: activa && !_ocupado ? () => _probar(a) : null,
                  icon: const Icon(Icons.play_arrow), label: const Text('Probar')),
            TextButton.icon(
                onPressed: error.isEmpty ? () => _exportar(a) : null,
                icon: const Icon(Icons.ios_share), label: const Text('Exportar')),
            PopupMenuButton<String>(
              onSelected: (v) => switch (v) { 'codigo' => _editar(a), 'datos' => _datos(a), _ => _quitar(a) },
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'codigo', child: Text('Ver y cambiar el codigo')),
                PopupMenuItem(value: 'datos', child: Text('Nombre, autor y licencia')),
                PopupMenuItem(value: 'quitar', child: Text('Quitar')),
              ],
            ),
          ]),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final apps = (_d?['apps'] as List? ?? const []).map((a) => Map<String, dynamic>.from(a as Map)).toList();
    final quitadas = (_d?['quitadas'] as List? ?? const []).cast<Map>();
    final avisos = (_d?['avisos'] as List? ?? const []);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Apps de los lentes'),
        actions: [IconButton(tooltip: 'Actualizar', onPressed: _cargar, icon: const Icon(Icons.refresh))],
        bottom: _ocupado
            ? const PreferredSize(preferredSize: Size.fromHeight(3), child: LinearProgressIndicator(minHeight: 3))
            : null,
      ),
      floatingActionButton: FloatingActionButton.extended(
          onPressed: _ocupado ? null : _agregar, icon: const Icon(Icons.add), label: const Text('Agregar')),
      body: RefreshIndicator(
        onRefresh: _cargar,
        child: ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 96), children: [
          if (_error != null) Card(child: ListTile(leading: const Icon(Icons.cloud_off), title: Text(_error!))),
          if (_d == null && _error == null) const Center(child: Padding(padding: EdgeInsets.all(40), child: CircularProgressIndicator())),
          if (_d != null && apps.isEmpty)
            const Card(
                child: ListTile(
                    leading: Icon(Icons.extension),
                    title: Text('Todavia no hay apps'),
                    subtitle: Text('Pulsa Agregar: trae una de GitHub, sube un archivo o programa la tuya.'))),
          for (final a in apps) _tarjeta(a),
          for (final v in avisos)
            Card(child: ListTile(leading: const Icon(Icons.warning_amber, color: Colors.orangeAccent), title: Text('$v'))),
          if (apps.isNotEmpty)
            const Padding(
                padding: EdgeInsets.all(8),
                child: Text('Probar la abre en el emulador de la PC. Subirlas a los lentes reales llega cuando los tengas '
                    'para comprobarlo.', style: TextStyle(fontSize: 12, color: Colors.white70))),
          if (quitadas.isNotEmpty)
            ExpansionTile(title: Text('Quitadas (${quitadas.length})'), children: [
              for (final q in quitadas)
                ListTile(
                    dense: true,
                    title: Text('${q['nombre']}'),
                    trailing: TextButton(
                        onPressed: () => _hacer(() => _c.post('/lentes/apps/recuperar', {'id': q['id']})),
                        child: const Text('Recuperar'))),
            ]),
          if (_d != null)
            Padding(
                padding: const EdgeInsets.all(8),
                child: SelectableText('Carpeta en la PC: ${_d!['carpeta']}',
                    style: const TextStyle(fontSize: 11, color: Colors.white54))),
        ]),
      ),
    );
  }
}

/// Ver y cambiar el Lua de una app, y probarlo en el emulador sin salir.
class _EditorApp extends StatefulWidget {
  final Conexion c;
  final Map<String, dynamic> app;
  final Future<void> Function(Map<String, dynamic>) probar;
  const _EditorApp(this.c, this.app, this.probar);

  @override
  State<_EditorApp> createState() => _EditorAppState();
}

class _EditorAppState extends State<_EditorApp> {
  final _texto = TextEditingController();
  late String _archivo = '${widget.app['entrada']}'.isNotEmpty ? '${widget.app['entrada']}' : 'main.lua';
  late Map<String, dynamic> _app = widget.app;
  String _guardado = '';
  bool _cargando = true;

  bool get _cambio => _texto.text != _guardado;

  @override
  void initState() {
    super.initState();
    _texto.addListener(() {
      if (mounted) setState(() {});
    });
    unawaited(_leer(_archivo));
  }

  @override
  void dispose() {
    _texto.dispose();
    super.dispose();
  }

  void _aviso(Object t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$t'.replaceFirst('Exception: ', ''))));
  }

  Future<void> _leer(String archivo) async {
    try {
      final d = await widget.c.get('/lentes/apps/${_app['id']}/codigo', {'archivo': archivo}) as Map;
      _guardado = '${d['texto']}'.replaceAll('\r\n', '\n');
      _archivo = archivo;
      _texto.text = _guardado;
    } catch (e) {
      _aviso(e);
    }
    if (mounted) setState(() => _cargando = false);
  }

  Future<bool> _guardar() async {
    final t = _texto.text;
    try {
      _app = Map<String, dynamic>.from(
          await widget.c.post('/lentes/apps/${_app['id']}/codigo', {'archivo': _archivo, 'texto': t}) as Map);
      if (mounted) setState(() => _guardado = t);
      return true;
    } catch (e) {
      _aviso(e);
      return false;
    }
  }

  Future<void> _probar() async {
    if (_cambio && !await _guardar()) return;
    if (_app['activa'] != true) {
      _aviso('Activala primero en la lista: asi ves que permisos usa.');
      return;
    }
    await widget.probar(_app);
  }

  Future<bool> _salir() async {
    if (!_cambio) return true;
    return await showDialog<bool>(
            context: context,
            builder: (x) => AlertDialog(
                  title: const Text('Hay cambios sin guardar'),
                  actions: [
                    TextButton(onPressed: () => Navigator.pop(x, false), child: const Text('Seguir editando')),
                    TextButton(onPressed: () => Navigator.pop(x, true), child: const Text('Salir sin guardar')),
                  ],
                )) ??
        false;
  }

  @override
  Widget build(BuildContext context) {
    final archivos = (_app['archivos'] as List).cast<String>();
    return PopScope(
      canPop: !_cambio,
      onPopInvokedWithResult: (hecho, _) async {
        if (hecho) return;
        final nav = Navigator.of(context);
        if (await _salir()) nav.pop();
      },
      child: Scaffold(
        appBar: AppBar(title: Text('${_app['nombre']}'), actions: [
          IconButton(
              tooltip: 'Guardar',
              onPressed: _cambio ? () async {
                if (await _guardar()) _aviso('Guardado');
              } : null,
              icon: const Icon(Icons.save)),
          IconButton(tooltip: 'Guardar y probar', onPressed: _probar, icon: const Icon(Icons.play_arrow)),
        ]),
        body: _cargando
            ? const Center(child: CircularProgressIndicator())
            : Column(children: [
                if (archivos.length > 1)
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 12),
                    child: DropdownButton<String>(
                      isExpanded: true,
                      value: archivos.contains(_archivo) ? _archivo : null,
                      items: [for (final f in archivos) DropdownMenuItem(value: f, child: Text(f))],
                      onChanged: (f) async {
                        if (f != null && f != _archivo && await _salir()) await _leer(f);
                      },
                    ),
                  ),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: TextField(
                      controller: _texto,
                      expands: true,
                      maxLines: null,
                      minLines: null,
                      autocorrect: false,
                      enableSuggestions: false,
                      keyboardType: TextInputType.multiline,
                      textAlignVertical: TextAlignVertical.top,
                      style: const TextStyle(fontFamily: 'monospace', fontSize: 13, height: 1.35),
                      decoration: const InputDecoration(border: OutlineInputBorder()),
                    ),
                  ),
                ),
              ]),
      ),
    );
  }
}
