import 'package:flutter/material.dart';

import '../main.dart';

/// En la web no hay navegador dentro de Halo: la consulta asistida se hace desde el celular.
Future<String?> abrirConsultaAsistida(BuildContext context, Servicios s, List<String> recetas) async {
  ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
      content: Text('Esta consulta se hace desde la app del celular (ahí Halo la llena y tú haces la verificación).')));
  return null;
}
