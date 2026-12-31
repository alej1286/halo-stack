import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// En la web no hay camara ni microfono de lentes: el emulador se usa desde el celular.
class LentesVirtualesPantalla extends StatelessWidget {
  final Servicios s;
  const LentesVirtualesPantalla(this.s, {super.key});

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Lentes virtuales')),
        body: const Center(child: Text('Los lentes virtuales se abren desde el celular.')),
      );
}
