import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:web_socket_channel/web_socket_channel.dart';

import 'ajustes.dart';

enum EstadoConexion { sinConfigurar, conectando, conectado, desconectado }

/// Un evento del servidor para una pregunta: delta, transcripcion, fin, error.
class Evento {
  final String tipo;
  final Map<String, dynamic> datos;
  Evento(this.tipo, this.datos);
  String get texto => (datos['texto'] ?? datos['mensaje'] ?? '') as String;
}

/// Conexion permanente con el cerebro (la PC) por WebSocket, con reconexion
/// automatica. Funciona desde cualquier lugar gracias a Tailscale.
class Conexion extends ChangeNotifier {
  final Ajustes ajustes;
  Conexion(this.ajustes);

  WebSocketChannel? _canal;
  StreamSubscription? _sub;
  Timer? _reintento;
  Timer? _latido;
  Timer? _plazoSaludo;
  /// Cuanto se espera el saludo de la PC al abrir y la señal de que recibio lo que dijiste (las pruebas lo acortan).
  @visibleForTesting
  Duration esperaSaludo = const Duration(seconds: 10);
  @visibleForTesting
  Duration esperaRecibido = const Duration(seconds: 12);
  DateTime _ultimoTic = DateTime.now();
  int _intentos = 0;
  int _contador = 0;
  EstadoConexion estado = EstadoConexion.sinConfigurar;
  String? error;
  Map<String, dynamic> proveedores = {};
  String principal = '';
  /// La PC tiene la voz natural (Kokoro) lista.
  bool vozPc = false;
  final Set<String> _conVoz = {}; // pedidos con voz: terminan con audio_fin
  final _sync = StreamController<String>.broadcast();
  final _avisos = StreamController<Map<String, dynamic>>.broadcast();
  final _acciones = StreamController<Map<String, dynamic>>.broadcast();

  /// Lo que la PC le pide al celular: {t:accion, id, tipo, ...} (SMS, WhatsApp, llamar, Waze...).
  Stream<Map<String, dynamic>> get acciones => _acciones.stream;

  /// Ordenes de la pagina del emulador en la PC (lentes virtuales): tocar el boton, cambiar el modo.
  final _emu = StreamController<Map<String, dynamic>>.broadcast();
  Stream<Map<String, dynamic>> get emulador => _emu.stream;

  /// Camara, microfono y pantalla de los lentes virtuales hacia la PC. false si no hay conexion.
  bool enviarEmulador(Map<String, dynamic> d) => _enviar(d);

  /// Manda un mensaje suelto a la PC (resultado de una accion, notificaciones...).
  bool mandar(Map<String, dynamic> d) => _enviar(d);

  /// Avisos que la PC manda sola (correo importante, buenos dias...): {titulo, texto}.
  Stream<Map<String, dynamic>> get avisos => _avisos.stream;

  /// Avisos de la PC cuando algo cambia en otro dispositivo: 'chat', 'memoria' o 'config'.
  Stream<String> get sincronizar => _sync.stream;
  final Map<String, StreamController<Evento>> _pendientes = {};
  // Preguntas enviadas que todavia no recibieron nada: si la conexion estaba muerta (cambio de red,
  // celular dormido) se vuelven a mandar solas al reconectar, en vez de esperar para siempre.
  final Map<String, Map<String, dynamic>> _sinRespuesta = {};
  final Map<String, int> _reenvios = {};
  // Las que la PC ya tiene (o a las que se les mando toda la voz): si se corta, al volver se pide seguir desde donde iban.
  final Set<String> _enLaPc = {};
  final Map<String, int> _eventos = {}; // cuantos eventos llegaron de cada una
  final Set<String> _porCancelar = {}; // lo que paraste: se le repite a la PC en la proxima conexion
  final Map<String, Timer> _vigias = {};
  DateTime _ultimoRecibido = DateTime.now();

  List<MapEntry<String, dynamic>> get proveedoresListos =>
      proveedores.entries.where((e) => (e.value as Map)['listo'] == true).toList();

  Uri _http(String ruta, [Map<String, String>? q]) =>
      Uri.parse('${ajustes.servidor}$ruta').replace(queryParameters: q);

  Map<String, String> get _cabeceras =>
      {'Authorization': 'Bearer ${ajustes.token}', 'Content-Type': 'application/json'};

  void iniciar() {
    if (!ajustes.configurado) {
      estado = EstadoConexion.sinConfigurar;
      notifyListeners();
      return;
    }
    _conectar();
  }

