import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:wakelock_plus/wakelock_plus.dart';

import '../main.dart';
import '../servicios/conexion.dart';

enum _Fase { iniciando, escuchando, pensando, hablando, silenciada, reconectando, guardando, terminada }

class _Turno {
  final bool usuario;
  String texto;
  _Turno(this.usuario, this.texto);
}

/// Llamada de voz manos libres con el asistente: hablas, te contesta en voz alta,
/// y al colgar se guarda un resumen y lo que contaste en la memoria.
class LlamadaPantalla extends StatefulWidget {
  final Servicios s;
  const LlamadaPantalla(this.s, {super.key});

  /// Si una llamada termino sin conexion, se guarda al volver a conectar.
  static Future<void> guardarPendientes(Servicios s) async {
    for (final desde in s.ajustes.llamadasPendientes) {
      try {
        await s.conexion.post('/llamada/fin', {'desde': desde}, espera: const Duration(seconds: 90));
        await s.ajustes.quitarLlamadaPendiente(desde);
      } catch (_) {
        return; // se reintenta en la proxima conexion
      }
    }
  }

  @override
  State<LlamadaPantalla> createState() => _LlamadaPantallaState();
}

class _LlamadaPantallaState extends State<LlamadaPantalla> {
  _Fase _fase = _Fase.iniciando;
  final DateTime _inicio = DateTime.now();
  final List<_Turno> _turnos = [];
  final _scroll = ScrollController();
  String _parcial = '';
  String? _aviso;
  Timer? _reloj;
  bool _activa = true;
  bool _silenciada = false;
  int _silencios = 0;
  int _fallosRapidos = 0;
  void Function()? _interrumpir;
  Map<String, dynamic>? _resultado;
  String? _errorGuardar;

  Conexion get _c => widget.s.conexion;

