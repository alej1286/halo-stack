import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Lo que la PC le pide al celular: mensajes (SMS, WhatsApp), llamadas, Waze o Maps.
/// El trabajo de verdad lo hace el codigo nativo de Android (canal "halo/telefono").
/// En la version web no hace nada.
class TelefonoNativo {
  static const _canal = MethodChannel('halo/telefono');
  final _notificaciones = StreamController<Map<String, dynamic>>.broadcast();

  TelefonoNativo() {
    if (kIsWeb) return;
    _canal.setMethodCallHandler((llamada) async {
      if (llamada.method == 'notificacion' && llamada.arguments is Map) {
        _notificaciones.add(Map<String, dynamic>.from(llamada.arguments as Map));
      }
      return null;
    });
  }

  bool get disponible => !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  /// Mensajes de WhatsApp o SMS que acaban de llegar.
  Stream<Map<String, dynamic>> get notificaciones => _notificaciones.stream;

  Future<List<String>> capacidades() async {
    if (!disponible) return const [];
    try {
      final r = await _canal.invokeMethod<List<dynamic>>('capacidades');
      // 'web': el navegador del celular que Halo maneja cuando una pagina bloquea el de la PC
      return [...(r ?? const []).map((e) => e.toString()), 'web'];
    } catch (_) {
      return const [];
    }
  }

  /// Ejecuta lo que pidio la PC. Nunca lanza: siempre devuelve {ok, detalle?...}.
  Future<Map<String, dynamic>> ejecutar(String tipo, Map<String, dynamic> datos) async {
    if (!disponible) return {'ok': false, 'detalle': 'Solo funciona en el celular'};
    try {
      final r = await _canal.invokeMethod<Map<dynamic, dynamic>>(tipo, datos).timeout(const Duration(seconds: 10));
      return Map<String, dynamic>.from(r ?? {'ok': false, 'detalle': 'sin respuesta'});
    } on PlatformException catch (e) {
      return {'ok': false, 'detalle': e.message ?? e.code};
    } on MissingPluginException {
      return {'ok': false, 'detalle': 'Esta version de la app no sabe hacer "$tipo"'};
    } catch (e) {
      return {'ok': false, 'detalle': '$e'};
    }
  }

  /// Mensajes que llegaron mientras la app no estaba conectada (se mandan al reconectar).
  Future<List<Map<String, dynamic>>> pendientes() async {
    if (!disponible) return const [];
    try {
      final r = await _canal.invokeMethod<List<dynamic>>('pendientes');
      return (r ?? const []).whereType<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
    } catch (_) {
      return const [];
    }
  }

  /// {notificaciones: bool, superponer: bool}
  Future<Map<String, bool>> permisosEspeciales() async {
    if (!disponible) return const {};
    try {
      final r = await _canal.invokeMethod<Map<dynamic, dynamic>>('permisosEspeciales');
      return (r ?? {}).map((k, v) => MapEntry(k.toString(), v == true));
    } catch (_) {
      return const {};
    }
  }

  /// Aviso de Halo como notificacion propia (con sonido).
  /// reemplaza: la notificacion de WhatsApp (nota de voz) que esta sustituye. silencioso: no suena (resumen).
  Future<bool> notificar(String titulo, String texto, {String? audio, String? reemplaza, bool silencioso = false}) async {
    if (!disponible) return false;
    try {
      await _canal.invokeMethod('notificar', {
        'titulo': titulo, 'texto': texto, if (audio != null) 'audio': audio,
        if (reemplaza != null) 'reemplaza': reemplaza, 'silencioso': silencioso,
      });
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<void> abrirAjuste(String cual) async {
    if (!disponible) return;
    try {
      await _canal.invokeMethod('abrirAjuste', {'cual': cual});
    } catch (_) {}
  }
}
