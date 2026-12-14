# Halo Stack

Tu asistente personal con **memoria en tu PC**, que usas desde el **telefono** (donde estes) y desde los **lentes Brilliant Labs Halo**.

```
 Halo ──Bluetooth──► Telefono (app Halo Stack) ──Tailscale (gratis, cifrado)──► PC (cerebro)
  boton, mic,          voz a texto, voz, chat,                                  modelo local en la GPU,
  camara, pantalla     camara, decodifica audio                                 memoria SQLite, Whisper
```

## Partes

| Carpeta | Que es |
|---|---|
| `servidor/` | El cerebro (Python). Corre siempre en la PC. |
| `app/` | App Android (Flutter). Se compila sola en GitHub Actions. |
| `instalar/` | `instalar.bat`: instala o actualiza el cerebro en Windows. |

## El cerebro (PC)

- **Modelo local**: Qwen 3.5 9B en Ollama, cargado siempre en la GPU (RTX 4060, 8 GB) y sin modo "pensar", para responder rapido. Respuestas en streaming.
- **Cualquier proveedor**: pon tu API key desde la app (Ajustes > Modelos): OpenAI, Anthropic, Gemini, Groq (tiene nivel gratis), OpenRouter, LM Studio.
- **Claude Pro**: si Claude Code esta instalado y con sesion iniciada en la PC, aparece como un modelo mas. Usa los limites de tu suscripcion, solo para ti y desde tu PC.
- **Memoria optimizada** (`~/HaloStack/memoria.db`):
  - un solo archivo SQLite en modo WAL (rapido y resistente a cortes de luz);
  - busqueda hibrida: vectores int8 en RAM + texto completo (FTS5), en milisegundos;
  - los embeddings corren en el CPU para no quitarle VRAM al modelo;
  - no guarda duplicados (refuerza el recuerdo existente);
  - aprende sola solo cuando hablas de ti (filtro barato antes de gastar GPU);
  - cada noche: resume por dia las conversaciones de mas de 60 dias, borra fotos de mas de 30 dias (guardadas en WebP de ~60 KB), compacta la base y guarda 3 respaldos.
- **Seguridad**: solo acepta conexiones de esta PC y de tus dispositivos en Tailscale, y siempre con el token de vinculacion.
- Arranca solo con Windows y se reinicia si se cae. Bitacora en `~/HaloStack/logs/`.

## La app (telefono)

- **Asistente**: texto, voz (reconocimiento en el propio telefono, rapido y gratis), fotos con la camara, eleccion de modelo, respuestas que se van escribiendo en vivo y lectura en voz alta opcional.
- **Memoria**: buscar, agregar, editar, fijar y borrar recuerdos.
- **Lentes Halo**: clic = hablar, doble clic = foto + pregunta, clic largo = siguiente pagina o borrar. El audio de los lentes se decodifica en el telefono (LC3) y Whisper lo transcribe en la PC.
- Se mantiene conectada con la pantalla apagada (servicio en primer plano).

Por voz: *"recuerda que ..."* guarda algo tal cual; *"olvida lo de ..."* lo borra.

## Instalar

1. **PC**: doble clic en `instalar\instalar.bat` (pide permiso de administrador una vez). Instala Python (uv), Ollama y el modelo, Tailscale, el arranque automatico, y abre la pagina con el codigo QR.
2. **Telefono**: instala Tailscale desde Play Store e inicia sesion con la **misma cuenta** que en la PC. Instala el APK de Halo Stack (pestaña Releases de este repo).
3. En la app: Ajustes > **Escanear codigo** y apunta al QR de la PC.

Para actualizar el cerebro: vuelve a correr `instalar.bat` (no toca tu memoria).

## Comandos utiles (PC)

```
cd %USERPROFILE%\HaloStack\cerebro-app
uv run python -m cerebro vincular    # pagina con el QR
uv run python -m cerebro estado      # memoria y modelos
uv run python -m cerebro mantener    # optimizar la memoria ahora
```

Configuracion: `%USERPROFILE%\HaloStack\config.toml`.