  @override
  void initState() {
    super.initState();
    WakelockPlus.enable().catchError((_) {});
    _reloj = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted && _activa) setState(() {});
    });
    WidgetsBinding.instance.addPostFrameCallback((_) => _bucle());
  }

  @override
  void dispose() {
    _reloj?.cancel();
    if (_activa) unawaited(_colgar(desdeDispose: true));
    WakelockPlus.disable().catchError((_) {});
    super.dispose();
  }

  void _set(VoidCallback f) {
    if (mounted) setState(f);
  }

  // ------------------------------------------------------------------ modelo
  String _modelo() {
    final listos = _c.proveedoresListos.map((e) => e.key).toSet();
    final elegido = widget.s.ajustes.proveedorLlamada;
    if (elegido.isNotEmpty && listos.contains(elegido)) return elegido;
    if (listos.contains('rapido')) return 'rapido'; // el mas fluido para conversar
    return '';
  }

  String _nombreModelo(String k) =>
      k.isEmpty ? 'Principal' : ((_c.proveedores[k] as Map?)?['nombre'] ?? k).toString();

  // ------------------------------------------------------------------ bucle de la llamada
  Future<void> _bucle() async {
    try {
      if (!await widget.s.voz.iniciarReconocimiento()) {
        _set(() => _aviso = 'Este telefono no tiene reconocimiento de voz disponible.');
        return;
      }
    } catch (e) {
      _set(() => _aviso = 'Activa el permiso del microfono para Halo Stack.');
      return;
    }
    if (await _esperarConexion()) {
      _set(() => _fase = _Fase.hablando);
      await widget.s.voz.decirYEsperar('Hola, te escucho.');
    }
    while (_activa && mounted) {
      if (_silenciada) {
        await Future.delayed(const Duration(milliseconds: 250));
        continue;
      }
      if (!await _esperarConexion()) continue;
      _set(() {
        _fase = _Fase.escuchando;
        _parcial = '';
      });
      final t0 = DateTime.now();
      String texto;
      try {
        texto = await widget.s.voz.escuchar((p) => _set(() => _parcial = p), sinPitidos: true,
            pausa: const Duration(milliseconds: 1200));
      } catch (e) {
        _set(() => _aviso = '$e');
        await Future.delayed(const Duration(seconds: 1));
        continue;
      }
      if (!_activa || !mounted) break;
      _set(() => _parcial = '');
      if (_silenciada) continue;
      texto = texto.trim();
      if (texto.isEmpty) {
        // el microfono se cerro sin oir nada: reintento sin quedar en un bucle loco
        if (DateTime.now().difference(t0).inMilliseconds < 600) {
          _fallosRapidos++;
          await Future.delayed(Duration(milliseconds: 300 * _fallosRapidos.clamp(1, 10)));
          if (_fallosRapidos == 8) {
            _set(() => _aviso = 'El microfono esta ocupado por otra app. Cierrala y sigue hablando.');
          }
          continue;
        }
        _fallosRapidos = 0;
        _silencios++;
        if (_silencios == 10) {
          _set(() => _fase = _Fase.hablando);
          await widget.s.voz.decirYEsperar('¿Sigues ahí?');
        } else if (_silencios >= 16) {
          _set(() => _fase = _Fase.hablando);
          await widget.s.voz.decirYEsperar('Bueno, cuelgo por ahora. ¡Hasta luego!');
          await _colgar();
          break;
        }
        continue;
      }
      _fallosRapidos = 0;
      _silencios = 0;
      _set(() {
        _aviso = null;
        _turnos.add(_Turno(true, texto));
      });
      _abajo();
      if (_esDespedida(texto)) {
        _set(() => _fase = _Fase.hablando);
        await widget.s.voz.decirYEsperar('¡Hasta luego! Ya guardo lo que hablamos.');
        await _colgar();
        break;
      }
      await _responder(texto);
    }
  }

  /// Espera a la PC (hasta 20 s); avisa si no llega.
  Future<bool> _esperarConexion() async {
    if (_c.estado == EstadoConexion.conectado) return true;
    _set(() => _fase = _Fase.reconectando);
    for (var i = 0; i < 80 && _activa; i++) {
      if (_c.estado == EstadoConexion.conectado) {
        _set(() => _aviso = null);
        return true;
      }
      if (i == 0 && _c.estado == EstadoConexion.desconectado) unawaited(_c.reiniciar());
      await Future.delayed(const Duration(milliseconds: 250));
    }
    if (_activa) {
      _set(() => _aviso = 'No llego a tu PC. Revisa que este encendida y con Tailscale.');
      await widget.s.voz.decirYEsperar('No logro conectar con tu computadora, sigo intentando.');
    }
    return false;
  }

  Future<void> _responder(String texto) async {
    _set(() => _fase = _Fase.pensando);
    final turno = _Turno(false, '');
    _set(() => _turnos.add(turno));
    final voz = widget.s.voz;
    final (id, eventos) = _c.preguntar(texto, origen: 'llamada', proveedor: _modelo());
    final listo = Completer<void>();
    var interrumpida = false;
    String? error;
    _interrumpir = () {
      interrumpida = true;
      _c.cancelar(id);
      unawaited(voz.callar());
      if (!listo.isCompleted) listo.complete();
    };
    final sub = eventos.listen((ev) {
      if (interrumpida) return;
      switch (ev.tipo) {
        case 'delta':
          if (_fase == _Fase.pensando) _set(() => _fase = _Fase.hablando);
          voz.alimentar(ev.texto);
          _set(() => turno.texto += ev.texto);
          _abajo();
          break;
        case 'fin':
          if (turno.texto.isEmpty && ev.texto.isNotEmpty) {
            voz.alimentar(ev.texto);
            _set(() => turno.texto = ev.texto);
          }
          voz.terminarFrases();
          if (!listo.isCompleted) listo.complete();
          break;
        case 'error':
          error = ev.texto;
          if (!listo.isCompleted) listo.complete();
          break;
        case 'cancelado':
          if (!listo.isCompleted) listo.complete();
          break;
      }
    }, onDone: () {
      if (!listo.isCompleted) listo.complete();
    });
    await listo.future;
    await sub.cancel();
    if (error != null && !interrumpida) {
      _set(() => turno.texto = error!);
      await voz.callar();
      await voz.decirYEsperar(_c.estado == EstadoConexion.conectado
          ? 'Perdón, tuve un problema para responder. ¿Me lo repites?'
          : 'Se cortó la conexión con tu computadora. Dame un momento.');
    } else if (!interrumpida) {
      if (_fase == _Fase.pensando) _set(() => _fase = _Fase.hablando);
      await voz.terminado();
    }
    if (interrumpida && turno.texto.isNotEmpty) _set(() => turno.texto += ' …');
    _interrumpir = null;
  }

  static final _despedida = RegExp(
      r'^(ok(ay)?,? )?(bueno,? )?(adios|adiós|chao|chau|bye|hasta luego|hasta pronto|nos vemos|cuelga|puedes colgar|'
      r'eso es todo|ya terminé|ya termine|termina la llamada|colgar)\b',
      caseSensitive: false);

  bool _esDespedida(String t) {
    final limpio = t.toLowerCase().replaceAll(RegExp(r'[¡!¿?.,]'), '').trim();
    return limpio.split(RegExp(r'\s+')).length <= 6 && _despedida.hasMatch(limpio);
  }

  // ------------------------------------------------------------------ controles
  void _tocar() {
    if (_fase == _Fase.pensando || _fase == _Fase.hablando) {
      HapticFeedback.lightImpact();
      _interrumpir?.call();
      unawaited(widget.s.voz.callar());
    }
  }

  Future<void> _silenciar() async {
    HapticFeedback.selectionClick();
    final nuevo = !_silenciada;
    _set(() {
      _silenciada = nuevo;
      _fase = nuevo ? _Fase.silenciada : _Fase.escuchando;
    });
    if (nuevo) {
      _interrumpir?.call();
      await widget.s.voz.cancelarEscucha();
      await widget.s.voz.callar();
    }
  }

  Future<void> _colgar({bool desdeDispose = false}) async {
    if (!_activa) return;
    _activa = false;
    _reloj?.cancel();
    if (!desdeDispose) HapticFeedback.mediumImpact();
    _interrumpir?.call();
    await widget.s.voz.cancelarEscucha();
    await widget.s.voz.callar();
    final desde = _inicio.millisecondsSinceEpoch / 1000.0;
    final hubo = _turnos.any((t) => t.usuario);
    if (!hubo) {
      _set(() => _fase = _Fase.terminada);
      return;
    }
    _set(() => _fase = _Fase.guardando);
    try {
      final r = await _c.post('/llamada/fin', {'desde': desde, 'hasta': DateTime.now().millisecondsSinceEpoch / 1000.0},
          espera: const Duration(seconds: 90));
      _set(() {
        _resultado = Map<String, dynamic>.from(r as Map);
        _fase = _Fase.terminada;
      });
    } catch (e) {
      await widget.s.ajustes.agregarLlamadaPendiente(desde);
      _set(() {
        _errorGuardar = 'La conversacion quedo guardada en tu PC. Los recuerdos se sacan solos '
            'en cuanto la app vuelva a conectar.';
        _fase = _Fase.terminada;
      });
    }
  }

  void _abajo() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(_scroll.position.maxScrollExtent,
            duration: const Duration(milliseconds: 200), curve: Curves.easeOut);
      }
    });
  }

  String get _duracion {
    final d = DateTime.now().difference(_inicio);
    return '${d.inMinutes.toString().padLeft(2, '0')}:${(d.inSeconds % 60).toString().padLeft(2, '0')}';
  }

  // ------------------------------------------------------------------ pantalla
  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: !_activa,
      onPopInvokedWithResult: (hizoPop, _) {
        if (!hizoPop) _colgar();
      },
      child: Scaffold(
        backgroundColor: const Color(0xFF0E1513),
        body: SafeArea(
          child: _fase == _Fase.guardando || _fase == _Fase.terminada ? _final(context) : _enLlamada(context),
        ),
      ),
    );
  }

  Widget _enLlamada(BuildContext context) {
    final tema = Theme.of(context);
    final (icono, estado, color) = switch (_fase) {
      _Fase.iniciando => (Icons.call, 'Llamando...', Colors.white70),
      _Fase.escuchando => (Icons.mic, 'Te escucho...', Colors.greenAccent),
      _Fase.pensando => (Icons.more_horiz, 'Pensando...  (toca para interrumpir)', Colors.amberAccent),
      _Fase.hablando => (Icons.graphic_eq, 'Hablando...  (toca para interrumpir)', Colors.lightBlueAccent),
      _Fase.silenciada => (Icons.mic_off, 'Microfono silenciado', Colors.redAccent),
      _Fase.reconectando => (Icons.wifi_find, 'Conectando con tu PC...', Colors.orangeAccent),
      _ => (Icons.call_end, '', Colors.white70),
    };
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: _tocar,
      child: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
          child: Row(children: [
            Text(_duracion, style: tema.textTheme.titleMedium?.copyWith(color: Colors.white70)),
            const Spacer(),
            PopupMenuButton<String>(
              tooltip: 'Modelo de la llamada',
              onSelected: (v) async {
                await widget.s.ajustes.setProveedorLlamada(v);
                _set(() {});
              },
              itemBuilder: (_) => [
                PopupMenuItem(value: '', child: Text('Automatico (${_nombreModelo(_modelo())})')),
                for (final e in _c.proveedoresListos) PopupMenuItem(value: e.key, child: Text(_nombreModelo(e.key))),
              ],
              child: Chip(
                visualDensity: VisualDensity.compact,
                avatar: const Icon(Icons.memory, size: 16),
                label: Text(_nombreModelo(_modelo())),
              ),
            ),
          ]),
        ),
        const SizedBox(height: 24),
        AnimatedContainer(
          duration: const Duration(milliseconds: 300),
          width: _fase == _Fase.hablando ? 150 : 132,
          height: _fase == _Fase.hablando ? 150 : 132,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: color.withValues(alpha: 0.14),
            border: Border.all(color: color.withValues(alpha: 0.8), width: 3),
          ),
          child: Icon(icono, size: 56, color: color),
        ),
        const SizedBox(height: 14),
        Text('Halo', style: tema.textTheme.headlineSmall?.copyWith(color: Colors.white)),
        const SizedBox(height: 4),
        Text(estado, style: tema.textTheme.bodyMedium?.copyWith(color: color)),
        if (_aviso != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 10, 24, 0),
            child: Text(_aviso!, textAlign: TextAlign.center, style: const TextStyle(color: Colors.orangeAccent)),
          ),
        const SizedBox(height: 12),
        Expanded(
          child: ListView(
            controller: _scroll,
            padding: const EdgeInsets.symmetric(horizontal: 20),
            children: [
              for (final t in _turnos.length > 12 ? _turnos.sublist(_turnos.length - 12) : _turnos)
                if (t.texto.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 5),
                    child: Text(
                      t.texto,
                      textAlign: t.usuario ? TextAlign.right : TextAlign.left,
                      style: TextStyle(color: t.usuario ? Colors.white : Colors.white70, fontSize: 15),
                    ),
                  ),
              if (_parcial.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 5),
                  child: Text(_parcial,
                      textAlign: TextAlign.right,
                      style: const TextStyle(color: Colors.white54, fontSize: 15, fontStyle: FontStyle.italic)),
                ),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(32, 8, 32, 28),
          child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
            _boton(
              icono: _silenciada ? Icons.mic_off : Icons.mic_none,
              texto: _silenciada ? 'Activar' : 'Silenciar',
              color: _silenciada ? Colors.white : Colors.white24,
              colorIcono: _silenciada ? Colors.black : Colors.white,
              alTocar: _silenciar,
            ),
            _boton(
              icono: Icons.call_end,
              texto: 'Colgar',
              color: Colors.redAccent.shade700,
              colorIcono: Colors.white,
              grande: true,
              alTocar: _colgar,
            ),
          ]),
        ),
      ]),
    );
  }

  Widget _boton(
      {required IconData icono,
      required String texto,
      required Color color,
      required Color colorIcono,
      required VoidCallback alTocar,
      bool grande = false}) {
    final lado = grande ? 76.0 : 62.0;
    return Column(mainAxisSize: MainAxisSize.min, children: [
      SizedBox(
        width: lado,
        height: lado,
        child: RawMaterialButton(
          onPressed: alTocar,
          shape: const CircleBorder(),
          fillColor: color,
          elevation: 0,
          child: Icon(icono, color: colorIcono, size: grande ? 34 : 28),
        ),
      ),
      const SizedBox(height: 6),
      Text(texto, style: const TextStyle(color: Colors.white70, fontSize: 12)),
    ]);
  }

  Widget _final(BuildContext context) {
    final tema = Theme.of(context);
    final r = _resultado;
    final hechos = List<String>.from((r?['hechos'] as List?) ?? []);
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        const SizedBox(height: 24),
        Icon(_fase == _Fase.guardando ? Icons.hourglass_top : Icons.call_end, size: 56, color: Colors.white70),
        const SizedBox(height: 12),
        Text(
          _fase == _Fase.guardando ? 'Guardando lo que hablamos...' : 'Llamada terminada · $_duracion',
          textAlign: TextAlign.center,
          style: tema.textTheme.titleLarge?.copyWith(color: Colors.white),
        ),
        const SizedBox(height: 20),
        if (_fase == _Fase.guardando) const LinearProgressIndicator(),
        if (_errorGuardar != null) Text(_errorGuardar!, style: const TextStyle(color: Colors.orangeAccent)),
        if (r != null && r['resumen'] != null) ...[
          Text('Resumen', style: tema.textTheme.labelLarge?.copyWith(color: Colors.white70)),
          const SizedBox(height: 4),
          Text('${r['resumen']}', style: const TextStyle(color: Colors.white)),
          const SizedBox(height: 16),
        ],
        if (hechos.isNotEmpty) ...[
          Text('Lo que aprendi', style: tema.textTheme.labelLarge?.copyWith(color: Colors.white70)),
          for (final h in hechos)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('• $h', style: const TextStyle(color: Colors.white)),
            ),
        ],
        if (_fase == _Fase.terminada && r != null && r['resumen'] == null && hechos.isEmpty)
          const Text('No hubo nada nuevo que recordar.', style: TextStyle(color: Colors.white70)),
        const Spacer(),
        if (_fase == _Fase.terminada)
          FilledButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Listo')),
      ]),
    );
  }
}
