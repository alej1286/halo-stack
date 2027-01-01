import 'package:material_ui/material_ui.dart';

/// El interior plegable de una seccion de Ajustes. Recuerda si la dejaste abierta (por la clave de su titulo) y le da a lo
/// de adentro su propio cajon de memoria. Flutter guarda por esa misma clave la posicion de cada lista y cuadro de texto:
/// sin el cajon aparte, un cuadro de texto leia el "abierta: si" de su seccion como si fuera su posicion y se rompia (en
/// Reloj salia un cuadro gris sin fin), y una lista plegable de adentro se abria sola.
class SeccionAjustes extends StatefulWidget {
  final String clave;
  final bool abierta;
  final bool flechaDelante;
  final Widget? icono;
  final Widget? iconoFinal;
  final Widget titulo;
  final Widget? resumen;
  final Color color;
  final List<Widget> hijos;
  const SeccionAjustes({
    super.key,
    required this.clave,
    this.abierta = false,
    this.flechaDelante = false,
    this.icono,
    this.iconoFinal,
    required this.titulo,
    this.resumen,
    required this.color,
    required this.hijos,
  });

  @override
  State<SeccionAjustes> createState() => _SeccionAjustesState();
}

class _SeccionAjustesState extends State<SeccionAjustes> {
  final _cajon = PageStorageBucket();

  @override
  Widget build(BuildContext context) => ExpansionTile(
        key: PageStorageKey<String>(widget.clave),
        initiallyExpanded: widget.abierta,
        controlAffinity: widget.flechaDelante ? ListTileControlAffinity.leading : ListTileControlAffinity.trailing,
        leading: widget.icono,
        trailing: widget.iconoFinal,
        title: widget.titulo,
        subtitle: widget.resumen,
        iconColor: widget.color,
        collapsedIconColor: widget.color,
        shape: const Border(),
        collapsedShape: const Border(),
        childrenPadding: const EdgeInsets.fromLTRB(8, 0, 8, 12),
        expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          PageStorage(
            bucket: _cajon,
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: widget.hijos),
          ),
        ],
      );
}
