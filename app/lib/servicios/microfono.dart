import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:record/record.dart';

/// Microfono abierto todo el tiempo durante la llamada (sin el reconocedor de Android,
/// que cortaba a media frase y hacia "bip"). El audio se analiza aqui mismo con
/// [DetectorVoz] y solo se manda a la PC cuando terminaste de hablar.
class Microfono {
  final AudioRecorder _rec = AudioRecorder();
  StreamSubscription<Uint8List>? _sub;

  Future<bool> permiso() => _rec.hasPermission();

  bool get abierto => _sub != null;

  Future<void> abrir(void Function(Uint8List) alAudio) async {
    if (_sub != null) return;
    final flujo = await _rec.startStream(const RecordConfig(
      encoder: AudioEncoder.pcm16bits,
      sampleRate: 16000,
      numChannels: 1,
      echoCancel: true, // quita el eco de la voz de Halo
      noiseSuppress: true,
      autoGain: true,
      // manageBluetooth en false: el paquete, al ver cambiar un microfono, borraba la salida que elige la
      // llamada (clearCommunicationDevice) y la voz de Halo dejaba de ir al auricular. La ruta la manda el
      // modo llamada nativo.
      androidConfig: AndroidRecordConfig(
          audioSource: AndroidAudioSource.voiceCommunication, manageBluetooth: false),
      // Por defecto el paquete PAUSA la grabacion cuando otro audio toma el foco (la voz de Halo al
      // responder): por eso el microfono se quedaba mudo despues del saludo. En una llamada se graba siempre.
      audioInterruption: AudioInterruptionMode.none,
      // si cambia el microfono de entrada (p. ej. se conecta un audifono), sigue grabando con el nuevo
      audioRouteChange: AudioRouteChangeMode.follow,
    ));
    _sub = flujo.listen(alAudio, onError: (_) {});
  }

  Future<void> cerrar() async {
    await _sub?.cancel();
    _sub = null;
    try {
      if (await _rec.isRecording()) await _rec.stop();
    } catch (_) {}
  }

  Future<void> liberar() async {
    await cerrar();
    try {
      await _rec.dispose();
    } catch (_) {}
  }
}

/// Detector de voz con piso de ruido adaptable.
/// - No corta a media frase: espera [silencioFin] de silencio real antes de dar el turno.
/// - Ignora golpes, toses y ruidos cortos (menos de [minimoVoz]).
/// - Guarda 300 ms antes de que empieces a hablar para no comerse la primera silaba.
class DetectorVoz {
  static const int _bytesTrama = 640; // 20 ms a 16 kHz, 16 bits

  Duration silencioFin;
  Duration minimoVoz;
  Duration maximoTurno;

  /// Empezaste a hablar (incluye los 300 ms previos).
  void Function(Uint8List previo)? alEmpezar;

  /// Ya llevas suficiente voz como para que sea en serio (sirve para interrumpir o continuar).
  void Function()? alConfirmar;

  /// Audio mientras hablas.
  void Function(Uint8List trama)? alAudio;

  /// Terminaste el turno. [valido] es false si fue solo un ruido corto.
  void Function(bool valido)? alTerminar;

  /// Nivel 0..1 para la animacion.
  void Function(double nivel)? alNivel;

  DetectorVoz({
    this.silencioFin = const Duration(milliseconds: 1300),
    this.minimoVoz = const Duration(milliseconds: 300),
    this.maximoTurno = const Duration(seconds: 45),
  });

  final BytesBuilder _resto = BytesBuilder(copy: false);
  final List<Uint8List> _previo = [];
  // nivel de los ultimos 2 s (todas las tramas): su 10% mas bajo es el ruido de fondo REAL de ahora, aunque
  // cambie a mitad del turno (telefono pegado a la oreja: roce y respiracion por encima del silencio de antes)
  final List<double> _historia = [];
  static const int _tramasHistoria = 100;
  final List<double> _turno = []; // niveles del turno actual, para juzgar al final si fue voz o solo ruido
  double _piso = -55; // dBFS del ruido de fondo
  int _calibradas = 0;
  bool _hablando = false;
  bool _confirmado = false;
  int _votos = 0;
  int _msVoz = 0;
  int _msSilencio = 0;
  int _msTurno = 0;

  /// Mas exigente (por ejemplo mientras Halo habla, para no confundirse con su eco).
  bool estricto = false;

  bool get hablando => _hablando;

