import 'package:flutter/foundation.dart';

/// Los numeritos de las pestañas. Los avisos de la PC ya no salen abajo tapando la pantalla: cada uno suma en la
/// pestaña que le toca (Asistente, Memoria o Ajustes) y se ve al entrar ahí.
class Insignias extends ChangeNotifier {
  int asistente = 0;
  int memoria = 0;
  int ajustes = 0;

  /// Cambios de tu memoria desde la última vez que entraste a Memoria (de su registro en la PC).
  double memDesde = 0;
  int memNuevos = 0, memActualizados = 0, memBorrados = 0;
  int get memCambios => memNuevos + memActualizados + memBorrados;

  /// Avisos que van a cada pestaña (se ven arriba de Memoria y de Ajustes hasta que los quites).
  final List<Map<String, dynamic>> deMemoria = [];
  final List<Map<String, dynamic>> deAjustes = [];

  /// WhatsApp y Discord de la PC: {clave: {nombre, estado, caducado}}. Si un acceso caducó, suma en Ajustes.
  Map<String, dynamic> sesiones = {};
  List<String> get caducadas => [
        for (final e in sesiones.entries)
          if ((e.value as Map)['caducado'] == true) e.key,
      ];
  String nombreDe(String clave) => '${(sesiones[clave] as Map?)?['nombre'] ?? clave}';

  void ponerSesiones(Map<String, dynamic> s) {
    sesiones = s;
    notifyListeners();
  }

  /// A qué pestaña va un aviso, por su título. 0 Asistente, 1 Memoria, 2 Ajustes.
  static int pestanaDe(String titulo) {
    if (RegExp(r'memoria|recuerdo|🧩|ficha', caseSensitive: false).hasMatch(titulo)) return 1;
    if (RegExp(
            r'entrenamiento|entren[eé]|tu voz|whisper|frases que salen mal|copia de seguridad|actualizaci[oó]n|'
            r'versi[oó]n nueva|nueva versi[oó]n|mantenimiento|modelo grande|necesito un paso tuyo|🛠️|configuraci|'
            r'acceso caduc',
            caseSensitive: false)
        .hasMatch(titulo)) {
      return 2;
    }
    return 0;
  }

  /// Un aviso nuevo de la PC. [visible] es la pestaña que tienes abierta: si ya estás ahí, no suma.
  void aviso(Map<String, dynamic> d, int visible) {
    final titulo = d['titulo'] as String? ?? '';
    // "el acceso caducó" ya lo muestra el aviso de WhatsApp/Discord en Ajustes (con su boton): no se repite
    if (RegExp(r'acceso caduc', caseSensitive: false).hasMatch(titulo)) return;
    final p = pestanaDe(titulo);
    final item = {...d, 'llego': DateTime.now().millisecondsSinceEpoch};
    if (p == 1) {
      deMemoria.insert(0, item);
      if (deMemoria.length > 20) deMemoria.removeLast();
    } else if (p == 2) {
      deAjustes.insert(0, item);
      if (deAjustes.length > 20) deAjustes.removeLast();
    }
    if (p != visible) {
      if (p == 0) asistente++;
      if (p == 1) memoria++;
      if (p == 2) ajustes++;
    }
    notifyListeners();
  }

  void cambiosDeMemoria(double desde, int nuevos, int actualizados, int borrados, int visible) {
    final antes = memCambios;
    memDesde = desde;
    memNuevos = nuevos;
    memActualizados = actualizados;
    memBorrados = borrados;
    if (visible != 1 && memCambios > antes) memoria += memCambios - antes;
    notifyListeners();
  }

  /// Entraste a una pestaña: su numerito se borra (lo de arriba de la pantalla sigue hasta que lo quites).
  void visto(int pestana) {
    if (pestana == 0 && asistente > 0) asistente = 0;
    if (pestana == 1 && memoria > 0) memoria = 0;
    if (pestana == 2 && ajustes > 0) ajustes = 0;
    notifyListeners();
  }

  void quitar(List<Map<String, dynamic>> lista, [Map<String, dynamic>? uno]) {
    if (uno == null) {
      lista.clear();
    } else {
      lista.remove(uno);
    }
    notifyListeners();
  }

  void quitarCambiosDeMemoria() {
    memNuevos = memActualizados = memBorrados = 0;
    notifyListeners();
  }
}
