import 'dart:async';

import 'package:app_links/app_links.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import 'pantallas/barra_lectura.dart';
import 'pantallas/ajustes_pantalla.dart';
import 'pantallas/boveda_pantalla.dart';
import 'pantallas/consulta_asistida.dart';
import 'package:wakelock_plus/wakelock_plus.dart';
import 'pantallas/chat.dart';
import 'pantallas/llamada_pantalla.dart';
import 'pantallas/memoria_pantalla.dart';
import 'pantallas/vincular_sesion.dart';
import 'servicios/actualizador.dart';
import 'servicios/ajustes.dart';
import 'servicios/conexion.dart';
import 'servicios/lector.dart';
import 'servicios/recargar_web.dart';
import 'servicios/halo.dart';
import 'servicios/insignias.dart';
import 'servicios/segundo_plano.dart';
import 'servicios/telefono.dart';
import 'servicios/voz.dart';

/// Todo lo que comparten las pantallas.
class Servicios {
  final Ajustes ajustes;
  final Conexion conexion;
  final Voz voz;
  final Halo halo;
  final actualizador = Actualizador();
  // los numeritos de las pestañas (los avisos ya no tapan la parte de abajo)
  final insignias = Insignias();
  final TelefonoNativo telefono;
  // te lee avisos y mensajes en voz alta si lo activaste (aunque el telefono este bloqueado)
  late final Lector lector;
  Servicios(this.ajustes, this.conexion, this.voz, this.halo) : telefono = TelefonoNativo() {
    lector = Lector(ajustes, voz, conexion, telefono);
  }
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final ajustes = Ajustes();
  await ajustes.cargar();
  final conexion = Conexion(ajustes);
  final voz = Voz(ajustes);
  final halo = Halo(ajustes, conexion, voz);
  SegundoPlano.preparar();
  if (kIsWeb) await _vincularWeb(ajustes);
  conexion.iniciar();
  runApp(HaloStackApp(Servicios(ajustes, conexion, voz, halo)));
}

/// Version web: se sirve desde tu PC, asi que la PC es la misma direccion de la pagina.
/// El token llega en el enlace (#t=...) que da el telefono, o solo si la abres en la misma PC.
Future<void> _vincularWeb(Ajustes ajustes) async {
  final base = Uri.base;
  final origen = base.origin;
  final enlace = Uri.splitQueryString(base.fragment.startsWith('t=') ? base.fragment : '');
  var token = enlace['t'] ?? '';
  if (token.isEmpty && !ajustes.configurado) {
    try {
      final c = Conexion(ajustes);
      token = await c.tokenLocal(origen);
    } catch (_) {}
  }
  if (token.isNotEmpty) {
    await ajustes.vincular(origen, token);
  } else if (ajustes.configurado && ajustes.servidor != origen) {
    await ajustes.vincular(origen, ajustes.token);
  }
}

class HaloStackApp extends StatelessWidget {
  final Servicios s;
  const HaloStackApp(this.s, {super.key});

  @override
  Widget build(BuildContext context) {
    final esquema = ColorScheme.fromSeed(seedColor: const Color(0xFF2E7D6B), brightness: Brightness.dark);
    return SegundoPlano.envolver(
      MaterialApp(
        title: 'Halo Stack',
        debugShowCheckedModeBanner: false,
        theme: ThemeData(colorScheme: esquema, useMaterial3: true),
        home: Inicio(s),
      ),
    );
  }
}

class Inicio extends StatefulWidget {
  final Servicios s;
  const Inicio(this.s, {super.key});

  @override
  State<Inicio> createState() => _InicioState();
}

class _InicioState extends State<Inicio> with WidgetsBindingObserver {
  int _pestana = 0;
  bool _revisado = false;
  StreamSubscription<Uri>? _enlaces;
  StreamSubscription<Map<String, dynamic>>? _avisos;
  StreamSubscription<String>? _sync;
  StreamSubscription<Map<String, dynamic>>? _acciones;
  StreamSubscription<Map<String, dynamic>>? _notificaciones;
  bool _anunciado = false;
  // version web: huella de la compilacion que esta corriendo; si la PC tiene otra, la pagina se recarga sola
  String? _huellaWeb;
  Timer? _relojWeb;
  Timer? _relojSesiones; // WhatsApp y Discord: ¿su acceso sigue vigente?

