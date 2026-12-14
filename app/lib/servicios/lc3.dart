import 'dart:ffi';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:ffi/ffi.dart';

typedef _TamNativo = Uint32 Function(Int32 dtUs, Int32 srHz);
typedef _TamDart = int Function(int dtUs, int srHz);
typedef _SetupNativo = Pointer<Void> Function(Int32 dtUs, Int32 srHz, Int32 srPcmHz, Pointer<Void> mem);
typedef _SetupDart = Pointer<Void> Function(int dtUs, int srHz, int srPcmHz, Pointer<Void> mem);
typedef _DecodeNativo = Int32 Function(
    Pointer<Void> dec, Pointer<Void> entrada, Int32 nbytes, Int32 fmt, Pointer<Void> pcm, Int32 stride);
typedef _DecodeDart = int Function(
    Pointer<Void> dec, Pointer<Void> entrada, int nbytes, int fmt, Pointer<Void> pcm, int stride);

/// Decodificador LC3 (liblc3 compilada en la app). Convierte el audio del
/// microfono de Halo (tramas de 40 bytes, 10 ms, 16 kHz) a PCM 16 bits.
class DecodificadorLc3 {
  static const int dtUs = 10000;
  static const int tasa = 16000;
  static const int bytesTrama = 40;
  static const int muestras = 160;

  late final DynamicLibrary _lib;
  late final _DecodeDart _decode;
  late final Pointer<Void> _mem;
  late final Pointer<Void> _dec;
  late final Pointer<Uint8> _entrada;
  late final Pointer<Int16> _salida;
  final BytesBuilder _pendiente = BytesBuilder(copy: false);
  bool _cerrado = false;

  DecodificadorLc3() {
    _lib = DynamicLibrary.open('liblc3.so');
    final tam = _lib.lookupFunction<_TamNativo, _TamDart>('lc3_decoder_size');
    final setup = _lib.lookupFunction<_SetupNativo, _SetupDart>('lc3_setup_decoder');
    _decode = _lib.lookupFunction<_DecodeNativo, _DecodeDart>('lc3_decode');
    _mem = calloc<Uint8>(tam(dtUs, tasa)).cast<Void>();
    _dec = setup(dtUs, tasa, tasa, _mem);
    _entrada = calloc<Uint8>(bytesTrama);
    _salida = calloc<Int16>(muestras);
  }

  /// Recibe bytes LC3 (pueden venir partidos) y devuelve el PCM decodificado.
  Uint8List decodificar(List<int> datos) {
    _pendiente.add(datos);
    final todo = _pendiente.takeBytes();
    final completas = todo.length ~/ bytesTrama;
    final out = Uint8List(completas * muestras * 2);
    for (var i = 0; i < completas; i++) {
      _entrada.asTypedList(bytesTrama).setAll(0, todo.sublist(i * bytesTrama, (i + 1) * bytesTrama));
      _decode(_dec, _entrada.cast<Void>(), bytesTrama, 0 /* S16 */, _salida.cast<Void>(), 1);
      out.setAll(i * muestras * 2, _salida.cast<Uint8>().asTypedList(muestras * 2));
    }
    final resto = todo.length % bytesTrama;
    if (resto > 0) _pendiente.add(todo.sublist(todo.length - resto));
    return out;
  }

  void cerrar() {
    if (_cerrado) return;
    _cerrado = true;
    calloc.free(_mem);
    calloc.free(_entrada);
    calloc.free(_salida);
  }
}

/// Corta la grabacion sola cuando dejas de hablar (energia por bloques de 10 ms).
class DetectorSilencio {
  final double silencio;
  final double sinVoz;
  final double maximo;
  final List<double> _ruido = [];
  double _t = 0;
  bool hablo = false;
  int _seguidos = 0;
  double _callado = 0;

  DetectorSilencio({this.silencio = 1.4, this.sinVoz = 7, this.maximo = 30});

  double get _umbral {
    if (_ruido.isEmpty) return 350;
    final o = List<double>.from(_ruido)..sort();
    return (o[o.length ~/ 2] * 3).clamp(350, 6000).toDouble();
  }

  /// true cuando hay que dejar de grabar
  bool agregar(Uint8List pcm) {
    final m = pcm.buffer.asInt16List(pcm.offsetInBytes, pcm.lengthInBytes ~/ 2);
    for (var i = 0; i + 160 <= m.length; i += 160) {
      var media = 0.0;
      for (var j = i; j < i + 160; j++) {
        media += m[j];
      }
      media /= 160;
      var e = 0.0;
      for (var j = i; j < i + 160; j++) {
        final d = m[j] - media;
        e += d * d;
      }
      final rms = (e / 160);
      final r = math.sqrt(rms);
      _t += 0.01;
      if (_t <= 0.3 && !hablo) {
        _ruido.add(r);
        continue;
      }
      if (r > _umbral) {
        _seguidos++;
        _callado = 0;
        if (_seguidos >= 5) hablo = true;
      } else {
        _seguidos = 0;
        _callado += 0.01;
      }
      if (_t >= maximo) return true;
      if (hablo && _callado >= silencio) return true;
      if (!hablo && _t >= sinVoz) return true;
    }
    return false;
  }
}
