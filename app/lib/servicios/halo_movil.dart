import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:brilliant_ble/brilliant_bluetooth.dart';
import 'package:brilliant_ble/brilliant_connection_state.dart';
import 'package:brilliant_ble/brilliant_device.dart';
import 'package:brilliant_ble/brilliant_scanned_device.dart';
import 'package:brilliant_msg/tx/capture_settings.dart';
import 'package:brilliant_msg/tx/code.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:mcumgr_flutter/models/firmware_upgrade_mode.dart';

import 'ajustes.dart';
import 'conexion.dart';
import 'lc3.dart';
import 'segundo_plano.dart';
import 'subir_scripts.dart';
import 'voz.dart';

/// Protocolo de los lentes: es el de la app Noa de Brilliant Labs (Apache 2.0), cuyos scripts
/// (assets/halo/main.lua y sus vistas) corren tal cual dentro de Halo. Ver docs/HALO.md.
class HaloFlags {
  // telefono -> lentes (la mayoria van como codigo de 1 byte dentro de 0x22)
  static const dataMsg = 0x22;
  static const tapClic = 0x10; // armar el boton
  static const escuchar = 0x11; // microfono en LC3 (16 kHz, 32 kbps, con cancelacion de eco)
  static const dejarDeEscuchar = 0x12;
  static const captura = 0x14; // TxCaptureSettings
  static const version = 0x16; // respuesta: f_v:<fw>|a_v:<app>|p_v:<pkg>|eui:<eui>
  static const reproducir = 0x40; // altavoz de Halo encendido
  static const pararReproduccion = 0x41;
  static const standby = 0x42;
  static const volumenBase = 0x80; // 0x80 + 0..100
  static const layout = 0x60; // 1 texto, 2 voz, 4 imagen
  static const ondaVoz = 0x70;
  static const textoHud = 0x71; // [punto 0/1][utf8]
  static const pantallaAhorro = 0x72;
  static const fuenteHud = 0x75; // 8..16
  static const reiniciarAcumulado = 0x7E;
  // lentes -> telefono
  static const audio = 0x05;
  static const audioFin = 0x06;
  static const foto = 0x07;
  static const fotoFin = 0x08;
  static const clic = 0x0B; // 1 clic, 3 clic largo
  static const bateria = 0x0C; // [porcentaje, cargando]
  static const sigueVivo = 0xFE; // [origen]: 0 tiempo, 1 voz, 2 boton, 3 toque, 4 bt, 5 cargador
}

const _scriptsLentes = [
  // librerias de brilliant_msg
  'packages/brilliant_msg/lua/battery.min.lua',
  'packages/brilliant_msg/lua/camera.min.lua',
  'packages/brilliant_msg/lua/code.min.lua',
  'packages/brilliant_msg/lua/data.min.lua',
  'packages/brilliant_msg/lua/sprite.min.lua',
  'packages/brilliant_msg/lua/image_sprite_block.min.lua',
  'packages/brilliant_msg/lua/text_sprite_block.min.lua',
  // app de los lentes (Noa), main.lua al final
  'assets/halo/app_version.min.lua',
  'assets/halo/view.min.lua',
  'assets/halo/bg_view.min.lua',
  'assets/halo/header_view.min.lua',
  'assets/halo/image_view.min.lua',
  'assets/halo/plain_text_view.min.lua',
  'assets/halo/speech_wave.min.lua',
  'assets/halo/speech_wave_view.min.lua',
  'assets/halo/xp_coin.min.lua',
  'assets/halo/captions_view.min.lua',
  'assets/halo/teleprompter_view.min.lua',
  'assets/halo/base_layout.min.lua',
  'assets/halo/text_layout.min.lua',
  'assets/halo/plain_text_layout.min.lua',
  'assets/halo/speech_layout.min.lua',
  'assets/halo/encounter_layout.min.lua',
  'assets/halo/image_layout.min.lua',
  'assets/halo/captions_layout.min.lua',
  'assets/halo/teleprompter_layout.min.lua',
  'assets/halo/main.lua',
];
const _pkgVersion = '373e5f73'; // commit de brilliant_msg (PKG_VERSION en main.lua)
const firmwareIncluido = '0.8.36';
const _firmwareArchivo = 'assets/firmware/halo/$firmwareIncluido.bin';

