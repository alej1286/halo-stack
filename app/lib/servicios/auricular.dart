import 'package:flutter/services.dart';

/// Modo llamada del telefono: con el telefono pegado a la oreja la voz sale por el auricular
/// (solo tu la oyes) y la pantalla se apaga; al separarlo vuelve al altavoz.
class Auricular {
  static const _canal = MethodChannel('halo/audio');
  static void Function(bool cerca)? alCambiar;
  static bool _escuchando = false;

  static Future<void> llamada(bool si) async {
    if (!_escuchando) {
      _escuchando = true;
      _canal.setMethodCallHandler((c) async {
        if (c.method == 'oreja') alCambiar?.call(c.arguments == true);
        return null;
      });
    }
    try {
      await _canal.invokeMethod('modoLlamada', {'si': si});
    } catch (_) {}
  }
}
