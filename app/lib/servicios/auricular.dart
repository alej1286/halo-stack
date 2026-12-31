import 'package:flutter/services.dart';

/// Modo llamada del telefono: con el telefono pegado a la oreja la voz sale por el auricular
/// (solo tu la oyes) y la pantalla se apaga; al separarlo vuelve al altavoz.
class Auricular {
  static const _canal = MethodChannel('halo/audio');
  static void Function(bool cerca)? alCambiar;
  static void Function(Map info)? alAudio; // como sale la voz por el AudioTrack nativo (diagnostico)
  static void Function(bool ocupado)? alTelefono; // entro (o termino) una llamada telefonica de verdad
  static bool _escuchando = false;

  /// Audifonos de cable, USB o Bluetooth conectados (para leer en voz alta sin que nadie mas oiga).
  static Future<bool> audifonos() async {
    try {
      return await _canal.invokeMethod<bool>('audifonos') ?? false;
    } catch (_) {
      return false;
    }
  }

  static Future<void> llamada(bool si) async {
    if (!_escuchando) {
      _escuchando = true;
      _canal.setMethodCallHandler((c) async {
        if (c.method == 'oreja') alCambiar?.call(c.arguments == true);
        if (c.method == 'telefono') alTelefono?.call(c.arguments == true);
        if (c.method == 'pcmInfo' && c.arguments is Map) alAudio?.call(c.arguments as Map);
        return null;
      });
    }
    try {
      await _canal.invokeMethod('modoLlamada', {'si': si});
    } catch (_) {}
  }
}
