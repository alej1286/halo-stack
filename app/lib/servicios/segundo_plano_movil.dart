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

  static Future<void> iniciar() async {
    if (_iniciado || await FlutterForegroundTask.isRunningService) return;
    try {
      await FlutterForegroundTask.requestNotificationPermission();
      await FlutterForegroundTask.startService(
        serviceId: 4242,
        notificationTitle: 'Halo Stack activo',
        notificationText: 'Conectado a tus lentes y a tu PC',
        callback: iniciarTarea,
      );
      _iniciado = true;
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
    _iniciado = false;
    try {
      await FlutterForegroundTask.stopService();
    } catch (_) {}
  }
}
