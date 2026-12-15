import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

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

  /// Manda un mensaje suelto a la PC (resultado de una accion, notificaciones...).
  bool mandar(Map<String, dynamic> d) => _enviar(d);

  /// Avisos que la PC manda sola (correo importante, buenos dias...): {titulo, texto}.
  Stream<Map<String, dynamic>> get avisos => _avisos.stream;

  /// Avisos de la PC cuando algo cambia en otro dispositivo: 'chat', 'memoria' o 'config'.
  Stream<String> get sincronizar => _sync.stream;
  final Map<String, StreamController<Evento>> _pendientes = {};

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

  Future<void> _conectar() async {
    _reintento?.cancel();
    estado = EstadoConexion.conectando;
    notifyListeners();
    final base = Uri.parse(ajustes.servidor);
    final uri = base.replace(
        scheme: base.scheme == 'https' ? 'wss' : 'ws', path: '/ws', queryParameters: {'token': ajustes.token});
    try {
      final canal = WebSocketChannel.connect(uri);
      await canal.ready.timeout(const Duration(seconds: 8));
      _canal = canal;
      _sub = canal.stream.listen(_recibir, onDone: _caido, onError: (_) => _caido(), cancelOnError: true);
      _intentos = 0;
      error = null;
      _latido?.cancel();
      _latido = Timer.periodic(const Duration(seconds: 25), (_) => _enviar({'t': 'ping', 'id': 'latido'}));
    } catch (e) {
      error = 'No llego a la PC: ${e.toString().split('\n').first}';
      _caido();
    }
  }

  void _caido() {
    _latido?.cancel();
    _canal = null;
    if (estado == EstadoConexion.sinConfigurar) return;
    estado = EstadoConexion.desconectado;
    for (final c in _pendientes.values) {
      c.add(Evento('error', {'mensaje': 'Se perdio la conexion con la PC'}));
      c.close();
    }
    _pendientes.clear();
    notifyListeners();
    // reintento con espera creciente: 1, 2, 4 ... hasta 30 s
    final espera = min(30, pow(2, _intentos).toInt());
    _intentos++;
    _reintento = Timer(Duration(seconds: espera), _conectar);
  }

  Future<void> _cerrar() async {
    _reintento?.cancel();
    _latido?.cancel();
    await _sub?.cancel();
    await _canal?.sink.close();
    _canal = null;
  }

  void _recibir(dynamic msg) {
    if (msg is! String) return;
    final d = jsonDecode(msg) as Map<String, dynamic>;
    final t = d['t'] as String? ?? '';
    if (t == 'hola') {
      proveedores = Map<String, dynamic>.from(d['proveedores'] ?? {});
      principal = d['principal'] as String? ?? '';
      vozPc = d['voz_pc'] == true;
      estado = EstadoConexion.conectado;
      notifyListeners();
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
    if (t == 'sync') {
      final que = d['que'] as String? ?? '';
      if (que == 'config' && d['proveedores'] != null) actualizarProveedores(d);
      _sync.add(que);
      return;
    }
    final id = d['id']?.toString() ?? '';
    final c = _pendientes[id];
    if (c == null) return;
    c.add(Evento(t, d));
    final cierra = t == 'error' || t == 'cancelado' || t == 'audio_fin' || (t == 'fin' && !_conVoz.contains(id));
    if (cierra) {
      c.close();
      _pendientes.remove(id);
      _conVoz.remove(id);
    }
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
    _pendientes[id] = c;
    return c.stream;
  }

  /// Pregunta por texto (con foto opcional). Devuelve los eventos en streaming.
  (String, Stream<Evento>) preguntar(String texto,
      {Uint8List? foto,
      String origen = 'telefono',
      String? proveedor,
      bool voz = false,
      Uint8List? archivo,
      String? archivoNombre}) {
    final id = _nuevoId();
    final s = _abrir(id);
    if (voz) _conVoz.add(id);
    final ok = _enviar({
      't': 'pregunta',
      'id': id,
      'texto': texto,
      'origen': origen,
      if (voz) 'voz': true,
      if (proveedor != null && proveedor.isNotEmpty) 'proveedor': proveedor,
      if (foto != null) 'foto': base64Encode(foto),
      if (archivo != null) 'archivo': base64Encode(archivo),
      if (archivo != null) 'archivo_nombre': archivoNombre ?? 'archivo',
    });
    if (!ok) _falla(id, 'Sin conexion con la PC');
    return (id, s);
  }

  /// Audio en vivo (PCM 16 kHz) desde los lentes. Llamar a audioFin() al terminar.
  (String, Stream<Evento>) audioInicio(
      {Uint8List? foto, String origen = 'halo', String? proveedor, bool voz = false}) {
    final id = _nuevoId();
    final s = _abrir(id);
    if (voz) _conVoz.add(id);
    final ok = _enviar({
      't': 'audio_inicio',
      'id': id,
      'origen': origen,
      if (voz) 'voz': true,
      if (proveedor != null && proveedor.isNotEmpty) 'proveedor': proveedor,
      if (foto != null) 'foto': base64Encode(foto),
    });
    if (!ok) _falla(id, 'Sin conexion con la PC');
    return (id, s);
  }

  void audio(Uint8List pcm) => _canal?.sink.add(pcm);

  void audioFin(String id) => _enviar({'t': 'audio_fin', 'id': id});

  void cancelar(String id) => _enviar({'t': 'cancelar', 'id': id});

  /// La PC dice una frase con su voz natural (saludos y avisos de la llamada).
  (String, Stream<Evento>) decir(String texto) {
    final id = _nuevoId();
    final s = _abrir(id);
    _conVoz.add(id);
    if (!_enviar({'t': 'decir', 'id': id, 'texto': texto})) _falla(id, 'Sin conexion con la PC');
    return (id, s);
  }

  void _falla(String id, String msg) {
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

  Future<dynamic> put(String ruta, Map<String, dynamic> datos) async {
    final r = await http.put(_http(ruta), headers: _cabeceras, body: jsonEncode(datos))
        .timeout(const Duration(seconds: 20));
    return _respuesta(r);
  }

  Future<dynamic> post(String ruta, Map<String, dynamic> datos, {Duration? espera}) async {
    final r = await http.post(_http(ruta), headers: _cabeceras, body: jsonEncode(datos))
        .timeout(espera ?? const Duration(seconds: 20));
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
