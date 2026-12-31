import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Volver a la versión anterior del cerebro y de la web, por si una actualización salió mal. La PC guarda la que
/// estaba cada vez que instala una nueva; al volver, la que dejas queda como "anterior" (se puede regresar).
class VolverTarjeta extends StatefulWidget {
  final Servicios s;
  const VolverTarjeta(this.s, {super.key});

  @override
  State<VolverTarjeta> createState() => _VolverTarjetaState();
}

class _VolverTarjetaState extends State<VolverTarjeta> {
  Map<String, dynamic>? _d;
  String? _msg;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _leer());
  }

  Future<void> _leer() async {
    try {
      final d = Map<String, dynamic>.from(await widget.s.conexion.get('/sistema/version') as Map);
      if (mounted) setState(() => _d = d);
    } catch (_) {}
  }

  Future<void> _volver() async {
    final ant = _d?['anterior'] as Map?;
    final si = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('¿Volver a la versión anterior?'),
        content: Text('Se reinstala ${ant == null ? 'la versión anterior' : _que(ant)}. Tu memoria y tus ajustes no '
            'se tocan. Halo se reinicia en uno o dos minutos.\n\nLa app del teléfono se queda como está: Android no '
            'deja instalar una versión más vieja encima.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Volver')),
        ],
      ),
    );
    if (si != true) return;
    try {
      await widget.s.conexion.post('/sistema/volver', {});
      setState(() => _msg = 'Volviendo a la versión anterior: Halo se reinicia en uno o dos minutos.');
    } catch (e) {
      setState(() => _msg = 'No se pudo: $e');
    }
  }

  /// Que trae una version, en una frase, y de cuando es (las viejas no lo traen: solo la fecha de instalacion).
  static String _que(Map v) {
    final que = '${v['que_trae'] ?? ''}'.trim();
    final cuando = '${v['hecha'] ?? v['instalada'] ?? ''}'.trim();
    return que.isEmpty ? 'la instalada el $cuando' : '$que (del $cuando)';
  }

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    final act = _d?['actual'] as Map?;
    final ant = _d?['anterior'] as Map?;
    return Card(
      child: ListTile(
        leading: const Icon(Icons.history),
        title: const Text('Volver a la versión anterior'),
        subtitle: Text(
            _msg ??
                [
                  if (act != null) 'Ahora: ${_que(act)}.',
                  ant != null
                      ? 'Si vuelves: ${_que(ant)}.'
                      : 'Todavía no hay una versión anterior guardada (se guarda en la próxima actualización).',
                ].join('\n'),
            style: tema.textTheme.bodySmall),
        trailing: TextButton(
            onPressed: ant == null || _d?['volviendo'] == true || _msg != null ? null : _volver,
            child: const Text('Volver')),
      ),
    );
  }
}
