import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:halo_stack/servicios/ajustes.dart';
import 'package:halo_stack/servicios/conexion.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Una PC de mentira: abre el WebSocket y hace lo que diga la prueba con cada conexion.
class _Pc {
  final HttpServer servidor;
  int conexiones = 0;
  final mensajes = <Map<String, dynamic>>[];
  _Pc(this.servidor, void Function(WebSocket, int) alAbrir) {
    servidor.listen((r) async {
      final ws = await WebSocketTransformer.upgrade(r);
      ws.listen((m) {
        if (m is String) mensajes.add(jsonDecode(m) as Map<String, dynamic>);
      }, onError: (Object _) {});
      alAbrir(ws, ++conexiones);
    });
  }

  static Future<_Pc> abrir(void Function(WebSocket, int) alAbrir) async =>
      _Pc(await HttpServer.bind(InternetAddress.loopbackIPv4, 0), alAbrir);
}

const _hola = '{"t":"hola","proveedores":{},"principal":""}';

Future<Conexion> _conectar(_Pc pc) async {
  SharedPreferences.setMockInitialValues({'servidor': 'http://127.0.0.1:${pc.servidor.port}', 'token': 'x'});
  final ajustes = Ajustes();
  await ajustes.cargar();
  return Conexion(ajustes);
}

Future<void> _hasta(bool Function() listo) async {
  for (var i = 0; i < 100 && !listo(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 50));
  }
  expect(listo(), isTrue);
}

void main() {
  test('si la PC abre pero no saluda, se vuelve a intentar', () async {
    final pc = await _Pc.abrir((ws, n) {
      if (n > 1) ws.add(_hola);
    });
    final c = await _conectar(pc);
    c.esperaSaludo = const Duration(milliseconds: 200);
    c.iniciar();
    await _hasta(() => c.estado == EstadoConexion.conectado);
    expect(pc.conexiones, 2);
    await pc.servidor.close(force: true);
  });

  test('si nadie recibe lo que dijiste, se reconecta y la PC dice que no le llego', () async {
    late _Pc pc;
    pc = await _Pc.abrir((ws, n) {
      ws.add(_hola);
      if (n == 2) {
        unawaited(_hasta(() => pc.mensajes.any((m) => m['t'] == 'retomar'))
            .then((_) => ws.add('{"t":"error","id":"${pc.mensajes.last['id']}","perdida":true,"mensaje":"x"}')));
      }
    });
    final c = await _conectar(pc);
    c.esperaRecibido = const Duration(milliseconds: 200);
    c.iniciar();
    await _hasta(() => c.estado == EstadoConexion.conectado);
    final (id, eventos) = c.audioInicio(origen: 'llamada');
    c.audio(Uint8List(320));
    c.audioFin(id);
    final ev = await eventos.toList().timeout(const Duration(seconds: 5));
    expect(ev.single.tipo, 'error');
    expect(ev.single.datos['perdida'], isTrue);
    expect(pc.conexiones, 2);
    await pc.servidor.close(force: true);
  });

  test('si se corta a media respuesta, sigue donde iba y no pide repetir', () async {
    late String id;
    final pc = await _Pc.abrir((ws, n) {
      ws.add(_hola);
      if (n == 1) {
        Timer(const Duration(milliseconds: 300), () {
          ws.add('{"t":"recibido","id":"$id"}');
          ws.add('{"t":"delta","id":"$id","texto":"Hola, "}');
          Timer(const Duration(milliseconds: 100), ws.close);
        });
      } else {
        Timer(const Duration(milliseconds: 300), () => ws.add('{"t":"fin","id":"$id","texto":"Hola, ya."}'));
      }
    });
    final c = await _conectar(pc);
    c.iniciar();
    final (i, eventos) = c.preguntar('hola');
    id = i;
    final ev = await eventos.toList().timeout(const Duration(seconds: 6));
    expect(ev.map((e) => e.tipo), ['recibido', 'delta', 'fin']);
    final pedido = pc.mensajes.singleWhere((m) => m['t'] == 'retomar');
    expect(pedido['id'], id);
    expect(pedido['desde'], 1);
    expect(pc.mensajes.where((m) => m['t'] == 'pregunta').length, 1);
    await pc.servidor.close(force: true);
  });

  test('una voz larga tiene mas tiempo para subir', () async {
    final pc = await _Pc.abrir((ws, n) => ws.add(_hola));
    final c = await _conectar(pc);
    c.esperaRecibido = const Duration(milliseconds: 100);
    c.iniciar();
    await _hasta(() => c.estado == EstadoConexion.conectado);
    final (id, _) = c.audioInicio(repetir: 'mismo-id');
    expect(id, 'mismo-id');
    c.audio(Uint8List(20000)); // un segundo mas
    c.audioFin(id);
    await Future<void>.delayed(const Duration(milliseconds: 600));
    expect(pc.conexiones, 1);
    await _hasta(() => pc.conexiones == 2);
    await pc.servidor.close(force: true);
  });

  test('parar una pregunta que nunca llego termina la respuesta', () async {
    final pc = await _Pc.abrir((ws, n) {}); // nunca saluda: la pregunta queda esperando
    final c = await _conectar(pc);
    c.iniciar();
    final (id, eventos) = c.preguntar('hola');
    c.cancelar(id);
    final ev = await eventos.toList().timeout(const Duration(seconds: 5));
    expect(ev.single.tipo, 'cancelado');
    await pc.servidor.close(force: true);
  });
}
