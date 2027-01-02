# API

Base URL: `http://<pc>:8765` (inside Tailscale) or `http://127.0.0.1:8765` (on the PC).

## Authentication

Every endpoint requires the access token, either as `Authorization: Bearer <token>` or as `?token=<token>`, **except**:

| Open path | Why |
|---|---|
| `GET /salud` | Health check |
| `GET /app`, `/app/version`, `/app/HaloStack.apk` | Phone downloads the app |
| `GET /web`, `/web/...` | Web app static files (the data calls still need the token) |
| `/memoria/x/{code}` | One-time export/import links (10 minutes) |
| `/vincular`, `/vincular/datos`, `/google`, `/google/cliente`, `/google/conectar`, `/google/callback`, `/google/desconectar` | **Only from the PC itself (127.0.0.1)**: pairing QR, local token for the web app, Google setup |

## HTTP endpoints

### Status and configuration
| Method & path | Description |
|---|---|
| `GET /salud` | `{"ok": true, "version"}` |
| `GET /estado` | Version, uptime, main model, providers (without keys), memory stats |
| `PUT /config/principal` | `{"nombre": "auto" \| "<provider>"}` |
| `PUT /config/proveedor/{nombre}` | Update `api_key`, `modelo`, `activado`, `url` |
| `PUT /funciones/agente/{parte}` | `{"activo": true \| false}`. Turns one improvement of the investigator on or off (`evidencia`, `abrir`). Current state: `agente_partes` in `GET /uso-modelos` |
| `GET /costo-cero` | [Zero cost only](MODELS.md#zero-cost-only-optional): `activo` and, for each model, `estado` (`permitido`, `sin_confirmar`, `bloqueado`), `motivo`, `vence` and, for Claude, `ahora_no` (why it would not be used right now) |
| `PUT /costo-cero` | `{"activo": true \| false}`. Turns it on or off (off by default). Returns the same as `GET` |
| `PUT /costo-cero/{nombre}` | `{"confirmo": true \| false}`. You reviewed that this account does not charge (30 days, all its models in use), or say that it must not be used. `400` for a service that is always paid |
| `GET /modelos/{nombre}` | List the models a provider offers |
| `POST /probar/{nombre}` | Send a test question to a provider |
| `GET /config/voz`, `PUT /config/voz` | PC voice settings; GET also reports the device (GPU/CPU) and recent synthesis times |

### Memory
| Method & path | Description |
|---|---|
| `GET /memorias?q=&limite=&desde=&tipo=` | List or search (hybrid) memories |
| `POST /memorias` | `{"texto", "fijo"?}` → `{"id"}` (`null` if it was a duplicate) |
| `PUT /memorias/{id}` | Edit text and/or pin |
| `DELETE /memorias/{id}` | Delete |
| `GET /historial?limite=&antes=` | Conversation history |
| `GET /fotos/{nombre}` | A stored photo |
| `GET /documentos/{nombre}` | A PDF or Word file the assistant created |
| `GET /memoria/estadisticas` | Counts, sizes, search time, graph stats, embedding errors |
| `GET /memoria/grafo` | Knowledge graph for the map view |
| `GET /memoria/vectores?q=` | 2D layout of memory vectors (optionally around a query) |
| `GET /memoria/conocimiento`, `GET /memoria/entidad/{id}` | Entities and their relations |
| `POST /memoria/enlazar` | Link pending memories to the graph now |
| `GET /memoria/archivo` | Archived days |
| `GET /memoria/exportar` | Download the full memory file |
| `POST /memoria/importar?modo=combinar\|reemplazar` | Upload a memory file |
| `POST /memoria/enlace` | Create a one-time export/import link |
| `POST /mantenimiento` | Run maintenance now |

### Calls, Google, app
| Method & path | Description |
|---|---|
| `POST /llamada/fin` | `{"desde", "hasta"?}` summarize a call and extract facts |
| `GET /google/estado` | Connected account, client id, requested scopes, missing permissions |
| `POST /google/codigo` | `{"codigo", "correo"?}` server auth code from the phone's Google Sign-In |
| `POST /google/desconectar_app` | Disconnect the Google account |
| `GET /app/version` | Version of the APK the PC serves |
| `POST /sistema/fallo-app` | The app reports a part of a screen that broke: `{"que", "donde", "al", "web"}`; only written to the log |

Every successful `POST/PUT/PATCH/DELETE` on memory, config or Google paths sends a `sync` message to all connected clients.

## WebSocket `/ws?token=<token>`

JSON text messages, plus binary frames for microphone audio.

### Client → brain
| Message | Meaning |
|---|---|
| `{"t":"pregunta","id","texto","origen","proveedor"?,"voz"?,"foto"?,"archivo"?,"archivo_nombre"?}` | Ask a question. `origen`: `telefono`, `llamada`, `halo`, `web`. `proveedor`: a provider id, `auto`, or empty for the main model. `voz: true` returns synthesized audio. `archivo` (base64) + `archivo_nombre` attach a PDF, DOCX, XLSX or text file. The `fin` event lists created files in `archivos` |
| `{"t":"audio_inicio","id","origen","proveedor"?,"voz"?}` then binary PCM (16 kHz, mono, 16-bit) then `{"t":"audio_fin","id"}` | Ask by voice |
| `{"t":"decir","id","texto"}` | Synthesize a fixed phrase with the PC voice |
| `{"t":"cancelar","id"}` | Cancel a running answer |
| `audio_inicio` with `"virtual": true` | A question from the virtual glasses: answered like `halo`, and mirrored to the emulator page |
| `{"t":"emu_cuadro","jpeg"}`, `{"t":"emu_mic","pcm"}`, `{"t":"emu_hud","texto"}`, `{"t":"emu_estado","modo","estado"}`, `{"t":"emu_salir"}` | Virtual glasses: camera image (base64 JPEG), microphone (base64 16 kHz PCM), display text, mode and state, closed |
| `{"t":"ping","id"}` | Keep-alive |

After a dropped connection, a question the brain already confirmed with `recibido` continues with `{"t":"retomar","id","desde"}`, where `desde` is how
many events of that question arrived (`recibido` and `pensando` do not count). If it does not have it, it answers an `error` with `"perdida": true`. A
question without `recibido` is sent again with the same `id` and content, and is not done twice. An answer nobody comes back for is cancelled
after 60 s; a finished one is kept for 3 minutes. `cancelar` also works from the new connection.

### Brain → client
| Message | Meaning |
|---|---|
| `{"t":"hola","version","voz_pc","principal","proveedores"}` | Sent on connect |
| `{"t":"transcripcion","id","texto","incompleta"}` | What Whisper heard |
| `{"t":"herramienta","id","nombre","args"}` | A tool is being used (e.g. web search) |
| `{"t":"delta","id","texto"}` | Streaming answer text |
| `{"t":"reinicia","id"}` | The model failed half way: what was said does not count and the answer starts again. `fin` brings only the good one |
| `{"t":"audio","id","n","tasa":24000,"texto","pcm"}` | One synthesized phrase (base64 16-bit PCM) |
| `{"t":"audio_fin","id","n"}` | No more audio for this answer |
| `{"t":"fin","id","texto","proveedor","auto","ms","ms_primer","ms_contexto","ms_busqueda","agente"}` | Answer complete. `agente` = what it cost to investigate (counts and seconds), or null. `auto` = question type when automatic routing was used |
| `{"t":"cancelado","id"}`, `{"t":"error","id","mensaje"}`, `{"t":"pong","id"}` | |
| `{"t":"sync","que":"chat"\|"memoria"\|"config", ...}` | Something changed on another device. `config` includes the public provider list |
| `{"t":"emu_boton","tipo"}`, `{"t":"emu_modo","modo"}`, `{"t":"emu_oir","activo"}` | From the emulator page: tap (`1`) or long press (`3`), mode `boton` or `siempre`, stop (`false`) or resume sending the microphone |
| `{"t":"pag_ver","ver"}` | From the emulator page: whether it is visible. A hidden page gets no images |
| `{"t":"pag_pinto"}`, `{"t":"pag_salud"}` | From the emulator page: the last image is drawn (the next one can be sent), and how the page is doing every 10 s (for the log) |
| `{"t":"emu_detener"}` | From the emulator page: turn the virtual glasses off. Repeated until the phone answers `emu_salir` |

## Apps for the glasses and objects

| Route | Use |
|---|---|
| `GET /lentes/apps` | Installed apps, removed ones, warnings and the folder on the PC |
| `POST /lentes/apps/importar?nombre=&ruta=` | Install from the raw body (`.haloapp`, `.zip`, `.lua`). Several apps inside: `{"elegir":[{ruta,nombre}]}`, repeat with `ruta` |
| `POST /lentes/apps/github` `{url, ruta}` | Install from GitHub (same answer) |
| `POST /lentes/apps/nueva` `{nombre}` | New app from the example |
| `POST /lentes/apps/{id}` | `activa` (accepts its current permissions), `nombre`, `version`, `autor`, `licencia`, `descripcion` |
| `GET` / `POST /lentes/apps/{id}/codigo` | Read or save a Lua file (`archivo`, `texto`) |
| `POST /lentes/apps/{id}/correr`, `POST /lentes/apps/parar` | Run in the emulator, stop |
| `GET /lentes/apps/{id}/exportar` | Download the `.haloapp` |
| `DELETE /lentes/apps/{id}`, `POST /lentes/apps/recuperar` `{id}` | Remove (recoverable), recover |
| `GET` / `POST /objetos` | State and things seen; `activa`, `recordar` |
| `POST /objetos/{id}` | The name is right (empty) or the correct `nombre`; its profile learns it too |
| `POST /objetos/video?nombre=&parte=` | A video or photo to learn from (raw body, up to 8 GB). Deleted after it is used |
| `POST /objetos/revisar` | Check of what was learned; `a_fondo` cleans without the week of grace. A copy is kept first |
| `GET /objetos/{id}/foto`, `DELETE /objetos/{id}`, `DELETE /objetos` | Picture of a sighting, forget one thing, forget all |

The emulator WebSocket also carries `apps_lista`, `app_correr`, `app_parar`, `app_evento` (`toque`, `doble`, `largo`,
`golpe`), `app_estado`, `app_cuadro`, `app_texto`, `ens_*` (teaching: `ens_empezar`, `ens_parar`, `ens_foto`, `ens_subir`, `ens_siguiente`, `ens_revisar`, `ens_borrar`,
`ens_estado`), `pap_*` (papers: `pap_poner`, `pap_leer`, `pap_lista`, `pap_borrar`, `pap_estado`), `emu_foto` and `emu_aviso` (to the phone: take a large photo, show a notice), `apr_*` (with `apr_organizar`: everything to Claude at once, `apr_unir`: join several, `apr_sacar`: take pictures out of a profile) (training mode: `apr_poner`, `apr_estado`, `apr_lista`, `apr_ensenar`, `apr_descartar`, `apr_borrar`, `apr_preguntar`, `apr_rebuscar`, `apr_completo`, `apr_dicho`, `apr_entrenar`), `sub_poner`, `sub_estado` and `sub_texto` (live subtitles), `casa_*` (tour of the house: `casa_empezar` with an optional `nombre`, `casa_terminar`, `casa_borrar`, `casa_estado`), `obj_ensenar` (`nombre` and `caja` or `punto`, from 0 to 1; answers `obj_aprendido`), `obj_poner`, `obj_estado`, `obj_vistos`, `obj_lista`, `obj_foto` and `obj_olvidar`.

From the PC itself, `POST /interno/objetos/examen`, `POST /interno/objetos/pregunta` (loose questions over made-up sightings, nothing is saved), `POST /interno/aprender/huellas` and `POST /interno/aprender/examen`
measure recognition with the photos in `vision/medir`; the last one asks Claude only with `{"claude": true}`.

`GET /interno/chequeo` shows the last check of use and `POST /interno/chequeo` runs it now, without sending a notice.

## Emulator page

`GET /emulador` serves the page and `WebSocket /emulador/ws` feeds it. From the server PC itself (127.0.0.1) they
open without a token; from another of your devices (Tailscale, or LAN if allowed) both need the token
(`?token=`, the link in the app adds it; the page keeps it in the tab and removes it from the address bar). The page receives the phone's `emu_*` messages, the mirrored answer events (`emu_pregunta`,
`transcripcion`, `delta`, `herramienta`, `fin`, `audio`, `audio_fin`, `error`) and `emu_actividad` lines (route,
agent, tools, model) while it is open; it sends `emu_boton`, `emu_modo`, `emu_oir` and `emu_detener` to the phone.
