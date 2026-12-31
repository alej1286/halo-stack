import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// En la web no hay navegador dentro de Halo: la consulta asistida se hace desde el celular.
Future<String?> abrirConsultaAsistida(BuildContext context, Servicios s, List<String> recetas) async {
  ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
      content: Text('Esta consulta se hace desde la app del celular (ahí Halo la llena y tú haces la verificación).')));
  return null;
}

Future<(String?, String?)> consultaEnFondo(Servicios s, List<String> recetas) async =>
    (null, 'la consulta en vivo se hace desde la app del celular');

Future<void> revisionAutomatica(Servicios s) async {}