enum EstadoHalo { desconectado, buscando, conectando, listo, foto, escuchando, pensando, hablando, actualizando, error }

/// Controla los lentes Halo: boton, microfono, camara, pantalla, altavoz, bateria y firmware.
/// Clic: hablar (otro clic: terminar). Clic largo: foto + pregunta, o siguiente pagina si hay texto.
class Halo extends ChangeNotifier {
  final Ajustes ajustes;
  final Conexion conexion;
  final Voz voz;
  Halo(this.ajustes, this.conexion, this.voz);

  BrilliantDevice? _disp;
  StreamSubscription? _datos;
  StreamSubscription? _prints;
  StreamSubscription? _estadoSub;
  EstadoHalo estado = EstadoHalo.desconectado;
  bool _cortado = false; // Android perdio la conexion y aun no vuelve (aunque una pregunta a medias cambie el estado)
  int _cortes = 0;
  int _sesiones = 0; // cada pregunta limpia solo lo suyo
  bool _preparando = false;
  Future<void> _preparacion = Future<void>.value(); // la ultima, terminada o no
  String? mensaje;
  String ultimaPregunta = '';
  String ultimaRespuesta = '';

  // lo que reportan los lentes
  int? bateria;
  bool cargando = false;
  String? firmware;
  bool _avisoBateria = false;

  final List<String> _paginas = [];
  bool _ocupado = false;
  bool _escuchando = false;
  Completer<void>? _finAudio;
  final BytesBuilder _foto = BytesBuilder(copy: false);
  Completer<Uint8List>? _fotoLista;
  Completer<String>? _version;
  Completer<void>? _appIniciada;
  DecodificadorLc3? _lc3;
  DetectorSilencio? _detector;
  void Function(Uint8List pcm)? _alAudio;
  AltavozHalo? altavoz;
  Future<void> _cola = Future.value(); // un solo envio a la vez (como HaloDeviceBus de Noa)
  double progresoFirmware = 0;

  bool get conectado => estado.index >= EstadoHalo.listo.index && estado != EstadoHalo.error;

  /// Hay un firmware mas nuevo incluido en la app que el de los lentes.
  bool get firmwareNuevo => firmware != null && _compararVersion(firmware!, firmwareIncluido) < 0;

  void _estado(EstadoHalo e, [String? m]) {
    estado = e;
    mensaje = m;
    notifyListeners();
  }

  // ------------------------------------------------------------------ envios
  /// Cola de envio: uno a la vez; si Android dice "ocupado", reintenta (BleGattBusyRetry de Noa).
  Future<bool> _enviar(int flag, Uint8List payload) {
    final c = Completer<bool>();
    _cola = _cola.then((_) async {
      final disp = _disp;
      if (disp == null) {
        c.complete(false);
        return;
      }
      for (var intento = 0; intento < 3; intento++) {
        try {
          await disp.sendMessage(flag, payload).timeout(const Duration(seconds: 3));
          c.complete(true);
          return;
        } catch (_) {
          if (intento == 0 && payload.length > 1) {
            // descarta un mensaje a medias en los lentes antes de repetirlo
            try {
              await disp.sendMessage(HaloFlags.reiniciarAcumulado, Uint8List.fromList([flag]));
            } catch (_) {}
          }
          await Future.delayed(Duration(milliseconds: 150 * (intento + 1)));
        }
      }
      c.complete(false);
    });
    return c.future;
  }

  Future<bool> _codigo(int valor) => _enviar(HaloFlags.dataMsg, TxCode(value: valor).pack());

