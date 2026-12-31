import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Plazos, citas y pagos que salen de tu memoria (datos comprobados). Halo avisa 7 días antes, 2 días antes y el
/// mismo día; los pagos del mes salen en el resumen de la mañana el día antes y el día que tocan.
class PlazosPantalla extends StatefulWidget {
  final Servicios s;
  const PlazosPantalla(this.s, {super.key});

  @override
  State<PlazosPantalla> createState() => _PlazosPantallaState();
}

class _PlazosPantallaState extends State<PlazosPantalla> {
  List<Map<String, dynamic>> _plazos = [], _pagos = [];
  String? _error;
  bool _cargando = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _cargar());
  }

  Future<void> _cargar() async {
    setState(() => _cargando = true);
    try {
      final r = Map<String, dynamic>.from(await widget.s.conexion.get('/plazos', {'dias': '90'}) as Map);
      setState(() {
        _plazos = [for (final x in r['plazos'] as List) Map<String, dynamic>.from(x as Map)];
        _pagos = [for (final x in r['pagos'] as List) Map<String, dynamic>.from(x as Map)];
        _error = null;
      });
    } catch (e) {
      setState(() => _error = 'No pude leer los plazos: $e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  static String _cuando(int n) => n == 0 ? 'Hoy' : (n == 1 ? 'Mañana' : 'En $n días');

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Plazos y pagos'), actions: [
        IconButton(tooltip: 'Refrescar', onPressed: _cargando ? null : _cargar, icon: const Icon(Icons.refresh)),
      ]),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _cargar,
              child: ListView(padding: const EdgeInsets.all(12), children: [
                if (_error != null) Text(_error!),
                Text('Halo te avisa 7 días antes, 2 días antes y el mismo día. Salen de los datos comprobados de tu '
                    'memoria; lo que está por confirmar no avisa.', style: tema.textTheme.bodySmall),
                const SizedBox(height: 8),
                if (_pagos.isNotEmpty) ...[
                  Text('Pagos de hoy y mañana', style: tema.textTheme.titleSmall),
                  for (final p in _pagos)
                    Card(
                      child: ListTile(
                        leading: const Icon(Icons.payments_outlined),
                        title: Text('${p['cuando']} (día ${p['dia']})'),
                        subtitle: Text('${p['texto']}'),
                      ),
                    ),
                  const SizedBox(height: 8),
                ],
                Text('Próximos 90 días', style: tema.textTheme.titleSmall),
                if (_plazos.isEmpty)
                  const Padding(padding: EdgeInsets.all(8), child: Text('No hay plazos en tu memoria para estos días.')),
                for (final p in _plazos)
                  Card(
                    child: ListTile(
                      leading: CircleAvatar(
                        backgroundColor: (p['faltan'] as int) <= 2
                            ? Colors.redAccent
                            : ((p['faltan'] as int) <= 7 ? Colors.orange : tema.colorScheme.surfaceContainerHighest),
                        child: Text('${p['faltan']}', style: const TextStyle(fontSize: 13)),
                      ),
                      title: Text(
                          '${_cuando(p['faltan'] as int)} · ${(p['fecha'] as String).substring(8, 10)}/'
                          '${(p['fecha'] as String).substring(5, 7)}/${(p['fecha'] as String).substring(0, 4)}'),
                      subtitle: Text('${p['texto']}${(p['ref'] ?? '').toString().isNotEmpty ? '\nDe: ${p['ref']}' : ''}'),
                      isThreeLine: true,
                    ),
                  ),
              ]),
            ),
    );
  }
}
