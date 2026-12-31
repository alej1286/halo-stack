import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart';

/// Fichas: lo que Halo encontró para completar los datos de tus contactos y tus citas (dónde trabaja tu barbero, la
/// dirección y el teléfono de una cita). Solo propone lo que comprobó en la fuente; tú decides.
class FichasPantalla extends StatefulWidget {
  final Servicios s;
  const FichasPantalla(this.s, {super.key});

  @override
  State<FichasPantalla> createState() => _FichasPantallaState();
}

class _FichasPantallaState extends State<FichasPantalla> {
  List<Map<String, dynamic>> _lista = [];
  bool _auto = true;
  bool _aplicarSolo = true;
  bool _cargando = true;
  bool _buscando = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final r = await widget.s.conexion.get('/fichas');
      if (!mounted) return;
      setState(() {
        _lista = ((r['fichas'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _auto = r['auto'] != false;
        _aplicarSolo = r['aplicar_solo'] != false;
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

  Future<void> _decidir(Map<String, dynamic> x, String decision) async {
    try {
      final r = await widget.s.conexion.post('/fichas/${x['id']}', {'decision': decision});
      if (r is Map && r['texto'] != null) _aviso('${r['texto']}');
    } catch (e) {
      _aviso('$e');
    }
    _cargar();
  }

  Future<void> _buscar() async {
    final ctl = TextEditingController();
    final nombre = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Completar datos'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          decoration: const InputDecoration(
              hintText: 'Ej.: mi barbero Pedro (vacío: los que faltan y tus próximas citas)'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('Buscar')),
        ],
      ),
    );
    if (nombre == null) return;
    setState(() => _buscando = true);
    try {
      final r = await widget.s.conexion
          .post('/fichas/completar', {'nombre': nombre}, espera: const Duration(minutes: 5));
      final res = ((r['resultados'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
      final n = res.fold<int>(0, (a, x) => a + ((x['propuestos'] as List?)?.length ?? 0));
      _aviso(n > 0
          ? 'Encontré $n dato${n == 1 ? '' : 's'} comprobado${n == 1 ? '' : 's'}.'
          : (res.isNotEmpty && res.first['motivo'] != null
              ? 'Nada comprobable: ${res.first['motivo']}.'
              : 'No encontré nada que se pueda comprobar.'));
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _buscando = false);
    }
    _cargar();
  }

  static const _campos = {
    'trabajo': 'Trabaja en',
    'direccion': 'Dirección',
    'telefono': 'Teléfono',
    'correo': 'Correo',
    'web': 'Sitio web',
    'horario': 'Horario',
    'cargo': 'Cargo',
  };

  Widget _tarjeta(Map<String, dynamic> x, ThemeData tema) {
    final estado = '${x['estado']}';
    final esCita = '${x['evento'] ?? ''}'.isNotEmpty;
    final fuente = '${x['fuente']}';
    final esUrl = fuente.startsWith('http');
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 6),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 12, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Icon(esCita ? Icons.event_outlined : Icons.person_outline, size: 18),
            const SizedBox(width: 8),
            Expanded(child: Text('${x['sujeto']}', style: tema.textTheme.titleSmall)),
            if (estado != 'propuesta')
              Chip(
                visualDensity: VisualDensity.compact,
                label: Text({'aceptada': 'Comprobado', 'rechazada': 'No es', 'en_contacto': 'Agregado'}[estado] ??
                    estado),
              ),
          ]),
          const SizedBox(height: 6),
          Text('${_campos[x['campo']] ?? x['campo']}: ${x['valor']}', style: tema.textTheme.bodyLarge),
          const SizedBox(height: 6),
          Text('«${x['cita']}»', style: tema.textTheme.bodySmall?.copyWith(fontStyle: FontStyle.italic)),
          const SizedBox(height: 4),
          InkWell(
            onTap: esUrl ? () => launchUrl(Uri.parse(fuente), mode: LaunchMode.externalApplication) : null,
            child: Text('Fuente: ${esUrl ? Uri.parse(fuente).host : fuente} · coincide ${x['ancla']}',
                style: tema.textTheme.bodySmall?.copyWith(color: esUrl ? tema.colorScheme.primary : null)),
          ),
          Wrap(alignment: WrapAlignment.end, spacing: 4, children: [
            if (estado != 'rechazada')
              TextButton(onPressed: () => _decidir(x, 'rechazar'), child: const Text('No es')),
            if (estado == 'propuesta')
              TextButton(onPressed: () => _decidir(x, 'aceptar'), child: const Text('Aceptar')),
            if (estado == 'propuesta' || estado == 'aceptada')
              FilledButton.tonal(
                onPressed: () => _decidir(x, 'contacto'),
                child: Text(esCita ? 'Aprobar: agregar a la cita' : 'Aprobar: agregar al contacto'),
              ),
          ]),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    // por aprobar: lo que todavia no esta en el contacto o la cita (propuesto o ya comprobado)
    final propuestas = _lista.where((x) => x['estado'] == 'propuesta' || x['estado'] == 'aceptada').toList();
    final resto = _lista.where((x) => x['estado'] != 'propuesta' && x['estado'] != 'aceptada').toList();
    return Scaffold(
      appBar: AppBar(title: const Text('Fichas')),
      floatingActionButton: FloatingActionButton.extended(
        icon: _buscando
            ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
            : const Icon(Icons.travel_explore),
        label: Text(_buscando ? 'Buscando…' : 'Buscar ahora'),
        onPressed: _buscando ? null : _buscar,
      ),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _cargar,
              child: ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 96), children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(4, 4, 4, 8),
                  child: Text(
                      'Halo completa lo que falta de la gente con la que tratas (profesionales y negocios, nunca tu '
                      'familia) y de tus próximas citas. Solo propone un dato si la frase está en la fuente y en esa '
                      'misma fuente aparece algo que ya se sabía (su teléfono, su correo, su nombre completo o la '
                      'fecha de la cita). En tu celular (contactos y calendario) no cambia nada sin tu aprobación.',
                      style: tema.textTheme.bodySmall),
                ),
                SwitchListTile(
                  contentPadding: const EdgeInsets.symmetric(horizontal: 4),
                  title: const Text('Completar poco a poco por mi cuenta'),
                  subtitle: const Text('Unas pocas personas y citas cada 6 horas; te aviso lo que encuentre.'),
                  value: _auto,
                  onChanged: (v) async {
                    setState(() => _auto = v);
                    try {
                      await widget.s.conexion.put('/fichas/ajustes', {'auto': v});
                    } catch (e) {
                      _aviso('$e');
                    }
                  },
                ),
                SwitchListTile(
                  contentPadding: const EdgeInsets.symmetric(horizontal: 4),
                  title: const Text('Usar enseguida lo comprobado sin duda'),
                  subtitle: const Text('Si coincide su teléfono o correo (o la fecha de la cita en tu correo), Halo lo '
                      'da por bueno en sus respuestas. En tus contactos y tu calendario solo lo agrega si lo apruebas.'),
                  value: _aplicarSolo,
                  onChanged: (v) async {
                    setState(() => _aplicarSolo = v);
                    try {
                      await widget.s.conexion.put('/fichas/ajustes', {'aplicar_solo': v});
                    } catch (e) {
                      _aviso('$e');
                    }
                  },
                ),
                if (_error != null) Text(_error!),
                if (_lista.isEmpty && _error == null)
                  const Padding(
                      padding: EdgeInsets.all(24), child: Center(child: Text('Todavía no hay datos encontrados.'))),
                if (propuestas.isNotEmpty) ...[
                  Padding(
                      padding: const EdgeInsets.fromLTRB(4, 12, 4, 0),
                      child: Text('Por aprobar (${propuestas.length})', style: tema.textTheme.titleSmall)),
                  for (final x in propuestas) _tarjeta(x, tema),
                ],
                if (resto.isNotEmpty) ...[
                  Padding(
                      padding: const EdgeInsets.fromLTRB(4, 16, 4, 0),
                      child: Text('Revisados', style: tema.textTheme.titleSmall)),
                  for (final x in resto) _tarjeta(x, tema),
                ],
              ]),
            ),
    );
  }
}
