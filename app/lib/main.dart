import 'package:flutter/material.dart';
import 'package:flutter_foreground_task/flutter_foreground_task.dart';

import 'pantallas/ajustes_pantalla.dart';
import 'pantallas/chat.dart';
import 'pantallas/memoria_pantalla.dart';
import 'servicios/ajustes.dart';
import 'servicios/conexion.dart';
import 'servicios/halo.dart';
import 'servicios/segundo_plano.dart';
import 'servicios/voz.dart';

/// Todo lo que comparten las pantallas.
class Servicios {
  final Ajustes ajustes;
  final Conexion conexion;
  final Voz voz;
  final Halo halo;
  Servicios(this.ajustes, this.conexion, this.voz, this.halo);
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final ajustes = Ajustes();
  await ajustes.cargar();
  final conexion = Conexion(ajustes);
  final voz = Voz(ajustes);
  final halo = Halo(ajustes, conexion, voz);
  SegundoPlano.preparar();
  conexion.iniciar();
  runApp(HaloStackApp(Servicios(ajustes, conexion, voz, halo)));
}

class HaloStackApp extends StatelessWidget {
  final Servicios s;
  const HaloStackApp(this.s, {super.key});

  @override
  Widget build(BuildContext context) {
    final esquema = ColorScheme.fromSeed(seedColor: const Color(0xFF2E7D6B), brightness: Brightness.dark);
    return WithForegroundTask(
      child: MaterialApp(
        title: 'Halo Stack',
        debugShowCheckedModeBanner: false,
        theme: ThemeData(colorScheme: esquema, useMaterial3: true),
        home: Inicio(s),
      ),
    );
  }
}

class Inicio extends StatefulWidget {
  final Servicios s;
  const Inicio(this.s, {super.key});

  @override
  State<Inicio> createState() => _InicioState();
}

class _InicioState extends State<Inicio> {
  int _pestana = 0;

  @override
  void initState() {
    super.initState();
    widget.s.halo.addListener(_haloCambio);
    if (!widget.s.ajustes.configurado) _pestana = 2;
  }

  @override
  void dispose() {
    widget.s.halo.removeListener(_haloCambio);
    super.dispose();
  }

  void _haloCambio() {
    // con los lentes conectados, mantener todo vivo en segundo plano
    if (widget.s.halo.conectado && widget.s.ajustes.segundoPlano) {
      SegundoPlano.iniciar();
    } else if (!widget.s.halo.conectado) {
      SegundoPlano.detener();
    }
  }

  @override
  Widget build(BuildContext context) {
    final paginas = [
      ChatPantalla(widget.s),
      MemoriaPantalla(widget.s),
      AjustesPantalla(widget.s),
    ];
    return Scaffold(
      body: SafeArea(child: IndexedStack(index: _pestana, children: paginas)),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _pestana,
        onDestinationSelected: (i) => setState(() => _pestana = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.chat_bubble_outline), selectedIcon: Icon(Icons.chat_bubble), label: 'Asistente'),
          NavigationDestination(icon: Icon(Icons.psychology_outlined), selectedIcon: Icon(Icons.psychology), label: 'Memoria'),
          NavigationDestination(icon: Icon(Icons.settings_outlined), selectedIcon: Icon(Icons.settings), label: 'Ajustes'),
        ],
      ),
    );
  }
}
