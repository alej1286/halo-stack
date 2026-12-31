import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Examen nocturno: preguntas con respuesta conocida (de tus datos comprobados) para saber si Halo contesta peor
/// después de un cambio. Se hace solo cada noche; aquí se ve la última nota y se puede hacer ahora.
class ExamenTarjeta extends StatefulWidget {
  final Servicios s;
  const ExamenTarjeta(this.s, {super.key});

  @override
  State<ExamenTarjeta> createState() => _ExamenTarjetaState();
}

class _ExamenTarjetaState extends State<ExamenTarjeta> {
  Map<String, dynamic>? _d;
  Timer? _reloj;
  bool _verFallas = false;
  Map<String, dynamic>? _b; // examen del buscador

  @override
  void initState() {
    super.initState();
    _leer();
  }

  @override
  void dispose() {
    _reloj?.cancel();
    super.dispose();
  }

  Future<void> _leer() async {
    try {
      final d = Map<String, dynamic>.from(await widget.s.conexion.get('/examen') as Map);
      Map<String, dynamic>? b;
      try {
        b = Map<String, dynamic>.from(await widget.s.conexion.get('/examen/busqueda') as Map);
      } catch (_) {} // PC vieja: sin examen del buscador
      if (!mounted) return;
      setState(() {
        _d = d;
        _b = b;
      });
      // mientras corre, se mira cada 10 s hasta que termine
      if (d['corriendo'] == true || b?['corriendo'] == true) {
        _reloj ??= Timer.periodic(const Duration(seconds: 10), (_) => _leer());
      } else {
        _reloj?.cancel();
        _reloj = null;
      }
    } catch (_) {}
  }

  Future<void> _tomar() async {
    try {
      await widget.s.conexion.post('/examen/tomar', {});
    } catch (_) {}
    await _leer();
  }

  Future<void> _tomarBusqueda() async {
    try {
      await widget.s.conexion.post('/examen/busqueda/tomar', {});
    } catch (_) {}
    await _leer();
  }

  /// "Buscador: 44 de 50 (88%) · 26/12 3:10" — encuentra la memoria el dato cuando preguntas con otras palabras.
  Widget _buscador(ThemeData tema) {
    final b = _b;
    if (b == null) return const SizedBox.shrink();
    final u = b['ultimo'] == null ? null : Map<String, dynamic>.from(b['ultimo'] as Map);
    final corre = b['corriendo'] == true;
    final notas = [for (final n in (b['notas'] as List? ?? [])) if (n != null) (n as num).toInt()];
    final texto = corre
        ? 'Buscador: probando la memoria con preguntas dichas con otras palabras...'
        : u == null
            ? 'Buscador: todavía no se ha probado (${b['preguntas'] ?? 0} preguntas listas).'
            : 'Buscador: encontró ${u['bien']} de ${u['total']} datos (${u['pct']}%)'
                '${notas.length > 1 ? ' · antes: ${notas.sublist(0, notas.length - 1).map((n) => '$n%').join(' · ')}' : ''}';
    return Row(children: [
      Expanded(child: Text(texto, style: tema.textTheme.bodySmall)),
      if (!corre) TextButton(onPressed: _tomarBusqueda, child: const Text('Probar')),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final tema = Theme.of(context);
    final d = _d;
    final ult = d?['ultimo'] == null ? null : Map<String, dynamic>.from(d!['ultimo'] as Map);
    final corriendo = d?['corriendo'] == true;
    final fallas = [for (final f in (ult?['fallas'] as List? ?? [])) Map<String, dynamic>.from(f as Map)];
    final cuando = ult == null
        ? null
        : DateTime.fromMillisecondsSinceEpoch(((ult['cuando'] as num) * 1000).toInt());
    final notas = [for (final n in (d?['notas'] as List? ?? [])) if (n != null) (n as num).toInt()];
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            const Icon(Icons.fact_check_outlined),
            const SizedBox(width: 8),
            Expanded(child: Text('Examen nocturno', style: tema.textTheme.titleSmall)),
            if (corriendo)
              const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
            else
              TextButton(onPressed: _tomar, child: const Text('Hacer ahora')),
          ]),
          Text(
              corriendo
                  ? 'Halo está contestando las preguntas (tarda unos minutos)...'
                  : ult == null
                      ? 'Todavía no se ha hecho. ${d?['preguntas'] ?? 0} preguntas listas.'
                      : 'Última nota: ${ult['bien']} de ${ult['total']} (${ult['pct']}%) · '
                          '${cuando!.day}/${cuando.month} ${cuando.hour}:${cuando.minute.toString().padLeft(2, '0')}',
              style: tema.textTheme.bodySmall),
          if (notas.length > 1)
            Text('Notas anteriores: ${notas.map((n) => '$n%').join(' · ')}', style: tema.textTheme.bodySmall),
          if ((d?['error'] ?? '').toString().isNotEmpty) Text('Error: ${d!['error']}', style: tema.textTheme.bodySmall),
          _buscador(tema),
          if (fallas.isNotEmpty)
            TextButton(
                onPressed: () => setState(() => _verFallas = !_verFallas),
                child: Text(_verFallas ? 'Ocultar las que falló' : 'Ver las ${fallas.length} que falló')),
          if (_verFallas)
            for (final f in fallas)
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Text('• ${f['pregunta']}\n  Faltó: ${(f['faltan'] as List).join(', ')}\n  Dijo: ${f['respuesta']}',
                    style: tema.textTheme.bodySmall),
              ),
        ]),
      ),
    );
  }
}
