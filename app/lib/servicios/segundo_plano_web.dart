import 'package:flutter/widgets.dart';

class SegundoPlano {
  static bool get enLlamada => false;
  static bool get activo => true;
  static void preparar() {}
  static Future<void> iniciar() async {}
  static Future<void> detener() async {}
  static Future<void> iniciarLlamada() async {}
  static Future<void> terminarLlamada({required bool seguir}) async {}
  static Future<String> iniciarEmulador() async => '';
  static Future<void> terminarEmulador({required bool seguir}) async {}
  static Future<void> avisar(String titulo, String texto) async {}
  static Widget envolver(Widget hijo) => hijo;
}
