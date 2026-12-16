// Basado en lib/services/brilliant_script_upload.dart y device_scripts_section.dart de la app Noa
// (https://github.com/brilliantlabsAR/noa-app), Copyright Brilliant Labs Ltd., Apache License 2.0.
// Cambios: unido en una sola clase, nombres en espanol y sin el registro de Noa.
import 'dart:async';
import 'dart:convert';

import 'package:brilliant_ble/brilliant_device.dart';

/// Sube scripts Lua a Halo en trozos que caben en una escritura de Android (max. 512 bytes),
/// sin partir una secuencia de escape. El cargador del SDK no respeta ese limite.
class SubirScripts {
  static const int _maxAndroid = 512;
  static const int _sobrecarga = 22;

  /// Detiene la app Lua (hasta 3 Ctrl+C) hasta que el REPL responda a print(1).
  static Future<void> entrarAlRepl(BrilliantDevice d) async {
    for (var intento = 1; intento <= 3; intento++) {
      await d.sendBreakSignal();
      await d.drainPrintChannel();
      try {
        final r = await d.sendString('print(1)',
            awaitResponse: true, log: false, timeout: const Duration(milliseconds: 400));
        if (r?.trim() == '1') return;
      } catch (_) {}
    }
    throw Exception('la app de los lentes no se detuvo despues de 3 intentos');
  }

  /// Desarma el microfono que despierta por voz y borra los archivos viejos (como Noa).
  static Future<void> limpiar(BrilliantDevice d) async {
    try {
      await d.sendString('pcall(function() frame.microphone.aad_callback(nil) end)',
          awaitResponse: false, log: false);
      await Future.delayed(const Duration(milliseconds: 150));
    } catch (_) {}
    final r = await d.sendString('frame.file.remove_all();print(2)', awaitResponse: true, log: false);
    if (r != '2') throw Exception('no se pudieron borrar los archivos viejos: $r');
  }

  static Future<void> subir(BrilliantDevice d, String nombre, String contenido) async {
    final limite = (d.maxStringLength ?? _maxAndroid).clamp(1, _maxAndroid);
    final trozoMax = (limite - _sobrecarga - 1).clamp(1, _maxAndroid);
    final texto = contenido
        .replaceAll('\\', '\\\\')
        .replaceAll('\r\n', '\\n')
        .replaceAll('\n', '\\n')
        .replaceAll("'", "\\'")
        .replaceAll('"', '\\"');
    var r = await d.sendString('f=frame.file.open("$nombre", "w");print(2)', awaitResponse: true, log: false);
    if (r != '2') throw Exception('no se pudo abrir $nombre: $r');
    var i = 0;
    while (i < texto.length) {
      var n = trozoMax;
      if (i + n > texto.length) n = texto.length - i;
      String comando;
      while (true) {
        while (n > 0 && texto[i + n - 1] == '\\') {
          n--;
        }
        if (n <= 0) throw Exception('no se pudo partir $nombre en la posicion $i');
        comando = "f:write('${texto.substring(i, i + n)}');print(2)";
        if (comando.length <= limite && utf8.encode(comando).length <= limite) break;
        n--;
      }
      r = await d.sendString(comando, awaitResponse: true, log: false);
      if (r != '2') throw Exception('error escribiendo $nombre: $r');
      i += n;
    }
    r = await d.sendString('f:close();print(2)', awaitResponse: true, log: false);
    if (r != '2') throw Exception('no se pudo cerrar $nombre: $r');
  }
}
