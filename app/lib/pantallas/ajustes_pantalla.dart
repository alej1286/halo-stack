import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/material.dart';
import 'package:wakelock_plus/wakelock_plus.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart';
import 'aviso_dialogo.dart';
import '../servicios/conexion.dart';
import '../servicios/recargar_web.dart';
import '../servicios/halo.dart';
import 'celular_tarjeta.dart';
import 'entrenar_voz_pantalla.dart';
import 'reloj_tarjeta.dart';
import 'lentes_virtuales.dart';
import 'apps_lentes_pantalla.dart';
import 'objetos_tarjeta.dart';
import 'vincular_sesion.dart';
import 'recursos_tarjeta.dart';
import 'examen_tarjeta.dart';
import 'volver_tarjeta.dart';
import 'google_tarjeta.dart';
import 'composio_tarjeta.dart';

class AjustesPantalla extends StatefulWidget {
  final Servicios s;
  const AjustesPantalla(this.s, {super.key});

  @override
  State<AjustesPantalla> createState() => _AjustesPantallaState();
}

class _AjustesPantallaState extends State<AjustesPantalla> {
  Conexion get _c => widget.s.conexion;
  final _buscar = TextEditingController();
  String _filtro = '';

  /// De que trata cada seccion (se ve debajo del titulo) y palabras con que encontrarla en el buscador.
  static const _guia = <String, (String, String)>{
    'Versión de la web': ('Se pone al día sola o vuelve a la anterior', 'actualizar recargar version volver anterior'),
    'Versión de la app': ('Instalar la nueva o volver a la anterior', 'actualizar instalar version apk volver anterior'),
    'Tu PC': ('Conexión con tu computadora', 'vincular conectar qr codigo web enlace servidor tailscale'),
    'Uso de la PC': ('RAM y tarjeta de video: cuánto usa Halo y cuánto queda', 'ram memoria gpu tarjeta video vram grafica uso recursos'),
    'Lentes Halo': ('Conectar, apps instaladas, lentes virtuales y lo que ve la cámara', 'lentes gafas bluetooth microfono volumen firmware brilliant emulador virtuales apps aplicaciones importar exportar github objetos llaves camara reconocer'),
    'Modelos': ('Qué inteligencia contesta y su uso', 'modelo ia claude openai gemini local gemma cuota limite cuenta clave api'),
    'Navegador de Halo': ('Cuándo Halo navega solo y qué acepta por ti', 'navegador web cookies avisos legales pantalla'),
    'Cuentas de Google': ('Correo, calendario, Drive y Keep', 'google gmail correo calendario drive keep contactos'),
    'Celular (mensajes, llamadas, Waze)': ('Qué puede hacer Halo en tu teléfono', 'celular telefono mensajes sms llamadas waze contactos notificaciones permisos'),
    'Reloj (Galaxy Watch)': ('Halo en tu reloj', 'reloj watch galaxy'),
    'Voz': ('Lectura en voz alta, velocidad, entrenar tu voz y llamadas', 'voz leer hablar velocidad audifonos entrenar whisper llamada interrumpir tarjeta grafica'),
    'Mantenimiento': ('Examen nocturno, optimizar la memoria y copias',
        'mantenimiento optimizar memoria copia respaldo examen prueba nota control'),
  };

