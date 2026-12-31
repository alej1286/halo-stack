import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_recognition_error.dart';
import 'package:speech_to_text/speech_recognition_result.dart';
import 'package:speech_to_text/speech_to_text.dart';

import 'ajustes.dart';

/// Voz del telefono: reconocimiento en el propio telefono (rapido y gratis)
/// y lectura en voz alta de las respuestas con una voz en espanol latino.
class Voz {
  final Ajustes ajustes;
  Voz(this.ajustes);

  final SpeechToText _stt = SpeechToText();
  final FlutterTts _tts = FlutterTts();
  static const _audio = MethodChannel('halo/audio');
  bool _sttListo = false;
  String? _idioma;
  String? ultimoError;

  // ------------------------------------------------------------------ escuchar
  Future<bool> iniciarReconocimiento() async {
    if (_sttListo) return true;
    _sttListo = await _stt.initialize(
      onError: (SpeechRecognitionError e) => ultimoError = e.errorMsg,
      onStatus: (_) {},
    );
    if (_sttListo) {
      final locales = await _stt.locales();
      String? buscar(List<String> prefijos) {
        for (final p in prefijos) {
          for (final l in locales) {
            if (l.localeId.toLowerCase().replaceAll('-', '_') == p) return l.localeId;
          }
        }
        return null;
      }

      // espanol latino primero (EE.UU., Mexico, Latinoamerica); si no, cualquier espanol
      _idioma = buscar(['es_us', 'es_mx', 'es_419', 'es_co', 'es_ar']) ??
          locales.where((l) => l.localeId.toLowerCase().startsWith('es')).firstOrNull?.localeId;
    }
    return _sttListo;
  }

  bool get escuchando => _stt.isListening;

  /// Pide al telefono que no suene el "bip" del reconocedor (solo mientras escucha).
  Future<void> _pitidos(bool silenciar) async {
    try {
      await _audio.invokeMethod('silenciarPitidos', {'si': silenciar});
    } catch (_) {}
  }

  /// Escucha y llama a [parcial] mientras hablas; termina con el texto final
  /// ('' si no dijiste nada). En una llamada [sinPitidos] evita el bip en cada turno.
  Future<String> escuchar(void Function(String) parcial,
      {bool sinPitidos = false, Duration pausa = const Duration(milliseconds: 1100)}) async {
    if (!await iniciarReconocimiento()) {
      throw Exception('El reconocimiento de voz no esta disponible en este telefono');
    }
    await callar();
    if (_stt.isListening) await _stt.cancel();
    ultimoError = null;
    if (sinPitidos) await _pitidos(true);
    final c = Completer<String>();
    var ultimo = '';
    try {
      await _stt.listen(
        listenOptions: SpeechListenOptions(
            localeId: _idioma,
            pauseFor: pausa,
            listenFor: const Duration(seconds: 60),
            partialResults: true,
            cancelOnError: true,
            listenMode: ListenMode.dictation,
            autoPunctuation: true),
        onResult: (SpeechRecognitionResult r) {
          ultimo = r.recognizedWords;
          parcial(ultimo);
          if (r.finalResult && !c.isCompleted) c.complete(ultimo);
        },
      );
    } catch (e) {
      if (sinPitidos) await _pitidos(false);
      rethrow;
    }
    // por si termina sin resultado final (silencio, error del reconocedor, etc.)
    unawaited(Future.doWhile(() async {
      await Future.delayed(const Duration(milliseconds: 200));
      if (c.isCompleted) return false;
      if (!_stt.isListening) {
        await Future.delayed(const Duration(milliseconds: 350));
        if (!c.isCompleted) c.complete(ultimo);
        return false;
      }
      return true;
    }));
    final texto = await c.future;
    if (sinPitidos) {
      // el bip de cierre suena justo al terminar: se devuelve el sonido un instante despues
      await Future.delayed(const Duration(milliseconds: 250));
      await _pitidos(false);
    }
    return texto;
  }

  Future<void> pararEscucha() async {
    await _stt.stop();
    await _pitidos(false);
  }

  Future<void> cancelarEscucha() async {
    await _stt.cancel();
    await _pitidos(false);
  }

  // ------------------------------------------------------------------ hablar
  bool _ttsListo = false;
  final StringBuffer _pendiente = StringBuffer();
  final List<String> _cola = [];
  bool _hablando = false;
  // pausar y seguir lo que se esta leyendo en voz alta (respuestas, correos, mensajes)
  bool _pausado = false;
  String? _actual; // la frase que esta sonando: al seguir, empieza por ella
  /// Cambia cuando empieza, se pausa, sigue o termina la lectura (para mostrar los botones).
  final estadoLectura = ValueNotifier<String>('quieto'); // quieto | leyendo | pausado
  bool get pausado => _pausado;

  bool get hablando => _hablando || _cola.isNotEmpty;

  Future<void> _prepararTts() async {
    if (_ttsListo) return;
    await _tts.awaitSpeakCompletion(true);
    await _elegirVozLatina();
    _ttsListo = true;
  }

