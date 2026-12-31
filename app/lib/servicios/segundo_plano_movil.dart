import 'package:flutter/widgets.dart';
import 'package:flutter_foreground_task/flutter_foreground_task.dart';

/// Servicio en primer plano de Android: mantiene viva la conexion con los
/// lentes y con la PC aunque apagues la pantalla.
@pragma('vm:entry-point')
void iniciarTarea() {
  FlutterForegroundTask.setTaskHandler(_Manejador());
}

class _Manejador extends TaskHandler {
  @override
  Future<void> onStart(DateTime timestamp, TaskStarter starter) async {}

  @override
  void onRepeatEvent(DateTime timestamp) {}

  @override
  Future<void> onDestroy(DateTime timestamp, bool isTimeout) async {}
}

class SegundoPlano {
  static bool _iniciado = false;

  static Widget envolver(Widget hijo) => WithForegroundTask(child: hijo);

  static void preparar() {
    FlutterForegroundTask.initCommunicationPort();
    FlutterForegroundTask.init(
      androidNotificationOptions: AndroidNotificationOptions(
        channelId: 'halo_stack',
        channelName: 'Halo Stack',
        channelDescription: 'Mantiene la conexion con tus lentes y tu PC',
        channelImportance: NotificationChannelImportance.LOW,
        priority: NotificationPriority.LOW,
      ),
      iosNotificationOptions: const IOSNotificationOptions(showNotification: false),
      foregroundTaskOptions: ForegroundTaskOptions(
        eventAction: ForegroundTaskEventAction.nothing(),
        autoRunOnBoot: false,
        allowWakeLock: true,
        allowWifiLock: true,
      ),
    );
  }

  /// Arranca el servicio con los tipos pedidos y, si Android no lo deja, con los imprescindibles. Devuelve '' o que fallo.
  /// Android 14 y siguientes rechazan el servicio entero si falta el permiso de UNO de sus tipos: "connectedDevice" pide
  /// el de Bluetooth (o CHANGE_NETWORK_STATE), y sin lentes emparejados ese permiso nunca se habia dado.
  static Future<String> _arrancar(String titulo, String texto, List<List<ForegroundServiceTypes>> intentos) async {
    var fallo = '';
    for (final tipos in intentos) {
      final cuantos = '${tipos.length} tipos';
      try {
        final r = await FlutterForegroundTask.startService(
          serviceId: 4242,
          serviceTypes: tipos,
          notificationTitle: titulo,
          notificationText: texto,
          callback: iniciarTarea,
        );
        if (r is ServiceRequestSuccess) {
          _iniciado = true;
          return '';
        }
        fallo = '$cuantos: ${r is ServiceRequestFailure ? r.error : r}';
      } catch (e) {
        fallo = '$cuantos: $e';
      }
    }
    return fallo;
  }

  static bool _enLlamada = false;
  static bool get enLlamada => _enLlamada;

  /// El servicio de Android esta andando (sin permiso de microfono, el de la llamada no arranca).
  static bool get activo => _iniciado;

  /// Durante una llamada: microfono y audio protegidos aunque la pantalla se apague o abras otra app.
  static Future<void> iniciarLlamada() async {
    _enLlamada = true;
    if (_enEmulador) return; // el servicio del emulador ya protege microfono y audio (y no se corta la camara)
    try {
      if (await FlutterForegroundTask.isRunningService) await FlutterForegroundTask.stopService();
      _iniciado = false;
      await FlutterForegroundTask.requestNotificationPermission();
      await _arrancar('Llamada con Halo', 'Puedes apagar la pantalla o usar otra app', [
        [ForegroundServiceTypes.microphone, ForegroundServiceTypes.mediaPlayback, ForegroundServiceTypes.connectedDevice],
        [ForegroundServiceTypes.microphone, ForegroundServiceTypes.mediaPlayback],
        [ForegroundServiceTypes.microphone],
      ]);
    } catch (_) {}
  }

  /// Al colgar: vuelve al servicio normal si hay lentes conectados; si no, lo apaga.
  static Future<void> terminarLlamada({required bool seguir}) async {
    if (!_enLlamada) return;
    _enLlamada = false;
    if (_enEmulador) return;
    await detener();
    if (seguir) await iniciar();
  }

  static bool _enEmulador = false;

  /// Lentes virtuales: camara y microfono siguen con la pantalla apagada o en otra app. Se llama con la app a la
  /// vista (Android no deja empezar un servicio de camara desde el fondo). Devuelve '' o por que no se pudo.
  static Future<String> iniciarEmulador() async {
    _enEmulador = true;
    try {
      if (await FlutterForegroundTask.isRunningService) await FlutterForegroundTask.stopService();
      await FlutterForegroundTask.requestNotificationPermission();
      if (!_enEmulador) return ''; // se detuvo mientras preguntaba
      return await _arrancar(
          'Lentes virtuales encendidos', 'La camara y el microfono van a tu PC. Para apagarlos: Detener emulador', [
        [ForegroundServiceTypes.camera, ForegroundServiceTypes.microphone, ForegroundServiceTypes.mediaPlayback],
        [ForegroundServiceTypes.camera, ForegroundServiceTypes.microphone],
      ]);
    } catch (e) {
      return '$e';
    }
  }

  /// Al detener el emulador: vuelve al servicio normal si hace falta; si no, lo apaga.
  static Future<void> terminarEmulador({required bool seguir}) async {
    if (!_enEmulador) return;
    _enEmulador = false;
    if (_enLlamada) return;
    await detener();
    if (seguir) await iniciar();
  }

  static Future<void> iniciar() async {
    if (_enLlamada || _enEmulador) return; // la llamada o el emulador ya mantienen todo vivo
    if (_iniciado || await FlutterForegroundTask.isRunningService) return;
    try {
      await FlutterForegroundTask.requestNotificationPermission();
      // sin tipos se pedian todos los del manifiesto (tambien camara y microfono)
      await _arrancar('Halo Stack activo', 'Conectado a tus lentes y a tu PC', [
        [ForegroundServiceTypes.connectedDevice, ForegroundServiceTypes.mediaPlayback],
        [ForegroundServiceTypes.mediaPlayback],
      ]);
    } catch (_) {}
  }

  /// Muestra un aviso de la PC en la notificacion de Halo Stack (con la app en segundo plano).
  static Future<void> avisar(String titulo, String texto) async {
    try {
      if (!await FlutterForegroundTask.isRunningService) return;
      await FlutterForegroundTask.updateService(notificationTitle: titulo, notificationText: texto);
    } catch (_) {}
  }

  static Future<void> detener() async {
    if (_enLlamada || _enEmulador) return; // no se apaga en medio de una llamada ni con el emulador encendido
    _iniciado = false;
    try {
      await FlutterForegroundTask.stopService();
    } catch (_) {}
  }
}