  // ------------------------------------------------------------------ conexion
  Future<void> conectar() async {
    if (estado == EstadoHalo.buscando || estado == EstadoHalo.conectando) return;
    try {
      await BrilliantBluetooth.requestPermission();
      _estado(EstadoHalo.buscando, 'Buscando lentes...');
      BrilliantScannedDevice? encontrado;
      await for (final d in BrilliantBluetooth.scan().timeout(const Duration(seconds: 12), onTimeout: (s) => s.close())) {
        encontrado = d;
        break;
      }
      await BrilliantBluetooth.stopScan();
      if (encontrado == null) {
        _estado(EstadoHalo.desconectado,
            'No encontre los lentes. ¿Estan encendidos? Si es la primera vez, manten el boton 5 s.');
        return;
      }
      _estado(EstadoHalo.conectando, 'Conectando...');
      BrilliantDevice? disp;
      for (var intento = 0; intento < 3 && disp == null; intento++) {
        try {
          disp = await BrilliantBluetooth.connect(encontrado, timeout: const Duration(seconds: 20))
              .timeout(const Duration(seconds: 30));
        } catch (e) {
          if (intento == 2) rethrow;
          await Future.delayed(const Duration(seconds: 2));
        }
      }
      _disp = disp;
      _cortado = false;
      await ajustes.setUltimoHalo(disp!.uuid);
      await _prepararApp();
    } catch (e) {
      final t = '$e';
      _estado(
          EstadoHalo.error,
          t.contains('Incomplete set of services')
              ? 'Los lentes no estan en modo de emparejar (manten el boton 5 s) o estan unidos a otro telefono.'
              : 'Error al conectar: $e');
    }
  }

  /// Una vez a la vez: al reconectar Android y tocar Conectar casi juntos, se subirian los scripts mezclados.
  Future<void> _prepararApp() async {
    if (_preparando) return;
    _preparando = true;
    final cortes = _cortes;
    final anterior = _preparacion;
    final lista = Completer<void>();
    _preparacion = lista.future;
    try {
      // si se cortaron a media preparacion, esa termina antes: las dos a la vez mezclarian los scripts
      await anterior.timeout(const Duration(seconds: 30), onTimeout: () {});
      if (cortes == _cortes) await _preparar();
    } finally {
      lista.complete();
      if (cortes == _cortes) _preparando = false; // tras un corte, la marca ya es de la conexion nueva
    }
  }

  Future<void> _preparar() async {
    final disp = _disp!;
    await _estadoSub?.cancel();
    _estadoSub = disp.connectionState.listen((d) {
      if (d.state == BrilliantConnectionState.disconnected) {
        _cortado = true;
        _cortes++;
        _preparando = false;
        // la pregunta que estaba a medias termina ya: si no, seguia esperando y despues cortaba a la siguiente
        if (_finAudio != null && !_finAudio!.isCompleted) _finAudio!.complete();
        _finAudio = null;
        _escuchando = false;
        _ocupado = false;
        altavoz?.detener();
        _estado(EstadoHalo.desconectado, 'Lentes desconectados');
        if (!ajustes.segundoPlano) unawaited(SegundoPlano.detener());
      } else if (d.state == BrilliantConnectionState.connected && _cortado) {
        _cortado = false;
        _disp = d; // reconexion automatica de Android
        unawaited(_prepararApp().catchError(
            (Object e) => _estado(EstadoHalo.error, 'No pude preparar los lentes al reconectar: $e')));
      }
    }, onError: (_) {});
    await _datos?.cancel();
    _datos = disp.dataResponse.listen(_recibir);
    await _prints?.cancel();
    _prints = disp.stringResponse.listen(_print);
    await Future.delayed(const Duration(milliseconds: 200));

    // 1) ¿la app de los lentes ya corre y es la misma version? (PATH B de Noa): no se vuelve a subir
    final local = await _versionLocal();
    final resp = await _probarVersion();
    final datos = _parsearVersion(resp);
    firmware = datos['f_v'];
    final igual = resp != null && datos['a_v'] == local && datos['p_v'] == _pkgVersion;
    if (!igual) {
      // 2) PATH A: subir los scripts y reiniciar Lua
      _estado(EstadoHalo.conectando, 'Instalando la app en los lentes...');
      await _subirScripts(disp);
      final otra = _parsearVersion(await _probarVersion());
      firmware = otra['f_v'] ?? firmware;
    }
    // 3) puesta a punto
    await _codigo(HaloFlags.tapClic);
    await _codigo(HaloFlags.volumenBase + ajustes.volumenLentes.clamp(0, 100));
    await _enviar(HaloFlags.fuenteHud, TxCode(value: ajustes.fuenteLentes.clamp(8, 16)).pack());
    await _enviar(HaloFlags.layout, TxCode(value: 1).pack());
    altavoz = AltavozHalo(this);
    _estado(EstadoHalo.listo, firmwareNuevo ? 'Lentes listos · hay firmware nuevo ($firmwareIncluido)' : 'Lentes listos');
    await mostrar('Halo Stack listo');
    if (ajustes.segundoPlano) unawaited(SegundoPlano.iniciar());
  }

