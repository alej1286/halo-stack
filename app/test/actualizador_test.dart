import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:halo_stack/servicios/actualizador.dart';
import 'package:halo_stack/servicios/ajustes.dart';
import 'package:halo_stack/servicios/conexion.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const canal = MethodChannel('halo/actualizar');

  /// Lo que Android le pregunta a la app justo antes de instalar.
  Future<bool> pregunta() async {
    const codec = StandardMethodCodec();
    final r = await binding.defaultBinaryMessenger
        .handlePlatformMessage(canal.name, codec.encodeMethodCall(const MethodCall('puedeInstalar')), (_) {});
    return codec.decodeEnvelope(r!) as bool;
  }

  test('una version nueva espera a que termine la llamada', () async {
    SharedPreferences.setMockInitialValues({'servidor': 'http://127.0.0.1:1', 'token': 'x'});
    final ajustes = Ajustes();
    await ajustes.cargar();
    final a = Actualizador()..pausa = const Duration(milliseconds: 50);
    var intentos = 0;
    binding.defaultBinaryMessenger.setMockMethodCallHandler(canal, (c) async {
      intentos++;
      if (!await pregunta()) throw PlatformException(code: 'en_uso');
      return true;
    });

    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    a.enLlamada = true; // la llamada empezo mientras se descargaba
    await a.instalar(Conexion(ajustes));
    expect(intentos, 1);
    expect(a.mensaje, contains('cuando termines'));
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(intentos, 1);

    a.enLlamada = false;
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(intentos, 2);
    expect(a.mensaje, contains('Instalando'));
    debugDefaultTargetPlatformOverride = null;
  });
}
