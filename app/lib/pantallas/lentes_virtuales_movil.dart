import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:wakelock_plus/wakelock_plus.dart';

import '../main.dart';
import '../servicios/conexion.dart';
import '../servicios/lc3.dart';
import '../servicios/microfono.dart';

/// Lentes virtuales: el celular hace de lentes Halo para desarrollar sin tenerlos.
/// Su camara y su microfono van en vivo a la PC, y la pagina /emulador de la PC muestra la pantalla de los Halo
/// simulada, lo que Halo entendio, lo que contesta y lo que hace (y por ahi suena su voz).
/// Para Halo cada pregunta es igual que una de los lentes reales (origen "halo").
class LentesVirtualesPantalla extends StatefulWidget {
  final Servicios s;
  const LentesVirtualesPantalla(this.s, {super.key});

  @override
  State<LentesVirtualesPantalla> createState() => _LentesVirtualesState();
}

class _LentesVirtualesState extends State<LentesVirtualesPantalla> with WidgetsBindingObserver {
  CameraController? _cam;
  // permisos que necesita: camara y microfono (null = todavia no se sabe)
  bool? _permCamara;
  bool? _permMic;
  bool _arrancado = false;
  bool _revisando = false;
  String _error = '';
  final _mic = Microfono();
  Timer? _cuadros;
  bool _tomando = false;
  Uint8List? _ultimoCuadro;
  final _micBuf = BytesBuilder(copy: false);
  StreamSubscription<Map<String, dynamic>>? _ordenes;

  String _modo = 'boton'; // 'boton' o 'siempre'
  bool _oirEnPc = true; // false: lo que oye el microfono no se manda a la PC (las preguntas si)
  String _estado = 'Listo';
  String _hud = '';
  final List<String> _paginas = [];
  String _entendio = '';
  String _respuesta = '';

  // pregunta en curso
  bool _ocupado = false;
  bool _escuchando = false;
  String? _idActual;
  DetectorSilencio? _silencio;
  DetectorVoz? _voz;
  Completer<void>? _finAudio;

