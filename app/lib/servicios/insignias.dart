import 'dart:async';

import 'package:flutter/foundation.dart';

import 'conexion.dart';

/// Los numeritos de las pestañas y de cada sección. Lo visto se guarda en la PC (/novedades), así el celular y la web
/// muestran lo mismo. Un numerito NO se borra por entrar a la pestaña: se borra cuando abres lo nuevo (el dato de la
/// bóveda, la lista de cambios, las notas, los plazos) o quitas el aviso.
class Insignias extends ChangeNotifier {
  Map<String, dynamic> _m = {};
  List<Map<String, dynamic>> _ajustes = [];
  int _asistente = 0;

  int _n(String k) => (_m[k] as num?)?.toInt() ?? 0;

  /// Pestaña Asistente: avisos de la PC que llegaron al chat desde la última vez que lo abriste.
  int get asistente => _asistente;

  /// Pestaña Memoria: la suma de lo de adentro.
  int get memoria => _n('total');
  int get boveda => _n('boveda');
  int get notas => _n('notas');
  int get cambios => _n('cambios');
  int get plazos => _n('plazos');
  int get contradicciones => _n('contradicciones');
  int get porConfirmar => _n('por_confirmar');
  double get cambiosDesde => (_m['cambios_desde'] as num?)?.toDouble() ?? 0;
  Map<String, dynamic> get cambiosDetalle => Map<String, dynamic>.from((_m['cambios_detalle'] as Map?) ?? {});
  Set<String> get bovedaNuevos => {for (final x in (_m['boveda_ids'] as List?) ?? []) '$x'};
  int bovedaDe(String categoria) =>
      (((_m['boveda_por_categoria'] as Map?) ?? {})[categoria] as num?)?.toInt() ?? 0;

  /// Lo que está en "Más" (plazos y datos que chocan) suma en su botón.
  int get mas => plazos + contradicciones;

  /// Avisos que van a cada pestaña (arriba de Memoria y de Ajustes hasta que los quites).
  List<Map<String, dynamic>> get deMemoria =>
      [for (final x in (_m['avisos'] as List?) ?? []) Map<String, dynamic>.from(x as Map)];
  List<Map<String, dynamic>> get deAjustes => _ajustes;

  /// Pestaña Ajustes: sus avisos (los accesos caducados y la versión nueva se suman en main).
  int get ajustes => _ajustes.length;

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

  /// A qué pestaña va un aviso, por su título (igual que en la PC). 0 Asistente, 1 Memoria, 2 Ajustes.
  static int pestanaDe(String titulo) {
    final ajustes = RegExp(
        r'entrenamiento|entren[eé]|whisper|frases que salen mal|copia de seguridad|actualizaci[oó]n|'
        r'versi[oó]n nueva|nueva versi[oó]n|mantenimiento|modelo grande|necesito un paso tuyo|🛠️|configuraci|'
        r'acceso caduc|examen nocturno|revis[eé] nuestras',
        caseSensitive: false);
    if (ajustes.hasMatch(titulo)) return 2;
    if (RegExp(r'memoria|recuerdo|🧩|ficha|datos que chocan', caseSensitive: false).hasMatch(titulo)) return 1;
    return 0;
  }

  Timer? _espera;
  Conexion? _c;

  /// Vuelve a leer lo nuevo de la PC (al conectar, al volver a la app, cuando llega un aviso o cambia la memoria).
  /// Varios pedidos seguidos se juntan en uno.
  void leer(Conexion c) {
    _c = c;
    _espera?.cancel();
    _espera = Timer(const Duration(milliseconds: 400), _leerYa);
  }

  Future<void> _leerYa() async {
    final c = _c;
    if (c == null || c.estado != EstadoConexion.conectado) return;
    try {
      final r = Map<String, dynamic>.from(await c.get('/novedades') as Map);
      _m = Map<String, dynamic>.from((r['memoria'] as Map?) ?? {});
      _ajustes = [for (final x in (r['ajustes'] as List?) ?? []) Map<String, dynamic>.from(x as Map)];
      _asistente = (r['asistente'] as num?)?.toInt() ?? 0;
      notifyListeners();
    } catch (_) {
      // PC sin conexion o vieja: quedan los numeros de antes
    }
  }

  /// Viste algo: [clave] entera ('cambios', 'notas', 'plazos', 'asistente') o solo unos [ids] ('boveda', 'avisos').
  /// Se quita al instante en pantalla y la PC lo guarda (y se lo cuenta a los otros dispositivos).
  Future<void> visto(Conexion c, String clave, [List<Object>? ids]) async {
    _c = c;
    final quitar = {for (final i in ids ?? const <Object>[]) '$i'};
    if (clave == 'boveda' && quitar.isNotEmpty) {
      final lista = [for (final x in (_m['boveda_ids'] as List?) ?? []) if (!quitar.contains('$x')) x];
      _m['boveda'] = lista.length;
      _m['boveda_ids'] = lista;
    } else if (clave == 'avisos') {
      _m['avisos'] = [for (final x in deMemoria) if (!quitar.contains('${x['id']}')) x];
      _ajustes = [for (final x in _ajustes) if (!quitar.contains('${x['id']}')) x];
    } else if (clave == 'asistente') {
      _asistente = 0;
    } else {
      _m[clave] = 0;
    }
    notifyListeners();
    try {
      await c.post('/novedades/visto', {'clave': clave, if (ids != null) 'ids': ids});
    } catch (_) {}
    leer(c);
  }

  /// Quita avisos (uno o todos los de la lista).
  Future<void> quitar(Conexion c, List<Map<String, dynamic>> lista, [Map<String, dynamic>? uno]) =>
      visto(c, 'avisos', [for (final x in uno == null ? lista : [uno]) x['id'] as Object]);
}
