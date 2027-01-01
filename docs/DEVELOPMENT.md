# Development

## Repository layout

```
servidor/                 PC brain (Python 3.12, managed with uv)
  cerebro/
    __main__.py           Entry point: power settings, uvicorn, file watcher ("vigilar") that restarts on .py changes
    servidor.py           FastAPI app: who may come in, and the routers of rutas/ joined together
    acceso.py             Allowed addresses and rejection of other websites
    estado.py             Every part of Halo, created once and connected
    arranque.py           Start and stop: warm-up and the background jobs
    rutas/                HTTP and WebSocket routes, one module per area (memory, vault, voice, glasses, WhatsApp...).
                          Each has montar(estado) and returns its APIRouter; interno_*.py only answer this PC
    asistente.py          The Asistente class: joins the parts of charla/
    charla/               How a question is answered:
      turno.py            The answer in eight steps (instant answers, reading what is needed, memory, model, speaking,
                          checking, delivering); a Turno object goes from one to the next
      contexto.py         What the model is told for each question
      modelos.py, cupos.py, respaldo.py     Which model, account hours and quota, the next one if it fails
      biblioteca.py       Documents: reading, archiving, searching
      aprender.py, investigar.py, ordenar.py, auditar.py     Learning, completing the graph, tidying, checking
      patrones.py, textos.py, filtros.py, utiles.py          Phrases it recognizes, prompts, answer clean-up, helpers
    por_pregunta.py       Values that belong to one question (contextvars), so two at once never mix
    tarjeta.py            Loads the cuDNN of Halo before any other, and what the ONNX models do after a card failure (CPU for a while)
    vueltas.py            A question repeated after the network drops continues instead of being done twice
    tareas.py, base.py    Background tasks that cannot get lost; how the small databases are opened and copied
    selector.py           Automatic model routing
    calculo.py            Exact arithmetic for simple math questions (safe AST evaluator)
    proveedores.py        Ollama, Claude Code (warm process), Anthropic, OpenAI-compatible (tool calling)
    herramientas.py       Web search/reader and Google tools
    google_cuenta.py      Google OAuth (PKCE loopback, phone auth code), token refresh
    memoria.py            SQLite memory, vectors, FTS5, dedupe/merge, export/import
    conocimiento.py       Knowledge graph
    embeddings.py         fastembed (CPU)
    voz.py                Whisper speech-to-text
    guardian.py           Restarts Ollama if it stops answering
    armonia.py            Nightly check of data, privacy, speed and agreements
    chequeo.py            Check of use after each version and every day: screens, camera, voice, WhatsApp, a question
    pantallas.py          Opens every screen of the compiled web app in a hidden browser
    habla.py              Text-to-speech: Microsoft neural voices, Kokoro fallback (worker process)
    mantenimiento.py      Nightly maintenance
    config.py             Defaults, migrations, provider activation
    red.py                Network helpers (Tailscale address detection)
  tests/test_cerebro.py   Test suite (fake Ollama/OpenAI servers, no GPU or internet needed)
  pyproject.toml, uv.lock
app/                      Flutter app (Android + web)
  lib/main.dart           App shell, pairing, update check, web bootstrap
  lib/pantallas/          Screens: chat, call, memory, maps, storage, settings, Google card
  lib/servicios/          Connection (WebSocket), settings, voice, microphone/VAD, player, earpiece,
                          glasses (halo_movil.dart / halo_web.dart), background service
  native/                 Native helpers (LC3 audio codec)
instalar/                 Windows installer/updater (PowerShell) and voice model setup
tools/parchar_android.py  Patches the generated Android project in CI (MainActivity, manifest, signing)
docs/                     Documentation
.github/workflows/        CI
```

## Running the brain locally

```bash
cd servidor
uv sync
uv run python -m cerebro            # serves on :8765
```

Requirements for full functionality: Ollama with the Qwen models, an NVIDIA GPU (optional) and internet for the first model downloads.

## Tests

```bash
cd servidor
uvx ruff check cerebro tests                                        # rules in pyproject.toml
uv run --with pytest --with pytest-timeout pytest -q tests
cd .. && pip install halo-emulator==3.1.0 brilliant-msg==7.3.1 && python tools/probar_lentes.py
```

`tools/probar_lentes.py` starts the glasses app in the official Halo emulator with the exact list of scripts of the phone app and sends it the
same messages (text, volume, microphone, speaker, photo, button). It checks our side without the hardware; Bluetooth itself is not covered.
`pruebas.yml` runs the three commands on every push that changes the server, the screens or the glasses files.

