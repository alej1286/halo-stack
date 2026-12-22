import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Huella del celular para la bóveda. La llave queda en el chip seguro del teléfono y solo se usa con tu huella;
/// la app nunca la guarda. En la web no hay huella: ahí se pide aprobar en el celular.
class Huella {
  static const _canal = MethodChannel('halo/boveda');

  /// {"estado": "si" | "sin_huella" | "sin_huella_registrada" | "android_viejo" | "web", "guardada": bool}
  static Future<Map<String, dynamic>> estado() async {
    if (kIsWeb) return {'estado': 'web', 'guardada': false};
    try {
      final r = await _canal.invokeMethod<Map<dynamic, dynamic>>('estado');
      return Map<String, dynamic>.from(r ?? {});
    } catch (_) {
      return {'estado': 'sin_huella', 'guardada': false};
    }
  }

  /// Guarda la llave (base64) atada a tu huella.
  static Future<void> guardar(String llave) => _canal.invokeMethod('guardar', {'llave': llave});

  /// Firma un texto con la llave después de tu huella (la llave no sale del celular).
  static Future<String> firmar(String texto, String motivo) async =>
      (await _canal.invokeMethod<String>('firmar', {'texto': texto, 'motivo': motivo})) ?? '';

  /// Entrega la llave después de tu huella (solo para abrir la bóveda en una PC nueva o restaurar una copia).
  static Future<String> leer(String motivo) async =>
      (await _canal.invokeMethod<String>('leer', {'motivo': motivo})) ?? '';

  static Future<void> borrar() => _canal.invokeMethod('borrar');

  /// Mensaje claro para un error del canal.
  static String error(Object e) {
    if (e is PlatformException) {
      if (e.code == 'cancelado') return 'Cancelado';
      return e.message ?? e.code;
    }
    return '$e';
  }
}
