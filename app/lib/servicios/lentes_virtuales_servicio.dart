import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import '../main.dart';
import 'conexion.dart';
import 'lc3.dart';
import 'microfono.dart';
import 'segundo_plano.dart';

/// Lentes virtuales: el celular hace de lentes Halo para desarrollar sin tenerlos.
/// Su camara y su microfono van en vivo a la PC, y la pagina /emulador de la PC muestra la pantalla de los Halo
/// simulada, lo que Halo entendio, lo que contesta y lo que hace (y por ahi suena su voz).
/// Para Halo cada pregunta es igual que una de los lentes reales (origen "halo").
///
/// No depende de ninguna pantalla: una vez encendidos siguen con el celular bloqueado, en otra pantalla o en otra
/// app, y si algo los interrumpe (otra app usa la camara, se cae la conexion) se recuperan solos. Solo se apagan
/// con el boton Detener, aqui o en la pagina de la PC.
class LentesVirtuales extends ChangeNotifier {
  LentesVirtuales._(this.s);
  static LentesVirtuales? _unico;
  static LentesVirtuales de(Servicios s) => _unico ??= LentesVirtuales._(s);

  final Servicios s;
  static const _canal = MethodChannel('halo/camara');

  ValueNotifier<bool> get encendido => s.lentesVirtuales;
  String error = '';
  Uint8List? ultimoCuadro;
  String modo = 'boton'; // 'boton' o 'siempre'
  bool oirEnPc = true; // false: lo que oye el microfono no se manda a la PC (las preguntas si)
  String estado = 'Listo';
  String hud = '';
  String entendio = '';
  String respuesta = '';
  bool escuchando = false;

  final _mic = Microfono();
  final _micBuf = BytesBuilder(copy: false);
  final List<String> _paginas = [];
  StreamSubscription<Map<String, dynamic>>? _ordenes;
  Timer? _vigia;
  DateTime _ultimoAudio = DateTime.now();
  bool _abriendoMic = false;

  // pregunta en curso
  bool _ocupado = false;
  String? _idActual;
  DetectorSilencio? _silencio;
  DetectorVoz? _voz;
  Completer<void>? _finAudio;

  Conexion get _c => s.conexion;

  void _cambio(VoidCallback f) {
    f();
    notifyListeners();
  }

  // ------------------------------------------------------------------ encender y detener
  /// Con los permisos de camara y microfono ya dados y la app a la vista (Android no deja empezar la camara
  /// desde el fondo; una vez encendida si puede seguir).
  Future<void> encender() async {
    if (encendido.value) return;
    encendido.value = true;
    s.actualizador.enEmulador = true; // una version nueva cerraria la app en medio de la prueba
    _cambio(() {
      error = '';
      estado = 'Listo';
    });
    // 'inicio': si quedaba una orden vieja de detener en la PC, ya no vale
    _c.enviarEmulador({'t': 'emu_estado', 'modo': modo, 'estado': estado, 'oir': oirEnPc, 'inicio': true});
    _ordenes = _c.emulador.listen(_alOrden);
    final fondo = await SegundoPlano.iniciarEmulador();
    if (fondo.isNotEmpty) {
      error = 'Android no dejo encender el servicio de fondo: con la pantalla apagada se puede cortar ($fondo)';
    }
    if (!encendido.value) return; // se detuvo mientras arrancaba
    _canal.setMethodCallHandler((m) async {
      if (!encendido.value) return;
      if (m.method == 'cuadro') {
        final bytes = m.arguments as Uint8List;
        ultimoCuadro = bytes;
        if (error.startsWith('Camara')) error = '';
        _c.enviarEmulador({'t': 'emu_cuadro', 'jpeg': base64Encode(bytes)});
        notifyListeners();
      } else if (m.method == 'error') {
        _cambio(() => error = 'Camara: ${m.arguments} (se reintenta sola)');
      }
    });
    try {
      await _canal.invokeMethod('abrir');
    } catch (e) {
      _cambio(() => error = 'Camara: $e');
    }
    await _abrirMic();
    if (!encendido.value) return;
    // cada 5 s: la PC sabe que sigue vivo (aunque se reinicie) y, si el microfono se corto, se vuelve a abrir
    _vigia?.cancel();
    _vigia = Timer.periodic(const Duration(seconds: 5), (_) {
      _avisarEstado();
      if (DateTime.now().difference(_ultimoAudio) > const Duration(seconds: 6)) unawaited(_abrirMic());
    });
  }