  Future<String?> _versionLocal() async {
    try {
      final t = await rootBundle.loadString('assets/halo/app_version.min.lua');
      return RegExp(r'VERSION\s*=\s*"([0-9a-fA-F]{8,32})"').firstMatch(t)?.group(1);
    } catch (_) {
      return null;
    }
  }

  Future<String?> _probarVersion() async {
    for (var intento = 0; intento < 2; intento++) {
      final c = Completer<String>();
      _version = c;
      try {
        await _disp!.sendMessage(HaloFlags.dataMsg, TxCode(value: HaloFlags.version).pack());
        return await c.future.timeout(const Duration(seconds: 2));
      } catch (_) {
        await Future.delayed(const Duration(milliseconds: 800));
      } finally {
        _version = null;
      }
    }
    return null;
  }

  static Map<String, String> _parsearVersion(String? r) {
    final m = <String, String>{};
    for (final parte in (r ?? '').split('|')) {
      final i = parte.indexOf(':');
      if (i > 0) m[parte.substring(0, i).trim()] = parte.substring(i + 1).trim();
    }
    return m;
  }

  Future<void> _subirScripts(BrilliantDevice disp) async {
    // como Noa: detener la app Lua, borrar lo viejo y subir cada archivo (main.lua al final)
    await SubirScripts.entrarAlRepl(disp);
    await SubirScripts.limpiar(disp);
    for (final ruta in _scriptsLentes) {
      final nombre = ruta.split('/').last;
      final contenido = await rootBundle.loadString(ruta);
      for (var intento = 0; intento < 3; intento++) {
        try {
          await SubirScripts.subir(disp, nombre, contenido);
          break;
        } catch (e) {
          if (intento == 2) rethrow;
          await Future.delayed(Duration(milliseconds: 300 * (intento + 1)));
          await disp.drainPrintChannel();
        }
      }
    }
    final c = Completer<void>();
    _appIniciada = c;
    await disp.sendResetSignal(); // reinicia Lua: corre main.lua
    try {
      await c.future.timeout(const Duration(seconds: 8));
    } catch (_) {
      await disp.sendResetSignal();
      try {
        await c.future.timeout(const Duration(seconds: 6));
      } catch (_) {}
    } finally {
      _appIniciada = null;
    }
  }

  Future<void> desconectar() async {
    final disp = _disp;
    altavoz?.detener();
    _disp = null;
    await _datos?.cancel();
    await _prints?.cancel();
    await _estadoSub?.cancel();
    if (disp != null) {
      try {
        await disp.disconnect();
      } catch (_) {}
    }
    _estado(EstadoHalo.desconectado, null);
    if (!ajustes.segundoPlano) unawaited(SegundoPlano.detener());
  }

  /// Pone los lentes en reposo (ahorra bateria); despiertan con el boton.
  Future<void> reposo() => _enviar(HaloFlags.standby, TxCode(value: 0).pack());

  // ------------------------------------------------------------------ datos de los lentes
  void _print(String linea) {
    // puede llegar dos veces (se reinicia dos): completar otra vez tumbaria la escucha de los lentes
    final c = _appIniciada;
    if (linea.contains('App started') && c != null && !c.isCompleted) c.complete();
  }

