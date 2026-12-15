import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'conexion.dart';

/// Actualiza la app sola: la PC tiene siempre el APK mas nuevo (lo baja de GitHub), la app lo
/// descarga y Android lo instala. La primera vez Android pide confirmar (y permitir "instalar apps
/// desconocidas" para Halo Stack); desde ahi las siguientes se instalan sin preguntar.
class Actualizador extends ChangeNotifier {
  static const _canal = MethodChannel('halo/actualizar');

  int instalada = 0;
  int? disponible;
  String? mensaje;
  int progreso = -1; // 0-100 mientras descarga
  bool trabajando = false;
  bool enLlamada = false;
  Timer? _reloj;

  Actualizador() {
    if (kIsWeb) return;
    _canal.setMethodCallHandler((c) async {
      if (c.method == 'progreso') {
        progreso = (c.arguments as num?)?.toInt() ?? -1;
        mensaje = progreso >= 0 ? 'Descargando la version $disponible… $progreso%' : mensaje;
        notifyListeners();
      } else if (c.method == 'estado') {
        final e = '${c.arguments}';
        if (e == 'confirmar') {
          mensaje = 'Confirma la instalacion en la ventana de Android';
        } else if (e == 'listo') {
          mensaje = 'Actualizada';
        } else {
          mensaje = 'No se pudo instalar: ${e.replaceFirst('error:', '').trim()}';
          trabajando = false;
        }
        notifyListeners();
      }
      return null;
    });
  }

  bool get soportado => !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  /// Revisa cada pocas horas mientras la app esta abierta.
  void vigilar(Conexion c, bool Function() automatico) {
    _reloj?.cancel();
    _reloj = Timer.periodic(const Duration(hours: 3), (_) => revisar(c, instalarSola: automatico()));
  }

  /// Pregunta a la PC cual es la ultima version. Si hay una nueva y [instalarSola], la instala.
  Future<bool> revisar(Conexion c, {bool instalarSola = false, bool avisarSiNoHay = false}) async {
    if (!soportado || trabajando || c.estado != EstadoConexion.conectado) return false;
    try {
      final info = await PackageInfo.fromPlatform();
      instalada = int.tryParse(info.buildNumber) ?? 0;
      if (avisarSiNoHay) {
        // a mano: la PC mira primero en GitHub si salio una version nueva
        try {
          await c.post('/app/revisar', {}, espera: const Duration(minutes: 3));
        } catch (_) {}
      }
      final r = await c.get('/app/version');
      final v = (r['version'] as num?)?.toInt() ?? 0;
      if (r['disponible'] == true && v > instalada) {
        disponible = v;
        mensaje = 'Hay una version nueva de Halo Stack ($v)';
        notifyListeners();
        if (instalarSola && !enLlamada) await instalar(c);
        return true;
      }
      disponible = null;
      mensaje = avisarSiNoHay ? 'Ya tienes la ultima version ($instalada)' : null;
      notifyListeners();
    } catch (e) {
      if (avisarSiNoHay) {
        mensaje = 'No pude revisar: $e';
        notifyListeners();
      }
    }
    return false;
  }

  Future<void> instalar(Conexion c) async {
    if (!soportado || trabajando) return;
    trabajando = true;
    progreso = 0;
    mensaje = 'Descargando la version ${disponible ?? ''}…';
    notifyListeners();
    try {
      await _canal.invokeMethod('instalar', {'url': c.urlApk});
      mensaje = 'Instalando la version ${disponible ?? ''}… la app se cierra un momento y te avisa al terminar';
    } on PlatformException catch (e) {
      mensaje = 'No se pudo actualizar: ${e.message ?? e.code}';
    } catch (e) {
      mensaje = 'No se pudo actualizar: $e';
    }
    trabajando = false;
    notifyListeners();
  }

  void ocultar() {
    mensaje = null;
    notifyListeners();
  }

  @override
  void dispose() {
    _reloj?.cancel();
    super.dispose();
  }
}