  Future<void> reiniciar() async {
    _intentos = 0;
    await _cerrar();
    iniciar();
  }

  String _motivo = '';

  int _turno = 0; // cada intento de conexion tiene su numero: uno viejo que contesta tarde se cierra

  Future<void> _conectar() async {
    _reintento?.cancel();
    final turno = ++_turno;
    estado = EstadoConexion.conectando;
    notifyListeners();
    final base = Uri.parse(ajustes.servidor);
    final uri = base.replace(
        scheme: base.scheme == 'https' ? 'wss' : 'ws',
        path: '/ws',
        // por que se reconecto (la PC lo anota): para encontrar cortes de conexion
        queryParameters: {'token': ajustes.token, if (_motivo.isNotEmpty) 'motivo': _motivo});
    _motivo = '';
    WebSocketChannel? intento;
    try {
      final canal = intento = WebSocketChannel.connect(uri);
      await canal.ready.timeout(const Duration(seconds: 8));
      if (turno != _turno) {
        unawaited(canal.sink.close());
        return;
      }
      _canal = canal;
      _sub = canal.stream.listen(_recibir, onDone: () {
        _motivo = 'cerrada${canal.closeCode != null ? ' ${canal.closeCode}' : ''}';
        _caido();
      }, onError: (e) {
        _motivo = 'error ${e.toString().split('\n').first}';
        _caido();
      }, cancelOnError: true);
      // abrio pero la red se fue antes del saludo: sin este plazo se quedaba en "Conectando" para siempre
      _plazoSaludo?.cancel();
      _plazoSaludo = Timer(esperaSaludo, () {
        if (turno != _turno || estado != EstadoConexion.conectando) return;
        _motivo = 'sin saludo';
        _caido();
      });
      error = null;
      _ultimoRecibido = DateTime.now();
      _latido?.cancel();
      _ultimoTic = DateTime.now();
      _latido = Timer.periodic(const Duration(seconds: 10), (_) {
        final ahora = DateTime.now();
        // Si este tic llega tarde, la app estaba dormida (Android en reposo, o una pestana del navegador en
        // segundo plano que solo deja correr el reloj una vez por minuto): el silencio no fue culpa de la PC.
        // Se pregunta de nuevo y se le dan 15 s para contestar antes de darla por muerta.
        final dormida = ahora.difference(_ultimoTic) > const Duration(seconds: 20);
        _ultimoTic = ahora;
        if (dormida) {
          if (ahora.difference(_ultimoRecibido) > const Duration(seconds: 30)) {
            _ultimoRecibido = ahora.subtract(const Duration(seconds: 30));
          }
          _enviar({'t': 'ping', 'id': 'latido'});
          return;
        }
        // 45 s sin nada (ni el latido): la conexion esta muerta. Con menos, un salto de Tailscale en el
        // celular cortaba la conexion a cada rato sin necesidad
        if (ahora.difference(_ultimoRecibido) > const Duration(seconds: 45)) {
          _forzarReconexion('latido'); // la PC no contesta ni el latido: conexion muerta
          return;
        }
        _enviar({'t': 'ping', 'id': 'latido'});
      });
    } catch (e) {
      // la PC tardo (al arrancar puede trabarse unos segundos): sin cerrarla, esa conexion quedaba abierta y
      // sin uso, y se juntaban varias del mismo celular
      final viejo = intento;
      if (viejo != null) {
        unawaited(viejo.ready.then((_) => viejo.sink.close()).then<void>((_) {}, onError: (_) {}));
      }
      if (turno != _turno) return;
      error = 'No llego a la PC: ${e.toString().split('\n').first}';
      _caido();
    }
  }

  void _caido() {
    _latido?.cancel();
    _plazoSaludo?.cancel();
    final viejo = _sub;
    _sub = null;
    unawaited(viejo?.cancel());
    unawaited(_canal?.sink.close());
    _canal = null;
    if (estado == EstadoConexion.sinConfigurar) return;
    final estaba = estado == EstadoConexion.conectado;
    estado = EstadoConexion.desconectado;
    // lo que no habia llegado se reenvia al volver y lo que ya tenia la PC sigue donde iba; lo demas se corta con un aviso
    for (final id in _pendientes.keys.toList()) {
      if (_sinRespuesta.containsKey(id)) continue;
      if (_enLaPc.contains(id)) {
        if (estaba) _vigilarPedido(id, espera: const Duration(seconds: 45)); // la PC la sigue 60 s sin nadie conectado
        continue;
      }
      _falla(id, 'Se perdio la conexion con la PC. Vuelve a preguntar.');
    }
    notifyListeners();
    // reintento con espera creciente: 1, 2, 4 ... hasta 15 s (con preguntas esperando: enseguida)
    final espera = _sinRespuesta.isNotEmpty || _enLaPc.isNotEmpty ? 1 : min(15, pow(2, _intentos).toInt());
    _intentos++;
    _reintento?.cancel(); // uno solo: dos en fila abrian conexiones en paralelo
    _reintento = Timer(Duration(seconds: espera), _conectar);
  }

