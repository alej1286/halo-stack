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
  String get proveedor => _p.getString('proveedor') ?? '';
  double get velocidadVoz => _p.getDouble('velocidad_voz') ?? 0.55;
  int get gananciaMic => _p.getInt('ganancia_mic') ?? 0;
  String? get ultimoHalo => _p.getString('ultimo_halo');

  bool get configurado => servidor.isNotEmpty && token.isNotEmpty;

  Future<void> vincular(String servidor, String token) async {
    var s = servidor.trim();
    if (s.isNotEmpty && !s.startsWith('http')) s = 'http://$s';
    if (s.endsWith('/')) s = s.substring(0, s.length - 1);
    await _p.setString('servidor', s);
    await _p.setString('token', token.trim());
    notifyListeners();
  }

  Future<void> setHablar(bool v) async {
    await _p.setBool('hablar', v);
    notifyListeners();
  }

  Future<void> setSegundoPlano(bool v) async {
    await _p.setBool('segundo_plano', v);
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

  Future<void> setUltimoHalo(String v) async {
    await _p.setString('ultimo_halo', v);
  }
}