  /// Avisos de Halo mismo (version nueva, entrenamiento de tu voz, mantenimiento): arriba, chicos, hasta que los
  /// quites. Antes salian abajo tapando la pantalla.
  Widget _novedades() {
    final ins = widget.s.insignias;
    final act = widget.s.actualizador;
    final hayVersion = act.mensaje != null && !act.trabajando;
    final caidas = ins.caducadas;
    if (!hayVersion && !act.trabajando && ins.deAjustes.isEmpty && caidas.isEmpty) return const SizedBox.shrink();
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 6),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        if (act.mensaje != null)
          ListTile(
            leading: const Icon(Icons.system_update_outlined, color: Colors.amber),
            title: Text(act.mensaje!, maxLines: 2, overflow: TextOverflow.ellipsis),
            subtitle: act.trabajando && act.progreso >= 0
                ? Padding(padding: const EdgeInsets.only(top: 6), child: LinearProgressIndicator(value: act.progreso / 100))
                : null,
            trailing: act.disponible != null && !act.trabajando
                ? FilledButton(onPressed: () => act.instalar(_c), child: const Text('Actualizar'))
                : (act.trabajando ? null : IconButton(tooltip: 'Quitar', icon: const Icon(Icons.close), onPressed: act.ocultar)),
          ),
        // WhatsApp o Discord pidiendo el QR otra vez: Halo ya no los lee hasta volver a vincular
        for (final k in caidas)
          ListTile(
            leading: const Icon(Icons.link_off, color: Colors.redAccent),
            title: Text('${ins.nombreDe(k)}: el acceso caducó'),
            subtitle: const Text('Halo no puede leerlo hasta que lo vuelvas a vincular'),
            trailing: FilledButton(onPressed: () => vincularSesion(context, widget.s, k), child: const Text('Vincular')),
          ),
        for (final x in ins.deAjustes.take(4))
          ListTile(
            dense: true,
            leading: const Badge(smallSize: 8, child: Icon(Icons.notifications_none)),
            title: Text('${x['titulo'] ?? 'Aviso'}', maxLines: 1, overflow: TextOverflow.ellipsis),
            subtitle: Text('${x['texto'] ?? ''}'.split('\n').first, maxLines: 2, overflow: TextOverflow.ellipsis),
            onTap: () => verAviso(context, widget.s, x),
            trailing: IconButton(
                tooltip: 'Ya lo vi', icon: const Icon(Icons.close), onPressed: () => ins.quitar(_c, ins.deAjustes, x)),
          ),
        if (ins.deAjustes.length > 4)
          TextButton(
              onPressed: () => ins.quitar(_c, ins.deAjustes),
              child: Text('Ya vi los ${ins.deAjustes.length} avisos')),
      ]),
    );
  }

  @override
  void initState() {
    super.initState();
    _c.addListener(_cambio);
    widget.s.halo.addListener(_cambio);
    widget.s.ajustes.addListener(_cambio);
    widget.s.insignias.addListener(_cambio);
    widget.s.actualizador.addListener(_cambio);
    if (_c.estado == EstadoConexion.conectado) unawaited(_leerCuota());
    unawaited(_leerUso());
    _relojUso = Timer.periodic(const Duration(seconds: 20), (_) => _leerUso());
  }

  @override
  void dispose() {
    _relojUso?.cancel();
    _c.removeListener(_cambio);
    widget.s.halo.removeListener(_cambio);
    widget.s.ajustes.removeListener(_cambio);
    widget.s.insignias.removeListener(_cambio);
    widget.s.actualizador.removeListener(_cambio);
    _buscar.dispose();
    super.dispose();
  }

  void _cambio() {
    if (mounted) setState(() {});
    if (_cuota == null && _c.estado == EstadoConexion.conectado) unawaited(_leerCuota());
  }

  Map<String, dynamic>? _usoModelos;
  // orden en que Halo usa los modelos para una pregunta normal (si uno se agota o no contesta, pasa al siguiente)
  List<Map<String, dynamic>> _orden = [];
  // navegador de Halo (el mismo oculto de WhatsApp): si tiene la sesion de Google iniciada
  Map<String, dynamic>? _navegador;

  Future<void> _iniciarSesionGoogle() async {
    try {
      final r = await _c.post('/navegador/iniciar-sesion', {});
      _aviso('${(r as Map)['mensaje'] ?? 'Listo'}');
      await _leerUso();
    } catch (e) {
      _aviso('No se pudo abrir: $e');
    }
  }

  String _criterio = 'auto'; // auto | manual | credito | inteligencia
  bool _moviendo = false; // modo "cambiar el orden a mano"

  void _ponerOrden(Map o) => setState(() {
        _orden = [for (final x in o['general'] as List) Map<String, dynamic>.from(x as Map)];
        _criterio = '${o['criterio'] ?? 'auto'}';
      });

  Future<void> _cambiarOrden(Map<String, dynamic> datos) async {
    try {
      final r = await _c.put('/modelos/orden', datos);
      if (mounted && r is Map) _ponerOrden(r);
    } catch (e) {
      _aviso('No se pudo cambiar el orden: $e');
    }
  }

  Future<void> _mover(String id, int paso) async {
    final ids = [for (final x in _orden) '${x['id']}'];
    final i = ids.indexOf(id), j = i + paso;
    if (i < 0 || j < 0 || j >= ids.length) return;
    ids[i] = ids[j];
    ids[j] = id;
    await _cambiarOrden({'orden': ids});
  }

  Map<String, dynamic>? _datoOrden(String id) {
    for (final x in _orden) {
      if (x['id'] == id) return x;
    }
    return null;
  }

  int? _posicion(String id) {
    final i = _orden.indexWhere((x) => x['id'] == id);
    return i < 0 ? null : i + 1;
  }

  static const _estados = {
    'comprobado': 'comprobado gratis',
    'en_lista_gratis': 'en la lista gratis de OpenAI',
    'sin_cupo_gratis': 'sin cupo gratis',
    'agotado_hoy': 'agotado hoy',
    'retirado': 'retirado',
    'contesto_mal': 'contestó mal la prueba',
    'fallo': 'no contestó',
    'de_pago': 'de pago (no se usa)',
    'sin_plan': 'la cuenta no tiene plan de API',
    'sin_herramientas': 'no acepta herramientas',
    'ocupado': 'ocupado ahora',
  };

  String _lineaModelo(Map p) {
    final modelo = (p['modelo'] ?? '').toString();
    final rec = (p['modelo_recomendado'] ?? '').toString();
    if (p['modelo_auto'] == false) {
      return 'Elegido por ti: $modelo${rec.isNotEmpty && rec != modelo ? ' · Halo recomienda $rec' : ''}';
    }
    return rec.isNotEmpty ? 'Automático: $modelo (el mejor gratis comprobado)' : 'Automático: $modelo (revisando modelos…)';
  }
  Timer? _relojUso;
  bool _leyendoUso = false;
  bool? _todoCargado; // opcion de la PC: dejar todo cargado en la tarjeta de video durante las llamadas

  Future<void> _leerUso() async {
    if (_leyendoUso || _c.estado != EstadoConexion.conectado) return;
    _leyendoUso = true;
    try {
      final r = await _c.get('/uso-modelos');
      if (mounted && r is Map) setState(() => _usoModelos = Map<String, dynamic>.from(r));
      try {
        final n = await _c.get('/navegador/estado');
        if (mounted && n is Map) setState(() => _navegador = Map<String, dynamic>.from(n));
      } catch (_) {}
      try {
        final v = await _c.get('/config/voz');
        if (mounted && v is Map) setState(() => _todoCargado = v['todo_cargado'] == true);
      } catch (_) {}
      final o = await _c.get('/modelos/orden');
      if (mounted && o is Map && o['general'] is List) _ponerOrden(o);
    } catch (_) {
      // Se conserva la última lectura disponible.
    } finally {
      _leyendoUso = false;
    }
  }

  Future<void> _limiteUso(Map m) async {
    final entrada = TextEditingController(text: m['limite_local']?.toString() ?? '');
    final valor = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Límite diario local'),
        content: TextField(
          controller: entrada,
          keyboardType: TextInputType.number,
          decoration: const InputDecoration(
            labelText: 'Solicitudes por día',
            helperText: 'Vacío para quitar el límite. Reinicia a las 00:00 UTC.',
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, entrada.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    entrada.dispose();
    if (valor == null || !mounted) return;
    final n = valor.isEmpty ? null : int.tryParse(valor);
    if (valor.isNotEmpty && (n == null || n < 1 || n > 1000000)) {
      _aviso('Escribe un número entre 1 y 1000000.');
      return;
    }
    try {
      await _c.put('/uso-modelos/${m['id']}', {'limite_local': n});
      await _leerUso();
    } catch (e) {
      _aviso('No se pudo guardar el límite: $e');
    }
  }

  Future<void> _planificacion(bool activo) async {
    try {
      await _c.put('/funciones/planificar-consultas', {'activo': activo});
      await _leerUso();
    } catch (e) {
      _aviso('No se pudo cambiar: $e');
    }
  }

  /// "Si pagaras Gemini 3.8 Flash por lo que Halo mandó a la nube: ~$2.10/día, ~$63/mes (promedio de 5 días)."
  String? _textoEstimado() {
    final e = _usoModelos?['estimado'];
    if (e is! Map || (e['dias'] ?? 0) == 0) return null;
    final claude = e['claude_pro_usos_30d'] ?? 0;
    return 'Si pagaras ${e['referencia']} por lo que Halo mandó a la nube: ~\$${e['dolares_dia']}/día, '
        '~\$${e['dolares_mes']}/mes (promedio de ${e['dias']} día(s), estimado; precio: ${e['fuente']}). '
        'Tu Claude Pro resolvió $claude pedidos en 30 días por su precio fijo.';
  }

  Widget _tarjetaUsoModelos() {
    final filas = _usoModelos?['modelos'];
    if (filas is! List) {
      return Card(child: ListTile(
        title: const Text('Uso de modelos'),
        subtitle: const Text('Sin lectura del servidor'),
        trailing: IconButton(onPressed: _leerUso, icon: const Icon(Icons.refresh)),
      ));
    }
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Investigar antes de responder'),
            subtitle: const Text('En preguntas de tu vida (pedidos, pagos, citas, casos) busca a la vez en tu correo, '
                'agenda, chats y documentos. Solo lee; planea el modelo de tu PC.'),
            value: _usoModelos?['planificar_consultas'] == true,
            onChanged: _planificacion,
          ),
          const Text('Uso de modelos en la nube', style: TextStyle(fontWeight: FontWeight.bold)),
          if (_textoEstimado() != null)
            Padding(
              padding: const EdgeInsets.only(top: 4, bottom: 4),
              child: Text(_textoEstimado()!, style: Theme.of(context).textTheme.bodySmall),
            ),
          const Text('Consultas de chat de Halo por día UTC. Los límites locales no garantizan costo cero.',
              style: TextStyle(fontSize: 12)),
          for (final m in filas.whereType<Map>())
            Builder(builder: (context) {
              final usados = (m['solicitudes'] as num?)?.toInt() ?? 0;
              final limite = (m['limite_local'] as num?)?.toInt();
              final referencia = limite ?? 100;
              final h = m['tokens_proveedor'];
              return _cajaModelo(activo: m['listo'] == true, child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Expanded(child: Text('${m['nombre']}',
                      style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14))),
                  _estadoModelo(m['listo'] == true),
                  IconButton(onPressed: (m['modelo'] ?? '').toString().isEmpty ? null : () => _limiteUso(m), icon: const Icon(Icons.tune), tooltip: 'Ajustar límite local'),
                ]),
                Text('Modelo: ${m['modelo']}', style: const TextStyle(fontSize: 12, color: Colors.white70)),
                Text(_lineaCuenta(m['correo_cuenta'], m['cuenta_detalle']),
                    style: const TextStyle(fontSize: 12, color: Colors.white70)),
                const SizedBox(height: 6),
                LinearProgressIndicator(value: (usados / referencia).clamp(0.0, 1.0).toDouble()),
                Text(limite == null
                    ? '$usados intentos · referencia visual 100, sin límite local'
                    : '$usados de $limite intentos · límite local',
                    style: const TextStyle(fontSize: 12)),
                if (m['tope_tokens_dia'] is num && (m['tope_tokens_dia'] as num) > 0) ...[
                  LinearProgressIndicator(value: (((m['tokens_hoy'] as num?) ?? 0) / (m['tope_tokens_dia'] as num))
                      .clamp(0.0, 1.0).toDouble()),
                  Text('${m['tokens_hoy'] ?? 0} de ${m['tope_tokens_dia']} tokens gratis hoy · tope de Halo',
                      style: const TextStyle(fontSize: 12)),
                ],
                if (h is Map && h['total'] is num && h['restantes'] is num && h['total'] > 0)
                  LinearProgressIndicator(value: (1 - (h['restantes'] as num) / (h['total'] as num)).clamp(0.0, 1.0).toDouble()),
                if (h is Map && h['total'] is num && h['restantes'] is num && h['total'] > 0)
                  Text('Última lectura del proveedor · ${h['restantes']} de ${h['total']} tokens por ventana',
                      style: const TextStyle(fontSize: 12)),
              ]));
            }),
        ]),
      ),
    );
  }

  // ------------------------------------------------------------------ cuota de tu Claude Pro
  Map<String, dynamic>? _cuota;
  List<Map> _cuentas = [];
  bool _leyendoCuota = false;

  // varias cuentas Claude Pro: la 1 primero; si se acaba su limite salta sola a la 2, y asi
  Future<void> _agregarCuenta() async {
    try {
      await _c.post('/claude/cuentas', {});
      await _leerCuota();
      final nueva = _cuentas.isNotEmpty ? _cuentas.last : null;
      if (nueva != null) await _conectarCuenta(nueva);
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _conectarCuenta(Map cuenta) async {
    try {
      final r = await _c.post('/claude/cuentas/${cuenta['proveedor']}/conectar', {});
      _aviso((r as Map)['ok'] == true
          ? 'En la PC se abrio una ventana con un enlace. Abrelo donde ya tienes la OTRA cuenta (otra PC, el '
              'telefono o incognito), aprueba, y sigue los pasos de la ventana. Esta pantalla se actualiza sola.'
          : '${r['error']}');
      if (r['ok'] == true) unawaited(_esperarSesion(cuenta['proveedor'].toString()));
    } catch (e) {
      _aviso('$e');
    }
  }

  static const _dias = ['L', 'M', 'X', 'J', 'V', 'S', 'D'];

  Widget _botonCuenta(IconData icono, String texto, VoidCallback alTocar, {bool destacado = false}) {
    final estilo = OutlinedButton.styleFrom(
      foregroundColor: destacado ? Colors.black : Colors.white,
      backgroundColor: destacado ? Colors.amber : null,
      side: const BorderSide(color: Colors.white38),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      minimumSize: const Size(0, 34),
      textStyle: const TextStyle(fontSize: 12),
    );
    return OutlinedButton.icon(onPressed: alTocar, style: estilo, icon: Icon(icono, size: 16), label: Text(texto));
  }

  String _textoRol(Map cu) {
    final h = (cu['horario'] as Map?) ?? {};
    final dias = ((h['dias'] as List?) ?? []).map((d) => _dias[d as int]).join('');
    final horario = '$dias ${h['desde']}-${h['hasta']}';
    final ahora = cu['en_uso_ahora'] == true ? 'en uso ahora' : 'no se usa ahora';
    switch (cu['rol']) {
      case 'personal':
        return 'Personal · se cuida: en horario de trabajo ($horario) va de ultima y solo hasta '
            '${cu['reserva']}% de la semana · $ahora';
      case 'trabajo':
        return 'Trabajo · solo $horario · $ahora';
      default:
        return 'Sin marcar: elige si es personal o de trabajo · $ahora';
    }
  }

  Future<void> _ajustarCuenta(Map cu, String que) async {
    Map<String, dynamic>? cambios;
    if (que == 'personal' || que == 'trabajo') {
      cambios = {'rol': que};
    } else if (que == 'horario') {
      final h = Map<String, dynamic>.from((cu['horario'] as Map?) ?? {});
      final dias = Set<int>.from(((h['dias'] as List?) ?? [0, 1, 2, 3, 4]).cast<int>());
      TimeOfDay hora(String? t, int def) {
        final p = (t ?? '').split(':');
        return p.length == 2 ? TimeOfDay(hour: int.parse(p[0]), minute: int.parse(p[1])) : TimeOfDay(hour: def, minute: 0);
      }
      var desde = hora(h['desde'], 8), hasta = hora(h['hasta'], 17);
      String fmt(TimeOfDay t) => '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';
      final ok = await showDialog<bool>(
          context: context,
          builder: (c) => StatefulBuilder(
              builder: (c, set) => AlertDialog(
                    title: const Text('Horario de trabajo'),
                    content: Column(mainAxisSize: MainAxisSize.min, children: [
                      Wrap(spacing: 4, children: [
                        for (var i = 0; i < 7; i++)
                          FilterChip(
                              label: Text(_dias[i]),
                              selected: dias.contains(i),
                              onSelected: (s) => set(() => s ? dias.add(i) : dias.remove(i))),
                      ]),
                      const SizedBox(height: 8),
                      Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
                        TextButton(
                            onPressed: () async {
                              final t = await showTimePicker(context: c, initialTime: desde);
                              if (t != null) set(() => desde = t);
                            },
                            child: Text('Desde ${fmt(desde)}')),
                        TextButton(
                            onPressed: () async {
                              final t = await showTimePicker(context: c, initialTime: hasta);
                              if (t != null) set(() => hasta = t);
                            },
                            child: Text('Hasta ${fmt(hasta)}')),
                      ]),
                    ]),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancelar')),
                      FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Guardar')),
                    ],
                  )));
      if (ok == true) {
        cambios = {
          'horario': {'dias': (dias.toList()..sort()), 'desde': fmt(desde), 'hasta': fmt(hasta)}
        };
      }
    } else if (que == 'reserva') {
      var valor = ((cu['reserva'] as num?) ?? 50).toDouble();
      final ok = await showDialog<bool>(
          context: context,
          builder: (c) => StatefulBuilder(
              builder: (c, set) => AlertDialog(
                    title: const Text('Reserva de tu cuenta personal'),
                    content: Column(mainAxisSize: MainAxisSize.min, children: [
                      Text('En horario de trabajo, Halo deja de usar tu cuenta personal cuando lleva '
                          '${valor.round()}% de la semana. El resto queda para ti.'),
                      Slider(value: valor, min: 0, max: 100, divisions: 20, label: '${valor.round()}%',
                          onChanged: (v) => set(() => valor = v)),
                    ]),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancelar')),
                      FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Guardar')),
                    ],
                  )));
      if (ok == true) cambios = {'reserva': valor.round()};
    }
    if (cambios == null) return;
    try {
      await _c.cambiar('/claude/cuentas/${cu['proveedor']}', cambios);
      await _leerCuota();
    } catch (e) {
      _aviso('$e');
    }
  }

  /// Mientras inicias sesion en la PC, revisa cada 5 s (hasta 5 min) para mostrarla conectada al momento.
  Future<void> _esperarSesion(String proveedor) async {
    for (var i = 0; i < 60 && mounted; i++) {
      await Future.delayed(const Duration(seconds: 5));
      await _leerCuota();
      final c = _cuentas.where((x) => x['proveedor'] == proveedor).firstOrNull;
      if (c != null && c['con_sesion'] == true) {
        _aviso(c['misma_que'] != null
            ? 'Ojo: es la misma cuenta que "${c['misma_que']}". Genera el token desde un navegador donde este '
                'abierta la otra cuenta (incognito).'
            : '${c['nombre']} conectada.');
        return;
      }
    }
  }

  /// Otra cuenta sin cerrar la tuya: en cualquier equipo donde esa cuenta tenga Claude Code se corre
  /// "claude setup-token" y el token que da se pega aqui. Va directo a tu PC y se queda solo alli.
  Future<void> _pegarToken(Map cuenta) async {
    final campo = TextEditingController();
    final token = await showDialog<String>(
        context: context,
        builder: (c) => AlertDialog(
              title: Text('Token de ${cuenta['nombre']}'),
              content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('En el equipo donde esta abierta esa cuenta, abre una terminal y escribe:\n'
                    'claude setup-token\nAprueba en el navegador y copia el token que empieza con sk-ant-oat. '
                    'Pegalo aqui: se guarda solo en tu PC.', style: TextStyle(fontSize: 13)),
                const SizedBox(height: 8),
                TextField(
                    controller: campo, obscureText: true, autocorrect: false, enableSuggestions: false,
                    decoration: const InputDecoration(labelText: 'Token (sk-ant-oat...)')),
              ]),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(c, campo.text.trim()), child: const Text('Guardar')),
              ],
            ));
    campo.dispose();
    if (token == null || token.isEmpty) return;
    try {
      await _c.post('/claude/cuentas/${cuenta['proveedor']}/token', {'token': token});
      _aviso('Token guardado. Probando la cuenta...');
      final r = await _c.post('/probar/${cuenta['proveedor']}', {}, espera: const Duration(seconds: 90));
      _aviso((r as Map)['ok'] == true ? '${cuenta['nombre']} funciona.' : 'No funciono: ${r['error'] ?? r}');
      await _leerCuota();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _quitarCuenta(Map cuenta) async {
    final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
              title: Text('¿Quitar ${cuenta['nombre']}?'),
              content: const Text('Halo deja de usarla. La sesion guardada en la PC no se borra.'),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
                TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Quitar')),
              ],
            ));
    if (ok != true) return;
    try {
      await _c.borrar('/claude/cuentas/${cuenta['proveedor']}');
      await _leerCuota();
    } catch (e) {
      _aviso('$e');
    }
  }

  /// Cada modelo en su propia caja: borde de color a la izquierda (verde = listo, gris = inactivo), fondo
  /// propio y separacion, asi se ve donde empieza y termina la informacion de cada uno
  Widget _cajaModelo({required bool activo, required Widget child, VoidCallback? alTocar}) {
    final color = activo ? Colors.greenAccent.shade400 : Colors.white24;
    final caja = Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 10),
      decoration: BoxDecoration(
        color: Colors.white.withValues(alpha: 0.05),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: Colors.white12),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(10),
        child: Container(
          // franja de color a la izquierda: dice de un vistazo si el modelo esta listo
          decoration: BoxDecoration(border: Border(left: BorderSide(color: color, width: 5))),
          padding: const EdgeInsets.fromLTRB(12, 10, 8, 10),
          child: child,
        ),
      ),
    );
    return alTocar == null ? caja : InkWell(borderRadius: BorderRadius.circular(10), onTap: alTocar, child: caja);
  }

  Widget _estadoModelo(bool activo) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        decoration: BoxDecoration(
          color: (activo ? Colors.greenAccent : Colors.white38).withValues(alpha: 0.15),
          borderRadius: BorderRadius.circular(20),
        ),
        child: Text(activo ? 'activo' : 'inactivo',
            style: TextStyle(fontSize: 11, color: activo ? Colors.greenAccent : Colors.white60)),
      );

  /// "Cuenta: correo", o por que no se sabe (Google y Groq no lo dicen, una cuenta con token tampoco)
  String _lineaCuenta(dynamic correo, dynamic detalle) {
    final c = (correo ?? '').toString();
    if (c.isNotEmpty) return 'Cuenta: $c';
    final d = (detalle ?? '').toString();
    return d.isEmpty ? 'Cuenta: todavía sin revisar' : 'Cuenta: no se sabe ($d)';
  }

  List<Widget> _listaCuentas(Map q) {
    if (_cuentas.length <= 1) {
      return [
        if (_cuentas.isNotEmpty)
          Text(_lineaCuenta(_cuentas.first['correo'], _cuentas.first['cuenta_detalle']),
              style: const TextStyle(fontSize: 12, color: Colors.white70)),
        ..._barrasPlan(q['plan']),
        const SizedBox(height: 6),
        TextButton.icon(
            onPressed: _agregarCuenta, icon: const Icon(Icons.add), label: const Text('Agregar otra cuenta Claude Pro')),
      ];
    }
    final out = <Widget>[];
    for (final cu in _cuentas) {
      final sesion = cu['con_sesion'] == true;
      final caja = <Widget>[];
      caja.add(Text('${cu['nombre']}'
          '${!sesion ? ' · falta conectarla' : cu['misma_que'] != null ? ' · es la misma cuenta que "${cu['misma_que']}"' : cu['disponible'] == false ? ' · sin cupo ahora' : ' · conectada'}',
          style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 14)));
      caja.add(Text(_lineaCuenta(cu['correo'], cu['cuenta_detalle']),
          style: const TextStyle(fontSize: 12, color: Colors.white70)));
      caja.add(Text(_textoRol(cu), style: const TextStyle(fontSize: 11, color: Colors.white60)));
      // botones con texto (no solo iconos): se ven y se entienden en cualquier telefono
      final personal = cu['rol'] == 'personal';
      final principal = cu['proveedor'] == 'claude_pro';
      caja.add(Padding(
        padding: const EdgeInsets.only(top: 6, bottom: 2),
        child: Wrap(spacing: 8, runSpacing: 6, children: [
          if (!principal)
            _botonCuenta(Icons.vpn_key, 'Pegar token', () => _pegarToken(cu), destacado: !sesion),
          _botonCuenta(personal ? Icons.work_outline : Icons.person_outline,
              personal ? 'Marcar como trabajo' : 'Marcar como personal',
              () => _ajustarCuenta(cu, personal ? 'trabajo' : 'personal')),
          if (!personal) _botonCuenta(Icons.schedule, 'Horario', () => _ajustarCuenta(cu, 'horario')),
          if (personal) _botonCuenta(Icons.shield_outlined, 'Reserva', () => _ajustarCuenta(cu, 'reserva')),
          if (!sesion && principal)
            _botonCuenta(Icons.login, 'Iniciar sesion en la PC', () => _conectarCuenta(cu)),
          if (!principal) _botonCuenta(Icons.delete_outline, 'Quitar', () => _quitarCuenta(cu)),
        ]),
      ));
      caja.addAll(_barrasPlan(cu['plan'], pie: false));
      out.add(_cajaModelo(
          activo: sesion && cu['disponible'] != false,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: caja)));
    }
    out.add(const SizedBox(height: 6));
    out.add(const Text('En horario de trabajo se usan primero las de trabajo y la personal queda de ultima. '
        'Fuera de ese horario (noches y fines de semana) solo se usa la personal. El trabajo de fondo nunca '
        'gasta la personal. Cada barra incluye lo que esa cuenta usa en Halo, la app de Claude y Claude Code.',
        style: TextStyle(fontSize: 11, color: Colors.white54)));
    out.add(TextButton.icon(onPressed: _agregarCuenta, icon: const Icon(Icons.add), label: const Text('Agregar cuenta')));
    return out;
  }

  Future<void> _leerCuota() async {
    if (_leyendoCuota) return;
    _leyendoCuota = true;
    try {
      final r = await _c.get('/claude/cuota');
      if (mounted) setState(() => _cuota = (r as Map).cast<String, dynamic>());
      final cs = await _c.get('/claude/cuentas');
      if (mounted) setState(() => _cuentas = ((cs as Map)['cuentas'] as List? ?? []).cast<Map>());
    } catch (_) {
    } finally {
      _leyendoCuota = false;
    }
  }

  Future<void> _modoClaude(String modo) async {
    try {
      final r = await _c.put('/claude/cuota', {'modo': modo});
      if (mounted) setState(() => _cuota = (r as Map).cast<String, dynamic>());
    } catch (e) {
      _aviso('$e');
    }
  }

  Widget _tarjetaCuota() {
    final q = _cuota;
    if (q == null) return const SizedBox.shrink();
    final modo = (q['modo'] ?? 'equilibrado').toString();
    final tope5 = q['tope_5h'], topeSem = q['tope_semana'];
    final hasta = q['limite_del_plan_hasta'];
    final plan = q['plan_reciente'] is Map ? q['plan_reciente'] as Map : const {};
    final p5 = (plan['cinco_horas'] is Map ? plan['cinco_horas']['porcentaje'] : null);
    final pSem = (plan['semana'] is Map ? plan['semana']['porcentaje'] : null);
    final uso = q['segun_plan'] == true
        ? 'Halo usa tu plan hasta el ${q['reserva_5h']}% (5 horas) y el ${q['reserva_semana']}% (semana); el resto queda '
            'para ti.${p5 != null ? ' Ahora: ${(p5 as num).round()}% y ${((pSem ?? 0) as num).round()}%.' : ''}'
        : tope5 == null
            ? 'Sin tope de Halo: solo el limite de tu plan. Usado: ${q['usados_5h']} en 5 h, ${q['usados_semana']} en la semana.'
            : 'Usado por Halo: ${q['usados_5h']} de $tope5 (5 horas) y ${q['usados_semana']} de $topeSem (semana).';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Tu Claude Pro', style: TextStyle(fontWeight: FontWeight.bold)),
          const SizedBox(height: 4),
          const Text('Comparte limites con la app de Claude. La memoria del dia a dia nunca lo gasta.',
              style: TextStyle(fontSize: 12)),
          const SizedBox(height: 8),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'ahorro', label: Text('Ahorro')),
              ButtonSegment(value: 'equilibrado', label: Text('Equilibrado')),
              ButtonSegment(value: 'maximo', label: Text('Maximo')),
            ],
            selected: {modo},
            onSelectionChanged: (v) => _modoClaude(v.first),
          ),
          const SizedBox(height: 6),
          Text(switch (modo) {
            'ahorro' => 'Claude solo para lo dificil, con Haiku. Lo demas con los modelos gratis y el local.',
            'maximo' => 'Claude primero para casi todo.',
            _ => 'Claude para tus cuentas, mensajes y lo dificil. Lo demas, gratis o local.',
          }, style: const TextStyle(fontSize: 12)),
          const SizedBox(height: 4),
          Text(hasta != null ? 'Tu plan llego al limite: Halo sigue con los demas modelos hasta que se renueve.' : uso,
              style: TextStyle(fontSize: 12, color: hasta != null ? Colors.orangeAccent : null)),
          ..._listaCuentas(q),
        ]),
      ),
    );
  }

  /// El % real de tu plan (lo informa Claude Code en cada respuesta): ventana de 5 horas y semana.
  List<Widget> _barrasPlan(dynamic plan, {bool pie = true}) {
    if (plan is! Map) {
      return const [
        SizedBox(height: 6),
        Text('Tu plan: el porcentaje aparece despues de la proxima respuesta con Claude.',
            style: TextStyle(fontSize: 12, color: Colors.white54)),
      ];
    }
    const dias = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo'];
    String hora(DateTime d) => '${d.hour % 12 == 0 ? 12 : d.hour % 12}:${d.minute.toString().padLeft(2, '0')} '
        '${d.hour < 12 ? 'am' : 'pm'}';
    Widget barra(String titulo, dynamic v, bool semana) {
      if (v is! Map) return const SizedBox.shrink();
      final pct = ((v['porcentaje'] ?? 0) as num).toDouble();
      final r = v['renueva'];
      final cuando = r is num ? DateTime.fromMillisecondsSinceEpoch((r * 1000).round()) : null;
      final renueva = cuando == null
          ? ''
          : semana
              ? ' · se renueva el ${dias[cuando.weekday - 1]} ${hora(cuando)}'
              : ' · se renueva a las ${hora(cuando)}';
      final color = pct >= 90 ? Colors.redAccent : (pct >= 70 ? Colors.orangeAccent : Colors.tealAccent);
      return Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('$titulo: ${pct.toStringAsFixed(0)}%$renueva', style: const TextStyle(fontSize: 12)),
          const SizedBox(height: 4),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(value: (pct / 100).clamp(0.0, 1.0), minHeight: 8, color: color),
          ),
        ]),
      );
    }

    return [
      const SizedBox(height: 4),
      barra('Tu plan, ventana de 5 horas', plan['cinco_horas'], false),
      barra('Tu plan, semana', plan['semana'], true),
      if (pie) const SizedBox(height: 4),
      if (pie)
        const Text('Incluye todo lo que usas: Halo, la app de Claude y Claude Code.',
            style: TextStyle(fontSize: 11, color: Colors.white54)),
    ];
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  // ------------------------------------------------------------------ vincular
  /// Copia el enlace para abrir esta misma app en el navegador (en cualquier dispositivo con Tailscale).
  Future<void> _enlaceWeb() async {
    final enlace = _c.enlaceWeb;
    await Clipboard.setData(ClipboardData(text: enlace));
    if (!mounted) return;
    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Usar Halo en la web'),
        content: SelectableText('Enlace copiado. Abrelo en el navegador de tu computadora o tablet '
            '(con Tailscale activo). Es el mismo chat y la misma memoria: todo queda sincronizado.\n\n'
            'En la misma PC tambien puedes abrir http://127.0.0.1:8765/web\n\n'
            'No lo compartas: el enlace incluye tu llave de acceso.'),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Listo'))],
      ),
    );
  }

  Future<void> _escanear() async {
    final permiso = await Permission.camera.request();
    if (!permiso.isGranted) {
      _aviso('Halo Stack necesita la camara para leer el codigo. Activala en Ajustes de Android.');
      if (permiso.isPermanentlyDenied) await openAppSettings();
      return;
    }
    if (!mounted) return;
    final datos = await Navigator.push<String>(
      context,
      MaterialPageRoute(builder: (_) => const _Escaner()),
    );
    if (datos == null) return;
    if (await widget.s.ajustes.vincularDesde(datos)) {
      await _c.reiniciar();
      _aviso('Vinculado. Conectando...');
    } else {
      _aviso('Ese codigo no es de Halo Stack');
    }
  }

  Future<void> _manual() async {
    final url = TextEditingController(text: widget.s.ajustes.servidor);
    final tok = TextEditingController(text: widget.s.ajustes.token);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Vincular a mano'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          TextField(controller: url, decoration: const InputDecoration(labelText: 'Direccion (ej. http://mi-pc:8765)')),
          TextField(controller: tok, decoration: const InputDecoration(labelText: 'Token')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Guardar')),
        ],
      ),
    );
    if (ok != true) return;
    await widget.s.ajustes.vincular(url.text, tok.text);
    await _c.reiniciar();
  }

  // ------------------------------------------------------------------ proveedores
  Future<void> _configurarProveedor(String nombre, Map p) async {
    final clave = TextEditingController();
    String modelo = (p['modelo'] ?? '').toString();
    List<String> modelos = [];
    var auto = p['modelo_auto'] != false;
    Map<String, String> estadoDe = {};
    String recomendado = (p['modelo_recomendado'] ?? '').toString();
    final automatizable = p.containsKey('modelo_auto');
    String? errorModelos;
    final necesitaClave = p['tipo'] == 'openai' || p['tipo'] == 'anthropic';
    // perfiles gratis: solo se usan si confirmas que tu cuenta cumple la condicion (Halo no la puede revisar)
    const gratis = {
      'gemini_gratis': [
        'Confirmé que el proyecto de esta clave no tiene facturación vinculada',
        'Revísalo en Google AI Studio. Gratis con límites; Google puede usar lo que envíes para mejorar sus productos.'
      ],
      'mistral_gratis': [
        'Confirmé que mi organización de Mistral está en el plan gratis (Experiment)',
        'Pide verificar tu teléfono y Mistral puede entrenar con lo que envíes. Halo nunca le manda tu memoria, '
            'tus cuentas, tus chats ni tus fotos.'
      ],
      'openai_gratis': [
        'Confirmé que OpenAI me muestra "enrolled for complimentary daily tokens"',
        'Necesita saldo positivo y comparte lo que envíes con OpenAI. Pasando la cuota cobra: Halo se detiene en tu '
            'tope diario, sin herramientas y sin tus datos personales.'
      ],
      'cloudflare_gratis': [
        'Confirmé que mi cuenta de Cloudflare está en el plan Workers Free',
        'En el plan Free, al pasar las 10.000 neuronas del día da error y no cobra. En Workers Paid sí cobraría.'
      ],
    };
    const ayuda = {
      'openrouter_gratis': 'Crea la clave en openrouter.ai (Keys), sin tarjeta. Halo solo usa sus modelos ":free" '
          '(\$0): 20 por minuto y 50 al día; 1000 al día si alguna vez compras 10 créditos. No recibe tus datos personales.',
      'zai_gratis': 'Crea la clave en z.ai (API Keys). Halo solo usa los modelos GLM Flash, que cuestan \$0 '
          '(uno a la vez). No recibe tus datos personales.',
      'cloudflare_gratis': 'En dash.cloudflare.com: copia el Account ID (32 letras y números) y crea un token de API '
          'con permiso "Workers AI". 10.000 neuronas al día (unos cientos de preguntas con GLM-4.7-Flash); se renueva a '
          'las 00:00 UTC (7 pm en Miami en invierno). Cloudflare no entrena con lo que recibe.',
      'mistral_gratis': 'Mistral quitó la API gratis: en su modo Free toda pregunta da error 402. Solo sirve si pagas '
          'un plan con API.',
    };
    final esGratis = gratis.containsKey(nombre);
    final cuentaCf = TextEditingController(text: (p['cuenta_id'] ?? '').toString());
    var sinFacturacion = p['confirmo_gratis'] == true;
    // Gemini con clave propia: sin facturacion, Google usa lo que recibe para entrenar y Halo no le manda tus datos
    final esGoogle = (p['url'] ?? '').toString().contains('generativelanguage.googleapis.com') &&
        !esGratis && p['clave_de'] == null;
    var conFacturacion = p['facturacion_confirmada'] == true;
    final tope = TextEditingController(text: (p['tope_tokens_dia'] ?? '').toString());

    Future<void> cargarModelos(StateSetter set) async {
      try {
        final r = await _c.get('/modelos/$nombre');
        set(() {
          modelos = List<String>.from(r['modelos'] as List);
          for (final d in (r['detalle'] as List? ?? [])) {
            final m = Map<String, dynamic>.from(d as Map);
            estadoDe[m['id'].toString()] = _estados[m['estado']] ?? (m['estado'] ?? '').toString();
          }
          if ((r['recomendado'] ?? '').toString().isNotEmpty) recomendado = r['recomendado'].toString();
          // la lista trae nombres con y sin "models/": que el elegido coincida
          if (!modelos.contains(modelo) && modelos.contains('models/$modelo')) modelo = 'models/$modelo';
          if (!modelos.contains(modelo) && modelo.startsWith('models/') && modelos.contains(modelo.substring(7))) {
            modelo = modelo.substring(7);
          }
        });
      } catch (e) {
        set(() => errorModelos = 'Guarda la API key primero para ver los modelos');
      }
    }

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(builder: (ctx, set) {
        if (modelos.isEmpty && errorModelos == null && (p['listo'] == true || !necesitaClave)) {
          cargarModelos(set);
        }
        return AlertDialog(
          title: Text((p['nombre'] ?? nombre).toString()),
          content: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              if (ayuda[nombre] != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Text(ayuda[nombre]!, style: Theme.of(ctx).textTheme.bodySmall),
                ),
              if (necesitaClave)
                TextField(
                  controller: clave,
                  onChanged: (_) { if (esGratis) set(() => sinFacturacion = false); },
                  obscureText: true,
                  decoration: InputDecoration(
                    labelText: 'API key',
                    helperText: p['tiene_api_key'] == true ? 'Guardada (termina en ${p['api_key_final']})' : 'Se guarda solo en tu PC',
                  ),
                ),
              if (nombre == 'cloudflare_gratis')
                TextField(
                  controller: cuentaCf,
                  decoration: const InputDecoration(labelText: 'Account ID de Cloudflare'),
                ),
              if (p['cuenta_detectada'] is Map)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.account_circle_outlined),
                  title: Text(((p['cuenta_detectada'] as Map)['correo'] ?? '').toString().isNotEmpty
                      ? 'Cuenta: ${(p['cuenta_detectada'] as Map)['correo']}'
                      : 'Cuenta no detectada'),
                  subtitle: ((p['cuenta_detectada'] as Map)['detalle'] ?? '').toString().isEmpty
                      ? null
                      : Text('${(p['cuenta_detectada'] as Map)['detalle']}'),
                ),

              if (esGratis)
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  title: Text(gratis[nombre]![0]),
                  subtitle: Text(gratis[nombre]![1]),
                  value: sinFacturacion,
                  onChanged: (v) => set(() => sinFacturacion = v ?? false),
                ),
              if (esGoogle)
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('El proyecto de esta clave tiene la facturación activa'),
                  subtitle: const Text('Con facturación, Google no usa lo que le mandas para entrenar y Gemini '
                      'puede contestar con tus datos. Sin confirmar, solo recibe preguntas sin datos tuyos. Revísalo '
                      'en aistudio.google.com (Billing).'),
                  value: conFacturacion,
                  onChanged: (v) => set(() => conFacturacion = v ?? false),
                ),
              if (nombre == 'openai_gratis')
                TextField(
                  controller: tope,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                    labelText: 'Tope de tokens por día',
                    helperText: 'Debajo de tu cuota gratis (2.5 millones en los niveles 1 y 2). Reinicia 00:00 UTC.',
                  ),
                ),
              const SizedBox(height: 12),
              if (automatizable)
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Elegir el mejor modelo solo (recomendado)'),
                  subtitle: Text(recomendado.isNotEmpty
                      ? 'Halo recomienda: $recomendado. Revisa los modelos nuevos cada 12 horas.'
                      : 'Halo busca los modelos de este servicio y elige el mejor gratis.'),
                  value: auto,
                  onChanged: (v) => set(() => auto = v),
                ),
              if (modelos.isNotEmpty && !(automatizable && auto))
                DropdownButtonFormField<String>(
                  isExpanded: true,
                  value: modelos.contains(modelo) ? modelo : null,
                  decoration: const InputDecoration(labelText: 'Modelo (elegido por ti)'),
                  items: [
                    for (final m in modelos)
                      DropdownMenuItem(
                          value: m,
                          child: Text(
                              m.isEmpty
                                  ? '(por defecto)'
                                  : '$m${m == recomendado || m == 'models/$recomendado' ? ' · recomendado' : ''}'
                                      '${estadoDe[m.replaceFirst('models/', '')] != null ? ' · ${estadoDe[m.replaceFirst('models/', '')]}' : ''}',
                              overflow: TextOverflow.ellipsis))
                  ],
                  onChanged: (v) => set(() => modelo = v ?? ''),
                )
              else if (automatizable && auto)
                const SizedBox.shrink()
              else
                TextFormField(
                  initialValue: modelo,
                  decoration: InputDecoration(labelText: 'Modelo', helperText: errorModelos),
                  onChanged: (v) => modelo = v,
                ),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cerrar')),
            if (p['listo'] == true)
              TextButton(
                onPressed: () async {
                  _aviso('Probando...');
                  try {
                    final r = await _c.post('/probar/$nombre', {}, espera: const Duration(seconds: 90));
                    _aviso(r['ok'] == true
                        ? '${r['segundos']} s · ${r['respuesta']}'
                        : 'No funciona: ${r['error']}');
                  } catch (e) {
                    _aviso('$e');
                  }
                },
                child: const Text('Probar'),
              ),
            FilledButton(
              onPressed: () async {
                try {
                  final r = await _c.put('/config/proveedor/$nombre', {
                    if (clave.text.trim().isNotEmpty) 'api_key': clave.text.trim(),
                    if (!(automatizable && auto)) 'modelo': modelo,
                    if (automatizable) 'modelo_auto': auto,
                    if (esGratis) 'confirmo_gratis': sinFacturacion,
                    if (esGoogle) 'facturacion_confirmada': conFacturacion,
                    if (nombre == 'cloudflare_gratis' && cuentaCf.text.trim().isNotEmpty)
                      'cuenta_id': cuentaCf.text.trim(),
                    if (nombre == 'openai_gratis' && int.tryParse(tope.text.trim()) != null)
                      'tope_tokens_dia': int.parse(tope.text.trim()),
                  });
                  _c.actualizarProveedores(r as Map<String, dynamic>);
                  if (clave.text.trim().isNotEmpty && modelos.isEmpty) {
                    clave.clear();
                    errorModelos = null;
                    await cargarModelos(set);
                    return;
                  }
                  if (ctx.mounted) Navigator.pop(ctx);
                } catch (e) {
                  _aviso('$e');
                }
              },
              child: const Text('Guardar'),
            ),
          ],
        );
      }),
    );
  }

  Future<void> _principal(String nombre) async {
    try {
      final r = await _c.put('/config/principal', {'nombre': nombre});
      _c.actualizarProveedores(r as Map<String, dynamic>);
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _actualizarFirmware() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Actualizar firmware de los lentes'),
        content: const Text('Tarda unos minutos. No apagues los lentes ni cierres la app. '
            'Deben estar cargando o tener al menos 20 % de bateria.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Actualizar')),
        ],
      ),
    );
    if (ok != true) return;
    _aviso(await widget.s.halo.actualizarFirmware());
  }

  @override
  Widget build(BuildContext context) {
    final a = widget.s.ajustes;
    final h = widget.s.halo;
    final conectado = _c.estado == EstadoConexion.conectado;
    final titulo = Theme.of(context).textTheme.titleMedium;
    return ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 24), children: _porImportancia([
      // buscar un ajuste por lo que hace ("volumen", "cuota", "whisper"...) en vez de abrir seccion por seccion
      TextField(
        controller: _buscar,
        onChanged: (v) => setState(() => _filtro = v.trim().toLowerCase()),
        decoration: InputDecoration(
          prefixIcon: const Icon(Icons.search),
          hintText: 'Buscar un ajuste',
          suffixIcon: _filtro.isEmpty
              ? null
              : IconButton(
                  tooltip: 'Borrar',
                  icon: const Icon(Icons.close),
                  onPressed: () => setState(() {
                        _buscar.clear();
                        _filtro = '';
                      })),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(24)),
        ),
      ),
      const SizedBox(height: 4),
      if (_filtro.isEmpty) _novedades(),
      if (kIsWeb) ...[
        _seccion(Icons.system_update_alt, 'Versión de la web', [
        Card(
          child: ListTile(
            leading: const Icon(Icons.system_update_alt),
            title: const Text('Se actualiza sola'),
            subtitle: const Text('Cuando la PC instala una versión nueva, esta página se vuelve a cargar sola '
                '(igual que la app del teléfono). Los ajustes son los mismos en la web y en el teléfono: se guardan en tu PC.'),
            trailing: TextButton(onPressed: recargarPagina, child: const Text('Recargar')),
          ),
        ),
        if (conectado) VolverTarjeta(widget.s),
        const SizedBox(height: 12),
        ]),
      ],
      if (!kIsWeb) ...[
        _seccion(Icons.system_update_alt, 'Versión de la app', [
        if (conectado) VolverTarjeta(widget.s),
        Card(
          child: Column(children: [
            ListTile(
              leading: Icon(Icons.system_update_outlined,
                  color: widget.s.actualizador.disponible != null ? Colors.amber : null),
              title: Text(widget.s.actualizador.disponible != null
                  ? 'Instalar la version ${widget.s.actualizador.disponible}'
                  : 'Actualizar ahora'),
              subtitle: Text(widget.s.actualizador.instalada > 0
                  ? 'Tienes la version ${widget.s.actualizador.instalada}'
                  : 'Busca e instala la ultima version'),
              enabled: conectado,
              onTap: () async {
                final hay = await widget.s.actualizador
                    .revisar(_c, instalarSola: true, avisarSiNoHay: true);
                if (!hay) _aviso(widget.s.actualizador.mensaje ?? 'Ya tienes la ultima version');
                if (mounted) setState(() {});
              },
            ),
            SwitchListTile(
              title: const Text('Actualizar sola'),
              subtitle: const Text('Instala la version nueva apenas tu PC la tenga'),
              value: a.actualizarSola,
              onChanged: (v) async {
                await a.setActualizarSola(v);
                if (mounted) setState(() {});
              },
            ),
          ]),
        ),
        const SizedBox(height: 12),
        ]),
      ],
      _seccion(Icons.computer, 'Tu PC', [
      Card(
        child: Column(children: [
          ListTile(
            leading: Icon(Icons.computer, color: conectado ? Colors.greenAccent : null),
            title: Text(a.servidor.isEmpty ? 'Sin vincular' : a.servidor),
            subtitle: Text(switch (_c.estado) {
              EstadoConexion.conectado => 'Conectada',
              EstadoConexion.conectando => 'Conectando...',
              EstadoConexion.desconectado => _c.error ?? 'Sin conexion (¿Tailscale activo en el telefono?)',
              EstadoConexion.sinConfigurar => 'En la PC abre "Vincular telefono" y escanea el codigo',
            }),
          ),
          OverflowBar(alignment: MainAxisAlignment.end, children: [
            if (conectado && !kIsWeb)
              TextButton.icon(
                onPressed: _enlaceWeb,
                icon: const Icon(Icons.open_in_browser),
                label: const Text('Usar en la web'),
              ),
            TextButton(onPressed: _manual, child: const Text('A mano')),
            if (!kIsWeb)
              FilledButton.icon(
                  onPressed: _escanear, icon: const Icon(Icons.qr_code_scanner), label: const Text('Escanear codigo')),
          ]),
        ]),
      ),
      const SizedBox(height: 12),
      ]),
      // en la web no hay camara de lentes: solo el enlace a la pagina del emulador
      if (kIsWeb) _seccion(Icons.visibility_outlined, 'Lentes Halo', [_tarjetaEmulador(), ..._appsYObjetos()]),
      if (!kIsWeb) ...[
      if (conectado)
        _seccion(Icons.memory, 'Uso de la PC', [RecursosTarjeta(widget.s)]),
      _seccion(Icons.visibility_outlined, 'Lentes Halo', [
      // mientras no hay lentes reales vinculados: el celular hace de lentes para probar y desarrollar
      if ((a.ultimoHalo ?? '').isEmpty && !h.conectado)
      Card(
        child: ListTile(
          leading: const Icon(Icons.view_in_ar),
          title: const Text('Lentes virtuales (emulador)'),
          subtitle: ValueListenableBuilder<bool>(
            valueListenable: widget.s.lentesVirtuales,
            builder: (_, on, __) => Text(
                on
                    ? 'ENCENDIDOS: la camara y el microfono van a la PC. Entra para detenerlos'
                    : 'El celular hace de lentes: su camara y su microfono van a la PC, que muestra la '
                        'pantalla de los Halo en http://127.0.0.1:8765/emulador',
                style: on ? const TextStyle(color: Colors.greenAccent) : null),
          ),
          trailing: const Icon(Icons.chevron_right),
          onTap: () => Navigator.of(context)
              .push(MaterialPageRoute(builder: (_) => LentesVirtualesPantalla(widget.s))),
        ),
      ),
      if ((a.ultimoHalo ?? '').isEmpty && !h.conectado) _tarjetaEmulador(),
      ..._appsYObjetos(),
      Card(
        child: Column(children: [
          ListTile(
            leading: Icon(Icons.visibility, color: h.conectado ? Colors.greenAccent : null),
            title: Text(switch (h.estado) {
              EstadoHalo.desconectado => 'Desconectados',
              EstadoHalo.buscando => 'Buscando...',
              EstadoHalo.conectando => 'Conectando...',
              EstadoHalo.error => 'Error',
              _ => 'Conectados',
            }),
            subtitle: Text(h.mensaje ?? 'Clic: hablar o callar · Clic largo: foto + pregunta, o siguiente pagina'),
            trailing: h.bateria == null
                ? null
                : Row(mainAxisSize: MainAxisSize.min, children: [
                    Icon(h.cargando ? Icons.battery_charging_full : Icons.battery_std,
                        size: 18, color: (h.bateria ?? 100) <= 20 && !h.cargando ? Colors.orangeAccent : null),
                    Text(' ${h.bateria}%'),
                  ]),
          ),
          if (h.estado == EstadoHalo.actualizando) LinearProgressIndicator(value: h.progresoFirmware),
          if (h.ultimaPregunta.isNotEmpty)
            ListTile(dense: true, title: Text('Tu: ${h.ultimaPregunta}'), subtitle: Text(h.ultimaRespuesta)),
          ListTile(
            title: const Text('Ganancia del microfono'),
            subtitle: Slider(
              value: a.gananciaMic.toDouble(),
              min: -10,
              max: 10,
              divisions: 20,
              label: '${a.gananciaMic}',
              onChanged: (v) => a.setGananciaMic(v.round()),
            ),
          ),
          SwitchListTile(
            title: const Text('Respuestas con voz en los lentes'),
            subtitle: const Text('La voz de la PC sale por el altavoz de Halo'),
            value: a.vozEnLentes,
            onChanged: a.setVozEnLentes,
          ),
          ListTile(
            title: const Text('Volumen de los lentes'),
            subtitle: Slider(
              value: a.volumenLentes.toDouble(),
              min: 0,
              max: 100,
              divisions: 20,
              label: '${a.volumenLentes}',
              onChanged: (v) => a.setVolumenLentes(v.round()),
            ),
          ),
          ListTile(
            title: const Text('Tamano del texto en los lentes'),
            subtitle: Slider(
              value: a.fuenteLentes.toDouble(),
              min: 8,
              max: 16,
              divisions: 8,
              label: '${a.fuenteLentes}',
              onChanged: (v) => a.setFuenteLentes(v.round()),
            ),
          ),
          if (h.firmware != null)
            ListTile(
              dense: true,
              title: Text('Firmware ${h.firmware}'),
              subtitle: Text(h.firmwareNuevo ? 'Hay una version nueva: $firmwareIncluido' : 'Al dia'),
              trailing: h.firmwareNuevo
                  ? TextButton(onPressed: _actualizarFirmware, child: const Text('Actualizar'))
                  : null,
            ),
          SwitchListTile(
            title: const Text('Mantener conectado con la pantalla apagada'),
            value: a.segundoPlano,
            onChanged: a.setSegundoPlano,
          ),
          OverflowBar(alignment: MainAxisAlignment.end, children: [
            if (h.conectado)
              TextButton(onPressed: h.desconectar, child: const Text('Desconectar'))
            else
              FilledButton.icon(
                onPressed: (h.estado == EstadoHalo.buscando || h.estado == EstadoHalo.conectando) ? null : h.conectar,
                icon: const Icon(Icons.bluetooth),
                label: const Text('Conectar lentes'),
              ),
          ]),
        ]),
      ),
      const SizedBox(height: 12),
      ]),
      ],
      _seccion(Icons.psychology_outlined, 'Modelos', [
      if (!conectado) const Card(child: ListTile(title: Text('Conecta con tu PC para configurar los modelos'))),
      if (conectado) _tarjetaCuota(),
      if (conectado) _tarjetaUsoModelos(),
      if (conectado)
        Card(
          child: Column(children: [
            ListTile(
              leading: Radio<String>(
                value: 'auto',
                groupValue: _c.principal,
                onChanged: (v) => _principal('auto'),
              ),
              title: const Text('Automatico (recomendado)'),
              subtitle: const Text('Elige solo el modelo segun la pregunta: charla y cosas tuyas con el local '
                  '(rapido y privado); correo, Drive, noticias y preguntas dificiles con Gemini.'),
              onTap: () => _principal('auto'),
            ),
            ListTile(
              leading: const Icon(Icons.manage_search),
              title: const Text('Revisar de qué cuenta es cada clave'),
              subtitle: const Text('Claude Pro, OpenAI y Mistral lo dicen solos; Google y Groq no.'),
              onTap: () async {
                try {
                  final r = await _c.post('/config/cuentas/identificar', {}, espera: const Duration(seconds: 70));
                  _c.actualizarProveedores(r as Map<String, dynamic>);
                  if (mounted) setState(() {});
                  _aviso('Cuentas revisadas.');
                } catch (e) {
                  _aviso('No se pudo revisar: $e');
                }
              },
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
              child: Text('Orden de uso: el 1 contesta primero. Si se agota o no contesta, pasa solo al siguiente. '
                  'Halo busca cada 12 horas los modelos nuevos de cada servicio y elige el mejor gratis. Puedes '
                  'ordenarlos por crédito gratis que queda hoy, por inteligencia o a mano (tus datos personales '
                  'nunca van a los modelos que entrenan con lo que reciben, aunque estén arriba).',
                  style: Theme.of(context).textTheme.bodySmall),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12),
              child: Wrap(spacing: 6, runSpacing: 4, children: [
                ChoiceChip(
                  label: const Text('Automático'),
                  selected: _criterio == 'auto',
                  onSelected: (_) => _cambiarOrden({'criterio': 'auto'}),
                ),
                ChoiceChip(
                  avatar: const Icon(Icons.savings_outlined, size: 16),
                  label: const Text('Por crédito gratis'),
                  selected: _criterio == 'credito',
                  onSelected: (_) => _cambiarOrden({'criterio': 'credito'}),
                ),
                ChoiceChip(
                  avatar: const Icon(Icons.psychology_outlined, size: 16),
                  label: const Text('Por inteligencia'),
                  selected: _criterio == 'inteligencia',
                  onSelected: (_) => _cambiarOrden({'criterio': 'inteligencia'}),
                ),
                FilterChip(
                  avatar: const Icon(Icons.swap_vert, size: 16),
                  label: Text(_criterio == 'manual' ? 'A mano (tuyo)' : 'Cambiar a mano'),
                  selected: _moviendo || _criterio == 'manual',
                  onSelected: (v) => setState(() => _moviendo = v),
                ),
              ]),
            ),
            ListTile(
              leading: const Icon(Icons.auto_awesome),
              title: const Text('Buscar modelos nuevos ahora'),
              subtitle: const Text('Prueba los más recientes de cada servicio y elige el mejor gratis.'),
              onTap: () async {
                _aviso('Buscando y probando modelos (hasta 2 minutos)...');
                try {
                  final r = await _c.post('/modelos/actualizar', {}, espera: const Duration(seconds: 180));
                  _c.actualizarProveedores(Map<String, dynamic>.from(r as Map));
                  await _leerUso();
                  _aviso('Modelos revisados.');
                } catch (e) {
                  _aviso('No se pudo revisar: $e');
                }
              },
            ),
            for (final e in (_c.proveedores.entries.toList()
                  ..sort((a, b) => (_posicion(a.key) ?? 999).compareTo(_posicion(b.key) ?? 999))))
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                child: _cajaModelo(
                activo: (e.value as Map)['listo'] == true,
                child: ListTile(
                contentPadding: EdgeInsets.zero,
                leading: Radio<String>(
                  value: e.key,
                  groupValue: _c.principal,
                  onChanged: (e.value as Map)['listo'] == true ? (v) => _principal(v!) : null,
                ),
                title: Text('${_posicion(e.key) != null ? '${_posicion(e.key)}. ' : ''}${((e.value as Map)['nombre'] ?? e.key)}',
                    style: const TextStyle(fontWeight: FontWeight.bold)),
                subtitle: Text(((e.value as Map)['listo'] == true
                        ? ((e.value as Map).containsKey('modelo_auto')
                            ? 'Listo · ${_lineaModelo(e.value as Map)}'
                            : 'Listo · ${((e.value as Map)['modelo'] ?? '').toString().isEmpty ? 'modelo por defecto' : (e.value as Map)['modelo']}')
                        : ((e.value as Map)['tipo'] == 'claude_code' ? 'Instala Claude Code en la PC' : 'Falta API key o modelo')) +
                    (() {
                      final d = (e.value as Map)['cuenta_detectada'];
                      return d is Map ? '\n${_lineaCuenta(d['correo'], d['detalle'])}' : '';
                    })() +
                    (() {
                      final o = _datoOrden(e.key);
                      if (o == null || o['credito_texto'] == null) return '';
                      return '\nCrédito: ${o['credito_texto']} · Inteligencia ~${o['inteligencia']}/100';
                    })()),
                trailing: _moviendo && _posicion(e.key) != null
                    ? Row(mainAxisSize: MainAxisSize.min, children: [
                        IconButton(
                            tooltip: 'Subir',
                            icon: const Icon(Icons.arrow_upward),
                            onPressed: _posicion(e.key) == 1 ? null : () => _mover(e.key, -1)),
                        IconButton(
                            tooltip: 'Bajar',
                            icon: const Icon(Icons.arrow_downward),
                            onPressed: _posicion(e.key) == _orden.length ? null : () => _mover(e.key, 1)),
                      ])
                    : const Icon(Icons.chevron_right),
                onTap: () => _configurarProveedor(e.key, e.value as Map),
              ))),
            const SizedBox(height: 10),
          ]),
        ),
      const SizedBox(height: 12),
      ]),
      if (conectado) ...[
        _seccion(Icons.public, 'Navegador de Halo', [
        Card(
          child: Column(children: [
            ListTile(
              leading: const Icon(Icons.travel_explore),
              title: Text(_navegador?['google'] == true ? 'Google: sesión iniciada' : 'Google: sin sesión'),
              subtitle: const Text('Halo navega solo cuando hace falta para verificar algo (portales oficiales, '
                  'consultas) y para leer tus notas de Google Keep. Nunca escribe contraseñas, no resuelve CAPTCHA '
                  'y no pulsa botones que pagan; para enviar o borrar algo te pide permiso.'),
            ),
            if (!kIsWeb)
              SwitchListTile(
                secondary: const Icon(Icons.screen_lock_portrait_outlined),
                title: const Text('Pantalla siempre encendida con Halo abierto'),
                subtitle: const Text('Así Halo puede trabajar solo en el celular (consultas, navegador, voz) mientras '
                    'tienes la app abierta, por ejemplo manejando.'),
                value: widget.s.ajustes.pantallaEncendida,
                onChanged: (v) async {
                  await widget.s.ajustes.setPantallaEncendida(v);
                  (v ? WakelockPlus.enable() : WakelockPlus.disable()).catchError((_) {});
                  if (mounted) setState(() {});
                },
              ),
            SwitchListTile(
              secondary: const Icon(Icons.gavel_outlined),
              title: const Text('Aceptar avisos legales por mí'),
              subtitle: const Text('Ej. «I ACCEPT» en la consulta de la corte y los avisos de cookies. Halo te '
                  'cuenta cuál aceptó. Con tus datos (país, nombre, número de caso) llena las consultas que los pidan.'),
              value: _navegador?['aceptar_avisos'] != false,
              onChanged: (v) async {
                try {
                  await _c.put('/navegador/ajustes', {'aceptar_avisos': v});
                  setState(() => _navegador = {...?_navegador, 'aceptar_avisos': v});
                } catch (e) {
                  if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
                }
              },
            ),
            for (final x in ((_navegador?['siempre'] as List?) ?? const []))
              ListTile(
                dense: true,
                leading: const Icon(Icons.done_all),
                title: Text('Siempre: «${'$x'.split('|').last}»'),
                subtitle: Text('$x'.split('|').first),
                trailing: IconButton(
                  tooltip: 'Quitar',
                  icon: const Icon(Icons.close),
                  onPressed: () async {
                    await _c.put('/navegador/ajustes', {'quitar_siempre': '$x'});
                    setState(() => _navegador = {
                          ...?_navegador,
                          'siempre': [...((_navegador?['siempre'] as List?) ?? const [])]..remove(x),
                        });
                  },
                ),
              ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              child: Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: _navegador?['ventana_abierta'] == true ? null : _iniciarSesionGoogle,
                  icon: const Icon(Icons.login),
                  label: Text(_navegador?['ventana_abierta'] == true
                      ? 'Ventana abierta en tu PC…'
                      : (_navegador?['google'] == true
                          ? 'Volver a iniciar sesión en Google (en tu PC)'
                          : 'Iniciar sesión en Google (se abre en tu PC)')),
                ),
              ),
            ),
          ]),
        ),
        const SizedBox(height: 12),
        ]),
      ],
      if (conectado) ...[
        _seccion(Icons.account_circle_outlined, 'Cuentas de Google', [
        GoogleTarjeta(_c),
        const SizedBox(height: 12),
        ]),
      ],
      if (conectado) ...[
        _seccion(Icons.travel_explore, 'Búsqueda web gratis', [
        WebGratisTarjeta(_c),
        const SizedBox(height: 12),
        ]),
        _seccion(Icons.extension_outlined, 'Más herramientas (Composio)', [
        ComposioTarjeta(_c),
        const SizedBox(height: 12),
        ]),
      ],
      if (!kIsWeb) ...[
        _seccion(Icons.phone_android, 'Celular (mensajes, llamadas, Waze)', [
        CelularTarjeta(widget.s),
        const SizedBox(height: 12),
        ]),
      ],
      if (conectado) ...[
        _seccion(Icons.watch_outlined, 'Reloj (Galaxy Watch)', [
        RelojTarjeta(widget.s),
        const SizedBox(height: 12),
        ]),
      ],
      _seccion(Icons.record_voice_over_outlined, 'Voz', [
      Card(
        child: Column(children: [
          SwitchListTile(
            title: const Text('Leer las respuestas en voz alta'),
            value: a.hablarRespuestas,
            onChanged: a.setHablar,
          ),
          ListTile(
            title: const Text('Leerme en voz alta lo que llega'),
            subtitle: const Text('Aunque el telefono este bloqueado. Los avisos de Halo traen tus correos '
                'importantes y el resumen de tus grupos.'),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'no', label: Text('No')),
                ButtonSegment(value: 'avisos', label: Text('Avisos')),
                ButtonSegment(value: 'todo', label: Text('Avisos y mensajes')),
              ],
              selected: {a.leerEnVoz},
              onSelectionChanged: (v) => a.setLeerEnVoz(v.first),
            ),
          ),
          if (a.leerEnVoz != 'no')
            SwitchListTile(
              title: const Text('Solo con audifonos o Bluetooth'),
              subtitle: const Text('Para que nadie mas lo oiga'),
              value: a.leerSoloAudifonos,
              onChanged: a.setLeerSoloAudifonos,
            ),
          ListTile(
            title: const Text('Velocidad de la voz'),
            subtitle: Slider(value: a.velocidadVoz, min: 0.3, max: 0.9, onChanged: a.setVelocidadVoz),
          ),
          if (_todoCargado != null)
            ListTile(
              leading: const Icon(Icons.record_voice_over_outlined),
              title: const Text('Entrenar mi voz'),
              subtitle: const Text('Lee unas frases y Halo aprende a entenderte mejor (todo queda en tu PC)'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => Navigator.of(context)
                  .push(MaterialPageRoute(builder: (_) => EntrenarVozPantalla(widget.s))),
            ),
          if (_todoCargado != null)
            SwitchListTile(
              title: const Text('Llamadas: dejar todo cargado en la tarjeta de video'),
              subtitle: const Text('Apagado (recomendado): al llamar la PC aparta el modelo grande para que tu voz '
                  'no se entrecorte y lo vuelve a cargar al colgar. Encendido: todo queda cargado siempre, sin '
                  'esperas, pero la voz puede entrecortarse.'),
              value: _todoCargado!,
              onChanged: (v) async {
                setState(() => _todoCargado = v);
                try {
                  final r = await _c.put('/config/voz', {'todo_cargado': v});
                  if (mounted && r is Map) setState(() => _todoCargado = r['todo_cargado'] == true);
                } catch (_) {
                  if (mounted) setState(() => _todoCargado = !v);
                }
              },
            ),
        ]),
      ),
      const SizedBox(height: 12),
      ]),
      if (conectado)
        _seccion(Icons.build_outlined, 'Mantenimiento', [ExamenTarjeta(widget.s), Card(
          child: ListTile(
            leading: const Icon(Icons.cleaning_services_outlined),
            title: const Text('Optimizar memoria ahora'),
            subtitle: const Text('Se hace solo cada noche a las 3 am'),
            onTap: () async {
              _aviso('Optimizando...');
              try {
                final r = await _c.post('/mantenimiento', {}, espera: const Duration(minutes: 10));
                _aviso('Listo: ${r['recuerdos']} recuerdos, ${r['mb_base']} MB');
              } catch (e) {
                _aviso('$e');
              }
            },
          ),
        )]),
    ]));
  }

  /// Primero lo importante. Lo que no es una seccion (buscador, novedades) queda arriba.
  List<Widget> _porImportancia(List<Widget> todo) {
    final orden = _aspecto.keys.toList();
    String de(Widget w) => w is KeyedSubtree && w.key is ValueKey<String> ? (w.key! as ValueKey<String>).value : '';
    final secciones = todo.where((w) => de(w).isNotEmpty).toList()
      ..sort((a, b) => orden.indexOf(de(a)).compareTo(orden.indexOf(de(b))));
    final salida = todo.where((w) => de(w).isEmpty).toList();
    var nivel = 0;
    for (final w in secciones) {
      final n = _aspectoDe(de(w)).$1;
      if (n != nivel && _filtro.isEmpty) {
        salida.add(Padding(
          padding: const EdgeInsets.fromLTRB(4, 16, 4, 2),
          child: Text(const ['', 'Lo principal', 'De uso diario', 'Avanzado'][n],
              style: Theme.of(context).textTheme.labelLarge?.copyWith(color: Theme.of(context).hintColor)),
        ));
      }
      nivel = n;
      salida.add(w);
    }
    return salida;
  }

  /// Una seccion plegable: los ajustes ya no son una lista larga y apretada; se abre solo lo que se usa.
  static String _plano(String t) => t
      .toLowerCase()
      .replaceAll(RegExp('[áà]'), 'a')
      .replaceAll(RegExp('[éè]'), 'e')
      .replaceAll(RegExp('[íì]'), 'i')
      .replaceAll(RegExp('[óò]'), 'o')
      .replaceAll(RegExp('[úùü]'), 'u');

  Widget _seccion(IconData icono, String titulo, List<Widget> hijos) {
    final (resumen, claves) = _guia[titulo] ?? ('', '');
    final buscando = _filtro.isNotEmpty;
    if (buscando) {
      final donde = _plano('$titulo $resumen $claves');
      if (!_plano(_filtro).split(RegExp(r'\s+')).every(donde.contains)) return const SizedBox.shrink();
    }
    final (nivel, color) = _aspectoDe(titulo);
    // los lentes son lo mas importante: ademas del color, van alineados a la derecha
    final derecha = titulo == 'Lentes Halo';
    final lado = derecha ? TextAlign.end : TextAlign.start;
    final franja = BorderSide(color: color, width: const [6.0, 10.0, 6.0, 3.0][nivel]);
    final icono_ = CircleAvatar(
      radius: const [18.0, 22.0, 18.0, 15.0][nivel],
      backgroundColor: nivel == 1 ? color : color.withAlpha(nivel == 2 ? 55 : 25),
      child: Icon(icono, color: nivel == 1 ? Colors.black87 : color, size: nivel == 1 ? 26 : 20),
    );
    final texto = Theme.of(context).textTheme;
    return KeyedSubtree(
      key: ValueKey<String>(titulo),
      child: Card(
        margin: EdgeInsets.symmetric(vertical: nivel == 1 ? 8 : 5),
        clipBehavior: Clip.antiAlias,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(nivel == 1 ? 16 : 12),
          side: BorderSide(color: color.withAlpha(const [110, 220, 110, 45][nivel]), width: nivel == 1 ? 2 : 1),
        ),
        child: Container(
          // el color dice que seccion es y la fuerza del color, cuanto importa
          decoration: BoxDecoration(
            color: color.withAlpha(const [20, 70, 22, 0][nivel]),
            border: Border(left: derecha ? BorderSide.none : franja, right: derecha ? franja : BorderSide.none),
          ),
          child: ExpansionTile(
            // buscando, la seccion encontrada se abre sola
            key: PageStorageKey('ajustes-$titulo${buscando ? '-buscando' : ''}'),
            initiallyExpanded: buscando,
            controlAffinity: derecha ? ListTileControlAffinity.leading : ListTileControlAffinity.trailing,
            leading: derecha ? null : icono_,
            trailing: derecha ? icono_ : null,
            title: Text(titulo,
                textAlign: lado,
                style: (nivel == 1 ? texto.titleLarge : texto.titleMedium)
                    ?.copyWith(color: color, fontWeight: nivel == 3 ? FontWeight.w500 : FontWeight.w700)),
            subtitle: resumen.isEmpty ? null : Text(resumen, textAlign: lado, style: texto.bodySmall),
            iconColor: color,
            collapsedIconColor: color,
            shape: const Border(),
            collapsedShape: const Border(),
            childrenPadding: const EdgeInsets.fromLTRB(8, 0, 8, 12),
            expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
            children: hijos,
          ),
        ),
      ),
    );
  }

  /// Donde se ve el emulador: si esta app habla con el servidor en esta misma PC, la pagina local; si no
  /// (a distancia, por Tailscale), la misma pagina en la PC del servidor, con el token para entrar.
  ({bool local, String url, String mostrar}) _enlaceEmulador() {
    final base = Uri.tryParse(kIsWeb ? Uri.base.origin : widget.s.ajustes.servidor);
    final host = base?.host ?? '';
    final local = const {'127.0.0.1', 'localhost', '::1'}.contains(host);
    if (base == null || host.isEmpty) return (local: false, url: '', mostrar: '');
    final pagina = '${base.origin}/emulador';
    return (
      local: local,
      url: local ? pagina : '$pagina?token=${Uri.encodeQueryComponent(widget.s.ajustes.token)}',
      mostrar: pagina,
    );
  }

  /// Igual en la web y en el celular: las apps de los lentes y lo que reconoce su camara (viven en la PC).
  List<Widget> _appsYObjetos() => [
        Card(
          child: ListTile(
            leading: const Icon(Icons.apps),
            title: const Text('Apps de los lentes'),
            subtitle: const Text('Ver, agregar, probar, compartir y quitar las apps instaladas para los Halo'),
            trailing: const Icon(Icons.chevron_right),
            enabled: _c.estado == EstadoConexion.conectado,
            onTap: () => Navigator.of(context)
                .push(MaterialPageRoute(builder: (_) => AppsLentesPantalla(_c, enlaceEmulador: _enlaceEmulador().url))),
          ),
        ),
        if (_c.estado == EstadoConexion.conectado) ObjetosTarjeta(_c),
      ];

  Widget _tarjetaEmulador() {
    final e = _enlaceEmulador();
    return Card(
      child: ListTile(
        leading: Icon(e.local ? Icons.computer : Icons.public),
        title: const Text('Ver el emulador de los lentes'),
        subtitle: Text(e.url.isEmpty
            ? 'Primero vincula la PC'
            : '${e.local ? 'Servidor local (esta PC)' : 'Servidor a distancia (por Tailscale)'}: abre ${e.mostrar}'
                '${kIsWeb ? '\nLa camara y el microfono los pone el celular: Ajustes > Lentes Halo > Lentes virtuales.' : ''}'),
        isThreeLine: kIsWeb,
        trailing: const Icon(Icons.open_in_new),
        onTap: e.url.isEmpty
            ? null
            : () => launchUrl(Uri.parse(e.url), mode: LaunchMode.externalApplication, webOnlyWindowName: '_blank'),
      ),
    );
  }

  /// Orden, importancia (1 lo principal, 2 de uso diario, 3 avanzado) y color de cada seccion. Los colores estan elegidos
  /// para que las que quedan juntas no se parezcan, tambien cuando falta alguna (la web, o sin conexion con la PC).
  static const _aspecto = <String, (int, Color)>{
    'Lentes Halo': (1, Color(0xFF26C6DA)),
    'Tu PC': (1, Color(0xFFFF9800)),
    'Modelos': (1, Color(0xFFBA68C8)),
    'Celular (mensajes, llamadas, Waze)': (1, Color(0xFF66BB6A)),
    'Voz': (2, Color(0xFFEF5350)),
    'Cuentas de Google': (2, Color(0xFF42A5F5)),
    'Reloj (Galaxy Watch)': (2, Color(0xFFFFD54F)),
    'Uso de la PC': (2, Color(0xFFF06292)),
    'Más herramientas (Composio)': (3, Color(0xFF80CBC4)),
    'Búsqueda web gratis': (3, Color(0xFFD7A48F)),
    'Navegador de Halo': (3, Color(0xFF9FA8DA)),
    'Versión de la web': (3, Color(0xFFC5E1A5)),
    'Versión de la app': (3, Color(0xFFC5E1A5)),
    'Mantenimiento': (3, Color(0xFFB39DDB)),
  };

  static (int, Color) _aspectoDe(String titulo) => _aspecto[titulo] ?? (3, const Color(0xFFB0BEC5));
}

