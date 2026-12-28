import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:file_picker/file_picker.dart';
import 'package:image_picker/image_picker.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart';
import 'barra_carga.dart';
import 'consulta_asistida.dart';
import 'texto_rico.dart';
import '../servicios/conexion.dart';
import '../servicios/halo.dart';
import 'llamada_pantalla.dart';
import 'vincular_sesion.dart';

class Mensaje {
  final bool usuario;
  String texto;
  final Uint8List? foto;
  final String? fotoUrl;
  String? detalle;
  bool cargando;
  bool error;
  String? confirmar; // algo espera tu "si" (pulsar un boton en una pagina, mandar un mensaje...)
  bool siempre = false; // se puede dejar permitido para siempre (ese boton de ese sitio)
  List<String>? asistida; // consultas oficiales en vivo que hace el celular (corte, USCIS)
  Mensaje(this.usuario, this.texto,
      {this.foto, this.fotoUrl, this.detalle, this.cargando = false, this.error = false});
}

class ChatPantalla extends StatefulWidget {
  final Servicios s;
  const ChatPantalla(this.s, {super.key});

  @override
  State<ChatPantalla> createState() => _ChatPantallaState();
}

class _ChatPantallaState extends State<ChatPantalla> {
  Object? _leyendo; // el mensaje que se esta leyendo en voz alta (sus botones pasan a pausar/parar)
  final _texto = TextEditingController();
  final _scroll = ScrollController();
  final List<Mensaje> _mensajes = [];
  Uint8List? _foto;
  final List<(String, Uint8List)> _archivos = []; // PDF, Word, Excel, texto o fotos para mandar (hasta 10)
  String? _trabajo;
  bool _escuchando = false;
  bool _historialCargado = false;

  Conexion get _c => widget.s.conexion;

  StreamSubscription<String>? _sync;

  @override
  void initState() {
    super.initState();
    _c.addListener(_cambio);
    widget.s.halo.addListener(_cambio);
    widget.s.insignias.addListener(_cambio);
    _texto.addListener(_textoCambio);
    // lo que preguntes en otro dispositivo (web, telefono, lentes, llamada) aparece aqui al instante
    _sync = _c.sincronizar.where((q) => q == 'chat').listen((_) => _recargar());
    _cargarHistorial();
  }

  Future<void> _recargar() async {
    if (!mounted || _trabajo != null) return; // no interrumpe una respuesta en curso
    // antes se borraba todo y se volvia a cargar (se veia un scroll rapido cada vez que llegaba algo, y si estabas
    // leyendo mas arriba te bajaba): ahora solo se cambia si hay algo nuevo, y solo baja si ya estabas abajo
    final abajo = !_scroll.hasClients || _scroll.position.pixels >= _scroll.position.maxScrollExtent - 160;
    final nuevos = await _historial();
    if (!mounted || nuevos == null || _trabajo != null) return;
    String firma(List<Mensaje> l) => l.map((m) => '${m.usuario ? 1 : 0}${m.texto}').join('\u0001');
    if (firma(nuevos) == firma(_mensajes)) return;
    setState(() => _mensajes
      ..clear()
      ..addAll(nuevos));
    if (abajo) _abajo();
  }

  @override
  void dispose() {
    _texto.removeListener(_textoCambio);
    widget.s.insignias.removeListener(_cambio);
    _sync?.cancel();
    _c.removeListener(_cambio);
    widget.s.halo.removeListener(_cambio);
    super.dispose();
  }

  void _cambio() {
    if (!mounted) return;
    setState(() {});
    if (_c.estado == EstadoConexion.conectado && !_historialCargado) _cargarHistorial();
  }

  Future<void> _cargarHistorial() async {
    if (_c.estado != EstadoConexion.conectado || _historialCargado) return;
    _historialCargado = true;
    final previos = await _historial();
    if (previos == null) {
      _historialCargado = false;
      return;
    }
    if (mounted) setState(() => _mensajes.insertAll(0, previos));
    _abajo();
  }

