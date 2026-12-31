import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../servicios/conexion.dart';

/// Mas herramientas con tu cuenta de Composio (composio.dev): pones tu API key (va directo a la PC y se queda
/// solo alli), exploras su catalogo de apps y agregas las que quieras. Los modelos solo ven las apps que
/// agregaste; leer va directo y lo que cambia algo espera tu "si".
class ComposioTarjeta extends StatefulWidget {
  final Conexion c;
  const ComposioTarjeta(this.c, {super.key});

  @override
  State<ComposioTarjeta> createState() => _ComposioTarjetaState();
}

class _ComposioTarjetaState extends State<ComposioTarjeta> {
  Map<String, dynamic>? _estado;
  bool _ocupado = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final d = await widget.c.get('/composio', {'revisar': '1'});
      if (mounted) {
        setState(() {
          _estado = Map<String, dynamic>.from(d as Map);
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  void _aviso(String t) => ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));

  Future<void> _ponerClave() async {
    final campo = TextEditingController();
    final clave = await showDialog<String>(
        context: context,
        builder: (c) => AlertDialog(
              title: const Text('API key de Composio'),
              content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('Tu clave personal está en dashboard.composio.dev > Settings > Sessions & API Key '
                    '(empieza con ck_). Cópiala y pégala aquí: va directo a tu PC y se queda solo allí.',
                    style: TextStyle(fontSize: 13)),
                const SizedBox(height: 8),
                TextField(
                    controller: campo, obscureText: true, autocorrect: false, enableSuggestions: false,
                    decoration: const InputDecoration(labelText: 'API key')),
              ]),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
                FilledButton(onPressed: () => Navigator.pop(c, campo.text.trim()), child: const Text('Guardar')),
              ],
            ));
    campo.dispose();
    if (clave == null || clave.isEmpty) return;
    await _hacer(() => widget.c.put('/composio/clave', {'api_key': clave}), 'Clave guardada y probada.');
  }

  Future<void> _quitarClave() async {
    final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
              title: const Text('¿Quitar la API key de Composio?'),
              content: const Text('Halo deja de usar Composio. Tus apps conectadas siguen en tu cuenta de Composio.'),
              actions: [
                TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('No')),
                TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Quitar')),
              ],
            ));
    if (ok == true) await _hacer(() => widget.c.put('/composio/clave', {'api_key': ''}), 'Clave quitada.');
  }

  Future<void> _hacer(Future<dynamic> Function() f, String listo) async {
    setState(() => _ocupado = true);
    try {
      await f();
      _aviso(listo);
      await _cargar();
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _conectar(String slug) async {
    setState(() => _ocupado = true);
    try {
      final r = await widget.c.post('/composio/apps/$slug/conectar', {}, espera: const Duration(seconds: 40));
      final url = (r as Map)['url'] as String? ?? '';
      if (url.isEmpty) {
        _aviso('Esa app no necesita cuenta: ya se puede usar.');
      } else {
        await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
        _aviso('Inicia sesión en la página que se abrió. Cuando termines, toca Revisar.');
      }
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _explorar() async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => ExplorarComposio(widget.c)));
    await _cargar();
  }

  @override
  Widget build(BuildContext context) {
    final e = _estado;
    if (e == null) {
      return Padding(
          padding: const EdgeInsets.all(12),
          child: _error != null ? Text(_error!) : const LinearProgressIndicator());
    }
    final configurado = e['configurado'] == true;
    final detalle = (e['detalle'] as List? ?? []).cast<Map>();
    final apps = (e['apps'] as List? ?? []).cast<String>();
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Más apps con tu cuenta de Composio. Los modelos solo ven las que agregues; leer va directo y '
              'lo que cambia algo espera tu "sí". Lo que pasa por Composio sale por sus servidores.',
              style: TextStyle(fontSize: 13)),
          const SizedBox(height: 10),
          if (!configurado)
            FilledButton.icon(
                onPressed: _ocupado ? null : _ponerClave, icon: const Icon(Icons.key), label: const Text('Poner API key'))
          else ...[
            Row(children: [
              const Icon(Icons.check_circle, color: Colors.greenAccent, size: 18),
              const SizedBox(width: 6),
              Expanded(child: Text('API key guardada (…${e['api_key_final'] ?? ''})')),
              TextButton(onPressed: _ocupado ? null : _ponerClave, child: const Text('Cambiar')),
              TextButton(onPressed: _ocupado ? null : _quitarClave, child: const Text('Quitar')),
            ]),
            if (e['error'] != null) Text('${e['error']}', style: const TextStyle(color: Colors.orangeAccent)),
            const SizedBox(height: 6),
            Text(apps.isEmpty ? 'Todavía no agregaste apps.' : 'Tus apps:',
                style: const TextStyle(fontWeight: FontWeight.w600)),
            for (final a in apps) _filaApp(a, detalle.where((d) => d['slug'] == a).firstOrNull),
            const SizedBox(height: 8),
            Wrap(spacing: 8, children: [
              FilledButton.icon(
                  onPressed: _ocupado ? null : _explorar, icon: const Icon(Icons.search), label: const Text('Explorar apps')),
              if (apps.isNotEmpty)
                OutlinedButton.icon(
                    onPressed: _ocupado ? null : _cargar, icon: const Icon(Icons.refresh), label: const Text('Revisar')),
            ]),
          ],
        ]),
      ),
    );
  }

  Widget _filaApp(String slug, Map? d) {
    final conectada = d?['conectada'] == true;
    return ListTile(
      dense: true,
      contentPadding: EdgeInsets.zero,
      leading: Icon(conectada ? Icons.link : Icons.link_off, color: conectada ? Colors.greenAccent : Colors.white38),
      title: Text('${d?['nombre'] ?? slug}'),
      subtitle: Text(conectada ? 'Conectada' : 'Falta conectar tu cuenta'),
      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
        if (!conectada)
          TextButton(onPressed: _ocupado ? null : () => _conectar(slug), child: const Text('Conectar')),
        IconButton(
            tooltip: 'Quitar',
            icon: const Icon(Icons.remove_circle_outline),
            onPressed: _ocupado ? null : () => _hacer(() => widget.c.borrar('/composio/apps/$slug'), 'Quitada.')),
      ]),
    );
  }
}

