import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import '../main.dart';
import '../servicios/conexion.dart';
import '../servicios/huella.dart';

/// Boveda: tus datos confidenciales (notas de Keep, claves, cuentas, numeros de identidad) guardados cifrados
/// en tu PC. Los modelos (Claude o el local) nunca ven el valor: ven un marcador. Aqui solo se ve el titulo;
/// el valor aparece si tu lo pides y confirmas, y no se queda guardado en la app.
class BovedaPantalla extends StatefulWidget {
  final Servicios s;
  const BovedaPantalla(this.s, {super.key});

  @override
  State<BovedaPantalla> createState() => _BovedaPantallaState();
}

class _BovedaPantallaState extends State<BovedaPantalla> {
  List<Map<String, dynamic>> _datos = [];
  Map<String, dynamic> _keep = {};
  bool _disponible = true;
  bool _bloqueada = false;
  bool _tieneContrasena = false;
  Map<String, dynamic>? _celular;
  Map<String, dynamic> _huella = {'estado': 'web', 'guardada': false};
  StreamSubscription<String>? _sync;
  bool _cargando = true;
  String? _error;
  String _filtro = 'todos';
  String _busca = '';
  Timer? _vigia;

  Conexion get _c => widget.s.conexion;

  static const _categorias = {
    'todos': 'Todos',
    'identidad': 'Identidad',
    'cuenta': 'Cuentas',
    'tarjeta': 'Tarjetas',
    'contrasena': 'Claves',
    'nota': 'Notas',
    'otro': 'Otros',
  };

  static String _plano(String t) => t
      .toLowerCase()
      .replaceAll(RegExp('[áà]'), 'a')
      .replaceAll(RegExp('[éè]'), 'e')
      .replaceAll(RegExp('[íì]'), 'i')
      .replaceAll(RegExp('[óò]'), 'o')
      .replaceAll(RegExp('[úù]'), 'u');

  /// "social", "ssn", "seguro" o "hijo": busca en los titulos (nunca en los valores, que no salen de la PC).
  bool _coincide(Map<String, dynamic> d) {
    final q = _plano(_busca.trim());
    if (q.isEmpty) return true;
    final t = _plano('${d['titulo']}');
    final sinonimos = {
      'social': ['seguro social', 'ssn'],
      'ssn': ['seguro social'],
      'seguro': ['seguro social'],
      'a number': ['a-number'],
      'anumber': ['a-number'],
    };
    return q.split(RegExp(r'\s+')).every((w) => t.contains(w) || (sinonimos[w] ?? []).any(t.contains));
  }

  static const _iconos = {
    'nota': Icons.sticky_note_2_outlined,
    'contrasena': Icons.key_outlined,
    'cuenta': Icons.account_balance_outlined,
    'tarjeta': Icons.credit_card_outlined,
    'identidad': Icons.badge_outlined,
  };

  @override
  void initState() {
    super.initState();
    _sync = _c.sincronizar.where((q) => q == 'boveda').listen((_) => _cargar());
    widget.s.insignias.addListener(_nuevos);
    widget.s.insignias.leer(_c);
    _cargar();
  }

  void _nuevos() {
    if (mounted) setState(() {});
  }

  /// Un dato nuevo queda marcado "Nuevo" hasta que lo abres (o tocas "Ya los vi"). Se guarda en la PC: igual en la web.
  bool _esNuevo(Map<String, dynamic> it) => widget.s.insignias.bovedaNuevos.contains('${it['id']}');

  void _visto(List<Map<String, dynamic>> lista) {
    final ids = [for (final it in lista) if (_esNuevo(it)) it['id'] as Object];
    if (ids.isNotEmpty) unawaited(widget.s.insignias.visto(_c, 'boveda', ids));
  }

  @override
  void dispose() {
    widget.s.insignias.removeListener(_nuevos);
    _vigia?.cancel();
    _sync?.cancel();
    super.dispose();
  }

  Future<void> _cargar() async {
    try {
      final r = await _c.get('/boveda');
      if (!mounted) return;
      setState(() {
        _disponible = r['disponible'] == true;
        _datos = ((r['datos'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _keep = Map<String, dynamic>.from((r['keep'] as Map?) ?? {});
        _bloqueada = r['bloqueada'] == true;
        _tieneContrasena = r['tiene_contrasena'] == true;
        _celular = r['celular'] == null ? null : Map<String, dynamic>.from(r['celular'] as Map);
        _error = null;
      });
      final h = await Huella.estado();
      if (mounted) setState(() => _huella = h);
      final corriendo = ['leyendo', 'clasificando'].contains(_keep['estado']);
      _vigia?.cancel();
      if (corriendo) _vigia = Timer(const Duration(seconds: 3), _cargar);
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  void _aviso(String t) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(t)));
  }

  Future<void> _importar() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Revisar mis notas de Keep'),
        content: const Text(
            'Halo abre tu Google Keep en su navegador de la PC y lee tus notas. Lo confidencial (claves, cuentas, '
            'tarjetas, números de identidad) se guarda cifrado y ningún modelo ve esos valores. Cada nota también '
            'queda cifrada. Solo el modelo local de tu PC clasifica el resto y agrega a tu memoria lo que dice la '
            'nota, sin inventar.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Revisar')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final r = await _c.post('/boveda/importar-keep', {});
      _aviso('${r['mensaje'] ?? 'Empecé'}');
    } catch (e) {
      _aviso('$e');
    }
    _cargar();
  }