  Future<void> _abrirMic() async {
    if (_abriendoMic || !encendido.value) return;
    _abriendoMic = true;
    try {
      await _mic.cerrar();
      _ultimoAudio = DateTime.now();
      await _mic.abrir(_alAudio);
      if (!encendido.value) await _mic.cerrar();
      if (error.startsWith('Microfono')) _cambio(() => error = '');
    } catch (e) {
      _cambio(() => error = 'Microfono: $e (se reintenta solo)');
    } finally {
      _abriendoMic = false;
    }
  }

  /// La unica forma de apagarlos: el boton Detener (en el celular o en la pagina de la PC).
  Future<void> detener() async {
    if (!encendido.value) return;
    encendido.value = false;
    s.actualizador.enEmulador = false;
    _vigia?.cancel();
    await _ordenes?.cancel();
    _ordenes = null;
    _cancelarPregunta();
    _voz = null;
    _paginas.clear();
    _micBuf.clear();
    ultimoCuadro = null;
    _c.enviarEmulador({'t': 'emu_salir'});
    _cambio(() {
      estado = 'Detenido';
      hud = '';
      error = '';
    });
    try {
      await _canal.invokeMethod('cerrar');
    } catch (_) {}
    await _mic.cerrar();
    await SegundoPlano.terminarEmulador(
        seguir: (s.halo.conectado && s.ajustes.segundoPlano) || s.ajustes.leerEnVoz != 'no');
  }

  // ------------------------------------------------------------------ microfono
  void _alAudio(Uint8List pcm) {
    if (!encendido.value) return;
    _ultimoAudio = DateTime.now();
    // para oirlo en la PC: trozos de ~100 ms
    if (oirEnPc) {
      _micBuf.add(pcm);
      if (_micBuf.length >= 3200) {
        _c.enviarEmulador({'t': 'emu_mic', 'pcm': base64Encode(_micBuf.takeBytes())});
      }
    }
    if (modo == 'siempre') {
      _voz ??= _nuevoDetectorVoz();
      _voz!.agregar(pcm);
      return;
    }
    if (escuchando) {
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
      if (escuchando) _c.audio(trama);
    };
    d.alTerminar = (valido) {
      if (!escuchando) return;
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
      cambiarModo(m);
    } else if (d['t'] == 'emu_detener') {
      unawaited(detener()); // el boton Detener de la pagina de la PC
    } else if (d['t'] == 'emu_oir') {
      ponerOir(d['activo'] != false);
    } else if (d['t'] == 'emu_foto') {
      unawaited(_mandarFoto('${d['id'] ?? ''}')); // la PC vio un papel y quiere leerlo
    } else if (d['t'] == 'emu_aviso') {
      if (!_ocupado) _mostrar('${d['texto'] ?? ''}'); // mientras contesta una pregunta no se tapa la respuesta
    } else if (d['t'] == 'emu_boton') {
      ((d['tipo'] as num?)?.toInt() ?? 1) == 3 ? toqueLargo() : toque();
    }
  }

  /// Una foto grande de la camara, para leer letra chica (el video va a 640x480). null si no se pudo.
  Future<Uint8List?> _fotoGrande() async {
    if (!encendido.value) return null;
    try {
      return await _canal.invokeMethod<Uint8List>('foto').timeout(const Duration(seconds: 5));
    } catch (_) {
      return null;
    }
  }

  Future<void> _mandarFoto(String id) async {
    final f = await _fotoGrande();
    if (encendido.value) _c.enviarEmulador({'t': 'emu_foto', 'id': id, 'jpeg': f == null ? '' : base64Encode(f)});
  }

  void ponerOir(bool v) {
    if (v == oirEnPc) return;
    _cambio(() => oirEnPc = v);
    _micBuf.clear();
    _avisarEstado();
  }

  void cambiarModo(String m) {
    if (m == modo) return;
    _cambio(() => modo = m);
    _voz = null;
    if (escuchando) _terminarDeEscuchar();
    _mostrar(m == 'siempre' ? 'Te escucho siempre' : 'Toca para preguntar');
    _avisarEstado();
  }