  void _recibir(List<int> d) {
    if (d.isEmpty) return;
    switch (d[0]) {
      case HaloFlags.clic:
        if (d.length > 1) _alClic(d[1]);
        break;
      case HaloFlags.audio:
        final lc3 = _lc3;
        if (lc3 != null && d.length > 1) {
          final pcm = lc3.decodificar(d.sublist(1));
          if (pcm.isNotEmpty) _alAudio?.call(pcm);
        }
        break;
      case HaloFlags.audioFin:
        _finAudio?.complete();
        _finAudio = null;
        break;
      case HaloFlags.foto:
        _foto.add(d.sublist(1));
        break;
      case HaloFlags.fotoFin:
        _foto.add(d.sublist(1)); // el ultimo trozo tambien trae datos
        final bytes = _foto.takeBytes();
        final f = _fotoLista;
        _fotoLista = null;
        if (f != null && !f.isCompleted) f.complete(bytes);
        break;
      case HaloFlags.bateria:
        if (d.length > 1 && d[1] > 0) {
          bateria = d[1];
          cargando = d.length > 2 && d[2] == 1;
          if (bateria! <= 20 && !cargando && !_avisoBateria) {
            _avisoBateria = true;
            unawaited(SegundoPlano.avisar('Lentes con poca bateria', 'A Halo le queda $bateria %.'));
          } else if (bateria! > 25 || cargando) {
            _avisoBateria = false;
          }
          notifyListeners();
        }
        break;
      case HaloFlags.version:
        final v = _version;
        if (v != null && !v.isCompleted) v.complete(utf8.decode(d.sublist(1), allowMalformed: true));
        break;
      case HaloFlags.sigueVivo:
        break; // despertaron (boton, voz, cargador): nada que hacer, la app de los lentes sigue
    }
  }

  void _alClic(int tipo) {
    if (tipo == 1) {
      if (altavoz?.activo ?? false) {
        altavoz?.detener(); // clic mientras habla: callarse
      } else if (_escuchando) {
        _parar();
      } else if (!_ocupado) {
        unawaited(_sesion(conFoto: false));
      }
    } else if (tipo == 3) {
      if (_ocupado) return;
      if (_paginas.isNotEmpty) {
        unawaited(_siguientePagina());
      } else {
        unawaited(_sesion(conFoto: true));
      }
    }
  }

  // ------------------------------------------------------------------ pantalla
  /// Muestra texto en la pantalla de los lentes (en paginas de ~8 lineas). Clic largo: siguiente.
  Future<void> mostrar(String texto) async {
    await _enviar(HaloFlags.layout, TxCode(value: 1).pack()); // vista de texto (si ya esta, no hace nada)
    _paginas
      ..clear()
      ..addAll(_paginar(texto.trim(), ajustes.fuenteLentes));
    await _siguientePagina();
  }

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

  Future<void> _siguientePagina() async {
    if (_paginas.isEmpty) return;
    final p = _paginas.removeAt(0);
    await _enviar(HaloFlags.textoHud, Uint8List.fromList([0, ...utf8.encode(p)]));
  }

  Future<void> limpiar() async {
    _paginas.clear();
    await _enviar(HaloFlags.textoHud, Uint8List.fromList([0]));
  }

  Future<void> _estadoCorto(String texto) => mostrar(texto);

  // ------------------------------------------------------------------ sesion de voz
  Future<Uint8List?> _tomarFoto() async {
    _foto.clear();
    final c = Completer<Uint8List>();
    _fotoLista = c;
    await _enviar(HaloFlags.captura, TxCaptureSettings(resolution: 640, qualityIndex: 2).pack());
    try {
      final f = await c.future.timeout(const Duration(seconds: 15));
      return f.isEmpty ? null : f;
    } catch (_) {
      return null; // no llego a tiempo
    } finally {
      _fotoLista = null;
      _foto.clear(); // lo que llegue tarde no se mezcla con la proxima foto
    }
  }

  static Uint8List _amplificar(Uint8List pcm, int db) {
    final f = math.pow(10, db / 20).toDouble();
    final m = Int16List.fromList(pcm.buffer.asInt16List(pcm.offsetInBytes, pcm.lengthInBytes ~/ 2));
    for (var i = 0; i < m.length; i++) {
      m[i] = (m[i] * f).round().clamp(-32768, 32767);
    }
    return m.buffer.asUint8List();
  }

