import 'package:material_ui/material_ui.dart';

/// Texto de Halo con un poco de forma, para que se lea sin esfuerzo: parrafos con aire, listas con viñetas,
/// titulos cortos en negrita y **negritas**. Todo se puede seleccionar y copiar.
class TextoRico extends StatelessWidget {
  final String texto;
  const TextoRico(this.texto, {super.key});

  static final _vineta = RegExp(r'^\s*([-•*]|\d{1,2}[.)])\s+');
  static final _negrita = RegExp(r'\*\*(.+?)\*\*');

  List<InlineSpan> _spans(String linea, TextStyle base) {
    final spans = <InlineSpan>[];
    var desde = 0;
    for (final m in _negrita.allMatches(linea)) {
      if (m.start > desde) spans.add(TextSpan(text: linea.substring(desde, m.start)));
      spans.add(TextSpan(text: m.group(1), style: const TextStyle(fontWeight: FontWeight.w600)));
      desde = m.end;
    }
    if (desde < linea.length) spans.add(TextSpan(text: linea.substring(desde)));
    return spans;
  }

  @override
  Widget build(BuildContext context) {
    final base = (Theme.of(context).textTheme.bodyMedium ?? const TextStyle()).copyWith(height: 1.4);
    final hijos = <Widget>[];
    var vacia = false;
    for (final cruda in texto.trimRight().split('\n')) {
      final linea = cruda.trimRight();
      if (linea.trim().isEmpty) {
        if (!vacia && hijos.isNotEmpty) hijos.add(const SizedBox(height: 8));
        vacia = true;
        continue;
      }
      vacia = false;
      final v = _vineta.firstMatch(linea);
      if (v != null) {
        final marca = v.group(1)!;
        final numerada = RegExp(r'^\d').hasMatch(marca);
        hijos.add(Padding(
          padding: const EdgeInsets.only(left: 4, top: 2, bottom: 2),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            SizedBox(width: numerada ? 22 : 16, child: Text(numerada ? marca : '•', style: base)),
            Expanded(child: Text.rich(TextSpan(style: base, children: _spans(linea.substring(v.end), base)))),
          ]),
        ));
        continue;
      }
      // un titulo corto que termina en ":" (por ejemplo "📬 Desde anoche:") va en negrita
      final titulo = linea.length <= 60 && linea.endsWith(':');
      hijos.add(Padding(
        padding: EdgeInsets.only(top: titulo && hijos.isNotEmpty ? 4 : 0, bottom: 2),
        child: Text.rich(TextSpan(
            style: titulo ? base.copyWith(fontWeight: FontWeight.w600) : base, children: _spans(linea, base))),
      ));
    }
    return SelectionArea(
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: hijos),
    );
  }
}
