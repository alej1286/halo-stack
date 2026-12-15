# Halo Stack

A private, self-hosted personal AI assistant. Your **memory lives on your own Windows PC**, you talk to it from an **Android app** (chat or hands-free voice calls), from a **web version** of the same app, and — when they arrive — from **Brilliant Labs Halo** smart glasses.

```
 Halo glasses ──Bluetooth──► Android app ──┐
                                          ├──Tailscale (free, encrypted)──► PC "brain" (always on)
 Any browser ─── web app (same UI) ───────┘                                 · local models on the GPU (Ollama)
                                                                            · hybrid memory (SQLite: vectors + text + graph)
                                                                            · speech-to-text (Whisper) + natural Latin American voice (Microsoft neural voices, Kokoro fallback)
                                                                            · optional cloud models (Gemini free tier, Claude Pro…)
                                                                            · web search + Google (Gmail, Calendar, Drive, Tasks)
```

## Highlights

- **Your data stays home.** Memories, conversations and photos are stored in one SQLite file on your PC. Google tokens never leave the PC.
- **Fast.** Memory search takes ~1–2 ms; speech recognition on the GPU ~0.5 s; the PC voice speaks 5–10× faster than real time.
- **Automatic model selection.** Each question is routed in under 1 ms to the best model for it: small talk and personal questions stay on the local model; email, Drive, news and hard questions go to Gemini (free tier); it falls back to the local model if a cloud model fails.
- **Hybrid memory** (vectors + full-text + knowledge graph) that deduplicates, keeps the most detailed version, corrects itself when facts change, and keeps learning while you talk — including during voice calls.
- **Truthful by design.** Answers about the world are checked on the internet first and cite their sources; if something can't be verified, the assistant says so.
- **Voice calls** in Latin-American Spanish with barge-in, earpiece mode when the phone is at your ear, and automatic memories when you hang up.
- **Synced everywhere.** The Android app and the web app are the same app; what you do on one appears instantly on the other.
- **Free or almost free.** Local models, Tailscale, GitHub Actions builds and Gemini's free tier cost nothing. Optional: your Claude Pro subscription via Claude Code.

## Documentation

| Guide | What's inside |
|---|---|
| [Installation](docs/INSTALLATION.md) | PC requirements, one-click installer, phone app, Tailscale, Google, Gemini, Claude Pro, updating, uninstalling |
| [User guide](docs/USER_GUIDE.md) | Chat, voice calls, memory screens, settings, web app, glasses, voice commands |
| [Architecture](docs/ARCHITECTURE.md) | Components, data flow, latency budget, design decisions |
| [Memory](docs/MEMORY.md) | Storage format, hybrid retrieval, continuous learning, maintenance, export/import |
| [Models & tools](docs/MODELS.md) | Providers, automatic routing, fallback, truth rules, web search and Google tools |
| [Configuration](docs/CONFIGURATION.md) | Every setting in `config.toml` |
| [API](docs/API.md) | HTTP endpoints and the WebSocket protocol |
| [Security & privacy](docs/SECURITY.md) | Access token, network exposure, Google permissions, what is sent to the cloud |
| [Development](docs/DEVELOPMENT.md) | Repository layout, tests, CI builds, releasing |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Logs and fixes for common problems |

## Repository layout

| Folder | What it is |
|---|---|
| `servidor/` | The PC "brain" (Python 3.12, FastAPI). Runs all the time. |
| `app/` | The Android app (Flutter). Also compiled to the web app. |
| `instalar/` | Windows installer and updater (`instalar.bat`, `actualizar.bat`). |
| `tools/` | Build helpers used by CI (Android patching). |
| `docs/` | This documentation. |
| `.github/workflows/` | CI: builds the APK and the web app on every code update. |

> The code, comments and on-screen texts are in Spanish (the assistant talks Latin-American Spanish). The documentation is in English.

## Status

Working: chat, voice calls, memory (hybrid + graph), automatic model routing, Gemini/Claude/local models, web search, Google account tools, web app with live sync. Pending: real-world testing with the Halo glasses (hardware not yet received).

## License

Personal project. No license granted for redistribution unless stated otherwise.
