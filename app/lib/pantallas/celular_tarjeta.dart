import 'package:material_ui/material_ui.dart';
import 'package:permission_handler/permission_handler.dart';

import '../main.dart';

/// Permisos para que Halo pueda mandar SMS y WhatsApp, llamar, abrir Waze o Maps y leer tus mensajes.
/// Nada se envia ni se llama sin que digas "si" primero.
class CelularTarjeta extends StatefulWidget {
  final Servicios s;
  const CelularTarjeta(this.s, {super.key});

  @override
  State<CelularTarjeta> createState() => _CelularTarjetaState();
}

class _CelularTarjetaState extends State<CelularTarjeta> with WidgetsBindingObserver {
  Map<String, bool> _permisos = {};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _leer();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState estado) {
    if (estado == AppLifecycleState.resumed) _leer(); // volviste de los ajustes de Android
  }

  Future<void> _leer() async {
    final especiales = await widget.s.telefono.permisosEspeciales();
    final p = {
      'sms': await Permission.sms.isGranted,
      'llamar': await Permission.phone.isGranted,
      'contactos': await Permission.contacts.isGranted,
      'notificaciones': especiales['notificaciones'] ?? false,
      'superponer': especiales['superponer'] ?? false,
      'accesibilidad': especiales['accesibilidad'] ?? false,
      'archivos': especiales['archivos'] ?? false,
    };
    if (!mounted) return;
    setState(() => _permisos = p);
    // la PC se entera de lo que ahora se puede hacer
    widget.s.conexion.mandar({'t': 'telefono', 'capacidades': await widget.s.telefono.capacidades()});
  }

  Future<void> _pedir(String cual) async {
    switch (cual) {
      case 'sms':
        await Permission.sms.request();
      case 'llamar':
        await Permission.phone.request();
      case 'contactos':
        await Permission.contacts.request();
      default:
        await widget.s.telefono.abrirAjuste(cual);
        return; // se relee al volver
    }
    await _leer();
  }

  Widget _fila(String clave, IconData icono, String titulo, String detalle) {
    final ok = _permisos[clave] ?? false;
    return ListTile(
      leading: Icon(icono),
      title: Text(titulo),
      subtitle: Text(detalle),
      trailing: ok
          ? const Icon(Icons.check_circle, color: Colors.greenAccent)
          : TextButton(onPressed: () => _pedir(clave), child: const Text('Activar')),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.s.telefono.disponible) return const SizedBox.shrink();
    return Card(
      child: Column(children: [
        _fila('contactos', Icons.contacts_outlined, 'Contactos', 'Para encontrar a quien escribir o llamar'),
        _fila('sms', Icons.sms_outlined, 'Enviar SMS', 'Siempre te pregunta antes de enviar'),
        _fila('llamar', Icons.call_outlined, 'Llamar', 'Siempre te pregunta antes de llamar'),
        _fila('notificaciones', Icons.notifications_active_outlined, 'Leer y responder mensajes',
            'WhatsApp y SMS que te llegan (en Android: activa "Halo Stack")'),
        _fila('archivos', Icons.mic_none, 'Notas de voz de WhatsApp',
            'Halo las escribe y te deja escucharlas desde la notificacion (tambien en el reloj) sin abrir el '
                'chat. Activa "Acceso a todos los archivos" para Halo Stack'),
        _fila('superponer', Icons.open_in_new, 'Abrir apps desde Halo',
            'Waze, Maps o WhatsApp aunque la app este en segundo plano (activa "Halo Stack")'),
        _fila('accesibilidad', Icons.touch_app_outlined, 'Controlar el celular',
            'Halo usa apps por ti cuando se lo pides (Accesibilidad > Apps instaladas > Halo Stack). '
                'Antes de enviar, pagar o borrar siempre te pregunta'),
      ]),
    );
  }
}
