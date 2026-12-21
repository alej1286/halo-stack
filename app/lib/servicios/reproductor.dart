import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Reproduce la voz natural que genera la PC (Kokoro), frase por frase y en orden.
class Reproductor {
  final AudioPlayer _p = AudioPlayer(playerId: 'halo_voz');
  final Map<int, Uint8List> _pendientes = {};
  int _siguiente = 0;
  int? _total; // cuantas frases tendra la respuesta (llega con audio_fin)
  bool _sonando = false;
  bool _activo = false;
  int _turno = 0; // cambia al parar: descarta audio viejo que llegue tarde
  StreamSubscription<void>? _fin;
  Timer? _seguro; // por si el telefono no avisa que termino el audio (algunos Samsung en modo llamada)

  // En Android la voz va directo a un AudioTrack de llamada (codigo nativo): sigue al auricular cuando
  // pegas el telefono a la oreja. El reproductor de archivos no sonaba ahi hasta despegarlo.
  static const _audio = MethodChannel('halo/audio');
  final bool _nativo = !kIsWeb && defaultTargetPlatform == TargetPlatform.android;
  bool get nativo => _nativo;
  DateTime _finEstimado = DateTime.fromMillisecondsSinceEpoch(0);
  void Function(String error)? alError; // la llamada lo manda a la PC para encontrar fallas
  Timer? _alTerminar;
  int _extendido = 0; // ms que se alargo el fin por lo que el altavoz aun tenia por sonar

  Reproductor() {
    unawaited(_p.setReleaseMode(ReleaseMode.stop));
    // en Android suena el AudioTrack nativo y la salida la decide el modo llamada (codigo nativo): el reproductor
    // de archivos no debe tocar el altavoz, o pelea con el auricular
    if (_nativo) {
      _fin = _p.onPlayerComplete.listen((_) => _termino());
      return;
    }
    // como una llamada: sigue la salida que elige el telefono (auricular junto a la oreja, si no altavoz)
    unawaited(_p.setAudioContext(AudioContext(
      android: const AudioContextAndroid(
        isSpeakerphoneOn: true,
        stayAwake: true,
        contentType: AndroidContentType.speech,
        usageType: AndroidUsageType.voiceCommunication,
        audioFocus: AndroidAudioFocus.gainTransientMayDuck,
        audioMode: AndroidAudioMode.inCommunication,
      ),
    )).catchError((_) {}));
    _fin = _p.onPlayerComplete.listen((_) => _termino());
  }

  /// Junto a la oreja la voz va al auricular y lejos al altavoz. El reproductor tiene que pedir lo mismo que
  /// el modo llamada: si pide altavoz en cada frase, pelea con el auricular y se oye a ratos o nada.
  Future<void> rutaOreja(bool cerca) async {
    if (_nativo) return; // la ruta la pone el modo llamada nativo
    try {
      await _p.setAudioContext(AudioContext(
        android: AudioContextAndroid(
          isSpeakerphoneOn: !cerca,
          stayAwake: true,
          contentType: AndroidContentType.speech,
          usageType: AndroidUsageType.voiceCommunication,
          audioFocus: AndroidAudioFocus.gainTransientMayDuck,
          audioMode: AndroidAudioMode.inCommunication,
        ),
      ));
    } catch (_) {}
  }

  void _termino() {
    _seguro?.cancel();
    if (!_sonando) return;
    _sonando = false;
    _tocarSiguiente();
  }

  /// true si ya llego audio que todavia no ha sonado.
  bool get tienePendientes => _pendientes.isNotEmpty;

  /// En Android lo que suena se calcula por el reloj (cuanto audio se mando y cuando acaba), no por un aviso:
  /// si el aviso se perdia, la llamada se quedaba en "Hablando" para siempre y no te escuchaba.
  bool get _suenaAhora => _nativo ? DateTime.now().isBefore(_finEstimado) : _sonando;

  /// true solo mientras suena audio de verdad.
  bool get sonando => _activo && _suenaAhora;

  /// true mientras hay voz sonando o por llegar.
  bool get hablando => _activo && (_suenaAhora || _pendientes.isNotEmpty || _total == null || _siguiente < _total!);

  /// Empieza una respuesta nueva.
  int empezar() {
    _turno++;
    _extendido = 0;
    _pendientes.clear();
    _siguiente = 0;
    _total = null;
    _activo = true;
    if (_nativo) {
      // cada respuesta en una pista nueva (como el saludo, que si se oia): una pista vieja que se quedo sin
      // audio entre respuestas, o que no siguio el cambio a auricular, podia sonar muda en la oreja
      _finEstimado = DateTime.fromMillisecondsSinceEpoch(0);
      unawaited(_audio.invokeMethod('pcmParar').catchError((_) => null));
    }
    return _turno;
  }

  void agregar(int turno, int n, Uint8List pcm, int tasa) {
    if (turno != _turno || !_activo) return;
    if (_nativo) {
      _pendientes[n] = _wav(pcm, tasa);
      _escribirNativo();
      return;
    }
    _pendientes[n] = _wav(pcm, tasa);
    _tocarSiguiente();
  }