  void _forzarReconexion([String motivo = '']) {
    if (motivo.isNotEmpty) _motivo = motivo;
    if (estado == EstadoConexion.sinConfigurar || estado == EstadoConexion.conectando) return;
    _intentos = 0;
    _caido();
  }

  /// Al volver a la app (o al despertar el celular): comprueba en 3 s que la PC contesta; si no, reconecta.
  Future<void> comprobar() async {
    if (estado != EstadoConexion.conectado) {
      if (estado == EstadoConexion.desconectado) {
        _intentos = 0;
        _reintento?.cancel();
        unawaited(_conectar());
      }
      return;
    }
    // dos intentos de 4 s: por Tailscale en el celular a veces el primero tarda
    for (var i = 0; i < 2; i++) {
      final antes = _ultimoRecibido;
      _enviar({'t': 'ping', 'id': 'latido'});
      await Future.delayed(const Duration(seconds: 4));
      if (_ultimoRecibido != antes || estado != EstadoConexion.conectado) return;
    }
    _forzarReconexion('al volver a la app');
  }

  /// Cada pregunta tiene un vigia: si en 12 s no llega nada, la conexion se da por muerta y se reenvia
  /// (hasta 2 veces); si ya respondia y se queda 90 s callada, se avisa en vez de esperar para siempre.
  void _vigilarPedido(String id, {Duration espera = const Duration(seconds: 12)}) {
    _vigias[id]?.cancel();
    _vigias[id] = Timer(espera, () {
      if (!_pendientes.containsKey(id)) return;
      if (_sinRespuesta.containsKey(id)) {
        final n = (_reenvios[id] ?? 0) + 1;
        _reenvios[id] = n;
        if (n > 2) {
          _falla(id, 'No pude llegar a tu PC. Revisa que Tailscale este encendido en el celular.');
          return;
        }
        _forzarReconexion('pregunta sin respuesta');
        _vigilarPedido(id, espera: const Duration(seconds: 15));
      } else {
        _falla(
            id,
            estado == EstadoConexion.conectado
                ? 'Tu PC dejo de responder. Vuelve a preguntar.'
                : 'Se corto la conexion con tu PC. Si pediste hacer algo, revisa si ya quedo hecho antes de repetirlo.');
      }
    });
  }

  Future<void> _cerrar() async {
    _turno++;
    _reintento?.cancel();
    _latido?.cancel();
    _plazoSaludo?.cancel();
    await _sub?.cancel();
    await _canal?.sink.close();
    _canal = null;
  }