/// El catalogo de Composio: buscas y agregas las apps que quieras usar.
class ExplorarComposio extends StatefulWidget {
  final Conexion c;
  const ExplorarComposio(this.c, {super.key});

  @override
  State<ExplorarComposio> createState() => _ExplorarComposioState();
}

class _ExplorarComposioState extends State<ExplorarComposio> {
  final _buscar = TextEditingController();
  final List<Map> _apps = [];
  String _siguiente = '';
  bool _cargando = false;
  String? _error;
  Timer? _espera;

  @override
  void initState() {
    super.initState();
    _cargar(nuevo: true);
  }

  @override
  void dispose() {
    _espera?.cancel();
    _buscar.dispose();
    super.dispose();
  }

  Future<void> _cargar({bool nuevo = false}) async {
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final d = await widget.c.get('/composio/apps', {
        'buscar': _buscar.text.trim(),
        if (!nuevo && _siguiente.isNotEmpty) 'cursor': _siguiente,
      });
      final m = d as Map;
      setState(() {
        if (nuevo) _apps.clear();
        _apps.addAll((m['apps'] as List? ?? []).cast<Map>());
        _siguiente = m['siguiente'] as String? ?? '';
      });
    } catch (e) {
      setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _cambiar(Map a) async {
    final agregada = a['agregada'] == true;
    try {
      if (agregada) {
        await widget.c.borrar('/composio/apps/${a['slug']}');
      } else {
        await widget.c.post('/composio/apps/${a['slug']}', {});
      }
      setState(() => a['agregada'] = !agregada);
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Apps de Composio')),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.all(12),
          child: TextField(
            controller: _buscar,
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Buscar (zoho, maps, notion…)'),
            onChanged: (_) {
              _espera?.cancel();
              _espera = Timer(const Duration(milliseconds: 500), () => _cargar(nuevo: true));
            },
          ),
        ),
        if (_error != null) Padding(padding: const EdgeInsets.all(12), child: Text(_error!)),
        Expanded(
          child: ListView.builder(
            itemCount: _apps.length + 1,
            itemBuilder: (_, i) {
              if (i == _apps.length) {
                if (_cargando) return const Padding(padding: EdgeInsets.all(16), child: Center(child: CircularProgressIndicator()));
                return _siguiente.isEmpty
                    ? const SizedBox(height: 24)
                    : TextButton(onPressed: () => _cargar(), child: const Text('Ver más'));
              }
              final a = _apps[i];
              final agregada = a['agregada'] == true;
              final logo = a['logo'] as String? ?? '';
              final n = a['herramientas'];
              return ListTile(
                leading: logo.startsWith('https://')
                    ? Image.network(logo, width: 32, height: 32, errorBuilder: (_, __, ___) => const Icon(Icons.apps))
                    : const Icon(Icons.apps),
                title: Text('${a['nombre']}'),
                subtitle: Text([
                  if ((a['descripcion'] as String? ?? '').isNotEmpty) a['descripcion'],
                  if (n is num) '${n.toInt()} herramientas',
                  if (a['sin_cuenta'] == true) 'no necesita cuenta',
                ].join(' · '), maxLines: 3, overflow: TextOverflow.ellipsis),
                trailing: agregada
                    ? OutlinedButton(onPressed: () => _cambiar(a), child: const Text('Quitar'))
                    : FilledButton(onPressed: () => _cambiar(a), child: const Text('Agregar')),
              );
            },
          ),
        ),
      ]),
    );
  }
}