class _Escaner extends StatefulWidget {
  const _Escaner();

  @override
  State<_Escaner> createState() => _EscanerState();
}

class _EscanerState extends State<_Escaner> {
  final _control = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  bool _listo = false;

  @override
  void dispose() {
    _control.dispose();
    super.dispose();
  }

  bool _esDeHalo(String v) => v.startsWith('halostack://') || v.contains('"t"');

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Escanea el codigo de tu PC')),
      body: MobileScanner(
        controller: _control,
        onDetect: (captura) {
          if (_listo) return;
          for (final b in captura.barcodes) {
            final v = b.rawValue;
            if (v != null && _esDeHalo(v)) {
              _listo = true;
              Navigator.pop(context, v);
              return;
            }
          }
        },
        errorBuilder: (context, error) => Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
            const Icon(Icons.no_photography_outlined, size: 48),
            const SizedBox(height: 12),
            const Text('No se pudo abrir la camara aqui.', textAlign: TextAlign.center),
            const SizedBox(height: 8),
            Text('Usa la camara normal del telefono para escanear el codigo de la PC: '
                'te abre Halo Stack ya vinculado.',
                textAlign: TextAlign.center),
            const SizedBox(height: 12),
            Text('(${error.errorCode.name}${error.errorDetails?.message != null ? ': ${error.errorDetails!.message}' : ''})',
                textAlign: TextAlign.center, style: const TextStyle(color: Colors.grey, fontSize: 12)),
            const SizedBox(height: 16),
            FilledButton(onPressed: () => _control.start(), child: const Text('Reintentar')),
          ]),
        ),
      ),
    );
  }
}
