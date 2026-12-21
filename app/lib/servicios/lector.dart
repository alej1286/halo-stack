import 'dart:async';

import 'auricular.dart';
import 'ajustes.dart';
import 'conexion.dart';
import 'segundo_plano.dart';
import 'telefono.dart';
import 'voz.dart';

/// Te lee en voz alta, aunque el telefono este bloqueado (con el servicio de Halo activo):
/// - los avisos de Halo (correos importantes, buenos dias, resumen de grupos), y
/// - si lo eliges, los mensajes nuevos de WhatsApp y SMS de personas (los grupos van en el resumen).
/// Opcion: solo cuando hay audifonos o Bluetooth conectados, para que nadie mas lo oiga.
class Lector {
  final Ajustes ajustes;
  final Voz voz;
  final List<StreamSubscription> _subs = [];
  final Map<String, DateTime> _leidos = {};

  Lector(this.ajustes, this.voz, Conexion conexion, TelefonoNativo telefono) {
    _subs.add(conexion.avisos.listen((d) => _aviso(d)));
    _subs.add(telefono.notificaciones.listen((n) => _mensaje(n)));
  }

  bool get activo => ajustes.leerEnVoz != 'no';

  Future<void> _aviso(Map<String, dynamic> d) async {
    if (!activo) return;
    if (d['silencioso'] == true) return; // el resumen de lo que no urge no se lee en voz alta
    final titulo = limpiarTitulo(d['titulo'] as String? ?? 'Aviso');
    final texto = limpiarAviso(d['texto'] as String? ?? '');
    if (texto.isEmpty) return;
    await _decir('$titulo. $texto');
  }

  Future<void> _mensaje(Map<String, dynamic> n) async {
    if (ajustes.leerEnVoz != 'todo') return;
    final chat = (n['chat'] ?? '').toString();
    final de = (n['de'] ?? chat).toString();
    final texto = (n['texto'] ?? '').toString().trim();
    if (texto.isEmpty || chat.isEmpty) return;
    if (de != chat) return; // grupo: va en el resumen de grupos, no uno por uno
    final app = n['app'] == 'sms' ? 'Mensaje' : (n['app'] == 'discord' ? 'Discord' : 'WhatsApp');
    await _decir('$app de $de: ${texto.length > 600 ? '${texto.substring(0, 600)}…' : texto}');
  }

  Future<void> _decir(String texto) async {
    // lo mismo dos veces en poco tiempo (Android repite notificaciones): una sola vez
    final ahora = DateTime.now();
    _leidos.removeWhere((_, t) => ahora.difference(t).inMinutes > 5);
    if (_leidos.containsKey(texto)) return;
    _leidos[texto] = ahora;
    if (SegundoPlano.enLlamada) return; // en una llamada con Halo no se interrumpe
    if (ajustes.leerSoloAudifonos && !await Auricular.audifonos()) return;
    await voz.terminado(); // si ya esta leyendo algo, despues
    voz.alimentar('$texto\n');
    voz.terminarFrases();
  }

  /// "🔔 2 correos importantes" -> "2 correos importantes"
  static String limpiarTitulo(String t) =>
      t.replaceAll(RegExp(r'[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]', unicode: true), '').trim();

  /// Quita lo que no se dice en voz alta: "(Relacionado con: ...)", enlaces, markdown.
  static String limpiarAviso(String t) => t
      .split('\n')
      .where((l) => !l.trim().startsWith('(Relacionado con'))
      .join('\n')
      .replaceAll(RegExp(r'https?://\S+'), 'un enlace')
      .trim();

  void cerrar() {
    for (final s in _subs) {
      s.cancel();
    }
  }
}
