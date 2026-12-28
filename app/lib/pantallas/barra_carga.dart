import 'dart:async';

import 'package:flutter/material.dart';

import '../main.dart';

/// Barra de progreso de lo que la PC esta cargando (el modelo local en la tarjeta de video, el oido, la voz) con
/// cuanto falta mas o menos. Lo estimado sale de cuanto tardaron las ultimas veces. Pregunta a la PC cada segundo
/// y medio mientras esta en pantalla; si no se esta cargando nada no ocupa lugar.
class BarraCarga extends StatefulWidget {
  final Servicios s;
  const BarraCarga(this.s, {super.key});

  @override
  State<BarraCarga> createState() => _BarraCargaState();
}

class _BarraCargaState extends State<BarraCarga> {
  List<Map<String, dynamic>> _cargando = const [];
  Timer? _reloj;
  bool _leyendo = false;

  @override
  void initState() {
    super.initState();
    unawaited(_leer());
    _reloj = Timer.periodic(const Duration(milliseconds: 1500), (_) => unawaited(_leer()));
  }

  @override
  void dispose() {
    _reloj?.cancel();
    super.dispose();
  }

  Future<void> _leer() async {
    if (_leyendo || !mounted) return;
    _leyendo = true;
    try {
      final r = await widget.s.conexion.get('/pc/cargando');
      final lista = (r is Map && r['cargando'] is List)
          ? (r['cargando'] as List).whereType<Map>().map((e) => e.cast<String, dynamic>()).toList()
          : <Map<String, dynamic>>[];
      if (mounted) setState(() => _cargando = lista);
    } catch (_) {
      // sin conexion o una PC con version vieja: no se muestra nada
    } finally {
      _leyendo = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_cargando.isEmpty) return const SizedBox.shrink();
    final tema = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final c in _cargando) ...[
            Text(
              'Cargando ${c['nombre'] ?? 'un modelo'}… faltan ~${c['faltan_s'] ?? '?'} s',
              style: tema.textTheme.bodySmall,
            ),
            const SizedBox(height: 4),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(
                value: ((c['progreso'] ?? 0) as num).toDouble().clamp(0.0, 1.0),
                minHeight: 6,
              ),
            ),
            const SizedBox(height: 6),
          ],
        ],
      ),
    );
  }
}