  Future<void> _mostrar(Map<String, dynamic> it) async {
    _visto([it]);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('¿Mostrar el dato?'),
        content: Text('Se va a ver en pantalla: ${it['titulo']}. Asegúrate de que nadie más lo esté viendo.'
            '${kIsWeb ? '\n\nTu celular te pedirá la huella para aprobarlo.' : ''}'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Mostrar')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    String? valor;
    try {
      valor = kIsWeb ? await _pedirAlCelular(it) : await _verConHuella(it);
    } catch (e) {
      _aviso(Huella.error(e));
      return;
    }
    if (valor == null) return;
    final v = valor;
    if (!mounted) return;
    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('${it['titulo']}'),
        content: ConstrainedBox(
          constraints: const BoxConstraints(maxHeight: 420),
          child: SingleChildScrollView(child: SelectableText(v)),
        ),
        actions: [
          TextButton(
            onPressed: () {
              Clipboard.setData(ClipboardData(text: v));
              Navigator.pop(ctx);
              _aviso('Copiado. Bórralo del portapapeles cuando termines.');
            },
            child: const Text('Copiar'),
          ),
          FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cerrar')),
        ],
      ),
    );
  }

  /// En el celular: la PC manda un reto, tu huella abre la llave y la firma; con esa prueba la PC da el valor.
  Future<String?> _verConHuella(Map<String, dynamic> it) async {
    if (_huella['guardada'] != true) {
      _aviso('Primero activa la huella en este celular (arriba, en Seguridad).');
      return null;
    }
    final reto = '${(await _c.post('/boveda/reto', {}))['reto']}';
    final firma = await Huella.firmar('mostrar|$reto', 'Pon tu huella para ver: ${it['titulo']}');
    return '${(await _c.post('/boveda/${it['id']}/valor', {'reto': reto, 'firma': firma}))['valor']}';
  }

  /// En la web (sin huella): la PC le avisa al celular y lo apruebas con tu huella; aqui se espera.
  Future<String?> _pedirAlCelular(Map<String, dynamic> it) async {
    final pid = '${(await _c.post('/boveda/${it['id']}/pedir', {}))['pedido']}';
    if (!mounted) return null;
    var cancelado = false;
    final espera = showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        title: const Text('Aprueba en tu celular'),
        content: const Text('Abre Halo en tu celular (te llegó un aviso) y pon tu huella. Vence en 2 minutos.'),
        actions: [
          TextButton(
            onPressed: () {
              cancelado = true;
              Navigator.pop(ctx);
            },
            child: const Text('Cancelar'),
          ),
        ],
      ),
    );
    String? valor;
    try {
      for (var i = 0; i < 80 && !cancelado; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 1500));
        final r = await _c.get('/boveda/pedido/$pid');
        if (r['estado'] == 'aprobado') {
          valor = '${r['valor']}';
          break;
        }
        if (r['estado'] == 'negado' || r['estado'] == 'vencido') {
          _aviso(r['estado'] == 'negado' ? 'Lo negaste en el celular.' : 'Venció sin aprobarse.');
          break;
        }
      }
    } finally {
      if (!cancelado && mounted) Navigator.of(context).pop();
      await espera;
    }
    return valor;
  }

  /// Los campos van marcados para el gestor de contraseñas de Google: en una contraseña nueva ofrece «Sugerir
  /// contraseña segura» y al terminar ofrece guardarla (con el nombre «Halo Stack - Bóveda»); para abrir, la rellena.
  Future<String?> _pedirContrasena(String titulo, {bool nueva = false, String ayuda = ''}) async {
    final ctl = TextEditingController();
    final otra = TextEditingController();
    final usuario = TextEditingController(text: 'Halo Stack - Bóveda');
    final r = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(titulo),
        content: AutofillGroup(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            if (ayuda.isNotEmpty) Text(ayuda, style: Theme.of(ctx).textTheme.bodySmall),
            // el gestor de contraseñas necesita un "usuario" para guardar la contraseña con un nombre
            TextField(
              controller: usuario,
              readOnly: true,
              autofillHints: [nueva ? AutofillHints.newUsername : AutofillHints.username],
              decoration: const InputDecoration(labelText: 'Nombre con que se guarda'),
            ),
            TextField(
              controller: ctl,
              obscureText: true,
              autofocus: true,
              autofillHints: [nueva ? AutofillHints.newPassword : AutofillHints.password],
              decoration: InputDecoration(
                labelText: nueva ? 'Contraseña nueva (10+ caracteres)' : 'Contraseña',
                helperText: nueva ? 'Toca el campo: Google te puede sugerir una contraseña segura' : null,
              ),
            ),
            if (nueva)
              TextField(
                controller: otra,
                obscureText: true,
                autofillHints: const [AutofillHints.newPassword],
                decoration: const InputDecoration(labelText: 'Repítela'),
              ),
          ]),
        ),
        actions: [
          TextButton(
            onPressed: () {
              TextInput.finishAutofillContext(shouldSave: false);
              Navigator.pop(ctx);
            },
            child: const Text('Cancelar'),
          ),
          FilledButton(
            onPressed: () {
              if (nueva && ctl.text != otra.text) {
                ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('No coinciden')));
                return;
              }
              TextInput.finishAutofillContext(); // aqui Google ofrece guardarla
              Navigator.pop(ctx, ctl.text);
            },
            child: const Text('Seguir'),
          ),
        ],
      ),
    );
    ctl.clear();
    otra.clear();
    return (r == null || r.isEmpty) ? null : r;
  }

  Future<void> _ponerContrasena() async {
    String? actual;
    if (_tieneContrasena) {
      actual = await _pedirContrasena('Contraseña actual');
      if (actual == null) return;
    }
    final nueva = await _pedirContrasena(_tieneContrasena ? 'Cambiar contraseña' : 'Contraseña de la bóveda',
        nueva: true,
        ayuda: 'Con ella abres tu bóveda y tus copias si pierdes el celular o cambias de PC. Halo no la guarda: '
            'si la olvidas y pierdes el celular, no se puede recuperar. Anótala en un lugar seguro.');
    if (nueva == null) return;
    try {
      await _c.post('/boveda/contrasena', {'nueva': nueva, if (actual != null) 'actual': actual});
      _aviso('Contraseña guardada');
      _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _activarHuella() async {
    if (!_tieneContrasena) {
      _aviso('Primero pon la contraseña de la bóveda.');
      return;
    }
    final clave = await _pedirContrasena('Activar huella en este celular',
        ayuda: 'Tu contraseña prueba que eres tú; luego el celular guarda la llave en su chip seguro, atada a tu '
            'huella.');
    if (clave == null) return;
    try {
      final r = await _c.post('/boveda/celular', {'contrasena': clave, 'nombre': 'Android'});
      await Huella.guardar('${r['llave']}');
      _aviso('Huella activada en este celular');
    } catch (e) {
      _aviso(Huella.error(e));
    }
    _cargar();
  }

  Future<void> _quitarHuella() async {
    await Huella.borrar();
    try {
      await _c.delete('/boveda/celular');
    } catch (_) {}
    _aviso('La huella ya no abre la bóveda en este celular');
    _cargar();
  }

  Future<void> _desbloquear({required bool conHuella}) async {
    try {
      if (conHuella) {
        final llave = await Huella.leer('Pon tu huella para abrir la bóveda en esta PC');
        await _c.post('/boveda/desbloquear', {'llave': llave});
      } else {
        final clave = await _pedirContrasena('Abrir la bóveda');
        if (clave == null) return;
        await _c.post('/boveda/desbloquear', {'contrasena': clave});
      }
      _aviso('Bóveda abierta');
    } catch (e) {
      _aviso(Huella.error(e));
    }
    _cargar();
  }

  Widget _seguridad(BuildContext context) {
    final tema = Theme.of(context);
    final movil = !kIsWeb;
    final huellaOk = _huella['estado'] == 'si';
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 12, 12, 0),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Seguridad', style: tema.textTheme.titleMedium),
          const SizedBox(height: 6),
          if (_bloqueada) ...[
            const Text('La bóveda está bloqueada (la base viene de otra PC). Ábrela con tu huella o tu contraseña.'),
            const SizedBox(height: 6),
            Wrap(spacing: 8, children: [
              if (movil && _huella['guardada'] == true)
                FilledButton.icon(
                    onPressed: () => _desbloquear(conHuella: true),
                    icon: const Icon(Icons.fingerprint),
                    label: const Text('Abrir con huella')),
              OutlinedButton(onPressed: () => _desbloquear(conHuella: false), child: const Text('Con contraseña')),
            ]),
          ],
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: Icon(_tieneContrasena ? Icons.password : Icons.warning_amber_outlined),
            title: Text(_tieneContrasena ? 'Contraseña de recuperación puesta' : 'Falta la contraseña de recuperación'),
            subtitle: const Text('Abre la bóveda y las copias en otra PC o si pierdes el celular'),
            trailing: TextButton(onPressed: _ponerContrasena, child: Text(_tieneContrasena ? 'Cambiar' : 'Poner')),
          ),
          if (movil)
            ListTile(
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.fingerprint),
              title: Text(_huella['guardada'] == true
                  ? 'Huella activada en este celular'
                  : huellaOk
                      ? 'Huella sin activar'
                      : _huella['estado'] == 'sin_huella_registrada'
                          ? 'Registra una huella en Ajustes de Android'
                          : 'Este celular no tiene huella disponible'),
              subtitle: const Text('Para ver un dato secreto, abrir la bóveda o restaurar una copia'),
              trailing: _huella['guardada'] == true
                  ? TextButton(onPressed: _quitarHuella, child: const Text('Quitar'))
                  : TextButton(onPressed: huellaOk ? _activarHuella : null, child: const Text('Activar')),
            )
          else
            ListTile(
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.phone_android),
              title: Text(_celular == null ? 'Sin celular con huella' : 'Se aprueba con la huella del celular'),
              subtitle: const Text('Aquí no hay huella: para ver un dato, lo apruebas en tu celular'),
            ),
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.cloud_sync_outlined),
            title: const Text('Copias de seguridad'),
            subtitle: const Text('Todo el sistema cifrado en Google Drive y/o una carpeta'),
            trailing: const Icon(Icons.chevron_right),
            onTap: () => Navigator.of(context)
                .push(MaterialPageRoute<void>(builder: (_) => CopiasPantalla(widget.s))),
          ),
        ]),
      ),
    );
  }

  Future<void> _renombrar(Map<String, dynamic> it) async {
    final ctl = TextEditingController(text: '${it['titulo']}');
    final nuevo = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Cambiar el título'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          decoration: const InputDecoration(helperText: 'Lo ven los modelos: no pongas el dato aquí.'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('Guardar')),
        ],
      ),
    );
    if (nuevo == null || nuevo.isEmpty) return;
    try {
      await _c.put('/boveda/${it['id']}', {'titulo': nuevo});
      _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _borrar(Map<String, dynamic> it) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('¿Borrar de la bóveda?'),
        content: Text('Se borra para siempre: ${it['titulo']}. No se puede deshacer.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('No')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Borrar')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await _c.delete('/boveda/${it['id']}');
      _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _agregar() async {
    final titulo = TextEditingController();
    final valor = TextEditingController();
    String cat = 'contrasena';
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: const Text('Agregar a la bóveda'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: titulo,
              decoration: const InputDecoration(labelText: 'Título', helperText: 'Ej.: PIN de la tarjeta de Chase'),
            ),
            TextField(
              controller: valor,
              obscureText: true,
              decoration: const InputDecoration(labelText: 'Dato (queda cifrado)'),
            ),
            const SizedBox(height: 8),
            DropdownButton<String>(
              value: cat,
              isExpanded: true,
              items: [
                for (final e in _categorias.entries.where((e) => e.key != 'todos' && e.key != 'nota'))
                  DropdownMenuItem(value: e.key, child: Text(e.value)),
              ],
              onChanged: (v) => setD(() => cat = v ?? cat),
            ),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Guardar')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      await _c.post('/boveda', {'titulo': titulo.text.trim(), 'valor': valor.text, 'categoria': cat});
      _cargar();
    } catch (e) {
      _aviso('$e');
    } finally {
      valor.clear();
    }
  }

  String _estadoKeep() {
    final e = _keep['estado'];
    if (e == null || e == 'sin empezar') return 'Todavía no se han revisado tus notas de Keep.';
    if (e == 'leyendo') return 'Leyendo tus notas de Keep…';
    if (e == 'clasificando') {
      return 'Clasificando nota ${_keep['hechas'] ?? 0} de ${_keep['total'] ?? 0} '
          '(${_keep['secretos'] ?? 0} datos protegidos, ${_keep['datos'] ?? 0} a tu memoria)…';
    }
    if (e == 'error') return 'No terminó: ${_keep['error'] ?? 'algo falló'}';
    return 'Última revisión: ${_keep['total'] ?? 0} notas, ${_keep['nuevas'] ?? 0} nuevas, '
        '${_keep['secretos'] ?? 0} datos protegidos, ${_keep['datos'] ?? 0} datos a tu memoria.';
  }

  @override
  Widget build(BuildContext context) {
    final lista = (_filtro == 'todos' ? _datos : _datos.where((d) => d['categoria'] == _filtro))
        .where(_coincide)
        .toList();
    final corriendo = ['leyendo', 'clasificando'].contains(_keep['estado']);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Bóveda'),
        actions: [
          IconButton(tooltip: 'Agregar un dato', icon: const Icon(Icons.add), onPressed: _disponible ? _agregar : null),
          IconButton(tooltip: 'Actualizar', icon: const Icon(Icons.refresh), onPressed: _cargar),
        ],
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              children: [
                if (_error != null) Padding(padding: const EdgeInsets.all(12), child: Text(_error!)),
                if (!_disponible)
                  const Padding(
                    padding: EdgeInsets.all(12),
                    child: Text('La bóveda no está disponible en tu PC (falta actualizar el cerebro).'),
                  ),
                _seguridad(context),
                Card(
                  margin: const EdgeInsets.all(12),
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      const Row(children: [
                        Icon(Icons.lock_outline),
                        SizedBox(width: 8),
                        Expanded(child: Text('Cifrado en tu PC · ningún modelo ve los valores')),
                      ]),
                      const SizedBox(height: 8),
                      Text(_estadoKeep(), style: Theme.of(context).textTheme.bodySmall),
                      if (corriendo) const Padding(padding: EdgeInsets.only(top: 8), child: LinearProgressIndicator()),
                      const SizedBox(height: 8),
                      FilledButton.icon(
                        onPressed: _disponible && !corriendo ? _importar : null,
                        icon: const Icon(Icons.sticky_note_2_outlined),
                        label: const Text('Revisar mis notas de Keep'),
                      ),
                    ]),
                  ),
                ),
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Row(children: [
                    for (final e in _categorias.entries)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          label: Row(mainAxisSize: MainAxisSize.min, children: [
                            Text(e.key == 'todos'
                                ? '${e.value} (${_datos.length})'
                                : '${e.value} (${_datos.where((d) => d['categoria'] == e.key).length})'),
                            // cuantos nuevos sin abrir hay en esa categoria (sub-burbuja)
                            ...() {
                              final n =
                                  e.key == 'todos' ? widget.s.insignias.boveda : widget.s.insignias.bovedaDe(e.key);
                              return n > 0
                                  ? [
                                      const SizedBox(width: 6),
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                                        decoration: BoxDecoration(
                                            color: Theme.of(context).colorScheme.error,
                                            borderRadius: BorderRadius.circular(10)),
                                        child: Text(n == 1 ? '1 nuevo' : '$n nuevos',
                                            style: TextStyle(
                                                fontSize: 11, color: Theme.of(context).colorScheme.onError)),
                                      ),
                                    ]
                                  : <Widget>[];
                            }(),
                          ]),
                          selected: _filtro == e.key,
                          onSelected: (_) => setState(() => _filtro = e.key),
                        ),
                      ),
                  ]),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
                  child: TextField(
                    decoration: const InputDecoration(
                      prefixIcon: Icon(Icons.search),
                      hintText: 'Buscar: seguro social, A-Number, pasaporte, hijo…',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                    onChanged: (v) => setState(() => _busca = v),
                  ),
                ),
                if (lista.any(_esNuevo))
                  Padding(
                    padding: const EdgeInsets.fromLTRB(12, 6, 12, 0),
                    child: Row(children: [
                      Expanded(
                          child: Text(
                              '${lista.where(_esNuevo).length} nuevos aquí: siguen marcados hasta que los abras',
                              style: Theme.of(context).textTheme.bodySmall)),
                      TextButton(onPressed: () => _visto(lista), child: const Text('Ya los vi')),
                    ]),
                  ),
                if (lista.isEmpty)
                  Padding(
                      padding: const EdgeInsets.all(24),
                      child: Center(
                          child: Text(_busca.isEmpty ? 'Nada guardado aquí todavía.' : 'Nada con "$_busca".'))),
                for (final it in lista)
                  ListTile(
                    leading: Badge(
                        isLabelVisible: _esNuevo(it),
                        smallSize: 9,
                        child: Icon(_iconos[it['categoria']] ?? Icons.lock_outline)),
                    title: Row(children: [
                      if (_esNuevo(it))
                        Container(
                          margin: const EdgeInsets.only(right: 6),
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                          decoration: BoxDecoration(
                              color: Theme.of(context).colorScheme.error, borderRadius: BorderRadius.circular(8)),
                          child: Text('Nuevo',
                              style: TextStyle(fontSize: 11, color: Theme.of(context).colorScheme.onError)),
                        ),
                      Expanded(child: Text('${it['titulo']}', maxLines: 2, overflow: TextOverflow.ellipsis)),
                    ]),
                    subtitle: Text('${_categorias[it['categoria']] ?? it['categoria']} · '
                        '${it['origen'] == 'keep' ? 'de Google Keep' : it['origen'] == 'chat' ? 'dicho en el chat' : it['origen'] == 'documento' ? 'de un documento' : it['origen'] == 'memoria' ? 'hallado en tu memoria o historial' : 'agregado por ti'}'),
                    onTap: () => _mostrar(it),
                    trailing: PopupMenuButton<String>(
                      onSelected: (a) {
                        if (a == 'visto') _visto([it]);
                        if (a == 'mostrar') _mostrar(it);
                        if (a == 'renombrar') _renombrar(it);
                        if (a == 'borrar') _borrar(it);
                      },
                      itemBuilder: (_) => [
                        if (_esNuevo(it)) const PopupMenuItem(value: 'visto', child: Text('Ya lo vi')),
                        const PopupMenuItem(value: 'mostrar', child: Text('Mostrar')),
                        const PopupMenuItem(value: 'renombrar', child: Text('Cambiar el título')),
                        const PopupMenuItem(value: 'borrar', child: Text('Borrar')),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }
}

bool _aprobando = false;

/// En el celular: la versión web pidió ver un dato secreto. Se pregunta y se aprueba con la huella.
Future<void> aprobarPedidosBoveda(BuildContext context, Servicios s) async {
  if (kIsWeb || _aprobando) return;
  _aprobando = true;
  try {
    final r = await s.conexion.get('/boveda/pedidos');
    final pedidos = ((r['pedidos'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    for (final p in pedidos) {
      if (!context.mounted) return;
      final si = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('¿Aprobar en la web?'),
          content: Text('La versión web de Halo pide ver: ${p['titulo']}.\n\nSi no fuiste tú, niégalo.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Negar')),
            FilledButton.icon(
                onPressed: () => Navigator.pop(ctx, true),
                icon: const Icon(Icons.fingerprint),
                label: const Text('Aprobar')),
          ],
        ),
      );
      if (si == null) continue;
      try {
        if (si) {
          final firma = await Huella.firmar('aprobar|${p['reto']}', 'Pon tu huella para mostrarlo en la web');
          await s.conexion.post('/boveda/pedido/${p['id']}', {'aprobar': true, 'firma': firma});
        } else {
          await s.conexion.post('/boveda/pedido/${p['id']}', {'aprobar': false});
        }
      } catch (e) {
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(Huella.error(e))));
        }
      }
    }
  } catch (_) {
    // sin conexion o la PC sin boveda: nada que aprobar
  } finally {
    _aprobando = false;
  }
}