  void toque() {
    if (escuchando) {
      _terminarDeEscuchar(); // otro toque mientras escucha: listo, pregunta
    } else if (!_ocupado) {
      unawaited(_preguntar(conFoto: false));
    }
  }

  void toqueLargo() {
    if (_ocupado) return;
    if (_paginas.isNotEmpty) {
      _siguientePagina();
    } else {
      unawaited(_preguntar(conFoto: true));
    }
  }

  // ------------------------------------------------------------------ una pregunta (como los lentes reales)
  Future<void> _preguntar({required bool conFoto, Uint8List? previo}) async {
    if (_ocupado || !encendido.value) return;
    if (_c.estado != EstadoConexion.conectado) {
      _mostrar('Sin conexion con la PC');
      return;
    }
    _ocupado = true;
    try {
      final foto = conFoto ? (await _fotoGrande() ?? ultimoCuadro) : null;
      if (conFoto && foto == null) {
        _mostrar('No hay imagen de la camara');
        return;
      }
      _cambio(() {
        entendio = '';
        respuesta = '';
      });
      // la voz la dice la PC (voz: true) y suena en la pagina del emulador, no en el celular
      final (id, eventos) = _c.audioInicio(
          foto: foto, origen: 'halo', proveedor: s.ajustes.proveedor, voz: true, virtual: true);
      _idActual = id;
      _silencio = DetectorSilencio();
      _finAudio = Completer<void>();
      escuchando = true;
      if (previo != null && previo.isNotEmpty) _c.audio(previo);
      _ponerEstado('Escuchando...');
      _mostrar(conFoto ? 'Pregunta sobre la foto...' : 'Te escucho...');
      await _finAudio!.future.timeout(const Duration(seconds: 40), onTimeout: () {});
      escuchando = false;
      if (_idActual == null) return; // se cancelo (ruido)
      _c.audioFin(id);
      _ponerEstado('Pensando...');
      _mostrar('Pensando...');
      final buf = StringBuffer();
      var completa = '';
      await for (final ev in eventos) {
        if (ev.tipo == 'transcripcion') {
          _cambio(() => entendio = ev.texto);
        } else if (ev.tipo == 'delta') {
          buf.write(ev.texto);
          _cambio(() => respuesta = buf.toString());
        } else if (ev.tipo == 'fin') {
          completa = ev.texto.isEmpty ? buf.toString() : ev.texto;
          _cambio(() => respuesta = completa);
          _ponerEstado('Hablando...');
          _mostrar(completa.isEmpty ? 'No te escuche' : completa);
        } else if (ev.tipo == 'error') {
          _mostrar('Error: ${ev.texto}');
        }
      }
    } catch (e) {
      _mostrar('Error: $e');
    } finally {
      escuchando = false;
      _idActual = null;
      _ocupado = false;
      _voz?.reiniciar();
      _ponerEstado(modo == 'siempre' ? 'Te escucho' : 'Listo');
    }
  }

  void _terminarDeEscuchar() {
    if (!escuchando) return;
    escuchando = false;
    if (!(_finAudio?.isCompleted ?? true)) _finAudio!.complete();
  }

  void _cancelarPregunta() {
    final id = _idActual;
    _idActual = null;
    escuchando = false;
    if (id != null) _c.cancelar(id);
    if (!(_finAudio?.isCompleted ?? true)) _finAudio!.complete();
  }

  // ------------------------------------------------------------------ pantalla de los lentes (simulada)
  void _mostrar(String texto) {
    _paginas
      ..clear()
      ..addAll(_paginar(texto.trim(), s.ajustes.fuenteLentes));
    _siguientePagina();
  }

  void _siguientePagina() {
    if (_paginas.isEmpty || !encendido.value) return;
    final p = _paginas.removeAt(0);
    _cambio(() => hud = p);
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
    if (!encendido.value) return;
    _cambio(() => estado = e);
    _avisarEstado();
  }

  // 'app' (a la vista o en el fondo) y 'error' van al registro de la PC: sin eso no se sabia por que se paraba la camara
  void _avisarEstado() => _c.enviarEmulador({
        't': 'emu_estado', 'modo': modo, 'estado': estado, 'oir': oirEnPc, 'error': error,
        'app': WidgetsBinding.instance.lifecycleState?.name ?? '',
      });
}