  Future<List<Mensaje>?> _historial() async {
    try {
      final r = await _c.get('/historial', {'limite': '20'});
      final lista = (r['conversaciones'] as List).reversed;
      final previos = <Mensaje>[];
      for (final m in lista) {
        if (m['origen'] == 'aviso') {
          // la PC aviso sola (correo importante, buenos dias): solo la tarjeta del asistente
          previos.add(Mensaje(false, '${m['pregunta']}\n${m['respuesta']}', detalle: 'aviso'));
          continue;
        }
        final foto = m['foto'] as String?;
        previos.add(Mensaje(true, m['pregunta'] as String,
            fotoUrl: foto != null ? _c.urlFoto(foto) : null,
            detalle: switch (m['origen']) {
              'halo' => 'desde los lentes',
              'llamada' => 'en llamada',
              _ => null,
            }));
        previos.add(Mensaje(false, m['respuesta'] as String, detalle: m['proveedor'] as String?));
      }
      return previos;
    } catch (_) {
      return null;
    }
  }

  void _abajo() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(_scroll.position.maxScrollExtent,
            duration: const Duration(milliseconds: 200), curve: Curves.easeOut);
      }
    });
  }

  Future<void> _enviar([String? textoDirecto]) async {
    var texto = (textoDirecto ?? _texto.text).trim();
    final foto = _foto;
    final archivos = List<(String, Uint8List)>.of(_archivos);
    if (texto.isEmpty && foto == null && archivos.isEmpty) return;
    if (texto.isEmpty && archivos.isEmpty) texto = '¿Qué ves en esta foto?';
    final nombres = archivos.map((a) => a.$1).join(', ');
    _texto.clear();
    HapticFeedback.lightImpact();
    final respuesta = Mensaje(false, '', cargando: true);
    setState(() {
      // el resultado de una consulta en vivo trae toda la pagina: en la burbuja solo va una linea
      final mostrar = texto.startsWith('Resultado de la consulta')
          ? '🔎 Resultado de la consulta en vivo (Halo lo está leyendo)'
          : texto;
      _mensajes.add(Mensaje(true, archivos.isEmpty ? mostrar : '📎 $nombres${texto.isEmpty ? '' : '\n$texto'}',
          foto: foto));
      _mensajes.add(respuesta);
      _foto = null;
      _archivos.clear();
    });
    _abajo();
    // "leeme el correo de...", "lee en voz alta...": esta respuesta se escucha aunque no lo tengas activado
    final hablar = widget.s.ajustes.hablarRespuestas ||
        RegExp(r'^\s*(l[eé]e(me|lo|la|los|las)\b|lee en voz alta|d[ií]melo en voz)', caseSensitive: false)
            .hasMatch(texto);
    if (hablar) await widget.s.voz.callar();
    // los archivos van primero a la PC por HTTP (aguanta PDF grandes); la pregunta solo lleva sus ids
    final subidos = <String>[];
    if (archivos.isNotEmpty) {
      final mb = archivos.fold<int>(0, (s, a) => s + a.$2.length) / (1024 * 1024);
      setState(() => respuesta.texto = 'Subiendo ${archivos.length == 1 ? 'el archivo' : '${archivos.length} archivos'}'
          '${mb >= 5 ? ' (${mb.toStringAsFixed(0)} MB)' : ''}… ');
      try {
        for (final a in archivos) {
          subidos.add(await _c.subirArchivo(a.$1, a.$2));
        }
      } catch (e) {
        if (!mounted) return;
        setState(() {
          respuesta.texto = 'No pude subir los archivos a tu PC: $e';
          respuesta.error = true;
          respuesta.cargando = false;
        });
        return;
      }
      if (!mounted) return;
      setState(() => respuesta.texto = '');
    }
    final (id, eventos) = _c.preguntar(texto,
        foto: foto, proveedor: widget.s.ajustes.proveedor, subidos: subidos);
    _trabajo = id;
    await for (final ev in eventos) {
      if (!mounted) return;
      setState(() {
        switch (ev.tipo) {
          case 'delta':
            respuesta.texto += ev.texto;
            if (hablar) widget.s.voz.alimentar(ev.texto);
            break;
          case 'fin':
            respuesta.texto = ev.texto.isEmpty ? respuesta.texto : ev.texto;
            respuesta.cargando = false;
            final ms = ev.datos['ms'];
            respuesta.detalle = '${ev.datos['proveedor'] ?? ''}${ms != null && ms > 0 ? ' · ${(ms / 1000).toStringAsFixed(1)} s' : ''}';
            respuesta.confirmar = ev.datos['confirmar'] as String?;
            respuesta.siempre = ev.datos['siempre'] == true;
            final asis = ev.datos['asistida'];
            respuesta.asistida = asis is List && asis.isNotEmpty
                ? asis.map((e) => '$e').toList()
                : asis is String
                    ? [asis]
                    : null;
            // la pagina le pidio "no soy un robot" a Halo: el celular hace la consulta solo, sin esperar a que toques
            if (respuesta.asistida != null && !kIsWeb) {
              final m = respuesta;
              Future<void>.delayed(const Duration(milliseconds: 600), () => _consultaAsistida(m));
            }
            break;
          case 'error':
            respuesta.texto = ev.texto;
            respuesta.error = true;
            respuesta.cargando = false;
            break;
          case 'cancelado':
            respuesta.cargando = false;
            respuesta.detalle = 'cancelado';
            break;
        }
      });
      _abajo();
    }
    _trabajo = null;
    respuesta.cargando = false;
    if (mounted) setState(() {});
    if (hablar) {
      if (respuesta.error) {
        await widget.s.voz.callar();
      } else {
        widget.s.voz.terminarFrases();
      }
    }
  }

  Future<void> _microfono() async {
    if (_escuchando) {
      await widget.s.voz.pararEscucha();
      return;
    }
    await widget.s.voz.callar();
    setState(() => _escuchando = true);
    try {
      final texto = await widget.s.voz.escuchar((parcial) {
        if (mounted) setState(() => _texto.text = parcial);
      });
      if (mounted) setState(() => _escuchando = false);
      if (texto.trim().isNotEmpty) await _enviar(texto);
    } catch (e) {
      if (mounted) {
        setState(() => _escuchando = false);
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
      }
    }
  }

  Future<void> _llamar() async {
    await widget.s.voz.callar();
    if (!mounted) return;
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => LlamadaPantalla(widget.s)));
    if (!mounted) return;
    setState(() => _mensajes.clear()); // la llamada queda en el historial del chat
    _historialCargado = false;
    await _cargarHistorial();
  }

  /// En el telefono se elige: fotos de la galeria (una o varias) o tomar una con la camara. En la web, la galeria.
  // con el cuadro vacio se ve el microfono; al escribir, el boton de enviar (como en las apps de mensajes)
  bool _vacio = true;
  void _textoCambio() {
    final v = _texto.text.trim().isEmpty;
    if (v != _vacio && mounted) setState(() => _vacio = v);
  }

  /// Un solo boton para adjuntar (antes eran dos iconos parecidos al lado del texto).
  Future<void> _menuAdjuntar() async {
    final que = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          ListTile(
              leading: const Icon(Icons.add_photo_alternate_outlined),
              title: const Text('Foto'),
              subtitle: const Text('De la galería o con la cámara'),
              onTap: () => Navigator.pop(ctx, 'foto')),
          ListTile(
              leading: const Icon(Icons.attach_file),
              title: const Text('Documento'),
              subtitle: const Text('PDF, Word, Excel...'),
              onTap: () => Navigator.pop(ctx, 'doc')),
        ]),
      ),
    );
    if (que == 'foto') await _camara();
    if (que == 'doc') await _adjuntar();
  }

  Future<void> _camara() async {
    var desde = ImageSource.gallery;
    if (!kIsWeb) {
      final elegido = await showModalBottomSheet<ImageSource>(
        context: context,
        builder: (ctx) => SafeArea(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            ListTile(
              leading: const Icon(Icons.photo_library_outlined),
              title: const Text('Fotos de la galería'),
              subtitle: const Text('Una o varias'),
              onTap: () => Navigator.pop(ctx, ImageSource.gallery),
            ),
            ListTile(
              leading: const Icon(Icons.photo_camera_outlined),
              title: const Text('Tomar una foto'),
              onTap: () => Navigator.pop(ctx, ImageSource.camera),
            ),
          ]),
        ),
      );
      if (elegido == null) return;
      desde = elegido;
    }
    try {
      if (desde == ImageSource.camera) {
        final img = await ImagePicker()
            .pickImage(source: ImageSource.camera, maxWidth: 1600, maxHeight: 1600, imageQuality: 85);
        if (img == null) return;
        final bytes = await img.readAsBytes();
        setState(() => _foto = bytes);
        return;
      }
      // al achicarlas se guardan como JPG (las HEIC del Samsung tambien), asi la PC las puede ver
      final fotos =
          await ImagePicker().pickMultiImage(maxWidth: 1600, maxHeight: 1600, imageQuality: 85, limit: _maxArchivos);
      if (fotos.isEmpty) return;
      if (fotos.length == 1 && _archivos.isEmpty) {
        final bytes = await fotos.first.readAsBytes();
        setState(() => _foto = bytes);
        return;
      }
      final leidas = <(String, Uint8List)>[];
      for (final (i, f) in fotos.indexed) {
        final nombre = f.name.toLowerCase().endsWith('.jpg') || f.name.toLowerCase().endsWith('.jpeg')
            ? f.name
            : 'foto_${i + 1}.jpg';
        leidas.add((nombre, await f.readAsBytes()));
      }
      setState(() {
        for (final a in leidas) {
          if (_archivos.length < _maxArchivos) _archivos.add(a);
        }
      });
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('No pude abrir tus fotos: $e')));
      }
    }
  }

  static const _maxArchivos = 10, _maxUno = 150 * 1024 * 1024, _maxTotal = 300 * 1024 * 1024;

  /// Uno o varios archivos a la vez. Una sola foto va como foto (el modelo la ve); varios archivos, fotos
  /// incluidas, van juntos para que el asistente diga que es cada uno y como se relaciona con tu vida.
  Future<void> _adjuntar() async {
    final r = await FilePicker.platform.pickFiles(
        type: FileType.custom,
        allowedExtensions: const ['pdf', 'docx', 'xlsx', 'txt', 'csv', 'md', 'jpg', 'jpeg', 'png', 'webp', 'heic', 'heif', 'zip'],
        allowMultiple: true,
        withData: true);
    if (r == null || r.files.isEmpty) return;
    final elegidos = r.files.where((f) => f.bytes != null).toList();
    const fotos = ['jpg', 'jpeg', 'png', 'webp'];
    if (elegidos.length == 1 && _archivos.isEmpty && fotos.contains((elegidos.first.extension ?? '').toLowerCase())) {
      setState(() => _foto = elegidos.first.bytes);
      return;
    }
    final fuera = <String>[];
    var total = _archivos.fold<int>(0, (s, a) => s + a.$2.length);
    setState(() {
      for (final f in elegidos) {
        final n = f.bytes!.length;
        if (_archivos.length >= _maxArchivos || n > _maxUno || total + n > _maxTotal) {
          fuera.add(f.name);
          continue;
        }
        _archivos.add((f.name, f.bytes!));
        total += n;
      }
    });
    if (fuera.isNotEmpty && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('No agregue ${fuera.length} (maximo 10 archivos, 150 MB cada uno y 300 MB en total): '
              '${fuera.join(', ')}')));
    }
  }

  /// Texto de la respuesta con botones para abrir los PDF/Word que creo ("📄 nombre.pdf").
  Widget _textoConArchivos(String texto) {
    final lineas = texto.split('\n');
    final archivos = <String>[];
    final resto = <String>[];
    for (final l in lineas) {
      final m = RegExp(r'^📄\s+(\S+\.(pdf|docx))\s*$').firstMatch(l.trim());
      if (m != null) {
        archivos.add(m.group(1)!);
      } else {
        resto.add(l);
      }
    }
    if (archivos.isEmpty) return TextoRico(texto);
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      TextoRico(resto.join('\n').trim()),
      for (final a in archivos)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: FilledButton.tonalIcon(
            onPressed: () => launchUrl(Uri.parse(_c.urlDocumento(a)), mode: LaunchMode.externalApplication),
            icon: Icon(a.endsWith('.pdf') ? Icons.picture_as_pdf_outlined : Icons.description_outlined),
            label: Text(a, overflow: TextOverflow.ellipsis),
          ),
        ),
    ]);
  }

  Widget _estadoBarra() {
    final c = _c;
    final h = widget.s.halo;
    Color color;
    String txt;
    switch (c.estado) {
      case EstadoConexion.conectado:
        color = Colors.greenAccent;
        txt = 'PC conectada';
        break;
      case EstadoConexion.conectando:
        color = Colors.amber;
        txt = 'Conectando a la PC...';
        break;
      case EstadoConexion.sinConfigurar:
        color = Colors.grey;
        txt = 'Vincula tu PC en Ajustes';
        break;
      case EstadoConexion.desconectado:
        color = Colors.redAccent;
        txt = 'PC sin conexion';
        break;
    }
    final lentes = switch (h.estado) {
      EstadoHalo.listo => 'Lentes listos',
      EstadoHalo.escuchando => 'Lentes escuchando',
      EstadoHalo.pensando => 'Pensando...',
      EstadoHalo.foto => 'Tomando foto',
      EstadoHalo.hablando => 'Lentes hablando',
      EstadoHalo.actualizando => 'Actualizando lentes',
      EstadoHalo.buscando || EstadoHalo.conectando => 'Conectando lentes',
      _ => null,
    };
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 8, 4),
      child: Row(children: [
        Icon(Icons.circle, size: 10, color: color),
        const SizedBox(width: 6),
        Expanded(
          child: Text(lentes == null ? txt : '$txt · $lentes',
              style: Theme.of(context).textTheme.bodySmall, overflow: TextOverflow.ellipsis),
        ),
        // aviso chico si el acceso de WhatsApp o Discord caducó (tocarlo abre el codigo para vincular)
        for (final k in widget.s.insignias.caducadas)
          Padding(
            padding: const EdgeInsets.only(left: 4),
            child: ActionChip(
              visualDensity: VisualDensity.compact,
              avatar: const Icon(Icons.link_off, size: 16, color: Colors.redAccent),
              label: Text(widget.s.insignias.nombreDe(k), style: const TextStyle(fontSize: 12)),
              tooltip: 'El acceso caducó: toca para vincular',
              onPressed: () => vincularSesion(context, widget.s, k),
            ),
          ),
        if (!kIsWeb) // la llamada usa el microfono y el auricular del telefono
          IconButton(
            tooltip: 'Llamar (conversar por voz)',
            icon: const Icon(Icons.call, color: Colors.greenAccent),
            onPressed: c.estado == EstadoConexion.conectado ? _llamar : null,
          ),
        _selectorModelo(),
      ]),
    );
  }

  Widget _selectorModelo() {
    final listos = _c.proveedoresListos;
    final actual = widget.s.ajustes.proveedor;
    String nombre(String k) =>
        k == 'auto' ? 'Automatico' : ((_c.proveedores[k] as Map?)?['nombre'] ?? k).toString();
    return PopupMenuButton<String>(
      tooltip: 'Modelo',
      initialValue: actual,
      onSelected: (v) async {
        await widget.s.ajustes.setProveedor(v);
        setState(() {});
      },
      itemBuilder: (_) => [
        PopupMenuItem(value: '', child: Text('Principal (${nombre(_c.principal)})')),
        for (final e in listos) PopupMenuItem(value: e.key, child: Text(nombre(e.key))),
      ],
      child: Chip(
        visualDensity: VisualDensity.compact,
        avatar: const Icon(Icons.memory, size: 16),
        label: Text(actual.isEmpty ? 'Principal' : nombre(actual), overflow: TextOverflow.ellipsis),
      ),
    );
  }

  bool _consultando = false;

  Future<void> _consultaAsistida(Mensaje m) async {
    if (_consultando || m.asistida == null || !mounted) return;
    _consultando = true;
    try {
      // primero sin mostrar nada (detras de la pantalla); si una pagina pide "no soy un robot", se abre a la vista
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Consultando en vivo…')));
      final (q0, problema) = await consultaEnFondo(widget.s, m.asistida!);
      var q = q0;
      if (q == null && mounted && (problema ?? '').contains('robot')) {
        q = await abrirConsultaAsistida(context, widget.s, m.asistida!);
      } else if (q == null && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('No pude consultar: $problema')));
      }
      if (q != null && mounted) {
        setState(() => m.asistida = null);
        _enviar(q);
      }
    } finally {
      _consultando = false;
    }
  }

  void _responderPermiso(Mensaje m, String respuesta) {
    setState(() => m.confirmar = null);
    _enviar(respuesta);
  }

  Widget _burbuja(Mensaje m) {
    final tema = Theme.of(context).colorScheme;
    return Align(
      alignment: m.usuario ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * 0.84),
        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        decoration: BoxDecoration(
          color: m.usuario
              ? tema.primaryContainer
              : (m.error ? tema.errorContainer : tema.surfaceContainerHighest),
          borderRadius: BorderRadius.circular(16),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          if (m.foto != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: ClipRRect(borderRadius: BorderRadius.circular(10), child: Image.memory(m.foto!, height: 160)),
            ),
          if (m.fotoUrl != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(10),
                child: Image.network(m.fotoUrl!, height: 160, errorBuilder: (_, __, ___) => const SizedBox()),
              ),
            ),
          if (m.cargando && m.texto.isEmpty)
            const SizedBox(width: 24, height: 16, child: LinearProgressIndicator())
          else if (m.usuario)
            SelectableText(m.texto)
          else
            _textoConArchivos(m.texto),
          if (m.detalle != null && m.detalle!.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(m.detalle!,
                  style: Theme.of(context).textTheme.labelSmall?.copyWith(color: tema.onSurfaceVariant)),
            ),
          if (!m.usuario && m.asistida != null && !m.cargando)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: FilledButton.icon(
                onPressed: () => _consultaAsistida(m),
                icon: const Icon(Icons.how_to_reg_outlined),
                label: const Text('Hacer la consulta en el celular'),
              ),
            ),
          if (!m.usuario && m.confirmar != null && !m.cargando)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Wrap(spacing: 8, runSpacing: 4, children: [
                FilledButton(onPressed: () => _responderPermiso(m, 'sí'), child: const Text('Sí')),
                if (m.siempre)
                  OutlinedButton(
                      onPressed: () => _responderPermiso(m, 'sí, siempre'), child: const Text('Sí, siempre en este sitio')),
                TextButton(onPressed: () => _responderPermiso(m, 'no'), child: const Text('No')),
              ]),
            ),
          if (!m.usuario && !m.cargando && m.texto.trim().isNotEmpty)
            Align(
              alignment: Alignment.centerRight,
              child: ValueListenableBuilder<String>(
                valueListenable: widget.s.voz.estadoLectura,
                builder: (context, estado, _) {
                  final voz = widget.s.voz;
                  if (!identical(_leyendo, m) || estado == 'quieto') {
                    return IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Escuchar',
                      icon: const Icon(Icons.volume_up_outlined, size: 20),
                      onPressed: () {
                        _leyendo = m;
                        voz.hablar(m.texto);
                      },
                    );
                  }
                  final pausado = estado == 'pausado';
                  return Row(mainAxisSize: MainAxisSize.min, children: [
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: pausado ? 'Seguir' : 'Pausar',
                      icon: Icon(pausado ? Icons.play_arrow : Icons.pause, size: 20),
                      onPressed: () => pausado ? voz.seguir() : voz.pausar(),
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Parar',
                      icon: const Icon(Icons.stop, size: 20),
                      onPressed: () => voz.callar(),
                    ),
                  ]);
                },
              ),
            ),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final conectado = _c.estado == EstadoConexion.conectado;
    return Column(children: [
      _estadoBarra(),
      BarraCarga(widget.s), // la PC cargando el modelo en la tarjeta de video: barra con cuanto falta
      Expanded(
        child: _mensajes.isEmpty
            ? Center(
                child: Padding(
                  padding: const EdgeInsets.all(32),
                  child: Text(
                    conectado
                        ? 'Pregunta lo que quieras.\nDi "recuerda que..." para guardar algo en tu memoria.'
                        : 'Esperando conexion con tu PC',
                    textAlign: TextAlign.center,
                  ),
                ),
              )
            : ListView.builder(
                controller: _scroll,
                padding: const EdgeInsets.only(bottom: 8),
                itemCount: _mensajes.length,
                itemBuilder: (_, i) => _burbuja(_mensajes[i]),
              ),
      ),
      if (_archivos.isNotEmpty)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12),
          child: Wrap(spacing: 6, runSpacing: 2, children: [
            for (final a in _archivos)
              InputChip(
                avatar: const Icon(Icons.attach_file, size: 18),
                label: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 160),
                    child: Text(a.$1, overflow: TextOverflow.ellipsis)),
                onDeleted: () => setState(() => _archivos.remove(a)),
              ),
          ]),
        ),
      if (_foto != null)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12),
          child: Row(children: [
            ClipRRect(borderRadius: BorderRadius.circular(8), child: Image.memory(_foto!, height: 56)),
            IconButton(onPressed: () => setState(() => _foto = null), icon: const Icon(Icons.close)),
          ]),
        ),
      Padding(
        padding: const EdgeInsets.fromLTRB(8, 4, 8, 8),
        child: Row(children: [
          IconButton(
              tooltip: 'Adjuntar foto o documento',
              onPressed: conectado ? _menuAdjuntar : null,
              icon: const Icon(Icons.add_circle_outline)),
          Expanded(
            child: TextField(
              controller: _texto,
              minLines: 1,
              maxLines: 5,
              textInputAction: TextInputAction.send,
              onSubmitted: (_) => _enviar(),
              decoration: InputDecoration(
                hintText: _escuchando ? 'Escuchando...' : 'Escribe o habla',
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(24)),
                contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
              ),
            ),
          ),
          if (_trabajo != null)
            IconButton(
                tooltip: 'Parar', onPressed: () => _c.cancelar(_trabajo!), icon: const Icon(Icons.stop_circle_outlined))
          else if (kIsWeb || !_vacio || _foto != null)
            IconButton.filled(
                tooltip: 'Enviar', onPressed: conectado ? () => _enviar() : null, icon: const Icon(Icons.send)),
          if (!kIsWeb && (_vacio && _foto == null || _escuchando) && _trabajo == null)
            IconButton.filled(
              tooltip: _escuchando ? 'Dejar de escuchar' : 'Hablar',
              onPressed: conectado ? _microfono : null,
              icon: Icon(_escuchando ? Icons.stop : Icons.mic),
            ),
        ]),
      ),
    ]);
  }
}