  void _parar() {
    if (!_escuchando) return;
    _escuchando = false;
    unawaited(_codigo(HaloFlags.dejarDeEscuchar));
  }

  Future<void> _sesion({required bool conFoto}) async {
    if (_disp == null) return;
    _ocupado = true;
    final cortes = _cortes;
    final sesion = ++_sesiones;
    try {
      if (conexion.estado != EstadoConexion.conectado) {
        await _estadoCorto('Sin conexion con la PC');
        return;
      }
      Uint8List? foto;
      if (conFoto) {
        _estado(EstadoHalo.foto, 'Tomando foto...');
        await _estadoCorto('Foto...');
        foto = await _tomarFoto();
        if (foto == null) {
          await _estadoCorto('No pude tomar la foto');
          return;
        }
      }
      final enLentes = ajustes.vozEnLentes && altavoz != null;
      // empezar a mandar audio a la PC mientras hablas; la voz de la respuesta vuelve al altavoz de Halo
      final (id, eventos) =
          conexion.audioInicio(foto: foto, origen: 'halo', proveedor: ajustes.proveedor, voz: enLentes);
      _lc3 = DecodificadorLc3();
      _detector = DetectorSilencio();
      final ganancia = ajustes.gananciaMic;
      _alAudio = (pcm) {
        if (ganancia != 0) pcm = _amplificar(pcm, ganancia);
        conexion.audio(pcm);
        if (_escuchando && (_detector?.agregar(pcm) ?? false)) _parar();
      };
      _finAudio = Completer<void>();
      final fin = _finAudio!;
      _escuchando = true;
      _estado(EstadoHalo.escuchando, 'Escuchando...');
      await _estadoCorto(conFoto ? 'Pregunta sobre la foto...' : 'Te escucho...');
      await _codigo(HaloFlags.escuchar);
      await fin.future.timeout(const Duration(seconds: 40), onTimeout: () {});
      if (cortes != _cortes) {
        conexion.cancelar(id);
        return;
      }
      _escuchando = false;
      _alAudio = null;
      _lc3?.cerrar();
      _lc3 = null;
      conexion.audioFin(id);

      _estado(EstadoHalo.pensando, 'Pensando...');
      await _estadoCorto('Pensando...');
      final buf = StringBuffer();
      ultimaRespuesta = '';
      if (enLentes) altavoz!.empezar();
      await for (final ev in eventos) {
        if (cortes != _cortes) break;
        if (ev.tipo == 'transcripcion') {
          ultimaPregunta = ev.texto;
          notifyListeners();
        } else if (ev.tipo == 'delta') {
          buf.write(ev.texto);
        } else if (ev.tipo == 'fin') {
          ultimaRespuesta = ev.texto.isEmpty ? buf.toString() : ev.texto;
        } else if (ev.tipo == 'error') {
          ultimaRespuesta = 'Error: ${ev.texto}';
        } else if (ev.tipo == 'audio' && enLentes) {
          _estado(EstadoHalo.hablando, 'Hablando...');
          altavoz!.agregar((ev.datos['n'] as num).toInt(), base64Decode(ev.datos['pcm'] as String),
              (ev.datos['tasa'] as num?)?.toInt() ?? 24000);
        } else if (ev.tipo == 'audio_fin' && enLentes) {
          altavoz!.terminar((ev.datos['n'] as num?)?.toInt() ?? 0);
        }
      }
      if (cortes != _cortes) {
        conexion.cancelar(id);
        return;
      }
      if (enLentes) await altavoz!.hastaTerminar();
      if (ultimaRespuesta.isEmpty) {
        await _estadoCorto('No te escuche');
      } else {
        // el texto despues de la voz: mientras suena, el Bluetooth es del audio (como hace Noa)
        await mostrar(ultimaRespuesta);
        if (!enLentes && ajustes.hablarRespuestas) unawaited(voz.hablar(ultimaRespuesta));
      }
    } catch (e) {
      mensaje = 'Error: $e';
      try {
        await _estadoCorto('Error: revisa el telefono');
      } catch (_) {}
    } finally {
      if (sesion == _sesiones) {
        _escuchando = false;
        _alAudio = null;
        _lc3?.cerrar();
        _lc3 = null;
        _ocupado = false;
      }
      // si se desconectaron a mitad de la pregunta no estan listos: lo estaran cuando vuelvan y se preparen otra vez
      if (sesion == _sesiones && _cortado) {
        _estado(EstadoHalo.desconectado, 'Lentes desconectados');
      } else if (_disp != null && cortes == _cortes) {
        _estado(EstadoHalo.listo, 'Lentes listos');
      }
    }
  }

