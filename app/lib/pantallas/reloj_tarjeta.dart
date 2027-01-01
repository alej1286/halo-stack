import 'package:material_ui/material_ui.dart';

import '../main.dart';

/// Instala la app de Halo en el reloj (Galaxy Watch) desde la PC, por Wi-Fi. El codigo de emparejamiento lo
/// escribes tu aqui: va directo a la PC y no se guarda.
class RelojTarjeta extends StatefulWidget {
  final Servicios s;
  const RelojTarjeta(this.s, {super.key});

  @override
  State<RelojTarjeta> createState() => _RelojTarjetaState();
}

class _RelojTarjetaState extends State<RelojTarjeta> {
  final _emparejar = TextEditingController();
  final _codigo = TextEditingController();
  final _conectar = TextEditingController();
  bool _trabajando = false;
  String _resultado = '';

  @override
  void dispose() {
    _emparejar.dispose();
    _codigo.dispose();
    _conectar.dispose();
    super.dispose();
  }

  Future<void> _instalar() async {
    setState(() {
      _trabajando = true;
      _resultado = 'Instalando en el reloj (puede tardar 1-2 minutos)...';
    });
    try {
      final r = await widget.s.conexion.post('/reloj/instalar', {
        'emparejar': _emparejar.text.trim(),
        'codigo': _codigo.text.trim(),
        'conectar': _conectar.text.trim(),
      }, espera: const Duration(minutes: 6)) as Map;
      _resultado = '${r['detalle'] ?? (r['ok'] == true ? 'Listo' : 'No se pudo')}';
    } catch (e) {
      _resultado = 'No se pudo: $e';
    }
    _codigo.clear(); // el codigo es de un solo uso
    if (mounted) setState(() => _trabajando = false);
  }

  Widget _campo(TextEditingController c, String etiqueta, String ejemplo, {bool numeros = false}) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 4),
        child: TextField(
          controller: c,
          keyboardType: numeros ? TextInputType.number : TextInputType.url,
          decoration: InputDecoration(labelText: etiqueta, hintText: ejemplo, isDense: true),
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text(
            'Para oír en el reloj las notas de voz de WhatsApp ya escritas. En el reloj: Ajustes > Opciones de '
            'desarrollador > Depuración por Wi-Fi (mismo Wi-Fi que la PC) > Emparejar dispositivo nuevo.',
            style: TextStyle(fontSize: 12, color: Colors.white70),
          ),
          _campo(_emparejar, 'Emparejar: IP y puerto', '192.168.1.50:41235'),
          _campo(_codigo, 'Código de emparejamiento', '6 números', numeros: true),
          _campo(_conectar, 'Conectar: IP y puerto (pantalla anterior)', '192.168.1.50:37891'),
          const SizedBox(height: 8),
          FilledButton.icon(
            onPressed: _trabajando ? null : _instalar,
            icon: const Icon(Icons.watch),
            label: const Text('Instalar en el reloj'),
          ),
          if (_resultado.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_resultado)),
        ]),
      ),
    );
  }
}
