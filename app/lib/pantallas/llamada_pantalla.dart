import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:wakelock_plus/wakelock_plus.dart';

import '../main.dart';
import 'barra_carga.dart';
import 'consulta_asistida.dart';
import '../servicios/conexion.dart';
import '../servicios/microfono.dart';
import '../servicios/auricular.dart';
import '../servicios/reproductor.dart';
import '../servicios/segundo_plano.dart';

enum _Fase { preparando, iniciando, escuchando, pensando, hablando, silenciada, reconectando, guardando, terminada, volviendo }

class _Turno {
  final bool usuario;
  String texto;
  _Turno(this.usuario, this.texto);
}

/// Llamada de voz manos libres con Halo.
///
/// El microfono queda abierto toda la llamada y un detector de voz propio decide cuando
/// terminaste de hablar (espera una pausa real, no corta a media frase). Tu voz se
/// transcribe en la PC con Whisper (mucho mas preciso que el reconocedor del telefono).
/// Si sigues hablando mientras Halo piensa, junta todo en una sola frase en vez de
/// interrumpirte. Al colgar se guarda un resumen y lo que contaste.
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
  _Fase _fase = _Fase.preparando;
  Map<String, dynamic>? _prep; // avance de la PC al preparar la llamada o al volver despues de colgar
  bool _saltarEspera = false;
  final DateTime _inicio = DateTime.now();
  final List<_Turno> _turnos = [];
  final _scroll = ScrollController();
  final _mic = Microfono();
  final _rep = Reproductor(); // voz natural de la PC
  bool _enOreja = false; // telefono pegado a la oreja: la voz sale por el auricular
  int _turnoRep = 0;
  Map<String, dynamic>? _vozCfg;
  late final DetectorVoz _det;
  Timer? _vigia;
  String? _aviso;
  bool _activa = true;
  double _nivel = 0;

  // turno en curso
  BytesBuilder? _grabando; // audio de lo que estas diciendo ahora
  Uint8List? _ultimoAudio; // ultimo turno enviado (por si sigues hablando y hay que juntarlo)
  bool _continuando = false; // empezaste a hablar mientras Halo pensaba
  String? _idActual;
  StreamSubscription<Evento>? _sub;
  bool _respuestaTerminada = true;
  _Turno? _turnoUsuario;
  _Turno? _turnoHalo;
  Uint8List? _pendienteEnvio; // turno que no se pudo mandar por falta de conexion
  bool _reenviado = false; // ese turno ya se mando otra vez tras un corte: no se repite sin fin
  String? _pendienteId; // el id con que ya se habia mandado: la PC no lo hace dos veces
  bool _enTelefono = false; // hay una llamada telefonica ahora mismo
  bool _pausaTelefono = false; // entro una llamada telefonica: Halo espera callado hasta que termine
  DateTime _ignorarHasta = DateTime.now();
  DateTime _ultimaVoz = DateTime.now();
  // diagnostico del microfono (se manda a la PC para encontrar fallas)
  int _bytesMic = 0;
  double _nivelMax = 0;
  DateTime _enviadoEn = DateTime(2000); // cuando se mando tu ultimo turno
  DateTime? _sinSonarDesde; // en "hablando" pero sin audio sonando
  int _reaperturas = 0;
  bool _preguntoSiSigue = false;
  bool _reemplazarUsuario = false; // al juntar dos partes, se reemplaza el texto anterior
  bool _despidiendo = false;
  late final Future<void> _proteccion; // el servicio de Android que mantiene la llamada con la pantalla apagada
  bool _transcrito = true; // la PC ya oyo tu ultimo turno
  DateTime _hablandoDesde = DateTime.now();

  Map<String, dynamic>? _resultado;
  String? _errorGuardar;

  Conexion get _c => widget.s.conexion;

  bool get _usaPc => _c.vozPc && widget.s.ajustes.vozPc && _c.estado == EstadoConexion.conectado;

  /// Suena algo ahora mismo (voz de la PC o del telefono).
  bool get _sonando => _rep.sonando || widget.s.voz.hablando;

  /// Hay voz sonando o por llegar.
  bool get _hablandoAhora => _rep.hablando || widget.s.voz.hablando;

  /// La voz de la PC llega DESPUES del texto (se genera aparte): hasta su "audio_fin" no se vuelve a escuchar.
  /// Antes, si la voz tardaba mas de 4 s, se daba por perdida y Halo se quedaba escuchando sin leer la respuesta.
  bool _vozPorLlegar = false;
  DateTime? _finEn;

  bool get _esperandoVoz =>
      _vozPorLlegar && (_finEn == null || DateTime.now().difference(_finEn!) < const Duration(seconds: 75));

  void _audio(Evento ev) {
    if (ev.tipo == 'audio') {
      final pcm = base64Decode(ev.datos['pcm'] as String);
      _rep.agregar(_turnoRep, ev.datos['n'] as int, pcm, (ev.datos['tasa'] as num?)?.toInt() ?? 24000);
    } else if (ev.tipo == 'audio_fin') {
      _vozPorLlegar = false;
      _rep.terminar(_turnoRep, (ev.datos['n'] as num?)?.toInt() ?? 0);
    }
  }

  @override
  void initState() {
    super.initState();
    widget.s.actualizador.enLlamada = true; // no se actualiza en medio de una llamada
    _det = DetectorVoz(silencioFin: Duration(milliseconds: (widget.s.ajustes.pausaLlamada * 1000).round()));
    _det.alEmpezar = _alEmpezar;
    _det.alConfirmar = _alConfirmar;
    _det.alAudio = (t) {
      _grabando?.add(t);
    };
    _det.alTerminar = _alTerminar;
    _det.alNivel = (n) {
      if (n > _nivelMax) _nivelMax = n;
      if ((n - _nivel).abs() > 0.05 && mounted) setState(() => _nivel = n);
    };
    WakelockPlus.enable().catchError((_) {});
    // la llamada sigue con la pantalla apagada o en otra app (Waze...): Android no corta el microfono ni el audio
    _proteccion = SegundoPlano.iniciarLlamada();
    Auricular.alCambiar = (cerca) {
      unawaited(_rep.rutaOreja(cerca));
      _enOreja = cerca; // tambien con la pantalla apagada (junto a la oreja)
      if (mounted) setState(() {});
      _diag('oreja');
    };
    Auricular.alAudio = (info) => _diag('audio_nativo', info);
    Auricular.alTelefono = _telefono;
    _rep.alError = (e) => _diag('audio_error', {'error': e});
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      await Future.delayed(const Duration(milliseconds: 150)); // despues de preparar el reproductor
      unawaited(Auricular.llamada(true));
      _empezar();
    });
  }

  @override
  void dispose() {
    _vigia?.cancel();
    if (_activa) unawaited(_colgar(desdeDispose: true));
    unawaited(_mic.liberar());
    unawaited(_rep.liberar());
    Auricular.alCambiar = null;
    Auricular.alAudio = null;
    Auricular.alTelefono = null;
    unawaited(Auricular.llamada(false));
    if (!widget.s.ajustes.pantallaEncendida) WakelockPlus.disable().catchError((_) {});
    unawaited(SegundoPlano.terminarLlamada(seguir: widget.s.seguirDeFondo));
    widget.s.actualizador.enLlamada = false;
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
    return 'auto'; // la PC elige el modelo mas rapido y eficiente para cada pregunta
  }

  String _nombreModelo(String k) => k.isEmpty
      ? 'Principal'
      : k == 'auto'
          ? 'Automatico'
          : ((_c.proveedores[k] as Map?)?['nombre'] ?? k).toString();

  // ------------------------------------------------------------------ arranque
  /// Antes de abrir el microfono: la PC aparta el modelo grande de la tarjeta de video y deja lista tu voz y
  /// el oido (Whisper), para que nada se entrecorte. Se ve el avance; si la PC no lo sabe hacer, se sigue.
  Future<void> _prepararPc() async {
    if (_c.estado != EstadoConexion.conectado) return;
    try {
      final r = await _c.post('/llamada/preparar', {}, espera: const Duration(seconds: 10));
      _set(() => _prep = Map<String, dynamic>.from(r as Map));
    } catch (_) {
      return; // PC vieja o sin conexion: la llamada empieza igual
    }
    final hasta = DateTime.now().add(const Duration(seconds: 150));
    while (mounted && _activa && !_saltarEspera && DateTime.now().isBefore(hasta)) {
      await Future.delayed(const Duration(milliseconds: 700));
      try {
        final r = Map<String, dynamic>.from(await _c.get('/llamada/preparacion') as Map);
        _set(() => _prep = r);
        if (r['fase'] != 'preparando') break;
      } catch (_) {}
    }
  }

  Future<void> _empezar() async {
    _set(() => _fase = _Fase.preparando);
    await _prepararPc();
    if (!mounted || !_activa) return;
    _set(() => _fase = _Fase.iniciando);
    if (!await _mic.permiso()) {
      _set(() => _aviso = 'Halo Stack necesita permiso de microfono. Activalo en Ajustes de Android.');
      return;
    }
    if (!mounted || !_activa) return; // colgaste mientras tanto
    // la primera vez, el permiso se da recien ahora y antes Android no dejo arrancar la proteccion con la pantalla apagada
    unawaited(_proteccion.then((_) async {
      if (_activa && !SegundoPlano.activo) await SegundoPlano.iniciarLlamada();
    }));
    try {
      await _mic.abrir(_alMic);
    } catch (e) {
      _set(() => _aviso = 'No pude abrir el microfono: $e');
      return;
    }
    if (!mounted || !_activa) {
      unawaited(_mic.cerrar());
      return;
    }
    _vigia = Timer.periodic(const Duration(milliseconds: 100), (_) => _vigilar());
    _decir('Hola, te escucho.');
    unawaited(_revisarMicrofono());
  }

  void _alMic(Uint8List datos) {
    _bytesMic += datos.length;
    if (!_activa || _fase == _Fase.silenciada || DateTime.now().isBefore(_ignorarHasta)) return;
    if (_fase == _Fase.hablando && !widget.s.ajustes.interrumpirConVoz) return; // no confundir su propia voz
    // pegado a la oreja la voz de Halo sale por el auricular, a centimetros del microfono: su propio eco cortaba
    // la respuesta a los 0.3 s ("Halo se queda callado en la oreja"). Ahi no se interrumpe con la voz: separa el
    // telefono o toca la pantalla para cortarla.
    if (_fase == _Fase.hablando && _enOreja) return;
    _det.agregar(datos);
  }

  /// Vigila el microfono toda la llamada. En algunos telefonos (Samsung en modo llamada) Android lo deja
  /// mudo cuando empieza a sonar la voz de Halo: si pasan 2 s sin audio, se vuelve a abrir solo.
  /// A la PC le llega un resumen (para encontrar fallas) a los 4 s, a los 15 s y en cada reapertura.
  Future<void> _revisarMicrofono() async {
    var ultimo = _bytesMic;
    var quieto = 0; // segundos sin audio nuevo
    for (var seg = 1; _activa; seg++) {
      await Future.delayed(const Duration(seconds: 1));
      if (!_activa || !mounted) return;
      if (_fase == _Fase.silenciada) {
        ultimo = _bytesMic;
        quieto = 0;
        continue;
      }
      quieto = _bytesMic == ultimo ? quieto + 1 : 0;
      ultimo = _bytesMic;
      if (seg == 4 || seg == 15) _diag('revision');
      if (quieto >= 2) {
        if (_reaperturas >= 30) {
          _set(() => _aviso = 'El microfono no esta mandando sonido. Cierra otras apps que lo usen y vuelve a llamar.');
          continue;
        }
        _reaperturas++;
        _diag('microfono_detenido');
        await _mic.cerrar();
        try {
          await _mic.abrir(_alMic);
          if (_aviso != null && _aviso!.startsWith('El microfono')) _set(() => _aviso = null);
        } catch (e) {
          _set(() => _aviso = 'No pude abrir el microfono: $e');
        }
        quieto = 0;
      }
    }
  }

  void _diag(String evento, [Map? extra]) {
    _c.mandar({
      if (extra != null) ...extra.map((k, v) => MapEntry('$k', v)),
      'nativo': _rep.nativo,
      't': 'diag',
      'evento': evento,
      'bytes_mic': _bytesMic,
      'nivel_max': double.parse(_nivelMax.toStringAsFixed(2)),
      'fase': _fase.name,
      'reproductor': _rep.sonando,
      'voz_pc': _usaPc,
      'en_oreja': _enOreja,
      'reaperturas': _reaperturas,
    });
  }

  /// Habla una frase local (saludo, avisos) y luego vuelve a escuchar.
  void _decir(String texto) {
    if (_enTelefono) return _pausar(); // no habla encima de tu llamada
    _respuestaTerminada = true;
    _hablandoDesde = DateTime.now();
    _set(() => _fase = _Fase.hablando);
    _det
      ..reiniciar()
      ..estricto = true;
    if (_usaPc) {
      _turnoRep = _rep.empezar();
      final (_, eventos) = _c.decir(texto);
      eventos.listen(_audio, onError: (_) {});
    } else {
      unawaited(widget.s.voz.hablar(texto));
    }
  }

  Future<void> _decirYEsperar(String texto) async {
    _decir(texto);
    await Future.delayed(const Duration(milliseconds: 300));
    for (var i = 0; i < 150 && (_hablandoAhora || DateTime.now().difference(_hablandoDesde).inMilliseconds < 600); i++) {
      await Future.delayed(const Duration(milliseconds: 100));
    }
  }

  // ------------------------------------------------------------------ detector de voz
  void _alEmpezar(Uint8List previo) {
    _ultimaVoz = DateTime.now();
    _grabando = BytesBuilder(copy: false)..add(previo);
    // si vuelves a hablar enseguida (1.5 s) es que estabas terminando la idea: se junta todo. Si pasa mas, la
    // respuesta ya viene en camino: no se cancela (antes "¿me oyes?" repetido la cancelaba una y otra vez y
    // Halo nunca llegaba a contestar)
    if (_fase == _Fase.pensando &&
        DateTime.now().difference(_enviadoEn) < const Duration(milliseconds: 1500)) {
      _continuando = true;
    }
  }

  void _alConfirmar() {
    _ultimaVoz = DateTime.now();
    if (_fase == _Fase.pensando && _continuando) {
      // seguias hablando: se cancela la respuesta y se junta todo en un solo turno
      _diag('junta_turnos');
      _cancelarRespuesta();
      final antes = _ultimoAudio;
      if (antes != null) {
        final junto = BytesBuilder(copy: false)
          ..add(antes)
          ..add(Uint8List(6400)) // 200 ms de pausa entre las dos partes
          ..add(_grabando?.takeBytes() ?? Uint8List(0));
        _grabando = junto;
      }
      _set(() {
        if (_turnoHalo != null) _turnos.remove(_turnoHalo);
        _turnoHalo = null;
        final previos = _turnos.where((t) => t.usuario);
        if (previos.isNotEmpty) {
          _turnoUsuario = previos.last;
          _reemplazarUsuario = true;
        }
        _fase = _Fase.escuchando;
      });
    } else if (_fase == _Fase.hablando) {
      // posible interrupcion con la voz: no se corta nada todavia. Primero se transcribe lo que dijiste; si era
      // silencio, ruido, el eco de la voz de Halo o un "¿qué?" suelto, Halo sigue con lo que estaba haciendo
      // (antes se cancelaba al primer sonido y se perdian tareas a medias, como un borrador de correo)
      _diag('voz_posible');
    }
  }

  void _alTerminar(bool valido) {
    final audio = _grabando?.takeBytes();
    _grabando = null;
    final continuacion = _continuando;
    _continuando = false;
    if (!valido || audio == null) return; // tos, golpe, ruido corto
    if (_fase == _Fase.pensando && continuacion) return; // ruido mientras pensaba: sigue la respuesta
    if ((_fase == _Fase.pensando || _fase == _Fase.hablando) && widget.s.ajustes.interrumpirConVoz) {
      // le dijiste algo mientras pensaba o hablaba: se transcribe aparte y solo si de verdad dijiste otra cosa
      // reemplaza a la respuesta en curso
      _enviarCandidato(audio);
      return;
    }
    if (_fase != _Fase.escuchando) return;
    _reenviado = false;
    _enviar(audio);
  }

  static final _parar = RegExp(r'^(para|parar|detente|cállate|callate|espera|stop|ya|basta|no)\b', caseSensitive: false);

  /// Palabras de un texto, sin acentos ni signos (para comparar lo que dijiste con lo que decia Halo).
  static Set<String> _palabras(String t) {
    const de = 'áéíóúüñ', a = 'aeiouun';
    final b = StringBuffer();
    for (final c in t.toLowerCase().split('')) {
      final i = de.indexOf(c);
      b.write(i >= 0 ? a[i] : c);
    }
    return b.toString().split(RegExp(r'[^a-z0-9]+')).where((w) => w.length > 1).toSet();
  }

  /// true si lo transcrito es casi lo mismo que Halo estaba diciendo: el microfono oyo su propia voz.
  bool _esEco(String texto) {
    final suyo = _palabras(_turnoHalo?.texto ?? '');
    final mio = _palabras(texto);
    if (mio.isEmpty || suyo.isEmpty) return false;
    return mio.where(suyo.contains).length >= (mio.length * 0.6).ceil();
  }

  /// Lo que dijiste mientras Halo pensaba o hablaba: se manda aparte. Si sale vacio (silencio o ruido), es el eco
  /// de Halo o una o dos palabras sueltas que no son "para"/"espera", la respuesta en curso sigue. Si es otra
  /// cosa de verdad, se cancela la anterior y sigue esta.
  void _enviarCandidato(Uint8List audio) {
    if (_c.estado != EstadoConexion.conectado) return;
    final conVoz = _usaPc;
    _diag('candidato', {'audio_ms': audio.length ~/ 32});
    final (id, eventos) = _c.audioInicio(origen: 'llamada', proveedor: _modelo(), voz: conVoz);
    for (var i = 0; i < audio.length; i += 32000) {
      _c.audio(Uint8List.sublistView(audio, i, i + 32000 > audio.length ? audio.length : i + 32000));
    }
    _c.audioFin(id);
    final cola = StreamController<Evento>();
    var decidido = false;
    late final StreamSubscription<Evento> sub;
    sub = eventos.listen((ev) {
      if (decidido) {
        if (!cola.isClosed) cola.add(ev);
        return;
      }
      if (ev.tipo == 'transcripcion') {
        decidido = true;
        final texto = ev.texto.trim();
        final pocas = _palabras(texto).length <= 2 && !_parar.hasMatch(texto);
        if (texto.isEmpty || _esEco(texto) || pocas) {
          _diag('candidato_ignorado', {'motivo': texto.isEmpty ? 'vacio' : (_esEco(texto) ? 'eco' : 'pocas_palabras')});
          _c.cancelar(id);
          unawaited(sub.cancel());
          unawaited(cola.close());
          return;
        }
        // de verdad le dijiste otra cosa: lo nuevo reemplaza lo anterior
        _diag('nueva_pregunta');
        HapticFeedback.lightImpact();
        _cancelarRespuesta();
        _ultimoAudio = audio;
        _enviadoEn = DateTime.now();
        _respuestaTerminada = false;
        _set(() {
          if (_turnoHalo != null) _turnos.remove(_turnoHalo);
          _turnoHalo = null;
          _turnoUsuario = _Turno(true, '…');
          _turnos.add(_turnoUsuario!);
          _fase = _Fase.pensando;
        });
        if (conVoz) _turnoRep = _rep.empezar();
        _idActual = id;
        _escuchar(id, cola.stream, conVoz);
        cola.add(ev);
        if (_parar.hasMatch(texto) && _palabras(texto).length <= 2) {
          // "para", "espera": solo callarse y escuchar
          _cancelarRespuesta();
          _volverAEscuchar();
        }
        return;
      }
      if (ev.tipo == 'fin' || ev.tipo == 'error' || ev.tipo == 'cancelado') {
        decidido = true;
        unawaited(sub.cancel());
        unawaited(cola.close());
      }
    }, onDone: () {
      if (!cola.isClosed) unawaited(cola.close());
    });
  }

  // ------------------------------------------------------------------ enviar y recibir
  void _enviar(Uint8List audio, {String? repetir}) {
    _ultimoAudio = audio;
    _enviadoEn = DateTime.now();
    _preguntoSiSigue = false;
    if (_c.estado != EstadoConexion.conectado) {
      _pendienteEnvio = audio;
      _pendienteId = repetir;
      _set(() => _fase = _Fase.reconectando);
      if (_c.estado == EstadoConexion.desconectado) unawaited(_c.reiniciar());
      return;
    }
    _respuestaTerminada = false;
    _set(() {
      _fase = _Fase.pensando;
      if (_reemplazarUsuario && _turnoUsuario != null) {
        _turnoUsuario!.texto = '…';
      } else {
        _turnoUsuario = _Turno(true, '…');
        _turnos.add(_turnoUsuario!);
      }
      _reemplazarUsuario = false;
    });
    _abajo();
    final conVoz = _usaPc;
    if (conVoz) _turnoRep = _rep.empezar();
    _diag('enviado', {'audio_ms': audio.length ~/ 32});
    _transcrito = false;
    final (id, eventos) = _c.audioInicio(repetir: repetir, origen: 'llamada', proveedor: _modelo(), voz: conVoz);
    _idActual = id;
    for (var i = 0; i < audio.length; i += 32000) {
      _c.audio(Uint8List.sublistView(audio, i, i + 32000 > audio.length ? audio.length : i + 32000));
    }
    _c.audioFin(id);
    _escuchar(id, eventos, conVoz);
  }

  /// Lo que contesta Halo (a tu voz o a un resultado de consulta): texto en pantalla, voz y lo que sigue.
  void _escuchar(String id, Stream<Evento> eventos, bool conVoz) {
    final voz = widget.s.voz;
    _vozPorLlegar = conVoz;
    _finEn = null;
    unawaited(_sub?.cancel());
    _sub = eventos.listen((ev) {
      if (id != _idActual) return;
      switch (ev.tipo) {
        case 'transcripcion':
          _reenviado = false;
          _transcrito = true;
          final texto = ev.texto.trim();
          if (texto.isEmpty) {
            _set(() {
              _turnos.remove(_turnoUsuario);
              _turnoUsuario = null;
            });
            return;
          }
          _set(() => _turnoUsuario?.texto = texto);
          _turnoUsuario = null; // el proximo turno es nuevo (salvo que se junte)
          if (_esDespedida(texto)) {
            _cancelarRespuesta();
            _despedirse();
          }
          break;
        case 'delta':
          if (_turnoHalo == null) {
            _turnoHalo = _Turno(false, '');
            _set(() => _turnos.add(_turnoHalo!));
          }
          if (!conVoz) voz.alimentar(ev.texto);
          _set(() => _turnoHalo!.texto += ev.texto);
          _abajo();
          break;
        case 'audio':
        case 'audio_fin':
          _audio(ev);
          break;
        case 'fin':
          if (!conVoz) voz.terminarFrases();
          _respuestaTerminada = true;
          _finEn = DateTime.now();
          if (ev.texto.isEmpty) _vozPorLlegar = false;
          _turnoHalo = null;
          final asis = ev.datos['asistida'];
          if (asis is List && asis.isNotEmpty) {
            // Halo pidio una consulta oficial en vivo: el celular la hace detras de la pantalla mientras hablas
            unawaited(_consultaFondo(asis.map((e) => '$e').toList()));
          }
          if (ev.texto.isEmpty) {
            _diag('fin_sin_texto');
            // no se oyo nada claro: a seguir escuchando
            unawaited(_rep.parar());
            _volverAEscuchar();
          }
          break;
        case 'error':
          _vozPorLlegar = false;
          _diag('respuesta_error', {'error': ev.texto});
          _respuestaTerminada = true;
          _turnoHalo = null;
          final perdido = _ultimoAudio;
          final nollego = _c.estado != EstadoConexion.conectado || ev.datos['perdida'] == true;
          if (nollego && !_transcrito && !_reenviado && perdido != null) {
            // se corto justo al terminar de hablar y la PC no llego a oirlo: se manda solo al volver, no te lo pide otra vez
            _reenviado = true;
            _pendienteEnvio = perdido;
            _pendienteId = id;
            _reemplazarUsuario = _turnoUsuario != null;
            _set(() => _fase = _Fase.reconectando);
            break;
          }
          _set(() => _aviso = ev.texto);
          _decir(_c.estado == EstadoConexion.conectado
              ? 'Perdón, no te entendí bien. ¿Me lo repites?'
              : 'Se cortó la conexión con tu computadora. Dame un momento.');
          break;
        case 'cancelado':
          break;
      }
    });
  }

  bool _consultando = false;

  Future<void> _consultaFondo(List<String> recetas) async {
    if (_consultando) return;
    _consultando = true;
    try {
      final (q, problema) = await consultaEnFondo(widget.s, recetas);
      if (!mounted || !_activa) return;
      // espera a que Halo termine de hablar antes de seguir
      for (var i = 0; i < 120 && (!_respuestaTerminada || _fase == _Fase.hablando); i++) {
        await Future<void>.delayed(const Duration(milliseconds: 500));
      }
      while (_enTelefono && mounted && _activa) {
        await Future<void>.delayed(const Duration(seconds: 1)); // el resultado espera a que cuelgues la otra llamada
      }
      if (!mounted || !_activa) return;
      if (q == null) {
        _decir('No pude terminar la consulta en vivo: ${problema ?? 'no salió el resultado'}.');
      } else {
        _enviarTexto(q, 'Resultado de la consulta en vivo');
      }
    } finally {
      _consultando = false;
    }
  }

  /// Le manda a Halo un texto (no tu voz) dentro de la llamada; la respuesta se oye igual.
  void _enviarTexto(String texto, String etiqueta) {
    if (_c.estado != EstadoConexion.conectado) return;
    _respuestaTerminada = false;
    _set(() {
      _fase = _Fase.pensando;
      _turnoUsuario = _Turno(true, etiqueta);
      _turnos.add(_turnoUsuario!);
      _turnoUsuario = null;
    });
    _abajo();
    final conVoz = _usaPc;
    if (conVoz) _turnoRep = _rep.empezar();
    _transcrito = true; // es texto: la conexion lo reenvia sola
    final (id, eventos) = _c.preguntar(texto, origen: 'llamada', proveedor: _modelo(), voz: conVoz);
    _idActual = id;
    _escuchar(id, eventos, conVoz);
  }

  void _cancelarRespuesta() {
    _vozPorLlegar = false;
    final id = _idActual;
    if (id != null) _c.cancelar(id);
    _idActual = null;
    _respuestaTerminada = true;
    unawaited(_sub?.cancel());
    _sub = null;
    unawaited(widget.s.voz.callar());
    unawaited(_rep.parar());
  }

  void _volverAEscuchar() {
    _det
      ..reiniciar()
      ..estricto = false;
    // cola del eco (en la oreja, el auricular deja mas eco en el microfono)
    _ignorarHasta = DateTime.now().add(Duration(milliseconds: _enOreja ? 500 : 250));
    _ultimaVoz = DateTime.now();
    _set(() => _fase = _Fase.escuchando);
  }

  /// Cada 100 ms: pasa de "pensando" a "hablando" cuando suena la voz, vuelve a escuchar
  /// cuando termina, reintenta envios sin conexion y pregunta si sigues ahi.
  void _vigilar() {
    if (!_activa || _despidiendo) return;
    switch (_fase) {
      case _Fase.iniciando:
        break;
      case _Fase.pensando:
        if (_sonando) {
          _det
            ..reiniciar()
            ..estricto = true;
          _grabando = null;
          _continuando = false;
          _hablandoDesde = DateTime.now();
          _set(() => _fase = _Fase.hablando);
        }
        break;
      case _Fase.hablando:
        // margen para que el motor de voz alcance a empezar antes de volver a escuchar
        if (!_hablandoAhora && _respuestaTerminada && !_esperandoVoz &&
            DateTime.now().difference(_hablandoDesde) > const Duration(milliseconds: 700)) {
          _sinSonarDesde = null;
          _volverAEscuchar();
          break;
        }
        // seguro: si ya termino la respuesta, nada suena ni queda audio por sonar por 4 s
        // (se perdio el aviso de fin), a escuchar. Nunca corta una voz que esta llegando.
        if (_respuestaTerminada && !_sonando && !_rep.tienePendientes && !_esperandoVoz) {
          _sinSonarDesde ??= DateTime.now();
          if (DateTime.now().difference(_sinSonarDesde!) > const Duration(seconds: 4)) {
            _diag('fin_perdido');
            _sinSonarDesde = null;
            unawaited(_rep.parar());
            _volverAEscuchar();
          }
        } else {
          _sinSonarDesde = null;
        }
        break;
      case _Fase.reconectando:
        if (_c.estado == EstadoConexion.conectado) {
          final a = _pendienteEnvio;
          final repetir = _pendienteId;
          _pendienteEnvio = null;
          _pendienteId = null;
          _set(() => _aviso = null);
          // de hace mas de 2 minutos ya no viene al caso: no se manda una orden vieja
          if (a != null && DateTime.now().difference(_enviadoEn) < const Duration(minutes: 2)) {
            _set(() => _fase = _Fase.escuchando);
            _enviar(a, repetir: repetir);
          } else {
            if (_reemplazarUsuario) _set(() => _turnos.remove(_turnoUsuario));
            _reemplazarUsuario = false;
            _volverAEscuchar();
          }
        }
        break;
      case _Fase.escuchando:
        if (_c.estado != EstadoConexion.conectado) {
          _set(() => _fase = _Fase.reconectando);
          break;
        }
        if (_det.hablando) break;
        final callado = DateTime.now().difference(_ultimaVoz);
        if (callado > const Duration(seconds: 60) && !_preguntoSiSigue) {
          _preguntoSiSigue = true;
          _decir('¿Sigues ahí?');
        } else if (callado > const Duration(seconds: 100) && _preguntoSiSigue) {
          _despedirse(texto: 'Bueno, cuelgo por ahora. ¡Hasta luego!');
        }
        break;
      default:
        break;
    }
  }

  Future<void> _despedirse({String texto = '¡Hasta luego! Ya guardo lo que hablamos.'}) async {
    if (!_activa || _despidiendo) return;
    _despidiendo = true;
    _set(() => _fase = _Fase.hablando);
    _det.reiniciar();
    await _decirYEsperar(texto);
    await _colgar();
  }

  static final _despedida = RegExp(
      r'^(ok(ay)?,? )?(bueno,? )?(gracias,? )?(adios|adiós|chao|chau|bye|hasta luego|hasta pronto|nos vemos|'
      r'cuelga|puedes colgar|eso es todo|ya terminé|ya termine|termina la llamada|colgar)\b',
      caseSensitive: false);

  bool _esDespedida(String t) {
    final limpio = t.toLowerCase().replaceAll(RegExp(r'[¡!¿?.,]'), '').trim();
    return limpio.split(RegExp(r'\s+')).length <= 6 && _despedida.hasMatch(limpio);
  }

  // ------------------------------------------------------------------ controles
  void _tocar() {
    if (_fase == _Fase.pensando || _fase == _Fase.hablando) {
      _diag('toque_interrumpe');
      HapticFeedback.lightImpact();
      _cancelarRespuesta();
      _volverAEscuchar();
    }
  }

  /// Una llamada telefonica de verdad: Halo se calla y no escucha ni cuelga por silencio; al terminar, sigue.
  void _telefono(bool ocupado) {
    if (!_activa || _despidiendo) return;
    _enTelefono = ocupado;
    _diag('llamada_telefonica', {'ocupado': ocupado});
    if (ocupado) {
      // preparandose todavia: la pausa llega sola cuando vaya a saludar
      if (_fase == _Fase.silenciada || _fase == _Fase.preparando || _fase == _Fase.iniciando) return;
      _pausar();
    } else if (_pausaTelefono) {
      _pausaTelefono = false;
      _set(() => _aviso = null);
      if (_fase == _Fase.silenciada) _seguir();
    }
  }

  void _pausar() {
    _pausaTelefono = true;
    _cancelarRespuesta();
    _grabando = null;
    _det.reiniciar();
    _set(() {
      _aviso = 'En pausa por tu llamada. Halo sigue cuando termines.';
      _fase = _Fase.silenciada;
    });
  }

  /// Despues de una pausa: lo que quedo sin mandar por un corte sale ahora (no en el proximo corte); si no, a escuchar.
  void _seguir() {
    if (_pendienteEnvio != null) {
      _set(() => _fase = _Fase.reconectando);
    } else {
      _volverAEscuchar();
    }
  }

  void _silenciar() {
    HapticFeedback.selectionClick();
    if (_fase == _Fase.silenciada) {
      _seguir();
    } else {
      _cancelarRespuesta();
      _grabando = null;
      _det.reiniciar();
      _set(() => _fase = _Fase.silenciada);
    }
  }

  Future<void> _colgar({bool desdeDispose = false}) async {
    if (!_activa) return;
    _activa = false;
    _vigia?.cancel();
    if (!desdeDispose) HapticFeedback.mediumImpact();
    _cancelarRespuesta();
    await _mic.cerrar();
    await widget.s.voz.callar();
    await _rep.parar();
    final desde = _inicio.millisecondsSinceEpoch / 1000.0;
    final hablamos = _turnos.any((t) => t.usuario && t.texto != '…');
    if (desdeDispose) {
      if (hablamos) unawaited(_guardarLlamada(widget.s, desde, null));
      return;
    }
    // al colgar se vuelve directo al chat; lo hablado se guarda por detras (sin boton "Listo")
    final mensajero = mounted ? ScaffoldMessenger.maybeOf(context) : null;
    if (hablamos) unawaited(_guardarLlamada(widget.s, desde, mensajero));
    // la PC suelta la voz y vuelve a cargar el modelo grande: se ve el avance hasta que todo queda como antes
    await _volverPc();
    // primero se redibuja (ya no esta activa, asi la pantalla se deja cerrar) y luego se vuelve al chat
    _set(() => _fase = _Fase.terminada);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) Navigator.of(context).maybePop();
    });
  }

  Future<void> _volverPc() async {
    if (_c.estado != EstadoConexion.conectado) return;
    try {
      final r = Map<String, dynamic>.from(
          await _c.post('/llamada/soltar', {}, espera: const Duration(seconds: 10)) as Map);
      if (r['fase'] != 'volviendo') return;
      _saltarEspera = false;
      _set(() {
        _prep = r;
        _fase = _Fase.volviendo;
      });
    } catch (_) {
      return;
    }
    final hasta = DateTime.now().add(const Duration(minutes: 5));
    while (mounted && !_saltarEspera && DateTime.now().isBefore(hasta)) {
      await Future.delayed(const Duration(seconds: 1));
      try {
        final r = Map<String, dynamic>.from(await _c.get('/llamada/preparacion') as Map);
        _set(() => _prep = r);
        if (r['fase'] != 'volviendo') break;
      } catch (_) {}
    }
  }

  static String _tiempoTexto(int s) => s < 90 ? '$s s' : '${s ~/ 60} min ${(s % 60).toString().padLeft(2, '0')} s';

  /// Pantalla de espera mientras la PC acomoda todo (antes de la llamada y despues de colgar).
  Widget _esperaPc(BuildContext context) {
    final tema = Theme.of(context);
    final antes = _fase == _Fase.preparando;
    final p = _prep;
    final pasos = List<Map>.from((p?['pasos'] as List?) ?? const []);
    final progreso = (p?['progreso'] as num?)?.toDouble();
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        const SizedBox(height: 32),
        Icon(antes ? Icons.settings_voice : Icons.memory, size: 56, color: Colors.white70),
        const SizedBox(height: 12),
        Text(antes ? 'Preparando la llamada...' : 'Volviendo al modo normal...',
            textAlign: TextAlign.center, style: tema.textTheme.titleLarge?.copyWith(color: Colors.white)),
        BarraCarga(widget.s),
        const SizedBox(height: 6),
        Text(
            antes
                ? 'Tu PC deja la tarjeta de video para tu voz, así no se entrecorta.'
                : 'Tu PC suelta la voz y vuelve a cargar el modelo grande.',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white70)),
        const SizedBox(height: 20),
        LinearProgressIndicator(value: (progreso == null || progreso == 0) ? null : progreso),
        if ((p?['faltan_s'] as num?) != null && (p?['faltan_s'] as num) > 0)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text('Faltan ~${_tiempoTexto((p!['faltan_s'] as num).toInt())}',
                textAlign: TextAlign.center, style: const TextStyle(color: Colors.white70)),
          ),
        const SizedBox(height: 16),
        for (final paso in pasos)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Row(children: [
              paso['hecho'] == true
                  ? const Icon(Icons.check_circle, color: Colors.greenAccent, size: 20)
                  : const SizedBox(
                      width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)),
              const SizedBox(width: 10),
              Expanded(
                  child: Text(
                      '${paso['texto']}${(paso['nota'] ?? '').toString().isNotEmpty ? ' · ${paso['nota']}' : ''}',
                      style: const TextStyle(color: Colors.white))),
            ]),
          ),
        const Spacer(),
        TextButton(
          onPressed: () => _set(() => _saltarEspera = true),
          child: Text(antes ? 'Empezar ya sin esperar' : 'Ir al chat (sigue por detrás)'),
        ),
        if (antes)
          TextButton(
            onPressed: () {
              _activa = false;
              unawaited(_c.post('/llamada/soltar', {}).catchError((_) => null));
              Navigator.of(context).maybePop();
            },
            child: const Text('Cancelar'),
          ),
      ]),
    );
  }

  /// Guarda lo hablado en la llamada (resumen y recuerdos) sin detener al usuario; avisa con una linea al terminar.
  static Future<void> _guardarLlamada(Servicios s, double desde, ScaffoldMessengerState? mensajero) async {
    try {
      final r = await s.conexion.post(
          '/llamada/fin', {'desde': desde, 'hasta': DateTime.now().millisecondsSinceEpoch / 1000.0},
          espera: const Duration(seconds: 90));
      final hechos = ((r is Map ? r['hechos'] : null) as List?) ?? const [];
      mensajero?.showSnackBar(SnackBar(
          content: Text(hechos.isEmpty
              ? 'Guardé la llamada.'
              : 'Guardé la llamada y aprendí ${hechos.length} ${hechos.length == 1 ? 'dato' : 'datos'}.')));
    } catch (_) {
      await s.ajustes.agregarLlamadaPendiente(desde);
      mensajero?.showSnackBar(const SnackBar(
          content: Text('La llamada quedó guardada en tu PC; los recuerdos se sacan en cuanto la app vuelva a '
              'conectar.')));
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

  Future<void> _opciones() async {
    final a = widget.s.ajustes;
    if (_c.vozPc && _vozCfg == null) {
      try {
        _vozCfg = Map<String, dynamic>.from(await _c.get('/config/voz') as Map);
      } catch (_) {}
    }
    if (!mounted) return;
    await showModalBottomSheet(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, refrescar) => SafeArea(
          child: Padding(
            padding: const EdgeInsets.all(20),
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Esperar al terminar de hablar: ${a.pausaLlamada.toStringAsFixed(1)} s',
                  style: Theme.of(ctx).textTheme.titleSmall),
              const Text('Si te corta, sube este valor. Si tarda en contestar, bajalo.'),
              Slider(
                value: a.pausaLlamada,
                min: 0.6,
                max: 3.0,
                divisions: 12,
                label: '${a.pausaLlamada.toStringAsFixed(1)} s',
                onChanged: (v) async {
                  await a.setPausaLlamada(v);
                  _det.silencioFin = Duration(milliseconds: (v * 1000).round());
                  refrescar(() {});
                },
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Interrumpir a Halo hablando'),
                subtitle: const Text('Mejor con audifonos. Sin audifonos, toca la pantalla para interrumpir.'),
                value: a.interrumpirConVoz,
                onChanged: (v) async {
                  await a.setInterrumpirConVoz(v);
                  refrescar(() {});
                },
              ),
              if (_c.vozPc && _vozCfg != null)
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Dejar todo cargado en la tarjeta de video'),
                  subtitle: const Text('Apagado (recomendado): al llamar la PC aparta el modelo grande para que tu '
                      'voz no se entrecorte y lo vuelve a cargar al colgar. Encendido: todo queda cargado siempre '
                      '(sin esperas, pero la voz puede entrecortarse).'),
                  value: _vozCfg!['todo_cargado'] == true,
                  onChanged: (v) async {
                    try {
                      final r = await _c.put('/config/voz', {'todo_cargado': v});
                      _vozCfg = Map<String, dynamic>.from(r as Map);
                    } catch (_) {}
                    refrescar(() {});
                  },
                ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Voz natural de la PC'),
                subtitle: Text(_c.vozPc ? 'Kokoro, en tu computadora' : 'Aun no esta lista en la PC'),
                value: a.vozPc && _c.vozPc,
                onChanged: _c.vozPc
                    ? (v) async {
                        await a.setVozPc(v);
                        refrescar(() {});
                      }
                    : null,
              ),
              if (_c.vozPc && a.vozPc && _vozCfg != null)
                Wrap(spacing: 8, children: [
                  for (final e in Map<String, dynamic>.from(_vozCfg!['voces'] as Map).entries)
                    ChoiceChip(
                      label: Text('${e.value}'),
                      selected: _vozCfg!['voz'] == e.key,
                      onSelected: (_) async {
                        try {
                          final r = await _c.put('/config/voz', {'voz': e.key});
                          _vozCfg = Map<String, dynamic>.from(r as Map);
                          refrescar(() {});
                          _decir('Hola, así sueno ahora.');
                        } catch (_) {}
                      },
                    ),
                ]),
              const Divider(),
              Text('Modelo', style: Theme.of(ctx).textTheme.titleSmall),
              Wrap(spacing: 8, children: [
                ChoiceChip(
                  label: const Text('Automatico'),
                  selected: a.proveedorLlamada.isEmpty,
                  onSelected: (_) async {
                    await a.setProveedorLlamada('');
                    refrescar(() {});
                    _set(() {});
                  },
                ),
                for (final e in _c.proveedoresListos)
                  ChoiceChip(
                    label: Text(_nombreModelo(e.key)),
                    selected: a.proveedorLlamada == e.key,
                    onSelected: (_) async {
                      await a.setProveedorLlamada(e.key);
                      refrescar(() {});
                      _set(() {});
                    },
                  ),
              ]),
            ]),
          ),
        ),
      ),
    );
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
          child: _fase == _Fase.preparando || _fase == _Fase.volviendo
              ? _esperaPc(context)
              : _fase == _Fase.guardando || _fase == _Fase.terminada
                  ? _final(context)
                  : _enLlamada(context),
        ),
      ),
    );
  }

  Widget _enLlamada(BuildContext context) {
    final tema = Theme.of(context);
    final hablas = _fase == _Fase.escuchando && _det.hablando;
    final (icono, estado, color) = switch (_fase) {
      _Fase.iniciando => (Icons.call, 'Llamando...', Colors.white70),
      _Fase.escuchando => hablas
          ? (Icons.mic, 'Te escucho... sigue hablando', Colors.greenAccent)
          : (Icons.mic_none, 'Te escucho', Colors.greenAccent),
      _Fase.pensando => (Icons.more_horiz, 'Pensando...  (toca para interrumpir)', Colors.amberAccent),
      _Fase.hablando => (Icons.graphic_eq, 'Hablando...  (toca para interrumpir)', Colors.lightBlueAccent),
      _Fase.silenciada => (Icons.mic_off, 'Microfono silenciado', Colors.redAccent),
      _Fase.reconectando => (Icons.wifi_find, 'Conectando con tu PC...', Colors.orangeAccent),
      _ => (Icons.call_end, '', Colors.white70),
    };
    final lado = 128.0 + (_fase == _Fase.escuchando ? _nivel * 40 : (_fase == _Fase.hablando ? 16 : 0));
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: _tocar,
      child: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 8, 0),
          child: Row(children: [
            Text(_duracion, style: tema.textTheme.titleMedium?.copyWith(color: Colors.white70)),
            const Spacer(),
            ActionChip(
              visualDensity: VisualDensity.compact,
              avatar: const Icon(Icons.memory, size: 16),
              label: Text(_nombreModelo(_modelo())),
              onPressed: _opciones,
            ),
            IconButton(
                tooltip: 'Opciones de la llamada',
                onPressed: _opciones,
                icon: const Icon(Icons.tune, color: Colors.white70)),
          ]),
        ),
        const SizedBox(height: 20),
        SizedBox(
          height: 180,
          child: Center(
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 120),
              width: lado,
              height: lado,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: color.withValues(alpha: 0.14),
                border: Border.all(color: color.withValues(alpha: 0.8), width: 3),
              ),
              child: Icon(icono, size: 56, color: color),
            ),
          ),
        ),
        Text('Halo', style: tema.textTheme.headlineSmall?.copyWith(color: Colors.white)),
        const SizedBox(height: 4),
        Text(estado, style: tema.textTheme.bodyMedium?.copyWith(color: color)),
        if (_enOreja)
          const Padding(
            padding: EdgeInsets.only(top: 4),
            child: Text('Auricular: solo tu escuchas', style: TextStyle(color: Colors.white54, fontSize: 12)),
          ),
        if (_aviso != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 10, 24, 0),
            child: Text(_aviso!, textAlign: TextAlign.center, style: const TextStyle(color: Colors.orangeAccent)),
          ),
        const SizedBox(height: 12),
        BarraCarga(widget.s), // si la PC esta cargando el modelo en la tarjeta de video: cuanto falta
        Expanded(
          child: ListView(
            controller: _scroll,
            padding: const EdgeInsets.symmetric(horizontal: 20),
            children: [
              for (final t in _turnos.length > 14 ? _turnos.sublist(_turnos.length - 14) : _turnos)
                if (t.texto.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 5),
                    child: Text(
                      t.texto,
                      textAlign: t.usuario ? TextAlign.right : TextAlign.left,
                      style: TextStyle(color: t.usuario ? Colors.white : Colors.white70, fontSize: 15),
                    ),
                  ),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(32, 8, 32, 28),
          child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
            _boton(
              icono: _fase == _Fase.silenciada ? Icons.mic_off : Icons.mic_none,
              texto: _fase == _Fase.silenciada ? 'Activar' : 'Silenciar',
              color: _fase == _Fase.silenciada ? Colors.white : Colors.white24,
              colorIcono: _fase == _Fase.silenciada ? Colors.black : Colors.white,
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
