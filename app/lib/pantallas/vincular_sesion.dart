import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../main.dart';

/// Volver a vincular WhatsApp o Discord cuando su acceso caducó: muestra el código QR del navegador de Halo en tu
/// PC y se cierra solo apenas queda vinculado. En WhatsApp también se puede con tu número (sin escanear), que es
/// lo que sirve si estás en el mismo teléfono.
Future<void> vincularSesion(BuildContext context, Servicios s, String clave) =>
    showDialog<void>(context: context, builder: (_) => _Vincular(s, clave));

/// Lee de la PC cómo están WhatsApp y Discord (para los numeritos y avisos).
Future<void> leerSesiones(Servicios s) async {
  try {
    s.insignias.ponerSesiones(Map<String, dynamic>.from(await s.conexion.get('/sesiones') as Map));
  } catch (_) {
    // PC vieja sin /sesiones o sin conexion: se vuelve a mirar luego
  }
}

class _Vincular extends StatefulWidget {
  final Servicios s;
  final String clave;
  const _Vincular(this.s, this.clave);

  @override
  State<_Vincular> createState() => _VincularState();
}

class _VincularState extends State<_Vincular> {
  Uint8List? _qr;
  String _estado = 'Abriendo su navegador en la PC...';
  String? _codigo;
  bool _listo = false;
  Timer? _reloj;
  final _numero = TextEditingController();

  String get _nombre => widget.s.insignias.nombreDe(widget.clave);

  @override
  void initState() {
    super.initState();
    unawaited(_empezar());
  }

  @override
  void dispose() {
    _reloj?.cancel();
    _numero.dispose();
    super.dispose();
  }

  Future<void> _empezar() async {
    try {
      await widget.s.conexion.post('/${widget.clave}/iniciar', {}, espera: const Duration(seconds: 60));
    } catch (_) {}
    await _mirar();
    _reloj = Timer.periodic(const Duration(seconds: 4), (_) => _mirar());
  }

  Future<void> _mirar() async {
    try {
      final e = Map<String, dynamic>.from(await widget.s.conexion.get('/${widget.clave}/estado') as Map);
      final est = e['estado'] as String? ?? '';
      if (est == 'vinculado') {
        _reloj?.cancel();
        await leerSesiones(widget.s);
        if (mounted) setState(() => _listo = true);
        return;
      }
      final qr = await widget.s.conexion.bytes('/${widget.clave}/qr.png');
      if (!mounted) return;
      setState(() {
        if (qr != null) _qr = qr;
        _estado = qr != null ? 'Escanea este código' : 'Cargando...';
      });
    } catch (e) {
      if (mounted) setState(() => _estado = 'Sin respuesta de la PC: $e');
    }
  }

  Future<void> _conNumero() async {
    final n = _numero.text.trim();
    if (n.isEmpty) return;
    setState(() => _estado = 'Pidiendo el código...');
    try {
      final r = Map<String, dynamic>.from(await widget.s.conexion
          .post('/whatsapp/codigo', {'numero': n}, espera: const Duration(seconds: 60)) as Map);
      if (!mounted) return;
      setState(() {
        _codigo = r['codigo'] as String?;
        _estado = _codigo != null ? 'Escribe este código en WhatsApp' : 'No se pudo: ${r['error'] ?? ''}';
      });
    } catch (e) {
      if (mounted) setState(() => _estado = 'No se pudo: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final wa = widget.clave == 'whatsapp';
    final pasos = wa
        ? 'En tu teléfono: WhatsApp › Dispositivos vinculados › Vincular un dispositivo.'
        : 'En tu teléfono: Discord › Ajustes › Escanear código QR.';
    return AlertDialog(
      title: Text(_listo ? '$_nombre vinculado' : 'Vincular $_nombre'),
      content: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          if (_listo)
            const Text('Listo: Halo vuelve a leerlo.')
          else ...[
            Text(pasos),
            const SizedBox(height: 8),
            Text(_estado, style: Theme.of(context).textTheme.bodySmall),
            const SizedBox(height: 8),
            if (_codigo != null)
              SelectableText(_codigo!,
                  textAlign: TextAlign.center,
                  style: Theme.of(context).textTheme.headlineMedium?.copyWith(letterSpacing: 4))
            else if (_qr != null)
              Center(
                child: Container(
                  color: Colors.white,
                  padding: const EdgeInsets.all(8),
                  child: Image.memory(_qr!, width: 240, gaplessPlayback: true),
                ),
              ),
            if (!kIsWeb && !wa)
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: Text('Desde este mismo teléfono no se puede escanear: abre la web de Halo en tu PC '
                    '(Ajustes › Tu PC › Usar en la web) y escanéalo desde ahí.'),
              ),
            if (wa && _codigo == null) ...[
              const SizedBox(height: 12),
              const Text('¿Estás en el mismo teléfono? Vincúlalo con tu número:'),
              Row(children: [
                Expanded(
                  child: TextField(
                    controller: _numero,
                    keyboardType: TextInputType.phone,
                    decoration: const InputDecoration(hintText: 'Tu número con código de país'),
                  ),
                ),
                TextButton(onPressed: _conNumero, child: const Text('Pedir código')),
              ]),
              const Text('Luego en WhatsApp: Dispositivos vinculados › Vincular › Vincular con número de teléfono.',
                  style: TextStyle(fontSize: 12)),
            ],
          ],
        ]),
      ),
      actions: [TextButton(onPressed: () => Navigator.pop(context), child: Text(_listo ? 'Listo' : 'Cerrar'))],
    );
  }
}
