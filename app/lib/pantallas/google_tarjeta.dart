import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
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

  StreamSubscription<String>? _sync;

  @override
  void initState() {
    super.initState();
    _sync = widget.c.sincronizar.where((q) => q == 'config').listen((_) => _cargar());
    _cargar();
  }

  @override
  void dispose() {
    _sync?.cancel();
    super.dispose();
  }

  Future<void> _cargar() async {
    try {
      final e = await widget.c.get('/google/estado');
      if (mounted) {
        setState(() {
          _estado = Map<String, dynamic>.from(e as Map);
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  Future<void> _conectar() async {
    if (kIsWeb) {
      // la cuenta de Google se conecta con la del telefono; despues se ve conectada aqui tambien
      await showDialog<void>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Conecta Google desde el telefono'),
          content: const Text('En la app del telefono: Ajustes > Cuentas de Google > Continuar con Google. '
              'Queda guardado en tu PC, asi que aqui en la web tambien aparece conectado.'),
          actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Entendido'))],
        ),
      );
      await _cargar();
      return;
    }
    await _cargar(); // por si el registro en Google se hizo despues de abrir esta pantalla
    if (_estado == null) return; // sin conexion con la PC: el error ya se muestra en la tarjeta
    final clientId = _estado?['client_id'] as String?;
    if (clientId == null || clientId.isEmpty) {
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Falta un paso en la PC'),
          content: const Text('Google solo muestra la lista de cuentas a apps registradas. Halo todavia no '
              'esta registrada en Google Cloud (se hace una sola vez desde la PC). En cuanto lo este, este '
              'boton abrira la lista de cuentas de Google de tu telefono, sin escribir contrasena.'),
          actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Entendido'))],
        ),
      );
      return;
    }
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
    final faltan = ((e?['faltan_permisos'] as List?) ?? const []).isNotEmpty;
    return Card(
      child: Column(children: [
        ListTile(
          leading: const Icon(Icons.mail_outline),
          title: const Text('Gmail, Calendario y Drive'),
          subtitle: Text(e == null
              ? (_error ?? 'Cargando...')
              : conectada
                  ? 'Conectado: ${e['correo'] ?? 'tu cuenta'}. Halo puede leer y ordenar tu correo, crear borradores '
                      '(nunca envia), ver y agendar en el calendario (te pregunta antes), buscar, leer, crear y '
                      'organizar en Drive, Docs y Hojas, y ver tus tareas y contactos.'
                  : hayCliente
                      ? 'Elige la cuenta de Google que tienes en este telefono.'
                      : 'Falta registrar Halo en Google (un paso en la PC).'),
        ),
        if (_error != null && e != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ),
        Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
            child: Row(children: [
              if (!conectada)
                FilledButton.icon(
                  onPressed: _ocupado ? null : _conectar,
                  icon: _ocupado
                      ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.login),
                  label: const Text('Continuar con Google'),
                ),
              if (conectada && faltan)
                FilledButton(onPressed: _ocupado ? null : _conectar, child: const Text('Dar permisos nuevos')),
              if (conectada && faltan) const SizedBox(width: 8),
              if (conectada)
                OutlinedButton(onPressed: _ocupado ? null : _desconectar, child: const Text('Desconectar')),
            ]),
          ),
      ]),
    );
  }
}