  // ------------------------------------------------------------------ firmware (sin la app Noa)
  /// Actualiza el firmware de los lentes con el que trae la app (mcumgr, igual que Noa).
  /// Solo si estan cargando o tienen al menos 20 % de bateria.
  Future<String> actualizarFirmware() async {
    final disp = _disp;
    if (disp == null) return 'Conecta los lentes primero.';
    if (!cargando && (bateria ?? 0) < 20) {
      return 'Para actualizar, pon los lentes a cargar o espera a que tengan al menos 20 % de bateria.';
    }
    final id = disp.uuid;
    _estado(EstadoHalo.actualizando, 'Actualizando el firmware de los lentes... no los apagues');
    progresoFirmware = 0;
    mcumgr.FirmwareUpdateManager? gestor;
    StreamSubscription? sub;
    StreamSubscription? subProgreso;
    try {
      final datos = (await rootBundle.load(_firmwareArchivo)).buffer.asUint8List();
      gestor = await mcumgr.FirmwareUpdateManagerFactory().getUpdateManager(id);
      final listo = Completer<void>();
      sub = gestor.setup().listen((e) {
        if (e == mcumgr.FirmwareUpgradeState.success && !listo.isCompleted) listo.complete();
      }, onError: (e) {
        if (!listo.isCompleted) listo.completeError(e);
      }, onDone: () {
        if (!listo.isCompleted) listo.completeError(Exception('la actualizacion se corto'));
      });
      subProgreso = gestor.progressStream.listen((p) {
        progresoFirmware = p.imageSize > 0 ? p.bytesSent / p.imageSize : 0;
        mensaje = 'Actualizando firmware: ${(progresoFirmware * 100).round()} %';
        notifyListeners();
      });
      await gestor.update([mcumgr.Image(image: 0, data: datos)],
          configuration: const mcumgr.FirmwareUpgradeConfiguration(
            estimatedSwapTime: Duration(seconds: 5),
            eraseAppSettings: true,
            firmwareUpgradeMode: FirmwareUpgradeMode.testOnly,
          ));
      await listo.future.timeout(const Duration(minutes: 10));
      _estado(EstadoHalo.desconectado, 'Firmware $firmwareIncluido instalado. Reconectando...');
      await Future.delayed(const Duration(seconds: 8));
      unawaited(conectar());
      return 'Listo: los lentes tienen el firmware $firmwareIncluido.';
    } catch (e) {
      _estado(EstadoHalo.error, 'No se pudo actualizar el firmware: $e');
      return 'No se pudo actualizar el firmware: $e';
    } finally {
      await sub?.cancel();
      await subProgreso?.cancel();
      try {
        await gestor?.kill();
      } catch (_) {}
    }
  }

  static int _compararVersion(String a, String b) {
    List<int> partes(String v) =>
        RegExp(r'\d+').allMatches(v.split('-').first).map((m) => int.parse(m.group(0)!)).toList();
    final x = partes(a), y = partes(b);
    for (var i = 0; i < 3; i++) {
      final d = (i < x.length ? x[i] : 0) - (i < y.length ? y[i] : 0);
      if (d != 0) return d;
    }
    return 0;
  }
}

/// Altavoz de Halo: recibe la voz de la PC por frases (PCM), la pasa a 16 kHz, la codifica en LC3
/// y la manda a los lentes a ritmo de 10 ms por trama (como Lc3PacketPacer de Noa).
class AltavozHalo {
  final Halo halo;
  AltavozHalo(this.halo);

