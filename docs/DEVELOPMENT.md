# Development

## Repository layout

```
servidor/                 PC brain (Python 3.12, managed with uv)
  cerebro/
    __main__.py           Entry point: power settings, uvicorn, file watcher ("vigilar") that restarts on .py changes
    servidor.py           FastAPI app: HTTP API, WebSocket, pairing, web app, live sync
    asistente.py          Prompt building, streaming, automatic routing hook, background learning, call summaries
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
uv run pytest -q tests
```

The suite (56 tests) uses fake model servers and hash embeddings, so it runs in ~30 s without a GPU or internet. Claude Code is replaced by a fake `claude` executable created inside the test's temporary folder, so nothing outside the repository is needed. It covers pairing and auth, providers and fallback, tool calling (Ollama and OpenAI-compatible), automatic routing, memory dedupe/merge/corrections/continuous learning, the graph, calls, voice events, the Kokoro worker process, Google flows, the web app and cross-device sync.

## CI and releases

Code updates are uploaded as a single `codigo.tar.gz` to the `main` branch:

1. **`desempacar.yml`** unpacks it into the repository, commits, and starts the build.
2. **`apk.yml`** (`Compilar APK`):
   - creates the Flutter project files, patches Android (`tools/parchar_android.py`), runs `flutter analyze`;
   - builds the release APK signed with the cached key;
   - builds the web app (`flutter build web --release --base-href /web/ --no-web-resources-cdn`);
   - publishes a GitHub Release `app-N` with `HaloStack-N.apk` and `HaloStack-web-N.zip`.

To deploy to the PC, copy the new `servidor/`, `instalar/`, the APK (`app/HaloStack.apk` + `app/version.txt`) and the unzipped web app (`web/`) into the installer folder and run `instalar\actualizar.bat`.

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
- Every behavior change comes with a test in `tests/test_cerebro.py`.
- Never commit secrets (signing keys, tokens, API keys, `config.toml`).