  /// La web se pone al dia sola, igual que la app del telefono: cuando la PC instala una version nueva, la pagina
  /// abierta se recarga (si no, seguia mostrando la version vieja hasta recargarla a mano).
  Future<void> _revisarWeb() async {
    if (!kIsWeb) return;
    try {
      final r = await http.get(Uri.base.resolve('.last_build_id'), headers: {'Cache-Control': 'no-cache'})
          .timeout(const Duration(seconds: 15));
      if (r.statusCode != 200) return;
      final huella = r.body.trim().length <= 128 ? r.body.trim() : (r.headers['etag'] ?? '');
      if (huella.isEmpty) return;
      if (_huellaWeb == null) {
        _huellaWeb = huella;
        return;
      }
      if (huella != _huellaWeb && mounted) {
        _relojWeb?.cancel();
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            duration: Duration(seconds: 3), content: Text('Hay una versión nueva de Halo: se carga sola...')));
        await Future<void>.delayed(const Duration(seconds: 2));
        recargarPagina();
      }
    } catch (_) {
      // sin conexion con la PC: se vuelve a mirar en la proxima vuelta
    }
  }

  @override
  void initState() {
    super.initState();
    if (!kIsWeb) _pantalla(true);
    if (kIsWeb) {
      unawaited(_revisarWeb());
      _relojWeb = Timer.periodic(const Duration(minutes: 2), (_) => _revisarWeb());
    }
    WidgetsBinding.instance.addObserver(this);
    if (!kIsWeb) _enlaces = AppLinks().uriLinkStream.listen(_abrirEnlace);
    widget.s.halo.addListener(_haloCambio);
    widget.s.ajustes.addListener(_haloCambio);
    _haloCambio();
    widget.s.conexion.addListener(_revisarVersion);
    _avisos = widget.s.conexion.avisos.listen(_aviso);
    widget.s.actualizador.addListener(_refrescar);
    widget.s.insignias.addListener(_refrescar);
    // el celular hace lo que pide la PC (con tu "si" ya confirmado alla) y le cuenta lo que llega
    _acciones = widget.s.conexion.acciones.listen(_accion);
    _notificaciones = widget.s.telefono.notificaciones
        .listen((n) => widget.s.conexion.mandar({'t': 'notificacion', ...n}));
    // la PC bajo una version nueva de GitHub: se instala sola
    _sync = widget.s.conexion.sincronizar.listen((que) {
      // la web pidio ver un dato secreto: aqui se aprueba con tu huella
      if (que == 'boveda' && !kIsWeb && mounted) unawaited(aprobarPedidosBoveda(context, widget.s));
      // revision automatica de la corte y USCIS (la pide la PC): se hace sola, detras de la pantalla
      if (que == 'consulta_auto' && !kIsWeb) unawaited(revisionAutomatica(widget.s));
      if (que == 'sesiones') unawaited(leerSesiones(widget.s));
      if (que == 'app') {
        widget.s.actualizador.revisar(widget.s.conexion, instalarSola: widget.s.ajustes.actualizarSola);
        // la PC termina de copiar la web unos segundos despues
        if (kIsWeb) Future<void>.delayed(const Duration(seconds: 20), _revisarWeb);
      }
    });
    widget.s.actualizador.vigilar(widget.s.conexion, () => widget.s.ajustes.actualizarSola);
    _relojSesiones = Timer.periodic(const Duration(minutes: 5), (_) {
      if (widget.s.conexion.estado == EstadoConexion.conectado) unawaited(leerSesiones(widget.s));
    });
    if (!widget.s.ajustes.configurado) _pestana = 2;
  }

  /// La camara del telefono abre halostack://vincular?u=...&t=... -> queda vinculado solo.
  Future<void> _abrirEnlace(Uri uri) async {
    if (uri.scheme != 'halostack') return;
    final ok = await widget.s.ajustes.vincularDesde(uri.toString());
    if (!mounted) return;
    if (ok) {
      await widget.s.conexion.reiniciar();
      if (!mounted) return;
      setState(() => _pestana = 0);
    }
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(ok ? 'Vinculado con tu PC. Conectando...' : 'Ese enlace no es de Halo Stack')));
  }

  /// La PC avisa sola (correo importante, buenos dias): notificacion del telefono + un numerito en la pestaña que
  /// le toca (Asistente, Memoria o Ajustes). Ya no sale un mensaje abajo tapando la pantalla.
  DateTime _ultimaRevision = DateTime.now();

  void _aviso(Map<String, dynamic> d) {
    final titulo = d['titulo'] as String? ?? 'Aviso';
    final texto = d['texto'] as String? ?? '';
    final pestana = Insignias.pestanaDe(titulo);
    // lo de tu memoria (se ordeno, se completo) no suena en el telefono: queda en su pestaña
    if (pestana != 1) {
      // notificacion propia con sonido; si la app es vieja o no hay permiso, la notificacion fija de Halo
      unawaited(widget.s.telefono.notificar(titulo, texto, audio: d['audio'] as String?,
          reemplaza: d['reemplaza'] as String?, silencioso: d['silencioso'] == true).then((ok) {
        if (!ok) SegundoPlano.avisar(titulo, texto.split('\n').first);
      }));
    }
    widget.s.insignias.aviso(d, _pestana);
    if (pestana == 1) unawaited(_cambiosDeMemoria());
  }

  void _irA(int i) {
    setState(() => _pestana = i);
    widget.s.insignias.visto(i);
    if (i == 1) unawaited(_memoriaVista());
  }

  /// Al volver a la app (o despertar el celular) se comprueba al instante que la PC sigue al otro lado.
  @override
  void didChangeAppLifecycleState(AppLifecycleState estado) {
    if (!kIsWeb) _pantalla(estado == AppLifecycleState.resumed);
    if (estado == AppLifecycleState.resumed) {
      unawaited(widget.s.conexion.comprobar());
      if (kIsWeb) unawaited(_revisarWeb());
      // al volver a la app se mira si hay version nueva (cada 10 min como mucho): sale arriba para instalarla
      if (!kIsWeb && DateTime.now().difference(_ultimaRevision).inMinutes >= 10 &&
          widget.s.conexion.estado == EstadoConexion.conectado) {
        _ultimaRevision = DateTime.now();
        unawaited(widget.s.actualizador.revisar(widget.s.conexion, instalarSola: widget.s.ajustes.actualizarSola));
      }
      if (widget.s.conexion.estado == EstadoConexion.conectado) {
        unawaited(_cambiosDeMemoria());
        unawaited(leerSesiones(widget.s));
      }
      if (!kIsWeb && widget.s.conexion.estado == EstadoConexion.conectado) {
        unawaited(aprobarPedidosBoveda(context, widget.s));
        unawaited(revisionAutomatica(widget.s)); // si toca la revision del dia, se hace al volver a la app
      }
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _relojWeb?.cancel();
    _relojSesiones?.cancel();
    _avisos?.cancel();
    _sync?.cancel();
    _acciones?.cancel();
    _notificaciones?.cancel();
    _enlaces?.cancel();
    widget.s.ajustes.removeListener(_haloCambio);
    widget.s.actualizador.removeListener(_refrescar);
    widget.s.insignias.removeListener(_refrescar);
    widget.s.halo.removeListener(_haloCambio);
    widget.s.conexion.removeListener(_revisarVersion);
    super.dispose();
  }

  /// Al abrir la app (o reconectar): cuantos recuerdos se crearon, actualizaron y borraron desde la ultima vez que
  /// entraste a Memoria. Sale como numerito en la pestaña Memoria y arriba de esa pantalla.
  double _memHasta = 0;

  Future<void> _cambiosDeMemoria() async {
    try {
      final desde = widget.s.ajustes.bitacoraVista;
      final r = Map<String, dynamic>.from(
          await widget.s.conexion.get('/memoria/bitacora', {'desde': '$desde', 'limite': '1'}) as Map);
      _memHasta = (r['hasta'] as num).toDouble();
      final c = r['creados'] as int? ?? 0, a = r['actualizados'] as int? ?? 0, b = r['borrados'] as int? ?? 0;
      if (desde == 0) {
        await widget.s.ajustes.setBitacoraVista(_memHasta); // la primera vez solo marca desde cuando
        return;
      }
      widget.s.insignias.cambiosDeMemoria(desde, c, a, b, _pestana);
      if (_pestana == 1) await _memoriaVista();
    } catch (_) {
      // PC vieja sin bitacora: nada que mostrar
    }
  }

  /// Entraste a Memoria: lo de hasta ahora ya lo viste (el resumen sigue arriba hasta que lo quites).
  Future<void> _memoriaVista() async {
    if (_memHasta > widget.s.ajustes.bitacoraVista) await widget.s.ajustes.setBitacoraVista(_memHasta);
  }

  Future<void> _revisarVersion() async {
    if (widget.s.conexion.estado == EstadoConexion.conectado && widget.s.ajustes.llamadasPendientes.isNotEmpty) {
      unawaited(LlamadaPantalla.guardarPendientes(widget.s));
    }
    if (widget.s.conexion.estado != EstadoConexion.conectado) {
      _anunciado = false;
    } else if (!_anunciado) {
      _anunciado = true;
      unawaited(anunciarTelefono());
      unawaited(_cambiosDeMemoria());
      unawaited(leerSesiones(widget.s));
    }
    if (kIsWeb || _revisado || widget.s.conexion.estado != EstadoConexion.conectado) return;
    _revisado = true;
    // al abrir la app: si la PC tiene una version nueva, se instala sola (si esta activado)
    await widget.s.actualizador.revisar(widget.s.conexion, instalarSola: widget.s.ajustes.actualizarSola);
  }

  /// Con Halo abierto la pantalla no se apaga (si esta activado): asi Halo puede trabajar solo en el celular.
  void _pantalla(bool abierta) {
    final on = abierta && widget.s.ajustes.pantallaEncendida;
    (on ? WakelockPlus.enable() : WakelockPlus.disable()).catchError((_) {});
  }

  static const _canalWeb = MethodChannel('halo/consulta');

  Future<void> _accion(Map<String, dynamic> d) async {
    final id = d['id'];
    final tipo = d['tipo'] as String? ?? '';
    final datos = Map<String, dynamic>.from(d)..removeWhere((k, _) => k == 't' || k == 'id' || k == 'tipo');
    if (tipo == 'web' && !kIsWeb) {
      // el navegador del celular, manejado por Halo (cuando una pagina bloquea el de la PC)
      try {
        final r = await _canalWeb.invokeMethod<String>('web', {'url': datos['url'] ?? '', 'js': datos['js'] ?? ''});
        widget.s.conexion.mandar({'t': 'accion_resultado', 'id': id, 'ok': r != null, 'datos': r ?? '',
          if (r == null) 'detalle': 'la pagina no respondio'});
      } catch (e) {
        widget.s.conexion.mandar({'t': 'accion_resultado', 'id': id, 'ok': false, 'detalle': '$e'});
      }
      return;
    }
    final r = await widget.s.telefono.ejecutar(tipo, datos);
    widget.s.conexion.mandar({'t': 'accion_resultado', 'id': id, ...r});
  }

  /// Al conectar: la app le dice a la PC que puede hacer y le pasa los mensajes que llegaron mientras tanto.
  Future<void> anunciarTelefono() async {
    final t = widget.s.telefono;
    if (!t.disponible) return;
    widget.s.conexion.mandar({'t': 'telefono', 'capacidades': await t.capacidades()});
    for (final n in await t.pendientes()) {
      widget.s.conexion.mandar({'t': 'notificacion', ...n});
    }
  }

  void _refrescar() {
    if (mounted) setState(() {});
  }

  void _haloCambio() {
    // con los lentes conectados, o si te lee en voz alta, mantener todo vivo en segundo plano
    // (asi llegan y se leen los avisos con el telefono bloqueado)
    final leer = widget.s.ajustes.leerEnVoz != 'no';
    if ((widget.s.halo.conectado && widget.s.ajustes.segundoPlano) || leer) {
      SegundoPlano.iniciar();
    } else {
      SegundoPlano.detener();
    }
  }

  @override
  Widget build(BuildContext context) {
    final ins = widget.s.insignias;
    final act = widget.s.actualizador;
    final hayVersion = _pestana != 2 && act.disponible != null && !act.trabajando && act.mensaje != null;
    final paginas = [
      ChatPantalla(widget.s),
      MemoriaPantalla(widget.s),
      AjustesPantalla(widget.s),
    ];
    return Scaffold(
      body: SafeArea(
        child: Column(children: [
          // instalando una version: solo una barra fina arriba (el aviso con su boton esta en Ajustes)
          if (widget.s.actualizador.trabajando)
            LinearProgressIndicator(
                minHeight: 3,
                value: widget.s.actualizador.progreso >= 0 ? widget.s.actualizador.progreso / 100 : null),
          BarraLectura(widget.s.voz), // pausar o parar lo que te esta leyendo, en cualquier pantalla
          Expanded(child: IndexedStack(index: _pestana, children: paginas)),
        ]),
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _pestana,
        onDestinationSelected: _irA,
        destinations: [
          NavigationDestination(
              icon: _conNumero(const Icon(Icons.chat_bubble_outline), ins.asistente),
              selectedIcon: const Icon(Icons.chat_bubble),
              label: 'Asistente'),
          NavigationDestination(
              icon: _conNumero(const Icon(Icons.psychology_outlined), ins.memoria),
              selectedIcon: const Icon(Icons.psychology),
              label: 'Memoria'),
          NavigationDestination(
              icon: _conNumero(const Icon(Icons.settings_outlined), ins.ajustes + ins.caducadas.length + (hayVersion ? 1 : 0)),
              selectedIcon: const Icon(Icons.settings),
              label: 'Ajustes'),
        ],
      ),
    );
  }

  /// Un numerito chico sobre el icono de la pestaña (99+ si son muchos).
  static Widget _conNumero(Widget icono, int n) =>
      Badge(isLabelVisible: n > 0, label: Text(n > 99 ? '99+' : '$n'), child: icono);
}
