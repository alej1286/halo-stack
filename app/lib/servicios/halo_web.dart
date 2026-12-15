import 'package:flutter/foundation.dart';

import 'ajustes.dart';
import 'conexion.dart';
import 'voz.dart';

enum EstadoHalo { desconectado, buscando, conectando, listo, foto, escuchando, pensando, error }

/// Version web: los lentes se conectan por Bluetooth desde el telefono.
class Halo extends ChangeNotifier {
  final Ajustes ajustes;
  final Conexion conexion;
  final Voz voz;
  Halo(this.ajustes, this.conexion, this.voz);

  EstadoHalo estado = EstadoHalo.desconectado;
  String? mensaje = 'Los lentes se conectan desde el telefono.';
  String ultimaPregunta = '';
  String ultimaRespuesta = '';

  bool get conectado => false;

  Future<void> conectar() async {}
  Future<void> desconectar() async {}
  Future<void> mostrar(String texto) async {}
  Future<void> limpiar() async {}
}
