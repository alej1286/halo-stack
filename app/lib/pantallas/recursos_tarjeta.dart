import 'dart:async';

import 'package:flutter/material.dart';

import '../main.dart';
import '../servicios/conexion.dart';

/// Barras de la RAM y de la memoria de la tarjeta de video (GPU) de tu PC: cuánto usa cada parte de Halo, cuánto
/// el resto y cuánto queda libre. Se pone al día cada 8 segundos mientras la miras.
class RecursosTarjeta extends StatefulWidget {
  final Servicios s;
  const RecursosTarjeta(this.s, {super.key});

  @override
  State<RecursosTarjeta> createState() => _RecursosTarjetaState();
}

class _RecursosTarjetaState extends State<RecursosTarjeta> {
  Map<String, dynamic>? _datos;
  String? _error;
  Timer? _reloj;

  // un color fijo por parte de Halo (asi se reconoce igual en las dos barras)
  static const _colores = <String, Color>{
    'Cerebro de Halo': Color(0xFF4DB6AC),
    'Modelo grande (Gemma)': Color(0xFF7986CB),
    'Modelo local (Ollama)': Color(0xFF9575CD),
    'Voz y otros procesos de Halo': Color(0xFFFFB74D),
    'Navegador de Halo (WhatsApp, Discord)': Color(0xFF4FC3F7),
  };
  static const _otros = [Color(0xFF8D8D8D), Color(0xFF6E6E6E), Color(0xFF595959), Color(0xFF474747)];

  @override
  void initState() {
    super.initState();
    unawaited(_leer());
    _reloj = Timer.periodic(const Duration(seconds: 8), (_) => _leer());
  }

  @override
  void dispose() {
    _reloj?.cancel();
    super.dispose();
  }

  Future<void> _leer() async {
    if (widget.s.conexion.estado != EstadoConexion.conectado) return;
    try {
      final d = Map<String, dynamic>.from(await widget.s.conexion.get('/pc/recursos') as Map);
      if (mounted) setState(() {
        _datos = d;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = 'No pude leer el uso de la PC');
    }
  }

  Color _color(Map p, int i) => p['halo'] == true ? (_colores[p['nombre']] ?? Colors.tealAccent) : _otros[i % _otros.length];

  Widget _barra(String titulo, Map<String, dynamic> m) {
    final total = (m['total_gb'] as num).toDouble();
    final partes = [for (final p in (m['partes'] as List)) Map<String, dynamic>.from(p as Map)];
    final libre = (m['libre_gb'] as num).toDouble();
    final usado = (m['usado_gb'] as num).toDouble();
    // lo que suma cada programa puede pasar un poco del total (memoria compartida): la barra nunca se desborda
    final escala = [total, partes.fold<double>(0, (a, p) => a + (p['gb'] as num).toDouble())]
        .reduce((a, b) => a > b ? a : b);
    final halo = partes.where((p) => p['halo'] == true).fold<double>(0, (a, p) => a + (p['gb'] as num).toDouble());
    var gris = 0;
    final colores = [for (final p in partes) p['halo'] == true ? _color(p, 0) : _color(p, gris++)];
    final tema = Theme.of(context);
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        Expanded(child: Text(titulo, style: tema.textTheme.titleSmall)),
        Text('${usado.toStringAsFixed(1)} de ${total.toStringAsFixed(0)} GB', style: tema.textTheme.bodySmall),
      ]),
      const SizedBox(height: 6),
      ClipRRect(
        borderRadius: BorderRadius.circular(6),
        child: SizedBox(
          height: 22,
          child: LayoutBuilder(builder: (_, c) {
            final ancho = c.maxWidth - 1;
            return Row(children: [
              for (var i = 0; i < partes.length; i++)
                Tooltip(
                  message: '${partes[i]['nombre']}: ${(partes[i]['gb'] as num).toStringAsFixed(1)} GB',
                  child: Container(
                      width: (ancho * (partes[i]['gb'] as num).toDouble() / escala).clamp(0, ancho).toDouble(),
                      color: colores[i]),
                ),
              Expanded(child: Container(color: tema.colorScheme.surfaceContainerHighest)), // libre
            ]);
          }),
        ),
      ),
      const SizedBox(height: 6),
      Text('Halo usa ${halo.toStringAsFixed(1)} GB · libre ${libre.toStringAsFixed(1)} GB',
          style: tema.textTheme.bodySmall),
      const SizedBox(height: 4),
      Wrap(spacing: 12, runSpacing: 4, children: [
        for (var i = 0; i < partes.length; i++)
          Row(mainAxisSize: MainAxisSize.min, children: [
            Container(width: 10, height: 10, decoration: BoxDecoration(color: colores[i], shape: BoxShape.circle)),
            const SizedBox(width: 4),
            Text('${partes[i]['nombre']} ${(partes[i]['gb'] as num).toStringAsFixed(1)}',
                style: tema.textTheme.bodySmall),
          ]),
      ]),
      if ((m['la_usan'] as List?)?.isNotEmpty == true)
        Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Text('La tienen ocupada: ${(m['la_usan'] as List).join(', ')}', style: tema.textTheme.bodySmall),
        ),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final d = _datos;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: d == null
            ? Text(_error ?? 'Leyendo el uso de la PC...')
            : Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                _barra('Memoria RAM', Map<String, dynamic>.from(d['ram'] as Map)),
                const SizedBox(height: 16),
                if (d['gpu'] != null)
                  _barra('Tarjeta de video (${(d['gpu'] as Map)['nombre']})', Map<String, dynamic>.from(d['gpu'] as Map))
                else
                  const Text('No pude leer la tarjeta de video'),
                if (_error != null) Text(_error!, style: Theme.of(context).textTheme.bodySmall),
              ]),
      ),
    );
  }
}