  final Queue<Uint8List> _tramas = Queue();
  final Map<int, Uint8List> _frases = {};
  int _siguiente = 0;
  int? _total;
  bool activo = false;
  bool _encendido = false;
  Timer? _reloj;
  CodificadorLc3? _enc;
  Completer<void>? _fin;
  bool _enviando = false;
  int _turno = 0;

  void empezar() {
    detener();
    _turno++;
    activo = true;
    _siguiente = 0;
    _total = null;
    _fin = Completer<void>();
    _enc = CodificadorLc3();
  }

  void agregar(int n, Uint8List pcm, int tasa) {
    if (!activo) return;
    _frases[n] = Uint8List.fromList(pcm);
    // en orden: cada frase se codifica cuando llega la anterior
    while (_frases.containsKey(_siguiente)) {
      final datos = _frases.remove(_siguiente)!;
      _siguiente++;
      final muestras = datos.buffer.asInt16List(datos.offsetInBytes, datos.lengthInBytes ~/ 2);
      final enc = _enc;
      if (enc == null) return;
      _tramas.addAll(enc.codificar(remuestrear(muestras, tasa, CodificadorLc3.tasa)));
      _tramas.addAll(enc.vaciar());
    }
    unawaited(_arrancar());
    _revisarFin();
  }

  void terminar(int total) {
    _total = total;
    if (total == 0) {
      if (!(_fin?.isCompleted ?? true)) _fin!.complete();
      activo = false;
    }
    _revisarFin();
  }

  Future<void> hastaTerminar() async {
    final f = _fin;
    if (f == null) return;
    await f.future.timeout(const Duration(minutes: 3), onTimeout: () {});
  }

  Future<void> _arrancar() async {
    if (_encendido || _tramas.isEmpty) return;
    _encendido = true;
    final turno = _turno;
    await halo._codigo(HaloFlags.volumenBase + halo.ajustes.volumenLentes.clamp(0, 100));
    await halo._codigo(HaloFlags.reproducir);
    if (turno != _turno) return;
    // 200 ms de silencio para que el altavoz arranque sin cortar la primera palabra
    final silencio = _enc?.codificar(Int16List(CodificadorLc3.muestras * 20)) ?? const [];
    for (final t in silencio.reversed) {
      _tramas.addFirst(t);
    }
    _reloj?.cancel();
    // cada 20 ms: 2 tramas (si se atraso, hasta 6) en una sola escritura
    _reloj = Timer.periodic(const Duration(milliseconds: 20), (_) => _tic(turno));
  }

  Future<void> _tic(int turno) async {
    if (_enviando || turno != _turno) return;
    final disp = halo._disp;
    if (disp == null) {
      detener();
      return;
    }
    if (_tramas.isEmpty) {
      _revisarFin();
      return;
    }
    final cuantas = _tramas.length > 50 ? 6 : 2;
    final b = BytesBuilder(copy: false);
    for (var i = 0; i < cuantas && _tramas.isNotEmpty; i++) {
      b.add(_tramas.removeFirst());
    }
    _enviando = true;
    try {
      await disp.sendAudio(b.takeBytes());
    } catch (_) {
    } finally {
      _enviando = false;
    }
  }

  void _revisarFin() {
    final total = _total;
    if (total != null && _siguiente >= total && _tramas.isEmpty && !_enviando) {
      unawaited(_apagar());
    }
  }

  Future<void> _apagar() async {
    _reloj?.cancel();
    _reloj = null;
    if (_encendido) {
      _encendido = false;
      await Future.delayed(const Duration(milliseconds: 150));
      await halo._codigo(HaloFlags.pararReproduccion);
    }
    activo = false;
    _enc?.cerrar();
    _enc = null;
    if (!(_fin?.isCompleted ?? true)) _fin!.complete();
  }

  void detener() {
    _turno++;
    _tramas.clear();
    _frases.clear();
    _total = 0;
    unawaited(_apagar());
  }
}