  void _recibir(dynamic msg) {
    _ultimoRecibido = DateTime.now();
    if (msg is! String) return;
    final d = jsonDecode(msg) as Map<String, dynamic>;
    final t = d['t'] as String? ?? '';
    if (t == 'hola') {
      _plazoSaludo?.cancel();
      _intentos = 0;
      proveedores = Map<String, dynamic>.from(d['proveedores'] ?? {});
      principal = d['principal'] as String? ?? '';
      vozPc = d['voz_pc'] == true;
      estado = EstadoConexion.conectado;
      notifyListeners();
      for (final paquete in _sinRespuesta.values.toList()) {
        _canal?.sink.add(jsonEncode(paquete));
      }
      for (final id in _porCancelar) {
        _enviar({'t': 'cancelar', 'id': id});
      }
      _porCancelar.clear();
      for (final id in _enLaPc) {
        if (!_sinRespuesta.containsKey(id)) _enviar({'t': 'retomar', 'id': id, 'desde': _eventos[id] ?? 0});
      }
      return;
    }
    if (t == 'aviso') {
      _avisos.add(d);
      return;
    }
    if (t == 'accion') {
      _acciones.add(d);
      return;
    }
    if (t == 'emu_boton' || t == 'emu_modo' || t == 'emu_oir' || t == 'emu_detener' ||
        t == 'emu_foto' || t == 'emu_aviso') {
      _emu.add(d);
      return;
    }
    if (t == 'sync') {
      final que = d['que'] as String? ?? '';
      // los avisos de la PC (correo importante, citas, notas de voz) llegan como sync "aviso": antes solo se
      // anotaban y nunca salia la notificacion en el telefono (ni en el reloj)
      if (que == 'aviso' && (d['titulo'] != null || d['texto'] != null)) _avisos.add(d);
      if (que == 'config' && d['proveedores'] != null) actualizarProveedores(d);
      _sync.add(que);
      return;
    }
    final id = d['id']?.toString() ?? '';
    final c = _pendientes[id];
    if (c == null) return;
    if (_sinRespuesta.remove(id) != null) _reenvios.remove(id);
    if (t == 'recibido') {
      _enLaPc.add(id);
    } else if (t != 'pensando') {
      _eventos[id] = (_eventos[id] ?? 0) + 1;
    }
    // llego algo: mientras siga respondiendo, el vigia espera hasta 90 s entre eventos
    _vigilarPedido(id, espera: const Duration(seconds: 90));
    c.add(Evento(t, d));
    final cierra = t == 'error' || t == 'cancelado' || t == 'audio_fin' || (t == 'fin' && !_conVoz.contains(id));
    if (cierra) {
      c.close();
      _pendientes.remove(id);
      _conVoz.remove(id);
      _olvidar(id);
      _vigias.remove(id)?.cancel();
    }
  }

  void _olvidar(String id) {
    _enLaPc.remove(id);
    _eventos.remove(id);
  }

  bool _enviar(Map<String, dynamic> d) {
    final canal = _canal;
    if (canal == null || estado != EstadoConexion.conectado) return false;
    canal.sink.add(jsonEncode(d));
    return true;
  }

  String _nuevoId() => '${DateTime.now().millisecondsSinceEpoch}-${_contador++}';

  Stream<Evento> _abrir(String id) {
    final c = StreamController<Evento>();
    _olvidar(id);
    _pendientes[id] = c;
    return c.stream;
  }

  /// Pregunta por texto (con foto opcional). Devuelve los eventos en streaming.
  (String, Stream<Evento>) preguntar(String texto,
      {Uint8List? foto,
      String origen = 'telefono',
      String? proveedor,
      bool voz = false,
      List<(String, Uint8List)>? archivos,
      List<String>? subidos}) {
    final id = _nuevoId();
    final s = _abrir(id);
    if (voz) _conVoz.add(id);
    final paquete = {
      't': 'pregunta',
      'id': id,
      'texto': texto,
      'origen': origen,
      if (voz) 'voz': true,
      if (proveedor != null && proveedor.isNotEmpty) 'proveedor': proveedor,
      if (foto != null) 'foto': base64Encode(foto),
      if (archivos != null && archivos.isNotEmpty)
        'archivos': [for (final a in archivos) {'nombre': a.$1, 'datos': base64Encode(a.$2)}],
      if (subidos != null && subidos.isNotEmpty) 'subidos': subidos,
    };
    _sinRespuesta[id] = paquete;
    if (!_enviar(paquete) && estado == EstadoConexion.desconectado) {
      _intentos = 0;
      _reintento?.cancel();
      unawaited(_conectar()); // sin conexion: se reconecta ya y la pregunta sale al conectar
    }
    _vigilarPedido(id);
    return (id, s);
  }

  int _bytesVoz = 0; // lo mandado del turno en curso

  /// Audio en vivo (PCM 16 kHz) desde los lentes. Llamar a audioFin() al terminar. [repetir]: el id de un turno que se manda
  /// otra vez tras un corte; si la PC ya lo tenia, sigue con el en vez de hacerlo dos veces.
  (String, Stream<Evento>) audioInicio(
      {String? repetir, Uint8List? foto, String origen = 'halo', String? proveedor, bool voz = false, bool virtual = false}) {
    final id = repetir ?? _nuevoId();
    _bytesVoz = 0;
    final s = _abrir(id);
    if (voz) _conVoz.add(id);
    final ok = _enviar({
      't': 'audio_inicio',
      'id': id,
      'origen': origen,
      if (voz) 'voz': true,
      if (virtual) 'virtual': true,
      if (proveedor != null && proveedor.isNotEmpty) 'proveedor': proveedor,
      if (foto != null) 'foto': base64Encode(foto),
    });
    if (!ok) _falla(id, 'Sin conexion con la PC');
    return (id, s);
  }

