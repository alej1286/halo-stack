import 'dart:async';

import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_recognition_result.dart';
import 'package:speech_to_text/speech_to_text.dart';

import 'ajustes.dart';

/// Voz del telefono: reconocimiento en el propio telefono (rapido y gratis)
/// y lectura en voz alta de las respuestas.
class Voz {
  final Ajustes ajustes;
  Voz(this.ajustes);

  final SpeechToText _stt = SpeechToText();
  final FlutterTts _tts = FlutterTts();
  bool _sttListo = false;
  String? _idioma;

  Future<bool> iniciarReconocimiento() async {
    if (_sttListo) return true;
    _sttListo = await _stt.initialize(onError: (_) {}, onStatus: (_) {});
    if (_sttListo) {
      final locales = await _stt.locales();
      final es = locales.where((l) => l.localeId.toLowerCase().startsWith('es')).toList();
      final us = es.where((l) => l.localeId.toLowerCase().contains('us')).toList();
      _idioma = (us.isNotEmpty ? us.first : (es.isNotEmpty ? es.first : null))?.localeId;
    }
    return _sttListo;
  }

  bool get escuchando => _stt.isListening;

  /// Escucha y llama a [parcial] mientras hablas; termina con el texto final.
  Future<String> escuchar(void Function(String) parcial) async {
    if (!await iniciarReconocimiento()) {
      throw Exception('El reconocimiento de voz no esta disponible en este telefono');
    }
    await callar();
    final c = Completer<String>();
    var ultimo = '';
    await _stt.listen(
      localeId: _idioma,
      listenOptions: SpeechListenOptions(partialResults: true, cancelOnError: true, listenMode: ListenMode.dictation),
      pauseFor: const Duration(milliseconds: 1100),
      listenFor: const Duration(seconds: 60),
      onResult: (SpeechRecognitionResult r) {
        ultimo = r.recognizedWords;
        parcial(ultimo);
        if (r.finalResult && !c.isCompleted) c.complete(ultimo);
      },
    );
    // por si termina sin resultado final
    unawaited(Future.doWhile(() async {
      await Future.delayed(const Duration(milliseconds: 300));
      if (c.isCompleted) return false;
      if (!_stt.isListening) {
        await Future.delayed(const Duration(milliseconds: 400));
        if (!c.isCompleted) c.complete(ultimo);
        return false;
      }
      return true;
    }));
    return c.future;
  }

  Future<void> pararEscucha() => _stt.stop();

  bool _ttsListo = false;
  final StringBuffer _pendiente = StringBuffer();
  final List<String> _cola = [];
  bool _hablando = false;

  Future<void> _prepararTts() async {
    if (_ttsListo) return;
    await _tts.setLanguage('es-US');
    await _tts.awaitSpeakCompletion(true);
    _ttsListo = true;
  }

  Future<void> hablar(String texto) async {
    await callar();
    alimentar(texto);
    terminarFrases();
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

  void _encolar(String frase) {
    _cola.add(_limpiar(frase));
    if (!_hablando) _decir();
  }

  Future<void> _decir() async {
    _hablando = true;
    await _prepararTts();
    await _tts.setSpeechRate(ajustes.velocidadVoz);
    while (_cola.isNotEmpty) {
      await _tts.speak(_cola.removeAt(0));
    }
    _hablando = false;
  }

  Future<void> callar() async {
    _cola.clear();
    _pendiente.clear();
    await _tts.stop();
  }

  static String _limpiar(String t) => t
      .replaceAllMapped(RegExp(r'\[(.*?)\]\(.*?\)'), (m) => m.group(1) ?? '')
      .replaceAll(RegExp(r'[*_#`>]'), '');
}