/// Copias de seguridad de TODO el sistema, cifradas: Google Drive y/o una carpeta (por ejemplo sincronizada con
/// la nube). Se abren con la contraseña de la bóveda o con la huella del celular.
class CopiasPantalla extends StatefulWidget {
  final Servicios s;
  const CopiasPantalla(this.s, {super.key});

  @override
  State<CopiasPantalla> createState() => _CopiasPantallaState();
}

class _CopiasPantallaState extends State<CopiasPantalla> {
  Map<String, dynamic> _a = {};
  Map<String, dynamic> _estado = {};
  List<Map<String, dynamic>> _lista = [];
  List<Map<String, dynamic>> _sugeridas = [];
  bool _google = false;
  bool _tieneContrasena = false;
  bool _cargando = true;
  bool _ocupado = false;
  String? _error;
  final _carpeta = TextEditingController();

  Conexion get _c => widget.s.conexion;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final r = await _c.get('/copias');
      if (!mounted) return;
      setState(() {
        _a = Map<String, dynamic>.from(r['ajustes'] as Map);
        _estado = Map<String, dynamic>.from((r['estado'] as Map?) ?? {});
        _lista = ((r['lista'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _sugeridas = ((r['sugeridas'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _google = r['google'] == true;
        _tieneContrasena = (r['boveda'] as Map?)?['tiene_contrasena'] == true;
        _carpeta.text = '${_a['carpeta'] ?? ''}';
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  Future<void> _guardar(Map<String, dynamic> cambios) async {
    try {
      await _c.put('/copias/ajustes', cambios);
      await _cargar();
    } catch (e) {
      _aviso('$e');
    }
  }

  Future<void> _hacer() async {
    setState(() => _ocupado = true);
    try {
      final r = await _c.post('/copias/hacer', {}, espera: const Duration(minutes: 15));
      final errores = (r['errores'] as List?) ?? [];
      _aviso('Copia lista en: ${(r['donde'] as List).join(', ')}${errores.isEmpty ? '' : ' · Falló: ${errores.join('; ')}'}');
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
      _cargar();
    }
  }

  /// Prueba de restauracion: abre la copia mas nueva aparte y revisa que este completa (una vez al mes sola).
  Widget _pruebaTarjeta(ThemeData tema) {
    final p = _a['prueba'] is Map ? Map<String, dynamic>.from(_a['prueba'] as Map) : null;
    final cuando = p == null ? null : DateTime.fromMillisecondsSinceEpoch(((p['cuando'] as num) * 1000).toInt());
    final ok = p?['ok'] == true;
    return Card(
      child: ListTile(
        leading: Icon(p == null ? Icons.help_outline : (ok ? Icons.verified_outlined : Icons.error_outline),
            color: p == null ? null : (ok ? Colors.green : Colors.redAccent)),
        title: const Text('Prueba de restauración'),
        subtitle: Text(
            p == null
                ? 'Todavía no se ha probado. Se prueba sola una vez al mes.'
                : '${ok ? 'La copia más nueva abre bien' : 'Falló: ${(p['problemas'] as List? ?? []).join('; ')}'}'
                    '${p['recuerdos'] != null ? ' · ${p['recuerdos']} recuerdos, ${p['boveda']} datos de la bóveda' : ''}'
                    ' · probada el ${cuando!.day}/${cuando.month}/${cuando.year}',
            style: tema.textTheme.bodySmall),
        trailing: TextButton(onPressed: _ocupado ? null : _probar, child: const Text('Probar')),
      ),
    );
  }

  Future<void> _probar() async {
    setState(() => _ocupado = true);
    try {
      final r = await _c.post('/copias/probar', {}, espera: const Duration(minutes: 10));
      _aviso(r['ok'] == true ? 'La copia abre bien y está completa' : 'La prueba falló: ${(r['problemas'] as List).join('; ')}');
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
      _cargar();
    }
  }

  Future<void> _restaurar(Map<String, dynamic> it) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('¿Restaurar esta copia?'),
        content: Text('Todo el sistema vuelve a como estaba el ${_fecha(it)}: memoria, bóveda, adjuntos, documentos '
            'y ajustes. Antes se guarda una copia de lo actual en la PC.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Restaurar')),
        ],
      ),
    );
    if (ok != true) return;
    final base = {'nombre': it['nombre'], 'donde': it['donde']};
    setState(() => _ocupado = true);
    try {
      try {
        await _c.post('/copias/restaurar', base, espera: const Duration(minutes: 15));
      } catch (e) {
        if (!'$e'.contains('otra bóveda')) rethrow;
        // la copia es de otra boveda: se abre con la huella o con la contrasena
        final h = await Huella.estado();
        if (h['guardada'] == true) {
          final llave = await Huella.leer('Pon tu huella para abrir la copia');
          await _c.post('/copias/restaurar', {...base, 'llave': llave}, espera: const Duration(minutes: 15));
        } else {
          final clave = await _pedirClave();
          if (clave == null) return;
          await _c.post('/copias/restaurar', {...base, 'contrasena': clave}, espera: const Duration(minutes: 15));
        }
      }
      _aviso('Copia restaurada');
    } catch (e) {
      _aviso(Huella.error(e));
    } finally {
      if (mounted) setState(() => _ocupado = false);
      _cargar();
    }
  }

  Future<String?> _pedirClave() async {
    final ctl = TextEditingController();
    final r = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Contraseña de la bóveda'),
        content: AutofillGroup(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: TextEditingController(text: 'Halo Stack - Bóveda'),
              readOnly: true,
              autofillHints: const [AutofillHints.username],
              decoration: const InputDecoration(labelText: 'Nombre con que se guardó'),
            ),
            TextField(
                controller: ctl,
                obscureText: true,
                autofocus: true,
                autofillHints: const [AutofillHints.password],
                decoration: const InputDecoration(labelText: 'Contraseña')),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text), child: const Text('Abrir')),
        ],
      ),
    );
    ctl.clear();
    return (r == null || r.isEmpty) ? null : r;
  }

  String _fecha(Map<String, dynamic> it) {
    final m = RegExp(r'(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})').firstMatch('${it['nombre']}');
    return m == null ? '${it['fecha']}' : '${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}';
  }

  String _tam(num b) => b > 1e6 ? '${(b / 1e6).toStringAsFixed(1)} MB' : '${(b / 1e3).round()} KB';

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    final ultima = _a['ultima'] == null
        ? 'todavía ninguna'
        : DateTime.fromMillisecondsSinceEpoch(((_a['ultima'] as num) * 1000).round()).toLocal().toString().substring(0, 16);
    return Scaffold(
      appBar: AppBar(title: const Text('Copias de seguridad')),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : ListView(padding: const EdgeInsets.all(12), children: [
              if (_error != null) Text(_error!),
              if (!_tieneContrasena)
                Card(
                  color: tema.colorScheme.errorContainer,
                  child: const Padding(
                    padding: EdgeInsets.all(12),
                    child: Text('Pon primero la contraseña de tu bóveda (Memoria > Bóveda > Seguridad). Sin ella no '
                        'se hacen copias: si pierdes el celular no podrías abrirlas.'),
                  ),
                ),
              Text('Todo el sistema cifrado: memoria, grafo, conversaciones, bóveda, adjuntos, documentos, fotos y '
                  'ajustes. No lleva las sesiones de Google, Discord, WhatsApp, bancos ni Claude (quedan solo en la '
                  'PC). Última copia: $ultima.', style: tema.textTheme.bodySmall),
              if (_estado['estado'] == 'error')
                Padding(padding: const EdgeInsets.only(top: 6), child: Text('Último error: ${_estado['error']}')),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Copia automática'),
                value: _a['automatica'] != false,
                onChanged: (v) => _guardar({'automatica': v}),
              ),
              Row(children: [
                const Expanded(child: Text('Cada')),
                DropdownButton<double>(
                  value: [12.0, 24.0, 48.0, 168.0].contains((_a['cada_horas'] as num?)?.toDouble())
                      ? (_a['cada_horas'] as num).toDouble()
                      : 24.0,
                  items: const [
                    DropdownMenuItem(value: 12.0, child: Text('12 horas')),
                    DropdownMenuItem(value: 24.0, child: Text('día')),
                    DropdownMenuItem(value: 48.0, child: Text('2 días')),
                    DropdownMenuItem(value: 168.0, child: Text('semana')),
                  ],
                  onChanged: (v) => _guardar({'cada_horas': v}),
                ),
              ]),
              Row(children: [
                const Expanded(child: Text('Guardar las últimas')),
                DropdownButton<int>(
                  value: [5, 10, 20, 30].contains(_a['guardar']) ? _a['guardar'] as int : 10,
                  items: const [
                    DropdownMenuItem(value: 5, child: Text('5')),
                    DropdownMenuItem(value: 10, child: Text('10')),
                    DropdownMenuItem(value: 20, child: Text('20')),
                    DropdownMenuItem(value: 30, child: Text('30')),
                  ],
                  onChanged: (v) => _guardar({'guardar': v}),
                ),
              ]),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('En mi Google Drive'),
                subtitle: Text(_google
                    ? 'Carpeta «Halo Stack - Copias» en tu Drive'
                    : 'Conecta tu cuenta de Google en Ajustes para usarlo'),
                value: _a['google_drive'] != false && _google,
                onChanged: _google ? (v) => _guardar({'google_drive': v}) : null,
              ),
              TextField(
                controller: _carpeta,
                decoration: const InputDecoration(
                  labelText: 'Y/o en esta carpeta de la PC',
                  helperText: 'Por ejemplo una carpeta que tu PC sincroniza con la nube. Vacío = no usar.',
                ),
                onSubmitted: (v) => _guardar({'carpeta': v.trim()}),
              ),
              Wrap(spacing: 6, children: [
                for (final c in _sugeridas)
                  ActionChip(label: Text(c['nombre'] as String), onPressed: () => _guardar({'carpeta': c['ruta']})),
                TextButton(onPressed: () => _guardar({'carpeta': _carpeta.text.trim()}), child: const Text('Guardar carpeta')),
              ]),
              const SizedBox(height: 12),
              FilledButton.icon(
                onPressed: _ocupado || !_tieneContrasena ? null : _hacer,
                icon: const Icon(Icons.backup_outlined),
                label: Text(_ocupado ? 'Trabajando…' : 'Hacer copia ahora'),
              ),
              if (_ocupado) const Padding(padding: EdgeInsets.only(top: 8), child: LinearProgressIndicator()),
              const SizedBox(height: 8),
              _pruebaTarjeta(tema),
              const SizedBox(height: 16),
              Text('Copias (toca una para restaurarla)', style: tema.textTheme.titleMedium),
              if (_lista.isEmpty) const Padding(padding: EdgeInsets.all(12), child: Text('Todavía no hay copias.')),
              for (final it in _lista)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(it['donde'] == 'drive'
                      ? Icons.cloud_outlined
                      : it['donde'] == 'carpeta'
                          ? Icons.folder_outlined
                          : Icons.computer),
                  title: Text(_fecha(it)),
                  subtitle: Text('${it['donde'] == 'drive' ? 'Google Drive' : it['donde']} · ${_tam(it['tam'] as num? ?? 0)}'),
                  onTap: _ocupado ? null : () => _restaurar(it),
                ),
            ]),
    );
  }
}
