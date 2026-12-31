import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart';
import 'boveda_pantalla.dart';

String tamano(num bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  if (bytes < 1024 * 1024 * 1024) return '${(bytes / 1024 / 1024).toStringAsFixed(1)} MB';
  return '${(bytes / 1024 / 1024 / 1024).toStringAsFixed(2)} GB';
}

/// Cuanto ocupa la memoria, que hay dentro, y exportar / importar el archivo completo.
class EspacioPantalla extends StatefulWidget {
  final Servicios s;
  const EspacioPantalla(this.s, {super.key});

  @override
  State<EspacioPantalla> createState() => _EspacioPantallaState();
}

class _EspacioPantallaState extends State<EspacioPantalla> {
  Map<String, dynamic>? _e;
  String? _error;
  bool _ocupado = false;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final e = await widget.s.conexion.get('/memoria/estadisticas');
      if (mounted) setState(() => _e = Map<String, dynamic>.from(e as Map));
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  /// Pide a la PC un enlace de un solo uso y lo abre en el navegador del telefono.
  Future<void> _abrirEnlace(String accion) async {
    setState(() => _ocupado = true);
    try {
      if (accion == 'exportar') {
        final b = await widget.s.conexion.get('/boveda');
        if (b['tiene_contrasena'] != true) {
          _aviso('Primero pon la contraseña de tu bóveda (Memoria > Bóveda): con ella se abre la copia.');
          return;
        }
      }
      final r = await widget.s.conexion.post('/memoria/enlace?accion=$accion', {});
      final url = Uri.parse('${widget.s.ajustes.servidor}${r['ruta']}');
      await launchUrl(url, mode: LaunchMode.externalApplication);
      if (accion == 'exportar') {
        _aviso('Descargando la copia completa cifrada (.halo) en tu carpeta Descargas');
      }
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _optimizar() async {
    setState(() => _ocupado = true);
    try {
      await widget.s.conexion.post('/mantenimiento', {}, espera: const Duration(minutes: 5));
      await _cargar();
      _aviso('Memoria optimizada');
    } catch (e) {
      _aviso('$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  void _aviso(String t) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  @override
  Widget build(BuildContext context) {
    final e = _e;
    final tema = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Espacio de la memoria')),
      body: e == null
          ? Center(child: _error != null ? Text(_error!) : const CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _cargar,
              child: ListView(padding: const EdgeInsets.all(16), children: [
                if (_ocupado) const LinearProgressIndicator(),
                _Total(e),
                const SizedBox(height: 16),
                Text('Que hay guardado', style: tema.textTheme.titleMedium),
                _fila('Recuerdos', '${e['recuerdos']}', detalle: _tipos(e)),
                _fila('Fijados', '${e['fijos']}'),
                _fila('Conversaciones recientes', '${e['conversaciones']}'),
                _fila('Conversaciones archivadas', '${e['conversaciones_archivadas']}',
                    detalle: '${e['dias_archivados']} dias, texto completo comprimido '
                        '(${tamano((e['bytes'] as Map)['archivo'] as num)})'),
                _fila('Fotos', '${e['fotos']}'),
                if (e['grafo'] is Map) ...[
                  _fila('Entidades en el grafo', '${(e['grafo'] as Map)['entidades']}',
                      detalle: 'personas, lugares, mascotas, temas...'),
                  _fila('Relaciones en el grafo', '${(e['grafo'] as Map)['relaciones']}'),
                  if (((e['grafo'] as Map)['por_enlazar'] as num? ?? 0) > 0)
                    _fila('Recuerdos por enlazar al grafo', '${(e['grafo'] as Map)['por_enlazar']}',
                        detalle: 'se enlazan solos cuando no estas preguntando'),
                ],
                if ((e['sin_vector'] as num? ?? 0) > 0)
                  _fila('Pendientes de indexar', '${e['sin_vector']}', detalle: 'se completan solos'),
                const SizedBox(height: 16),
                Text('Velocidad', style: tema.textTheme.titleMedium),
                _fila('Busqueda en memoria',
                    e['ms_busqueda'] == null ? 'aun sin medir' : '${e['ms_busqueda']} ms'),
                _fila('Indice en RAM de la PC', tamano(((e['indice_ram_kb'] as num) * 1024).round())),
                _fila('Ultima optimizacion', _fecha(e['ultimo_mantenimiento'] as String?)),
                const SizedBox(height: 20),
                FilledButton.icon(
                  onPressed: _ocupado ? null : () => _abrirEnlace('exportar'),
                  icon: const Icon(Icons.download),
                  label: const Text('Exportar todo, cifrado (.halo)'),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: _ocupado ? null : () => _abrirEnlace('importar'),
                  icon: const Icon(Icons.upload),
                  label: const Text('Importar memoria'),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: () => Navigator.of(context)
                      .push(MaterialPageRoute<void>(builder: (_) => CopiasPantalla(widget.s))),
                  icon: const Icon(Icons.cloud_sync_outlined),
                  label: const Text('Copias de seguridad automáticas'),
                ),
                const SizedBox(height: 8),
                TextButton.icon(
                  onPressed: _ocupado ? null : _optimizar,
                  icon: const Icon(Icons.auto_fix_high),
                  label: const Text('Optimizar ahora'),
                ),
                const SizedBox(height: 12),
                Text(
                  'El .halo trae TODO el sistema cifrado: memoria, grafo, conversaciones, bóveda, adjuntos, '
                  'documentos, fotos y ajustes. Se abre con la contraseña de tu bóveda o con la huella de tu '
                  'celular. No lleva las sesiones de Google, Discord, WhatsApp, bancos ni Claude (quedan solo en '
                  'la PC). Importar un .halo restaura todo; antes se guarda una copia de lo actual en la PC.',
                  style: tema.textTheme.bodySmall,
                ),
              ]),
            ),
    );
  }

  String _tipos(Map e) {
    final t = Map<String, dynamic>.from(e['por_tipo'] as Map? ?? {});
    final nombres = {'hecho': 'datos', 'diario': 'resumenes de dia', 'nota': 'notas'};
    return t.entries.map((x) => '${x.value} ${nombres[x.key] ?? x.key}').join(' · ');
  }

  String _fecha(String? iso) {
    if (iso == null) return 'todavia no';
    final d = DateTime.tryParse(iso);
    if (d == null) return iso;
    return '${d.day}/${d.month}/${d.year} ${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';
  }

  Widget _fila(String titulo, String valor, {String? detalle}) => ListTile(
        dense: true,
        contentPadding: EdgeInsets.zero,
        title: Text(titulo),
        subtitle: detalle == null || detalle.isEmpty ? null : Text(detalle),
        trailing: Text(valor, style: const TextStyle(fontWeight: FontWeight.w600)),
      );
}

/// Barra con el total y en que se va el espacio.
class _Total extends StatelessWidget {
  final Map<String, dynamic> e;
  const _Total(this.e);

  @override
  Widget build(BuildContext context) {
    final b = Map<String, dynamic>.from(e['bytes'] as Map);
    final base = (b['base'] as num) + (b['wal'] as num);
    final fotos = b['fotos'] as num;
    final total = math.max(1, base + fotos);
    final esquema = Theme.of(context).colorScheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Ocupa ${tamano(base + fotos)}', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: Row(children: [
              Expanded(flex: math.max(1, (base * 1000 / total).round()),
                  child: Container(height: 12, color: esquema.primary)),
              Expanded(flex: math.max(1, (fotos * 1000 / total).round()),
                  child: Container(height: 12, color: esquema.tertiary)),
            ]),
          ),
          const SizedBox(height: 8),
          Wrap(spacing: 16, children: [
            _leyenda(esquema.primary, 'Base ${tamano(base)}'),
            _leyenda(esquema.tertiary, 'Fotos ${tamano(fotos)}'),
            Text('+ respaldos ${tamano(b['respaldos'] as num)}', style: const TextStyle(fontSize: 12)),
          ]),
        ]),
      ),
    );
  }

  Widget _leyenda(Color c, String t) => Row(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 10, height: 10, color: c),
        const SizedBox(width: 4),
        Text(t, style: const TextStyle(fontSize: 12)),
      ]);
}
