import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Abre un aviso completo. Al cerrarlo con "Listo" queda visto y su numerito se va (en el celular y en la web).
Future<void> verAviso(BuildContext context, Servicios s, Map<String, dynamic> x) async {
  final ts = (x['ts'] as num?)?.toDouble();
  final cuando = ts == null ? '' : DateTime.fromMillisecondsSinceEpoch((ts * 1000).round()).toString().substring(0, 16);
  final listo = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text('${x['titulo'] ?? 'Aviso'}'),
      content: SingleChildScrollView(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          if (cuando.isNotEmpty) Text(cuando, style: Theme.of(ctx).textTheme.bodySmall),
          const SizedBox(height: 8),
          SelectableText('${x['texto'] ?? ''}'),
        ]),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Dejarlo como nuevo')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Listo')),
      ],
    ),
  );
  if (listo == true) await s.insignias.quitar(s.conexion, [x]);
}
