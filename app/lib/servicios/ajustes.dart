import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Ajustes guardados en el telefono.
class Ajustes extends ChangeNotifier {
  late SharedPreferences _p;

  Future<void> cargar() async {
    _p = await SharedPreferences.getInstance();
  }

  String get servidor => _p.getString('servidor') ?? '';
  String get token => _p.getString('token') ?? '';
  bool get hablarRespuestas => _p.getBool('hablar') ?? false;
  bool get segundoPlano => _p.getBool('segundo_plano') ?? true;
  /// Con Halo abierto en el celular, la pantalla no se apaga (asi Halo puede trabajar solo: consultas, voz).
  bool get pantallaEncendida => _p.getBool('pantalla_encendida') ?? true;
  /// Instalar solas las versiones nuevas de la app.
  bool get actualizarSola => _p.getBool('actualizar_sola') ?? true;
  String get proveedor => _p.getString('proveedor') ?? '';
  /// Segundos de silencio que esperar antes de contestar en una llamada.
  double get pausaLlamada => _p.getDouble('pausa_llamada') ?? 0.8;
  /// Usar la voz natural de la PC (Kokoro) en las llamadas.
  bool get vozPc => _p.getBool('voz_pc') ?? true;
  /// Interrumpir a Halo hablando encima (mejor con audifonos).
  /// Interrumpir a Halo hablandole (el telefono quita el eco de su voz). Encendido por defecto desde la v87.
  bool get interrumpirConVoz => _p.getBool('interrumpir_voz_v2') ?? true;

  /// Modelo para las llamadas ('' = el mas rapido disponible).
  String get proveedorLlamada => _p.getString('proveedor_llamada') ?? '';
  double get velocidadVoz => _p.getDouble('velocidad_voz') ?? 0.55;
  int get gananciaMic => _p.getInt('ganancia_mic') ?? 0;
  String? get ultimoHalo => _p.getString('ultimo_halo');
  int get volumenLentes => _p.getInt('volumen_lentes') ?? 70;
  int get fuenteLentes => _p.getInt('fuente_lentes') ?? 12;
  bool get vozEnLentes => _p.getBool('voz_lentes') ?? true;

  bool get configurado => servidor.isNotEmpty && token.isNotEmpty;

  /// Acepta lo que traiga el QR: el enlace halostack://vincular?u=...&t=... o el JSON viejo.
  /// Devuelve true si eran datos de Halo Stack y quedo vinculado.
  Future<bool> vincularDesde(String datos) async {
    String? u, t;
    final texto = datos.trim();
    final enlace = Uri.tryParse(texto);
    if (enlace != null && enlace.scheme == 'halostack') {
      u = enlace.queryParameters['u'];
      t = enlace.queryParameters['t'];
    } else if (texto.startsWith('{')) {
      try {
        final d = jsonDecode(texto) as Map<String, dynamic>;
        u = d['u'] as String?;
        t = d['t'] as String?;
      } catch (_) {}
    }
    if (u == null || t == null || u.isEmpty || t.isEmpty) return false;
    await vincular(u, t);
    return true;
  }

  Future<void> vincular(String servidor, String token) async {
    var s = servidor.trim();
    if (s.isNotEmpty && !s.startsWith('http')) s = 'http://$s';
    if (s.endsWith('/')) s = s.substring(0, s.length - 1);
    await _p.setString('servidor', s);
    await _p.setString('token', token.trim());
    notifyListeners();
  }

  Future<void> setActualizarSola(bool v) async {
    await _p.setBool('actualizar_sola', v);
    notifyListeners();
  }

  Future<void> setHablar(bool v) async {
    await _p.setBool('hablar', v);
    notifyListeners();
  }

  /// Hasta cuando ya te mostro los cambios de la memoria (segundos, reloj de la PC).
  double get bitacoraVista => _p.getDouble('bitacora_vista') ?? 0;
  Future<void> setBitacoraVista(double v) => _p.setDouble('bitacora_vista', v);

  /// Leer en voz alta (aunque el telefono este bloqueado): 'no', 'avisos' (de Halo) o 'todo' (avisos y mensajes).
  String get leerEnVoz => _p.getString('leer_en_voz') ?? 'no';
  bool get leerSoloAudifonos => _p.getBool('leer_solo_audifonos') ?? false;

  Future<void> setLeerEnVoz(String v) async {
    await _p.setString('leer_en_voz', v);
    notifyListeners();
  }

  Future<void> setLeerSoloAudifonos(bool v) async {
    await _p.setBool('leer_solo_audifonos', v);
    notifyListeners();
  }

  Future<void> setPantallaEncendida(bool v) async {
    await _p.setBool('pantalla_encendida', v);
    notifyListeners();
  }

  Future<void> setSegundoPlano(bool v) async {
    await _p.setBool('segundo_plano', v);
    notifyListeners();
  }

  /// Llamadas que terminaron sin conexion: se guardan sus recuerdos al reconectar.
  List<double> get llamadasPendientes =>
      (_p.getStringList('llamadas_pendientes') ?? []).map(double.tryParse).whereType<double>().toList();

  Future<void> agregarLlamadaPendiente(double desde) async {
    final l = (_p.getStringList('llamadas_pendientes') ?? [])..add('$desde');
    await _p.setStringList('llamadas_pendientes', l.length > 20 ? l.sublist(l.length - 20) : l);
  }

  Future<void> quitarLlamadaPendiente(double desde) async {
    final l = (_p.getStringList('llamadas_pendientes') ?? [])..removeWhere((x) => double.tryParse(x) == desde);
    await _p.setStringList('llamadas_pendientes', l);
  }

  Future<void> setVozPc(bool v) async {
    await _p.setBool('voz_pc', v);
    notifyListeners();
  }

  Future<void> setPausaLlamada(double v) async {
    await _p.setDouble('pausa_llamada', v);
    notifyListeners();
  }

  Future<void> setInterrumpirConVoz(bool v) async {
    await _p.setBool('interrumpir_voz_v2', v);
    notifyListeners();
  }

  Future<void> setProveedorLlamada(String v) async {
    await _p.setString('proveedor_llamada', v);
    notifyListeners();
  }

  Future<void> setProveedor(String v) async {
    await _p.setString('proveedor', v);
    notifyListeners();
  }

  Future<void> setVelocidadVoz(double v) async {
    await _p.setDouble('velocidad_voz', v);
    notifyListeners();
  }

  Future<void> setGananciaMic(int v) async {
    await _p.setInt('ganancia_mic', v);
    notifyListeners();
  }

  Future<void> setVolumenLentes(int v) async {
    await _p.setInt('volumen_lentes', v);
    notifyListeners();
  }

  Future<void> setFuenteLentes(int v) async {
    await _p.setInt('fuente_lentes', v);
    notifyListeners();
  }

  Future<void> setVozEnLentes(bool v) async {
    await _p.setBool('voz_lentes', v);
    notifyListeners();
  }

  Future<void> setUltimoHalo(String v) async {
    await _p.setString('ultimo_halo', v);
  }
}
