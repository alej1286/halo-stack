import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

/// Lo que la app hace cuando una parte de una pantalla se rompe. Flutter pinta ahi un cuadro gris, que puede ser sin fin, y
/// no se lo dice a nadie: ahora sale un aviso corto en ese sitio y, si hay conexion, la PC lo anota en su registro para poder corregirlo.
class Fallos {
  final Future<void> Function(Map<String, dynamic>) _mandar;
  final _dichos = <String>{};
  int _envios = 0;
  Fallos(this._mandar);

  /// Cada fallo distinto se cuenta una vez, y no mas de estos envios mientras la app siga abierta: uno al dibujar se repite en
  /// cada cuadro.
  static const tope = 20;

  void vigilar() {
    final antes = FlutterError.onError;
    FlutterError.onError = (d) {
      antes?.call(d);
      contar(d);
    };
    ErrorWidget.builder = aviso;
  }

  void contar(FlutterErrorDetails d) {
    if (d.silent) return; // Flutter mismo dice que no importa (una imagen que no cargo)
    final e = d.exception;
    // un FormatException trae un pedazo de lo que se leia, que puede ser algo tuyo
    final que = _corto(e is FormatException ? 'FormatException: ${e.message}' : '$e', 300);
    if (_envios >= tope || !_dichos.add(que)) return;
    _envios++;
    final donde = '${d.stack ?? ''}'.split('\n').where((l) => l.trim().isNotEmpty).take(6).join(' | ');
    unawaited(_enviar({'que': que, 'donde': _corto(donde, 900), 'al': _corto('${d.context ?? ''}', 120), 'web': kIsWeb}));
  }

  Future<void> _enviar(Map<String, dynamic> datos) async {
    try {
      await _mandar(datos);
    } catch (e) {
      _dichos.remove(datos['que']); // si vuelve a pasar con la PC conectada, se cuenta
      debugPrint('no pude contarle el fallo a la PC: $e'); // sin conexion: el aviso de la pantalla sale igual
    }
  }

  static String _corto(String t, int n) => t.length <= n ? t : t.substring(0, n);

  /// Solo usa piezas basicas: se dibuja donde algo ya fallo, quizas sin tema ni tamaño de pantalla alrededor.
  static Widget aviso(FlutterErrorDetails d) => Container(
        color: const Color(0xFF3A2A2A),
        padding: const EdgeInsets.all(12),
        child: const Text(
          'Esta parte no se pudo mostrar. Sal y vuelve a entrar; si sigue igual, hay que corregirla.',
          textDirection: TextDirection.ltr,
          style: TextStyle(color: Color(0xFFFFCDD2), fontSize: 13, decoration: TextDecoration.none),
        ),
      );
}
