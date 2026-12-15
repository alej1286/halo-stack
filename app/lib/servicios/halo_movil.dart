import 'dart:async';
import 'dart:typed_data';

import 'package:brilliant_ble/brilliant_bluetooth.dart';
import 'package:brilliant_ble/brilliant_connection_state.dart';
import 'package:brilliant_ble/brilliant_device.dart';
import 'package:brilliant_ble/brilliant_scanned_device.dart';
import 'package:brilliant_msg/tx/capture_settings.dart';
import 'package:brilliant_msg/tx/code.dart';
import 'package:brilliant_msg/tx/text_page.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'ajustes.dart';
import 'conexion.dart';
import 'lc3.dart';
import 'voz.dart';

// Codigos de mensaje: deben coincidir con assets/halo_app.lua
const _capturaMsg = 0x0d;
const _limpiarMsg = 0x10;
const _paginaMsg = 0x20;
const _escucharMsg = 0x30;
const _pararMsg = 0x31;
const _audioMsg = 0x05;
const _audioFinMsg = 0x06;
const _fotoMsg = 0x07;
const _fotoFinMsg = 0x08;
const _clicMsg = 0x0B;

enum EstadoHalo { desconectado, buscando, conectando, listo, foto, escuchando, pensando, error }

/// Controla los lentes Halo: botones, microfono, camara y pantalla.
/// Clic: hablar. Doble clic: foto + pregunta. Clic largo: siguiente pagina / borrar.
class Halo extends ChangeNotifier {
  final Ajustes ajustes;
  final Conexion conexion;
  final Voz voz;
  Halo(this.ajustes, this.conexion, this.voz);

  BrilliantDevice? _disp;
  StreamSubscription? _datos;
  StreamSubscription? _estadoSub;
  EstadoHalo estado = EstadoHalo.desconectado;
  String? mensaje;
  String ultimaPregunta = '';
  String ultimaRespuesta = '';

  TxTextPage? _paginas;
  bool _ocupado = false;
  bool _escuchando = false;
  Completer<void>? _finAudio;
  final BytesBuilder _foto = BytesBuilder(copy: false);
  Completer<Uint8List>? _fotoLista;
  DecodificadorLc3? _lc3;
  DetectorSilencio? _detector;
  void Function(Uint8List pcm)? _alAudio;

  bool get conectado => estado.index >= EstadoHalo.listo.index && estado != EstadoHalo.error;