  double _percentil10() {
    if (_historia.isEmpty) return _piso;
    final o = List<double>.from(_historia)..sort();
    return o[(o.length * 0.1).floor()];
  }

  void reiniciar() {
    _resto.clear();
    _turno.clear();
    _previo.clear();
    _hablando = false;
    _confirmado = false;
    _votos = 0;
    _msVoz = _msSilencio = _msTurno = 0;
  }

  void agregar(Uint8List datos) {
    _resto.add(datos);
    if (_resto.length < _bytesTrama) return;
    final todo = _resto.takeBytes();
    var i = 0;
    for (; i + _bytesTrama <= todo.length; i += _bytesTrama) {
      _trama(Uint8List.sublistView(todo, i, i + _bytesTrama));
    }
    if (i < todo.length) _resto.add(Uint8List.fromList(todo.sublist(i)));
  }

  void _trama(Uint8List t) {
    final d = ByteData.sublistView(t);
    var suma = 0.0;
    final n = t.length ~/ 2;
    for (var k = 0; k < n; k++) {
      final v = d.getInt16(k * 2, Endian.little).toDouble();
      suma += v * v;
    }
    final rms = math.sqrt(suma / n);
    final db = 20 * math.log(rms / 32768 + 1e-9) / math.ln10;
    alNivel?.call(((db + 60) / 50).clamp(0.0, 1.0).toDouble());
    _historia.add(db);
    if (_historia.length > _tramasHistoria) _historia.removeAt(0);
    final fondo = _percentil10();

    if (_calibradas < 15) {
      // primeros 300 ms: aprende el ruido de fondo
      _piso = _calibradas == 0 ? db : _piso * 0.8 + db * 0.2;
      _calibradas++;
    }
    _piso = _piso.clamp(-75.0, -30.0).toDouble();
    final umbralVoz = math.max(_piso + (estricto ? 20 : 11), estricto ? -36.0 : -50.0);
    final umbralSilencio = math.max(_piso + 6, -54.0);

    if (!_hablando) {
      // el piso sigue al ruido cuando no hablas (baja rapido, sube despacio)
      if (db < _piso) {
        _piso = _piso * 0.7 + db * 0.3;
      } else if (db < _piso + 8) {
        _piso = _piso * 0.98 + db * 0.02;
      }
      // ruido parejo mas alto que antes (te pegaste el telefono a la oreja): el piso sube a ese ruido
      if (_historia.length >= 50 && fondo - 1 > _piso) _piso = _piso * 0.9 + (fondo - 1) * 0.1;
      _previo.add(Uint8List.fromList(t));
      if (_previo.length > 15) _previo.removeAt(0);
      _votos = db > umbralVoz ? _votos + 1 : math.max(0, _votos - 1);
      if (_votos >= (estricto ? 8 : 4)) {
        _hablando = true;
        _turno.clear();
        _confirmado = false;
        _msVoz = _votos * 20;
        _msSilencio = 0;
        _msTurno = _previo.length * 20;
        final previo = BytesBuilder(copy: false);
        for (final p in _previo) {
          previo.add(p);
        }
        _previo.clear();
        alEmpezar?.call(previo.takeBytes());
      }
      return;
    }

    alAudio?.call(Uint8List.fromList(t));
    _msTurno += 20;
    _turno.add(db);
    // silencio = cerca del ruido de fondo de AHORA (no solo del de antes de empezar a hablar)
    final silencioAhora = math.max(umbralSilencio, fondo + 6);
    final vozAhora = math.max(umbralVoz - 3, fondo + 12);
    if (db > silencioAhora) {
      _msSilencio = 0;
      if (db > vozAhora) _msVoz += 20;
    } else {
      _msSilencio += 20;
    }
    if (!_confirmado && _msVoz >= minimoVoz.inMilliseconds) {
      _confirmado = true;
      alConfirmar?.call();
    }
    if (_msSilencio >= silencioFin.inMilliseconds || _msTurno >= maximoTurno.inMilliseconds) {
      // se juzga con el ruido de fondo de AHORA: el roce al pegarse el telefono a la oreja no cuenta como voz
      final umbralFinal = math.max(umbralVoz - 3, fondo + 12);
      final valido = _turno.where((x) => x > umbralFinal).length * 20 >= minimoVoz.inMilliseconds;
      _turno.clear();
      _hablando = false;
      _confirmado = false;
      _votos = 0;
      alTerminar?.call(valido);
    }
  }
}
