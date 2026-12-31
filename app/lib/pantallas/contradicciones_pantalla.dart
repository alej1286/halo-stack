import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Datos de tu memoria que chocan entre sí (dos direcciones "actuales", dos médicos de cabecera...). Eliges cuál
/// es el bueno: el otro se borra (queda en el registro con su motivo). O dices que los dos están bien.
class ContradiccionesPantalla extends StatefulWidget {
  final Servicios s;
  const ContradiccionesPantalla(this.s, {super.key});

  @override
  State<ContradiccionesPantalla> createState() => _ContradiccionesPantallaState();
}

class _ContradiccionesPantallaState extends State<ContradiccionesPantalla> {
  List<Map<String, dynamic>> _lista = [];
  bool _cargando = true, _buscando = false;
  String? _msg;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _cargar());
  }

  Future<void> _cargar() async {
    setState(() => _cargando = true);
    try {
      final r = Map<String, dynamic>.from(await widget.s.conexion.get('/memoria/contradicciones') as Map);
      setState(() => _lista = [for (final x in r['abiertas'] as List) Map<String, dynamic>.from(x as Map)]);
    } catch (e) {
      setState(() => _msg = 'No pude leerlas: $e');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _buscar() async {
    setState(() => _buscando = true);
    try {
      final r = await widget.s.conexion.post('/memoria/contradicciones/buscar', {}, espera: const Duration(minutes: 5));
      _msg = 'Revisé ${r['revisadas']} parejas: ${r['nuevas']} chocan.';
    } catch (e) {
      _msg = 'No se pudo: $e';
    }
    if (mounted) setState(() => _buscando = false);
    await _cargar();
  }

  Future<void> _decidir(Map<String, dynamic> c, String eleccion) async {
    try {
      await widget.s.conexion.post('/memoria/contradicciones/${c['id']}', {'eleccion': eleccion});
      await _cargar();
    } catch (e) {
      setState(() => _msg = 'No se pudo: $e');
    }
  }

  Widget _dato(String letra, String texto, String? ref) => Container(
        padding: const EdgeInsets.all(8),
        margin: const EdgeInsets.only(bottom: 6),
        decoration: BoxDecoration(
            border: Border.all(color: Theme.of(context).dividerColor), borderRadius: BorderRadius.circular(8)),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('$letra) $texto'),
          if ((ref ?? '').isNotEmpty)
            Text('De: $ref', style: Theme.of(context).textTheme.bodySmall),
        ]),
      );

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Datos que chocan'), actions: [
        IconButton(
            tooltip: 'Buscar ahora',
            onPressed: _buscando ? null : _buscar,
            icon: _buscando
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.manage_search)),
      ]),
      body: _cargando
          ? const Center(child: CircularProgressIndicator())
          : ListView(padding: const EdgeInsets.all(12), children: [
              Text('Dos datos que dicen cómo es algo ahora y no pueden ser verdad a la vez. Elige el bueno: el otro '
                  'se borra. Se buscan solos cada noche.', style: tema.textTheme.bodySmall),
              if (_msg != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text(_msg!)),
              const SizedBox(height: 8),
              if (_lista.isEmpty)
                const Padding(padding: EdgeInsets.all(12), child: Text('No hay datos que choquen.')),
              for (final c in _lista)
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(10),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                      if ((c['por_que'] ?? '').toString().isNotEmpty)
                        Text('${c['por_que']}', style: tema.textTheme.titleSmall),
                      const SizedBox(height: 6),
                      _dato('A', '${c['texto_a']}', c['ref_a'] as String?),
                      _dato('B', '${c['texto_b']}', c['ref_b'] as String?),
                      Wrap(spacing: 8, children: [
                        FilledButton.tonal(onPressed: () => _decidir(c, 'a'), child: const Text('El bueno es A')),
                        FilledButton.tonal(onPressed: () => _decidir(c, 'b'), child: const Text('El bueno es B')),
                        TextButton(onPressed: () => _decidir(c, 'ambos'), child: const Text('Los dos están bien')),
                      ]),
                    ]),
                  ),
                ),
            ]),
    );
  }
}