  void _estado(EstadoHalo e, [String? m]) {
    estado = e;
    mensaje = m;
    notifyListeners();
  }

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
      final disp = await BrilliantBluetooth.connect(encontrado);
      _disp = disp;
      await ajustes.setUltimoHalo(disp.uuid);
      await _prepararApp();
    } catch (e) {
      _estado(EstadoHalo.error, 'Error al conectar: $e');
    }
  }

  Future<void> _prepararApp() async {
    final disp = _disp!;
    await _estadoSub?.cancel();
    _estadoSub = disp.connectionState.listen((d) {
      if (d.state == BrilliantConnectionState.disconnected) {
        _escuchando = false;
        _ocupado = false;
        _estado(EstadoHalo.desconectado, 'Lentes desconectados');
      } else if (d.state == BrilliantConnectionState.connected && estado == EstadoHalo.desconectado) {
        // reconexion automatica de Android: volver a subir la app
        _disp = d;
        _prepararApp();
      }
    }, onError: (_) {});
    await Future.delayed(const Duration(milliseconds: 500));
    await disp.sendBreakSignal();
    await disp.drainPrintChannel();
    for (final lib in ['data.min.lua', 'code.min.lua', 'text_page.min.lua', 'camera.min.lua']) {
      await disp.uploadScript(lib, await rootBundle.loadString('packages/brilliant_msg/lua/$lib'));
    }
    await disp.uploadScript('halo_app.lua', await rootBundle.loadString('assets/halo_app.lua'));
    await _datos?.cancel();
    _datos = disp.dataResponse.listen(_recibir);
    await disp.sendString('require("halo_app")', awaitResponse: true, timeout: const Duration(seconds: 10));
    _estado(EstadoHalo.listo, 'Lentes listos');
    await mostrar('​\n​\n​\nHalo Stack listo');
  }

  Future<void> desconectar() async {
    final disp = _disp;
    _disp = null;
    await _datos?.cancel();
    await _estadoSub?.cancel();
    if (disp != null) {
      try {
        await disp.sendBreakSignal();
        await Future.delayed(const Duration(milliseconds: 300));
        await disp.sendResetSignal();
        await Future.delayed(const Duration(milliseconds: 300));
        await disp.disconnect();
      } catch (_) {}
    }
    _estado(EstadoHalo.desconectado, null);
  }

  // ------------------------------------------------------------------ datos de los lentes
  void _recibir(List<int> d) {
    if (d.isEmpty) return;
    switch (d[0]) {
      case _clicMsg:
        if (d.length > 1) _alClic(d[1]);
        break;
      case _audioMsg:
        final lc3 = _lc3;
        if (lc3 != null && d.length > 1) {
          final pcm = lc3.decodificar(d.sublist(1));
          if (pcm.isNotEmpty) _alAudio?.call(pcm);
        }
        break;
      case _audioFinMsg:
        _finAudio?.complete();
        _finAudio = null;
        break;
      case _fotoMsg:
        _foto.add(d.sublist(1));
        break;
      case _fotoFinMsg:
        _fotoLista?.complete(_foto.takeBytes());
        _fotoLista = null;
        break;
    }
  }

  void _alClic(int tipo) {
    if (tipo == 1) {
      if (_escuchando) {
        _parar();
      } else if (!_ocupado) {
        _sesion(conFoto: false);
      }
    } else if (tipo == 2) {
      if (!_ocupado) _sesion(conFoto: true);
    } else if (tipo == 3) {
      if (_ocupado) return;
      if (_paginas?.hasMoreText ?? false) {
        _siguientePagina();
      } else {
        limpiar();
      }
    }
  }

  // ------------------------------------------------------------------ pantalla
  Future<void> mostrar(String texto) async {
    _paginas = TxTextPage(
      layout: CircularTextLayout(width: 256, height: 256, fontSize: 20, circleMargin: 18),
      text: texto,
    );
    await _siguientePagina();
  }

  Future<void> _estadoCorto(String texto) => mostrar('​\n​\n​\n$texto');

  Future<void> _siguientePagina() async {
    final disp = _disp;
    final p = _paginas;
    if (disp == null || p == null) return;
    final pagina = await p.rasterizeNextPage();
    if (pagina == null || pagina.isEmpty) return;
    await disp.sendMessage(_paginaMsg, pagina.pack());
    for (final s in pagina.rasterizedSprites) {
      await disp.sendMessage(_paginaMsg, s.pack());
    }
  }

  Future<void> limpiar() async {
    _paginas = null;
    await _disp?.sendMessage(_limpiarMsg, TxCode(value: 0).pack());
  }

  // ------------------------------------------------------------------ sesion de voz
  Future<Uint8List?> _tomarFoto() async {
    final disp = _disp!;
    _foto.clear();
    final c = Completer<Uint8List>();
    _fotoLista = c;
    await disp.sendMessage(_capturaMsg, TxCaptureSettings(resolution: 640).pack());
    try {
      final f = await c.future.timeout(const Duration(seconds: 15));
      return f.isEmpty ? null : f;
    } catch (_) {
      return null;
    }
  }

  void _parar() {
    if (!_escuchando) return;
    _escuchando = false;
    _disp?.sendMessage(_pararMsg, TxCode(value: 0).pack());
  }

  Future<void> _sesion({required bool conFoto}) async {
    final disp = _disp;
    if (disp == null) return;
    _ocupado = true;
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
      // empezar a mandar audio a la PC mientras hablas
      final (id, eventos) = conexion.audioInicio(foto: foto, origen: 'halo', proveedor: ajustes.proveedor);
      _lc3 = DecodificadorLc3();
      _detector = DetectorSilencio();
      _alAudio = (pcm) {
        conexion.audio(pcm);
        if (_escuchando && (_detector?.agregar(pcm) ?? false)) _parar();
      };
      _finAudio = Completer<void>();
      final fin = _finAudio!;
      _escuchando = true;
      _estado(EstadoHalo.escuchando, 'Escuchando...');
      await _estadoCorto(conFoto ? 'Pregunta sobre la foto...' : 'Te escucho...');
      final g = (ajustes.gananciaMic + 10).clamp(0, 20);
      await disp.sendMessage(_escucharMsg, Uint8List.fromList([1, g, 1, 1]));
      await fin.future.timeout(const Duration(seconds: 40), onTimeout: () {});
      _escuchando = false;
      _alAudio = null;
      _lc3?.cerrar();
      _lc3 = null;
      conexion.audioFin(id);

      _estado(EstadoHalo.pensando, 'Pensando...');
      await _estadoCorto('Pensando...');
      final buf = StringBuffer();
      await for (final ev in eventos) {
        if (ev.tipo == 'transcripcion') {
          ultimaPregunta = ev.texto;
          notifyListeners();
        } else if (ev.tipo == 'delta') {
          buf.write(ev.texto);
        } else if (ev.tipo == 'fin') {
          ultimaRespuesta = ev.texto.isEmpty ? buf.toString() : ev.texto;
        } else if (ev.tipo == 'error') {
          ultimaRespuesta = 'Error: ${ev.texto}';
        }
      }
      if (ultimaRespuesta.isEmpty) {
        await _estadoCorto('No te escuche');
      } else {
        await mostrar(ultimaRespuesta);
        if (ajustes.hablarRespuestas) unawaited(voz.hablar(ultimaRespuesta));
      }
    } catch (e) {
      mensaje = 'Error: $e';
      try {
        await _estadoCorto('Error: revisa el telefono');
      } catch (_) {}
    } finally {
      _escuchando = false;
      _alAudio = null;
      _lc3?.cerrar();
      _lc3 = null;
      _ocupado = false;
      if (_disp != null) _estado(EstadoHalo.listo, 'Lentes listos');
    }
  }
}