  void audio(Uint8List pcm) {
    _bytesVoz += pcm.length;
    _canal?.sink.add(pcm);
  }

  /// Terminaste de hablar. La PC contesta enseguida que lo recibio; si no dice nada, la conexion esta muerta (por
  /// ejemplo, al pasar de wifi a datos): se reconecta ya, no a los 45 s del latido, y se le pide seguir. Si la voz no le habia
  /// llegado, contesta con un error que trae "perdida".
  void audioFin(String id) {
    if (!_pendientes.containsKey(id)) return;
    if (!_enviar({'t': 'audio_fin', 'id': id})) {
      _falla(id, 'Se perdio la conexion con la PC. Vuelve a preguntar.');
      return;
    }
    _enLaPc.add(id);
    _vigias[id]?.cancel();
    // con mala señal subir la voz tarda: el plazo cuenta tambien eso (20 KB por segundo)
    _vigias[id] = Timer(esperaRecibido + Duration(milliseconds: _bytesVoz ~/ 20), () {
      if (!_pendientes.containsKey(id)) return;
      _vigilarPedido(id, espera: const Duration(seconds: 45));
      _forzarReconexion('voz sin respuesta');
    });
  }

  void cancelar(String id) {
    _sinRespuesta.remove(id); // cancelada: no se reenvia al reconectar
    _reenvios.remove(id);
    _conVoz.remove(id);
    _vigias.remove(id)?.cancel();
    _enviar({'t': 'cancelar', 'id': id});
    if (_enLaPc.contains(id)) _porCancelar.add(id); // y otra vez al volver: la red pudo morir sin que se note todavia
    _olvidar(id);
    // se cierra aqui, sin esperar a la PC: si la pregunta no le llego, nunca contesta y el chat se quedaba cargando
    final c = _pendientes.remove(id);
    if (c == null) return;
    c.add(Evento('cancelado', {'t': 'cancelado', 'id': id}));
    unawaited(c.close());
  }

  /// La PC dice una frase con su voz natural (saludos y avisos de la llamada).
  (String, Stream<Evento>) decir(String texto) {
    final id = _nuevoId();
    final s = _abrir(id);
    _conVoz.add(id);
    if (!_enviar({'t': 'decir', 'id': id, 'texto': texto})) _falla(id, 'Sin conexion con la PC');
    return (id, s);
  }

  void _falla(String id, String msg) {
    _sinRespuesta.remove(id);
    _reenvios.remove(id);
    _vigias.remove(id)?.cancel();
    _conVoz.remove(id);
    _olvidar(id);
    final c = _pendientes.remove(id);
    if (c == null) return;
    scheduleMicrotask(() {
      c.add(Evento('error', {'mensaje': msg}));
      c.close();
    });
  }

  // ------------------------------------------------------------------ REST
  Future<dynamic> get(String ruta, [Map<String, String>? q]) async {
    final r = await http.get(_http(ruta, q), headers: _cabeceras).timeout(const Duration(seconds: 20));
    return _respuesta(r);
  }

  /// Una imagen u otro archivo de la PC (el QR de WhatsApp o Discord). null si no hay (404).
  Future<Uint8List?> bytes(String ruta) async {
    final r = await http.get(_http(ruta), headers: _cabeceras).timeout(const Duration(seconds: 20));
    return r.statusCode == 200 ? r.bodyBytes : null;
  }

  Future<dynamic> put(String ruta, Map<String, dynamic> datos) async {
    final r = await http.put(_http(ruta), headers: _cabeceras, body: jsonEncode(datos))
        .timeout(const Duration(seconds: 20));
    return _respuesta(r);
  }

  /// Instala una app para los lentes desde un archivo (.haloapp, .zip o .lua). Si trae varias: {elegir: [...]}.
  Future<Map<String, dynamic>> subirAppLentes(String nombre, Uint8List datos, {String ruta = ''}) async {
    final r = await http
        .post(_http('/lentes/apps/importar', {'nombre': nombre, if (ruta.isNotEmpty) 'ruta': ruta}),
            headers: {'Authorization': 'Bearer ${ajustes.token}', 'Content-Type': 'application/octet-stream'},
            body: datos)
        .timeout(const Duration(minutes: 5));
    return Map<String, dynamic>.from(_respuesta(r) as Map);
  }

  /// Baja una app de los lentes como paquete .haloapp, para compartirla.
  String urlAppLentes(String id) => '${ajustes.servidor}/lentes/apps/$id/exportar?token=${ajustes.token}';