`tools/probar_pantallas.py <compiled web folder>` starts a brain with made-up data and opens every screen in headless Chrome, through the accessibility tree of
Flutter. `apk.yml` runs it before publishing; it also works with the `HaloStack-web-N.zip` of any release. A new screen or Settings section goes in `RECORRIDO`
(`servidor/cerebro/pantallas.py`) with a text that must be on it, or in `SIN_RECORRER` with the reason; `test_pantallas.py` fails if it is in neither.
Anything that is not a read is answered inside the browser, so opening a screen never changes data.

The suite (about 650 tests, 5 minutes) uses fake model servers and hash embeddings, so it needs no GPU. Claude Code is replaced by a fake `claude` executable created inside the test's temporary folder, so nothing outside the repository is needed. It covers pairing and auth, providers and fallback, tool calling (Ollama and OpenAI-compatible), automatic routing, memory dedupe/merge/corrections/continuous learning, the graph, calls, voice events, the Kokoro worker process, Google flows, the web app and cross-device sync.

## CI and releases

```mermaid
flowchart TD
    C[New code: codigo.tar.gz in the installer folder] --> P[Publish script on the PC]
    P --> G{Personal names from reemplazos.txt in the diff?}
    G -- yes --> STOP[Nothing is published]
    G -- no --> PU[Commit and push to main]
    PU --> CI[GitHub Actions: apk.yml]
    CI --> A1[flutter analyze + release APK, signed with the cached key]
    CI --> A2[Watch app APK]
    CI --> A3[Web app build]
    A1 & A2 & A3 --> R[GitHub Release app-N]
    PU --> Q{Did the app change?}
    Q -- yes --> D[Wait for app-N, download APK and web app]
    Q -- no --> I
    D --> I[actualizar.ps1: install on the PC, restart the brain]
```

1. The publish script on the PC (kept next to the installer, not in the repository) checks the diff against the
   private replacement list: if a personal name, address or similar appears, **nothing is published**.
2. It commits and pushes to `main`. Commit messages are in English and describe what the change is for.
3. **`apk.yml`** creates the Flutter project files, patches Android (`tools/parchar_android.py`), runs
   `flutter analyze` (any notice stops the build; the Flutter version is pinned) and `flutter test` (`app/test`), builds the release APK, the watch app (`gradle -p reloj assembleRelease`) and the web app
   (`flutter build web --release --base-href /web/ --no-web-resources-cdn`), opens every screen (if one breaks, nothing is released), and publishes a GitHub Release
   `app-N` with `HaloStack-N.apk`, `HaloReloj-N.apk` and `HaloStack-web-N.zip`.
4. If the app changed, the script waits for the release and downloads it; then it runs
   `instalar\actualizar.ps1`, which installs everything on the PC and restarts the brain.
5. **Going back:** the app's *volver a la version anterior* button runs `volver.ps1` through the same scheduled
   task.

## Web build notes

The web app reuses the Android code. Modules that cannot compile for the web are selected with conditional exports:

- `servicios/halo.dart` → `halo_movil.dart` (Bluetooth, LC3 via FFI) or `halo_web.dart` (stub)
- `servicios/segundo_plano.dart` → Android foreground service or a no-op

Phone-only UI (call button, dictation, QR scanner, glasses section, Google Sign-In) is hidden with `kIsWeb`. The web app gets the PC address from the page origin and the token from the `#t=` link fragment, or from `/vincular/datos` when opened on the PC itself.

## Signing key fingerprint

The Android Google client needs the SHA-1 of the APK signing certificate. To read it from any built APK:

```bash
keytool -printcert -jarfile HaloStack-N.apk
```

## Conventions

- Code, comments and UI texts are in Spanish; documentation in English.
- Every behavior change comes with a test in `servidor/tests`.
- A new route goes in the module of its area in `rutas/`; `tests/test_rutas.py` checks that no route hides another.
- `servidor.py` and `asistente.py` only join parts: new logic goes in its own module.
- What holds for a single question is a `PorPregunta` attribute, never a plain one.
- **Every change updates the documentation in the same commit**: the README and every guide that describes the
  changed part (installation, moving, architecture, memory, models, configuration, API, security), plus one line
  in [CHANGELOG.md](CHANGELOG.md). A change is not finished until the manual matches the system.
- Diagrams are Mermaid and are checked to render before publishing.
- Never commit secrets (signing keys, tokens, API keys, `config.toml`).

## Known notices from others

The build still prints these, and none comes from this code:

- **Kotlin Gradle Plugin:** five plugins have not all moved to built-in Kotlin (`flutter_tts` has no version that does). The Flutter version is
  pinned, so nothing breaks. Moving `flutter_foreground_task` and `file_picker` to their new major versions needs a test on a real phone.
- **`--pwa-strategy` is deprecated:** it is kept on purpose. Without it the current Flutter adds a service worker that serves an old web version.
- **Java source value 8:** compiler options of a plugin.