  Conexion get _c => widget.s.conexion;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WakelockPlus.enable().catchError((_) {});
    _ordenes = _c.emulador.listen(_alOrden);
    unawaited(_arrancar());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _cuadros?.cancel();
    _ordenes?.cancel();
    unawaited(_mic.liberar());
    _cam?.dispose();
    _c.enviarEmulador({'t': 'emu_salir'});
    WakelockPlus.disable().catchError((_) {});
    super.dispose();
  }

  // al volver de los ajustes de Android: si ya dio los permisos, arranca solo
  @override
  void didChangeAppLifecycleState(AppLifecycleState estado) {
    if (estado == AppLifecycleState.resumed && !_arrancado) unawaited(_arrancar(pedir: false));
  }

  /// Pide (o revisa) los permisos de camara y microfono. Devuelve true si estan los dos.
  Future<bool> _permisos({bool pedir = true}) async {
    var cam = await Permission.camera.status;
    var mic = await Permission.microphone.status;
    if (pedir && !cam.isGranted && !cam.isPermanentlyDenied) cam = await Permission.camera.request();
    if (pedir && !mic.isGranted && !mic.isPermanentlyDenied) mic = await Permission.microphone.request();
    if (mounted) setState(() {
      _permCamara = cam.isGranted;
      _permMic = mic.isGranted;
    });
    return cam.isGranted && mic.isGranted;
  }

  /// Boton Permitir: lo pide otra vez, o abre los ajustes de Android si el celular ya no deja preguntar.
  Future<void> _darPermiso(Permission p) async {
    final st = await p.status;
    if (st.isPermanentlyDenied || (await p.request()).isPermanentlyDenied) {
      await openAppSettings();
      return;
    }
    await _arrancar(pedir: false);
  }

  // ------------------------------------------------------------------ camara y microfono
  Future<void> _arrancar({bool pedir = true}) async {
    if (_arrancado || _revisando) return; // el dialogo de permisos tambien pausa y reanuda la app
    _revisando = true;
    final ok = await _permisos(pedir: pedir).whenComplete(() => _revisando = false);
    if (!ok || _arrancado || !mounted) return; // si falta, la tarjeta de permisos lo dice
    _arrancado = true;
    setState(() => _error = '');
    try {
      final camaras = await availableCameras();
      final trasera = camaras.firstWhere((c) => c.lensDirection == CameraLensDirection.back,
          orElse: () => camaras.first);
      final cam = CameraController(trasera, ResolutionPreset.low, enableAudio: false);
      await cam.initialize();
      if (!mounted) {
        await cam.dispose();
        return;
      }
      setState(() => _cam = cam);
      // en vivo: unas 3 imagenes por segundo (cada una espera a que la anterior termine)
      _cuadros = Timer.periodic(const Duration(milliseconds: 300), (_) => _cuadro());
    } catch (e) {
      setState(() => _error = 'Camara: $e');
    }
    try {
      if (!await _mic.permiso()) {
        setState(() => _error = '${_error.isEmpty ? '' : '$_error\n'}Falta el permiso del microfono');
      } else {
        await _mic.abrir(_alAudio);
      }
    } catch (e) {
      setState(() => _error = '${_error.isEmpty ? '' : '$_error\n'}Microfono: $e');
    }
    _avisarEstado();
  }

  Future<void> _cuadro() async {
    final cam = _cam;
    if (cam == null || _tomando || !cam.value.isInitialized || cam.value.isTakingPicture) return;
    _tomando = true;
    try {
      final f = await cam.takePicture();
      final bytes = await f.readAsBytes();
      _ultimoCuadro = bytes;
      _c.enviarEmulador({'t': 'emu_cuadro', 'jpeg': base64Encode(bytes)});
    } catch (_) {
      // un cuadro perdido no importa: viene otro enseguida
    } finally {
      _tomando = false;
    }
  }

  void _alAudio(Uint8List pcm) {
    // para oirlo en la PC: trozos de ~100 ms
    if (_oirEnPc) {
      _micBuf.add(pcm);
      if (_micBuf.length >= 3200) {
        _c.enviarEmulador({'t': 'emu_mic', 'pcm': base64Encode(_micBuf.takeBytes())});
      }
    }
    if (_modo == 'siempre') {
      _voz ??= _nuevoDetectorVoz();
      _voz!.agregar(pcm);
      return;
    }
    if (_escuchando) {
      _c.audio(pcm);
      if (_silencio?.agregar(pcm) ?? false) _terminarDeEscuchar();
    }
  }

  DetectorVoz _nuevoDetectorVoz() {
    final d = DetectorVoz();
    d.alEmpezar = (previo) {
      if (_ocupado) return; // mientras contesta no se empieza otra pregunta
      unawaited(_preguntar(conFoto: false, previo: previo));
    };
    d.alAudio = (trama) {
      if (_escuchando) _c.audio(trama);
    };
    d.alTerminar = (valido) {
      if (!_escuchando) return;
      if (valido) {
        _terminarDeEscuchar();
      } else {
        _cancelarPregunta(); // fue solo un ruido corto
      }
    };
    return d;
  }

  // ------------------------------------------------------------------ boton (en pantalla o desde la PC)
  void _alOrden(Map<String, dynamic> d) {
    if (d['t'] == 'emu_modo') {
      final m = d['modo'] == 'siempre' ? 'siempre' : 'boton';
      _cambiarModo(m);
    } else if (d['t'] == 'emu_oir') {
      _ponerOir(d['activo'] != false);
    } else if (d['t'] == 'emu_boton') {
      ((d['tipo'] as num?)?.toInt() ?? 1) == 3 ? _toqueLargo() : _toque();
    }
  }

  void _ponerOir(bool v) {
    if (v == _oirEnPc) return;
    setState(() => _oirEnPc = v);
    _micBuf.clear();
    _avisarEstado();
  }

  void _cambiarModo(String m) {
    if (m == _modo) return;
    setState(() => _modo = m);
    _voz = null;
    if (_escuchando) _terminarDeEscuchar();
    _mostrar(m == 'siempre' ? 'Te escucho siempre' : 'Toca para preguntar');
    _avisarEstado();
  }

  void _toque() {
    if (_escuchando) {
      _terminarDeEscuchar(); // otro toque mientras escucha: listo, pregunta
    } else if (!_ocupado) {
      unawaited(_preguntar(conFoto: false));
    }
  }

  void _toqueLargo() {
    if (_ocupado) return;
    if (_paginas.isNotEmpty) {
      _siguientePagina();
    } else {
      unawaited(_preguntar(conFoto: true));
    }
  }

  // ------------------------------------------------------------------ una pregunta (como los lentes reales)
  Future<void> _preguntar({required bool conFoto, Uint8List? previo}) async {
    if (_ocupado) return;
    if (_c.estado != EstadoConexion.conectado) {
      _mostrar('Sin conexion con la PC');
      return;
    }
    _ocupado = true;
    try {
      final foto = conFoto ? _ultimoCuadro : null;
      if (conFoto && foto == null) {
        _mostrar('No hay imagen de la camara');
        return;
      }
      setState(() {
        _entendio = '';
        _respuesta = '';
      });
      // la voz la dice la PC (voz: true) y suena en la pagina del emulador, no en el celular
      final (id, eventos) = _c.audioInicio(
          foto: foto, origen: 'halo', proveedor: widget.s.ajustes.proveedor, voz: true, virtual: true);
      _idActual = id;
      _silencio = DetectorSilencio();
      _finAudio = Completer<void>();
      _escuchando = true;
      if (previo != null && previo.isNotEmpty) _c.audio(previo);
      _ponerEstado('Escuchando...');
      _mostrar(conFoto ? 'Pregunta sobre la foto...' : 'Te escucho...');
      await _finAudio!.future.timeout(const Duration(seconds: 40), onTimeout: () {});
      _escuchando = false;
      if (_idActual == null) return; // se cancelo (ruido)
      _c.audioFin(id);
      _ponerEstado('Pensando...');
      _mostrar('Pensando...');
      final buf = StringBuffer();
      var completa = '';
      await for (final ev in eventos) {
        if (ev.tipo == 'transcripcion') {
          setState(() => _entendio = ev.texto);
        } else if (ev.tipo == 'delta') {
          buf.write(ev.texto);
          setState(() => _respuesta = buf.toString());
        } else if (ev.tipo == 'fin') {
          completa = ev.texto.isEmpty ? buf.toString() : ev.texto;
          setState(() => _respuesta = completa);
          _ponerEstado('Hablando...');
          _mostrar(completa.isEmpty ? 'No te escuche' : completa);
        } else if (ev.tipo == 'error') {
          _mostrar('Error: ${ev.texto}');
        }
      }
    } catch (e) {
      _mostrar('Error: $e');
    } finally {
      _escuchando = false;
      _idActual = null;
      _ocupado = false;
      _voz?.reiniciar();
      _ponerEstado(_modo == 'siempre' ? 'Te escucho' : 'Listo');
    }
  }

  void _terminarDeEscuchar() {
    if (!_escuchando) return;
    _escuchando = false;
    if (!(_finAudio?.isCompleted ?? true)) _finAudio!.complete();
  }

  void _cancelarPregunta() {
    final id = _idActual;
    _idActual = null;
    _escuchando = false;
    if (id != null) _c.cancelar(id);
    if (!(_finAudio?.isCompleted ?? true)) _finAudio!.complete();
  }

  // ------------------------------------------------------------------ pantalla de los lentes (simulada)
  void _mostrar(String texto) {
    _paginas
      ..clear()
      ..addAll(_paginar(texto.trim(), widget.s.ajustes.fuenteLentes));
    _siguientePagina();
  }

  void _siguientePagina() {
    if (_paginas.isEmpty) return;
    final p = _paginas.removeAt(0);
    setState(() => _hud = p);
    _c.enviarEmulador({'t': 'emu_hud', 'texto': p});
  }

  /// Las mismas paginas que los lentes reales (unas 8 lineas segun el tamano de letra).
  static List<String> _paginar(String t, int fuente) {
    final porPagina = fuente <= 10 ? 220 : (fuente <= 12 ? 160 : 120);
    final paginas = <String>[];
    var resto = t.replaceAll(RegExp(r'\s+'), ' ');
    while (resto.isNotEmpty) {
      if (resto.length <= porPagina) {
        paginas.add(resto);
        break;
      }
      var corte = resto.lastIndexOf(' ', porPagina);
      if (corte < porPagina ~/ 2) corte = porPagina;
      paginas.add('${resto.substring(0, corte).trim()} »');
      resto = resto.substring(corte).trim();
    }
    return paginas;
  }

  void _ponerEstado(String e) {
    if (!mounted) return;
    setState(() => _estado = e);
    _avisarEstado();
  }

  void _avisarEstado() =>
      _c.enviarEmulador({'t': 'emu_estado', 'modo': _modo, 'estado': _estado, 'oir': _oirEnPc});

  // ------------------------------------------------------------------ pantalla del celular
  Widget _tarjetaPermisos() {
    Widget fila(IconData icono, String nombre, String para, bool? ok, Permission p) => ListTile(
          leading: Icon(icono, color: ok == true ? Colors.greenAccent : Colors.orangeAccent),
          title: Text(nombre),
          subtitle: Text(para),
          trailing: ok == true
              ? const Icon(Icons.check_circle, color: Colors.greenAccent)
              : FilledButton(onPressed: () => _darPermiso(p), child: const Text('Permitir')),
        );
    return Card(
      child: Column(children: [
        const ListTile(
          leading: Icon(Icons.lock_open),
          title: Text('Permisos de los lentes virtuales'),
          subtitle: Text('Si Android ya no pregunta, Permitir abre los ajustes de Halo Stack: entra en Permisos y '
              'activa Camara y Microfono. Al volver, arranca solo.'),
        ),
        fila(Icons.photo_camera, 'Camara', 'Para ver lo que verian los lentes', _permCamara, Permission.camera),
        fila(Icons.mic, 'Microfono', 'Para oir tus preguntas', _permMic, Permission.microphone),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final cam = _cam;
    return Scaffold(
      appBar: AppBar(title: const Text('Lentes virtuales')),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        if (_permCamara == false || _permMic == false) ...[_tarjetaPermisos(), const SizedBox(height: 10)],
        AspectRatio(
          aspectRatio: 3 / 4,
          child: ClipRRect(
            borderRadius: BorderRadius.circular(12),
            child: cam != null && cam.value.isInitialized
                ? CameraPreview(cam)
                : Container(color: Colors.black, alignment: Alignment.center,
                    child: Text(
                        _error.isNotEmpty
                            ? _error
                            : (_permCamara == false || _permMic == false)
                                ? 'Faltan permisos: dalos arriba'
                                : 'Abriendo la camara...',
                        textAlign: TextAlign.center)),
          ),
        ),
        const SizedBox(height: 10),
        SegmentedButton<String>(
          segments: const [
            ButtonSegment(value: 'boton', label: Text('Boton'), icon: Icon(Icons.touch_app)),
            ButtonSegment(value: 'siempre', label: Text('Siempre escuchando'), icon: Icon(Icons.hearing)),
          ],
          selected: {_modo},
          onSelectionChanged: (v) => _cambiarModo(v.first),
        ),
        SwitchListTile(
          dense: true,
          title: const Text('Oir el microfono en la PC'),
          subtitle: const Text('Apagado: la PC no recibe lo que oye el microfono (tus preguntas si llegan)'),
          value: _oirEnPc,
          onChanged: _ponerOir,
        ),
        GestureDetector(
          onTap: _toque,
          onLongPress: _toqueLargo,
          child: Container(
            height: 76,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: _escuchando ? Colors.redAccent : Theme.of(context).colorScheme.primary,
              borderRadius: BorderRadius.circular(16),
            ),
            child: Text(_escuchando ? 'Escuchando... (toca para terminar)' : 'Toque: preguntar  ·  largo: foto',
                style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: Colors.white)),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: ListTile(
            leading: const Icon(Icons.visibility),
            title: Text(_estado),
            subtitle: Text(_hud.isEmpty ? 'La pantalla de los lentes sale aqui y en la PC' : _hud),
          ),
        ),
        if (_entendio.isNotEmpty) ListTile(dense: true, title: const Text('Entendi'), subtitle: Text(_entendio)),
        if (_respuesta.isNotEmpty) ListTile(dense: true, title: const Text('Respuesta'), subtitle: Text(_respuesta)),
        const Padding(
          padding: EdgeInsets.all(8),
          child: Text('En la PC del servidor abre http://127.0.0.1:8765/emulador: ahi ves la camara, oyes el '
              'microfono y la voz de Halo, y ves la pantalla de los lentes simulada y lo que Halo va haciendo.',
              style: TextStyle(fontSize: 12, color: Colors.white70)),
        ),
      ]),
    );
  }
}