  /// Busca una voz en espanol latino; prefiere las del propio telefono (sin internet, sin demora).
  Future<void> _elegirVozLatina() async {
    String idioma = 'es-US';
    for (final c in ['es-US', 'es-MX', 'es-419']) {
      try {
        if (await _tts.isLanguageAvailable(c) == true) {
          idioma = c;
          break;
        }
      } catch (_) {}
    }
    await _tts.setLanguage(idioma);
    try {
      final voces = List<Map>.from((await _tts.getVoices) as List? ?? []);
      final latinas = voces.where((v) {
        final loc = '${v['locale']}'.toLowerCase().replaceAll('_', '-');
        return loc == 'es-us' || loc == 'es-mx' || loc == 'es-419';
      }).toList();
      int puntos(Map v) {
        final n = '${v['name']}'.toLowerCase();
        var p = 0;
        if (n.contains('local')) p += 4; // sin red: empieza a hablar al instante
        if (!n.contains('network')) p += 2;
        if ('${v['locale']}'.toLowerCase().replaceAll('_', '-') == idioma.toLowerCase()) p += 1;
        return p;
      }

      latinas.sort((a, b) => puntos(b).compareTo(puntos(a)));
      if (latinas.isNotEmpty) {
        await _tts.setVoice({'name': '${latinas.first['name']}', 'locale': '${latinas.first['locale']}'});
      }
    } catch (_) {
      // si el motor no da la lista de voces, queda el idioma elegido
    }
  }

  Future<void> hablar(String texto) async {
    await callar();
    alimentar(texto);
    terminarFrases();
  }

  /// Habla y espera a que termine (para frases cortas de la llamada).
  Future<void> decirYEsperar(String texto) async {
    await hablar(texto);
    await terminado();
  }

  /// Recibe la respuesta mientras llega y empieza a hablar con la primera frase completa.
  void alimentar(String trozo) {
    _pendiente.write(trozo);
    final t = _pendiente.toString();
    final fin = RegExp(r'[.!?\n](\s|$)').allMatches(t).lastOrNull;
    if (fin == null) return;
    final frase = t.substring(0, fin.end).trim();
    _pendiente
      ..clear()
      ..write(t.substring(fin.end));
    if (frase.isNotEmpty) _encolar(frase);
  }

  void terminarFrases() {
    final resto = _pendiente.toString().trim();
    _pendiente.clear();
    if (resto.isNotEmpty) _encolar(resto);
  }

  /// Termina cuando ya no queda nada por decir.
  Future<void> terminado() async {
    while (_hablando || _cola.isNotEmpty) {
      if (_pausado && !_hablando) return; // en pausa: lo que sigue espera a que le des "seguir"
      await Future.delayed(const Duration(milliseconds: 80));
    }
  }

  void _encolar(String frase) {
    final limpia = _limpiar(frase);
    if (limpia.trim().isEmpty) return;
    _cola.add(limpia);
    if (!_hablando && !_pausado) _decir();
  }

  Future<void> _decir() async {
    _hablando = true;
    estadoLectura.value = 'leyendo';
    try {
      await _pitidos(false);
      await _prepararTts();
      await _tts.setSpeechRate(ajustes.velocidadVoz);
      while (_cola.isNotEmpty && !_pausado) {
        _actual = _cola.removeAt(0);
        await _tts.speak(_actual!);
        if (_pausado) {
          _cola.insert(0, _actual!); // se corto a la mitad: al seguir se repite esa frase
          break;
        }
        _actual = null;
      }
    } catch (_) {
      _cola.clear();
    } finally {
      _hablando = false;
      _actual = null;
      if (_pausado) {
        estadoLectura.value = 'pausado';
      } else {
        // entre frase y frase de una respuesta que va llegando la cola queda vacia un momento:
        // los botones no desaparecen hasta que de verdad termino
        Future.delayed(const Duration(milliseconds: 1500), () {
          if (!_hablando && _cola.isEmpty && !_pausado) estadoLectura.value = 'quieto';
        });
      }
    }
  }

  /// Pausa la lectura en voz alta; "seguir" continua desde la frase que sonaba.
  Future<void> pausar() async {
    if (!hablando) return;
    _pausado = true;
    estadoLectura.value = 'pausado';
    await _tts.stop();
  }

  void seguir() {
    if (!_pausado) return;
    _pausado = false;
    if (_cola.isEmpty) {
      estadoLectura.value = 'quieto';
      return;
    }
    if (!_hablando) _decir();
  }

  Future<void> callar() async {
    _cola.clear();
    _pendiente.clear();
    _pausado = false;
    estadoLectura.value = 'quieto';
    await _tts.stop();
  }

  static String _limpiar(String t) => t
      .replaceAllMapped(RegExp(r'\[(.*?)\]\(.*?\)'), (m) => m.group(1) ?? '')
      .replaceAll(RegExp(r'[*_#`>|~]'), '')
      .replaceAll(RegExp(r'[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]', unicode: true), '');
}
