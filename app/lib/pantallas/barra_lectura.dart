import 'package:material_ui/material_ui.dart';

import '../servicios/voz.dart';

/// Mientras te lee algo en voz alta (una respuesta, un correo, un mensaje), en cualquier pantalla:
/// pausar, seguir o parar.
class BarraLectura extends StatelessWidget {
  final Voz voz;
  const BarraLectura(this.voz, {super.key});

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<String>(
      valueListenable: voz.estadoLectura,
      builder: (context, estado, _) {
        if (estado == 'quieto') return const SizedBox.shrink();
        final pausado = estado == 'pausado';
        return Material(
          color: Theme.of(context).colorScheme.surfaceContainerHigh,
          child: Row(children: [
            const SizedBox(width: 12),
            Icon(pausado ? Icons.pause_circle_outline : Icons.graphic_eq, size: 18),
            const SizedBox(width: 8),
            Expanded(child: Text(pausado ? 'Lectura en pausa' : 'Leyendo en voz alta')),
            IconButton(
              tooltip: pausado ? 'Seguir' : 'Pausar',
              icon: Icon(pausado ? Icons.play_arrow : Icons.pause),
              onPressed: () => pausado ? voz.seguir() : voz.pausar(),
            ),
            IconButton(tooltip: 'Parar', icon: const Icon(Icons.stop), onPressed: () => voz.callar()),
          ]),
        );
      },
    );
  }
}