  Future<dynamic> delete(String ruta) async {
    final r = await http.delete(_http(ruta), headers: _cabeceras).timeout(const Duration(seconds: 20));
    return _respuesta(r);
  }

  Future<dynamic> post(String ruta, Map<String, dynamic> datos, {Duration? espera}) async {
    final r = await http.post(_http(ruta), headers: _cabeceras, body: jsonEncode(datos))
        .timeout(espera ?? const Duration(seconds: 20));
    return _respuesta(r);
  }

  /// Un video o foto para ensenarle: puede pesar gigas, asi que va por partes y nunca entero en memoria.
  Future<Map<String, dynamic>> subirVideo(String nombre, Stream<List<int>> datos, int peso,
      {String parte = '', void Function(double)? avance}) async {
    final p = http.StreamedRequest('POST', _http('/objetos/video', {'nombre': nombre, 'parte': parte}))
      ..headers['Authorization'] = 'Bearer ${ajustes.token}'
      ..headers['Content-Type'] = 'application/octet-stream'
      ..contentLength = peso;
    var van = 0;
    final respuesta = p.send();
    unawaited(p.sink
        .addStream(datos.map((t) {
          van += t.length;
          if (peso > 0) avance?.call(van / peso);
          return t;
        }))
        .then((_) => p.sink.close())
        .catchError((Object _) => p.sink.close()));
    final r = await http.Response.fromStream(await respuesta.timeout(const Duration(hours: 1)));
    return Map<String, dynamic>.from(_respuesta(r) as Map);
  }

  /// Sube un archivo (hasta 150 MB) a la PC por HTTP; devuelve su id para mandarlo en la pregunta.
  /// Asi un PDF grande (un FOIA de cientos de paginas) no viaja en base64 por el WebSocket.
  Future<String> subirArchivo(String nombre, Uint8List datos) async {
    final r = await http
        .post(_http('/adjuntos/subir', {'nombre': nombre}),
            headers: {'Authorization': 'Bearer ${ajustes.token}', 'Content-Type': 'application/octet-stream'},
            body: datos)
        .timeout(const Duration(minutes: 15));
    return (_respuesta(r) as Map)['id'] as String;
  }

  Future<dynamic> cambiar(String ruta, Map datos) async {
    final r = await http
        .patch(_http(ruta), headers: {..._cabeceras, 'Content-Type': 'application/json'}, body: jsonEncode(datos))
        .timeout(const Duration(seconds: 20));
    return _respuesta(r);
  }

  Future<dynamic> borrar(String ruta) async {
    final r = await http.delete(_http(ruta), headers: _cabeceras).timeout(const Duration(seconds: 20));
    return _respuesta(r);
  }

  dynamic _respuesta(http.Response r) {
    final cuerpo = utf8.decode(r.bodyBytes);
    if (r.statusCode >= 400) {
      String msg = cuerpo;
      try {
        final d = jsonDecode(cuerpo);
        msg = (d['detail'] ?? d['error'] ?? cuerpo).toString();
      } catch (_) {}
      throw Exception(msg);
    }
    return cuerpo.isEmpty ? null : jsonDecode(cuerpo);
  }

  /// APK mas nuevo que tiene la PC (para actualizar la app).
  String get urlApk => '${ajustes.servidor}/app/HaloStack.apk?token=${ajustes.token}';

  String urlFoto(String nombre) => '${ajustes.servidor}/fotos/$nombre?token=${ajustes.token}';

  /// PDF o Word que creo el asistente.
  String urlDocumento(String nombre) =>
      '${ajustes.servidor}/documentos/${Uri.encodeComponent(nombre)}?token=${ajustes.token}';

  /// Version web abierta en la misma PC: pide el token directamente (solo responde en la PC).
  Future<String> tokenLocal(String origen) async {
    final r = await http.get(Uri.parse('$origen/vincular/datos')).timeout(const Duration(seconds: 3));
    if (r.statusCode != 200) return '';
    return (jsonDecode(r.body) as Map)['token'] as String? ?? '';
  }

  /// Enlace para abrir esta misma app en el navegador de otro dispositivo (con Tailscale).
  String get enlaceWeb => '${ajustes.servidor}/web/#t=${ajustes.token}';

  /// Actualiza la lista de proveedores tras cambiar la configuracion.
  void actualizarProveedores(Map<String, dynamic> publico) {
    proveedores = Map<String, dynamic>.from(publico['proveedores'] ?? proveedores);
    principal = publico['principal'] as String? ?? principal;
    notifyListeners();
  }
}
