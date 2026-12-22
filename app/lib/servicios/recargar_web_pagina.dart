import 'dart:js_interop';

@JS('location')
external _Ubicacion get _ubicacion;

extension type _Ubicacion(JSObject _) implements JSObject {
  external void reload();
}

/// Vuelve a cargar la pagina: el servidor manda los archivos con no-cache, asi que llega la version nueva.
void recargarPagina() => _ubicacion.reload();