/// Busqueda web gratis con Tavily (1,000 al mes sin tarjeta): la clave va directo a la PC y se queda solo alli.
class WebGratisTarjeta extends StatefulWidget {
  final Conexion c;
  const WebGratisTarjeta(this.c, {super.key});

  @override
  State<WebGratisTarjeta> createState() => _WebGratisTarjetaState();
}

class _WebGratisTarjetaState extends State<WebGratisTarjeta> {
  Map<String, dynamic>? _e;
  bool _ocupado = false;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final d = await widget.c.get('/web-gratis');
      if (mounted) setState(() => _e = Map<String, dynamic>.from(d as Map));
    } catch (_) {}
  }

  Future<void> _poner([String? fija]) async {
    String? clave = fija;
    if (clave == null) {
      final campo = TextEditingController();
      clave = await showDialog<String>(
          context: context,
          builder: (c) => AlertDialog(
                title: const Text('Clave gratis de Tavily'),
                content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Text('Crea tu cuenta gratis en app.tavily.com (sin tarjeta) y copia tu API key (empieza con '
                      'tvly-). Va directo a tu PC y se queda solo allí.', style: TextStyle(fontSize: 13)),
                  const SizedBox(height: 8),
                  TextField(controller: campo, obscureText: true, autocorrect: false, enableSuggestions: false,
                      decoration: const InputDecoration(labelText: 'API key')),
                ]),
                actions: [
                  TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancelar')),
                  FilledButton(onPressed: () => Navigator.pop(c, campo.text.trim()), child: const Text('Guardar')),
                ],
              ));
      campo.dispose();
      if (clave == null || clave.isEmpty) return;
    }
    setState(() => _ocupado = true);
    try {
      final d = await widget.c.put('/web-gratis/tavily', {'api_key': clave});
      setState(() => _e = Map<String, dynamic>.from(d as Map));
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(clave.isEmpty ? 'Clave quitada.' : 'Clave guardada y probada.')));
      }
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final e = _e;
    if (e == null) return const Padding(padding: EdgeInsets.all(12), child: LinearProgressIndicator());
    final con = e['tavily'] == true;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Búsquedas más rápidas y sin bloqueos, gratis: Tavily da 1,000 al mes sin tarjeta. Si se acaban, '
              'Halo sigue con los buscadores de siempre. Las páginas difíciles se leen con Jina Reader (gratis, sin cuenta).',
              style: TextStyle(fontSize: 13)),
          const SizedBox(height: 10),
          if (!con)
            FilledButton.icon(
                onPressed: _ocupado ? null : () => _poner(), icon: const Icon(Icons.key), label: const Text('Poner clave de Tavily'))
          else
            Row(children: [
              const Icon(Icons.check_circle, color: Colors.greenAccent, size: 18),
              const SizedBox(width: 6),
              Expanded(child: Text('Tavily activo (…${e['final'] ?? ''}): ${e['usados']} de 1,000 este mes '
                  '(Halo para en ${e['tope']})')),
              TextButton(onPressed: _ocupado ? null : () => _poner(), child: const Text('Cambiar')),
              TextButton(onPressed: _ocupado ? null : () => _poner(''), child: const Text('Quitar')),
            ]),
        ]),
      ),
    );
  }
}
