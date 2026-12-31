import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:permission_handler/permission_handler.dart';

import '../main.dart';
import '../servicios/lentes_virtuales_servicio.dart';

/// Pantalla de los lentes virtuales. Solo los muestra y los maneja: la camara, el microfono y las preguntas viven
/// en [LentesVirtuales], que sigue aunque salgas de aqui, cambies de app o apagues la pantalla.
class LentesVirtualesPantalla extends StatefulWidget {
  final Servicios s;
  const LentesVirtualesPantalla(this.s, {super.key});

  @override
  State<LentesVirtualesPantalla> createState() => _LentesVirtualesState();
}

class _LentesVirtualesState extends State<LentesVirtualesPantalla> with WidgetsBindingObserver {
  late final LentesVirtuales _l = LentesVirtuales.de(widget.s);
  // permisos que necesita: camara y microfono (null = todavia no se sabe)
  bool? _permCamara;
  bool? _permMic;
  bool _revisando = false;
  bool _esperandoPermiso = false; // fue a los ajustes de Android: al volver con los permisos, arranca solo

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _l.addListener(_refrescar);
    unawaited(_arrancar());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _l.removeListener(_refrescar); // los lentes siguen encendidos: se apagan con Detener
    super.dispose();
  }

  void _refrescar() {
    if (mounted) setState(() {});
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState estado) {
    if (estado == AppLifecycleState.resumed && _esperandoPermiso) unawaited(_arrancar(pedir: false));
  }

  /// Pide (o revisa) los permisos de camara y microfono. Devuelve true si estan los dos.
  Future<bool> _permisos({bool pedir = true}) async {
    var cam = await Permission.camera.status;
    var mic = await Permission.microphone.status;
    if (pedir && !cam.isGranted && !cam.isPermanentlyDenied) cam = await Permission.camera.request();
    if (pedir && !mic.isGranted && !mic.isPermanentlyDenied) mic = await Permission.microphone.request();
    if (mounted) {
      setState(() {
        _permCamara = cam.isGranted;
        _permMic = mic.isGranted;
      });
    }
    return cam.isGranted && mic.isGranted;
  }

  /// Boton Permitir: lo pide otra vez, o abre los ajustes de Android si el celular ya no deja preguntar.
  Future<void> _darPermiso(Permission p) async {
    final st = await p.status;
    if (st.isPermanentlyDenied || (await p.request()).isPermanentlyDenied) {
      await openAppSettings();
      return;
    }
    await _arrancar(pedir: false);
  }

  Future<void> _arrancar({bool pedir = true}) async {
    if (_l.encendido.value || _revisando) return; // el dialogo de permisos tambien pausa y reanuda la app
    _revisando = true;
    final ok = await _permisos(pedir: pedir).whenComplete(() => _revisando = false);
    _esperandoPermiso = !ok; // si falta, la tarjeta de permisos lo dice
    if (ok && mounted) await _l.encender();
  }

  Widget _tarjetaPermisos() {
    Widget fila(IconData icono, String nombre, String para, bool? ok, Permission p) => ListTile(
          leading: Icon(icono, color: ok == true ? Colors.greenAccent : Colors.orangeAccent),
          title: Text(nombre),
          subtitle: Text(para),
          trailing: ok == true
              ? const Icon(Icons.check_circle, color: Colors.greenAccent)
              : FilledButton(onPressed: () => _darPermiso(p), child: const Text('Permitir')),
        );
    return Card(
      child: Column(children: [
        const ListTile(
          leading: Icon(Icons.lock_open),
          title: Text('Permisos de los lentes virtuales'),
          subtitle: Text('Si Android ya no pregunta, Permitir abre los ajustes de Halo Stack: entra en Permisos y '
              'activa Camara y Microfono. Al volver, arranca solo.'),
        ),
        fila(Icons.photo_camera, 'Camara', 'Para ver lo que verian los lentes', _permCamara, Permission.camera),
        fila(Icons.mic, 'Microfono', 'Para oir tus preguntas', _permMic, Permission.microphone),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final on = _l.encendido.value;
    final cuadro = _l.ultimoCuadro;
    return Scaffold(
      appBar: AppBar(title: const Text('Lentes virtuales')),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        if (_permCamara == false || _permMic == false) ...[_tarjetaPermisos(), const SizedBox(height: 10)],
        AspectRatio(
          aspectRatio: 3 / 4,
          child: ClipRRect(
            borderRadius: BorderRadius.circular(12),
            child: on && cuadro != null
                ? Image.memory(cuadro, fit: BoxFit.cover, gaplessPlayback: true)
                : Container(color: Colors.black, alignment: Alignment.center,
                    child: Text(
                        _l.error.isNotEmpty
                            ? _l.error
                            : (_permCamara == false || _permMic == false)
                                ? 'Faltan permisos: dalos arriba'
                                : on
                                    ? 'Abriendo la camara...'
                                    : 'Detenido',
                        textAlign: TextAlign.center)),
          ),
        ),
        const SizedBox(height: 10),
        SizedBox(
          height: 48,
          child: on
              ? FilledButton.icon(
                  style: FilledButton.styleFrom(backgroundColor: Colors.red.shade700, foregroundColor: Colors.white),
                  onPressed: () => unawaited(_l.detener()),
                  icon: const Icon(Icons.stop_circle_outlined),
                  label: const Text('Detener emulador'))
              : FilledButton.icon(
                  onPressed: () => unawaited(_arrancar()),
                  icon: const Icon(Icons.play_circle_outline),
                  label: const Text('Encender emulador')),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: Text(
              on
                  ? 'Encendido: puedes apagar la pantalla, salir de aqui o usar otra app. Solo se apaga con Detener '
                      '(o si cierras Halo Stack deslizandola fuera de las apps recientes).'
                  : 'Detenido: la camara y el microfono estan apagados.',
              style: const TextStyle(fontSize: 12, color: Colors.white70)),
        ),
        if (on && cuadro != null && _l.error.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(_l.error, style: const TextStyle(color: Colors.orangeAccent)),
          ),
        SegmentedButton<String>(
          segments: const [
            ButtonSegment(value: 'boton', label: Text('Boton'), icon: Icon(Icons.touch_app)),
            ButtonSegment(value: 'siempre', label: Text('Siempre escuchando'), icon: Icon(Icons.hearing)),
          ],
          selected: {_l.modo},
          onSelectionChanged: (v) => _l.cambiarModo(v.first),
        ),
        SwitchListTile(
          dense: true,
          title: const Text('Oir el microfono en la PC'),
          subtitle: const Text('Apagado: la PC no recibe lo que oye el microfono (tus preguntas si llegan)'),
          value: _l.oirEnPc,
          onChanged: _l.ponerOir,
        ),
        GestureDetector(
          onTap: _l.toque,
          onLongPress: _l.toqueLargo,
          child: Container(
            height: 76,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: _l.escuchando ? Colors.redAccent : Theme.of(context).colorScheme.primary,
              borderRadius: BorderRadius.circular(16),
            ),
            child: Text(_l.escuchando ? 'Escuchando... (toca para terminar)' : 'Toque: preguntar  ·  largo: foto',
                style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: Colors.white)),
          ),
        ),
        const SizedBox(height: 10),
        Card(
          child: ListTile(
            leading: const Icon(Icons.visibility),
            title: Text(_l.estado),
            subtitle: Text(_l.hud.isEmpty ? 'La pantalla de los lentes sale aqui y en la PC' : _l.hud),
          ),
        ),
        if (_l.entendio.isNotEmpty) ListTile(dense: true, title: const Text('Entendi'), subtitle: Text(_l.entendio)),
        if (_l.respuesta.isNotEmpty) ListTile(dense: true, title: const Text('Respuesta'), subtitle: Text(_l.respuesta)),
        const Padding(
          padding: EdgeInsets.all(8),
          child: Text('En la PC del servidor abre http://127.0.0.1:8765/emulador: ahi ves la camara, oyes el '
              'microfono y la voz de Halo, y ves la pantalla de los lentes simulada y lo que Halo va haciendo.',
              style: TextStyle(fontSize: 12, color: Colors.white70)),
        ),
      ]),
    );
  }
}