  /// Manda en orden todas las frases que ya llegaron; el AudioTrack las toca seguidas.
  void _escribirNativo() {
    while (_activo) {
      final wav = _pendientes.remove(_siguiente);
      if (wav == null) break;
      _siguiente++;
      final tasa = _tasa(wav);
      final pcm = Uint8List.sublistView(wav, 44);
      final ms = (pcm.length / 2 / tasa * 1000).round();
      final ahora = DateTime.now();
      final desde = _finEstimado.isAfter(ahora) ? _finEstimado : ahora.add(const Duration(milliseconds: 120));
      _finEstimado = desde.add(Duration(milliseconds: ms));
      _sonando = true;
      unawaited(_audio.invokeMethod('pcmEscribir', {'pcm': pcm, 'tasa': tasa}).catchError((e) {
        alError?.call('$e');
        return null;
      }));
    }
    _programarFin();
  }

  /// Al acabar el audio enviado: marca que ya no suena. Si el temporizador se adelanta (redondea a
  /// milisegundos), se vuelve a programar en vez de rendirse (antes se quedaba "sonando" para siempre).
  void _programarFin() {
    _alTerminar?.cancel();
    final falta = _finEstimado.difference(DateTime.now());
    _alTerminar = Timer(falta.isNegative ? Duration.zero : falta + const Duration(milliseconds: 5), () async {
      if (DateTime.now().isBefore(_finEstimado)) {
        _programarFin();
        return;
      }
      if (_nativo && _extendido < 4000) {
        // el reloj dice que acabo, pero el altavoz arranca tarde (en el carro, hasta ~1 s): se pregunta al
        // telefono cuanto audio falta de verdad. Asi no vuelve a escuchar mientras su propia voz aun suena
        // (se oia a si misma y la frase se cortaba)
        final turno = _turno;
        _finEstimado = DateTime.now().add(const Duration(milliseconds: 80));
        int falta = 0;
        try {
          falta = (await _audio.invokeMethod<int>('pcmRestante')) ?? 0;
        } catch (_) {}
        if (turno != _turno) return;
        if (falta > 40) {
          _extendido += falta;
          _finEstimado = DateTime.now().add(Duration(milliseconds: falta));
          _programarFin();
          return;
        }
      }
      _sonando = false;
      if (_total != null && _siguiente >= _total!) _activo = false;
    });
  }

  void terminar(int turno, int total) {
    if (turno != _turno) return;
    _total = total;
    if (total == 0 || (_siguiente >= total && !_suenaAhora)) _activo = false;
  }

  /// Ultima frase de la respuesta ya sonando (para la llamada): cuanto falta para que termine.
  Duration get faltaPorSonar {
    final f = _finEstimado.difference(DateTime.now());
    return f.isNegative ? Duration.zero : f;
  }

  Future<void> _tocarSiguiente() async {
    if (_sonando || !_activo) return;
    final datos = _pendientes.remove(_siguiente);
    if (datos == null) {
      if (_total != null && _siguiente >= _total!) _activo = false;
      return;
    }
    _siguiente++;
    _sonando = true;
    final ms = ((datos.length - 44) / 2 / _tasa(datos) * 1000).round();
    _seguro?.cancel();
    final turno = _turno;
    try {
      await _p.play(BytesSource(datos, mimeType: 'audio/wav'));
      // el seguro cuenta desde que el audio ya empezo (preparar el audio puede tardar en algunos Samsung)
      if (turno == _turno && _sonando) {
        _seguro = Timer(Duration(milliseconds: ms + 3000), _termino);
      }
    } catch (_) {
      _seguro?.cancel();
      _sonando = false;
      unawaited(_tocarSiguiente());
    }
  }

  static int _tasa(Uint8List wav) => ByteData.sublistView(wav, 24, 28).getUint32(0, Endian.little);

  Future<void> parar() async {
    _turno++;
    _activo = false;
    _pendientes.clear();
    _sonando = false;
    _seguro?.cancel();
    _alTerminar?.cancel();
    _finEstimado = DateTime.fromMillisecondsSinceEpoch(0);
    if (_nativo) {
      try {
        await _audio.invokeMethod('pcmParar');
      } catch (_) {}
      return;
    }
    try {
      await _p.stop();
    } catch (_) {}
  }

  Future<void> liberar() async {
    await parar();
    await _fin?.cancel();
    await _p.dispose();
  }

  static Uint8List _wav(Uint8List pcm, int tasa) {
    final b = BytesBuilder();
    final h = ByteData(44);
    void texto(int o, String s) {
      for (var i = 0; i < 4; i++) {
        h.setUint8(o + i, s.codeUnitAt(i));
      }
    }

    texto(0, 'RIFF');
    h.setUint32(4, 36 + pcm.length, Endian.little);
    texto(8, 'WAVE');
    texto(12, 'fmt ');
    h.setUint32(16, 16, Endian.little);
    h.setUint16(20, 1, Endian.little); // PCM
    h.setUint16(22, 1, Endian.little); // mono
    h.setUint32(24, tasa, Endian.little);
    h.setUint32(28, tasa * 2, Endian.little);
    h.setUint16(32, 2, Endian.little);
    h.setUint16(34, 16, Endian.little);
    texto(36, 'data');
    h.setUint32(40, pcm.length, Endian.little);
    b.add(h.buffer.asUint8List());
    b.add(pcm);
    return b.takeBytes();
  }
}
