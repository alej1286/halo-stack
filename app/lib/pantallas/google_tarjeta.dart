import 'package:flutter/material.dart';
import 'package:google_sign_in/google_sign_in.dart';

import '../servicios/conexion.dart';

/// Conecta Gmail, Calendario y Drive usando la cuenta de Google que ya tiene iniciada el telefono.
/// El telefono solo pide permiso y manda un codigo de un solo uso a la PC; el permiso permanente
/// (refresh token) queda guardado solo en la PC.
class GoogleTarjeta extends StatefulWidget {
  final Conexion c;
  const GoogleTarjeta(this.c, {super.key});

  @override
  State<GoogleTarjeta> createState() => _GoogleTarjetaState();
}

class _GoogleTarjetaState extends State<GoogleTarjeta> {
  static String? _iniciadoCon; // GoogleSignIn.initialize solo se puede llamar una vez
  Map<String, dynamic>? _estado;
  bool _ocupado = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final e = await widget.c.get('/google/estado');
      if (mounted) setState(() => _estado = Map<String, dynamic>.from(e as Map));
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  Future<void> _conectar() async {
    final clientId = _estado?['client_id'] as String?;
    if (clientId == null || clientId.isEmpty) return;
    final alcances = List<String>.from((_estado?['alcances'] as List?) ?? const []);
    setState(() {
      _ocupado = true;
      _error = null;
    });
    try {
      final gs = GoogleSignIn.instance;
      if (_iniciadoCon != clientId) {
        await gs.initialize(serverClientId: clientId);
        _iniciadoCon = clientId;
      }
      final cuenta = await gs.authenticate(scopeHint: alcances);
      final permiso = await cuenta.authorizationClient.authorizeServer(alcances);
      final codigo = permiso?.serverAuthCode;
      if (codigo == null || codigo.isEmpty) {
        throw 'Google no entrego el permiso. Vuelve a intentar.';
      }
      final e = await widget.c.post('/google/codigo', {'codigo': codigo, 'correo': cuenta.email});
      if (mounted) setState(() => _estado = Map<String, dynamic>.from(e as Map));
    } on GoogleSignInException catch (e) {
      if (mounted) {
        setState(() => _error = e.code == GoogleSignInExceptionCode.canceled
            ? 'Cancelado.'
            : 'Google: ${e.description ?? e.code.name}');
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _desconectar() async {
    setState(() => _ocupado = true);
    try {
      await widget.c.post('/google/desconectar_app', {});
      try {
        await GoogleSignIn.instance.disconnect();
      } catch (_) {}
      await _cargar();
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final e = _estado;
    final conectada = e?['conectada'] == true;
    final hayCliente = (e?['client_id'] as String?)?.isNotEmpty == true;
    return Card(
      child: Column(children: [
        ListTile(
          leading: const Icon(Icons.mail_outline),
          title: const Text('Gmail, Calendario y Drive'),
          subtitle: Text(e == null
              ? (_error ?? 'Cargando...')
              : conectada
                  ? 'Conectado: ${e['correo'] ?? 'tu cuenta'}. Halo puede leer correo, crear borradores (nunca envia), '
                      'ver y agendar en el calendario (te pregunta antes) y buscar en Drive.'
                  : hayCliente
                      ? 'Usa la cuenta de Google que tienes en este telefono.'
                      : 'Falta un paso en la PC: abre http://127.0.0.1:8765/google y carga el cliente de Google.'),
        ),
        if (_error != null && e != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ),
        if (e != null && hayCliente)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
            child: Row(children: [
              if (!conectada)
                FilledButton.icon(
                  onPressed: _ocupado ? null : _conectar,
                  icon: _ocupado
                      ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.login),
                  label: const Text('Conectar con la cuenta de este telefono'),
                ),
              if (conectada)
                OutlinedButton(onPressed: _ocupado ? null : _desconectar, child: const Text('Desconectar')),
            ]),
          ),
      ]),
    );
  }
}
