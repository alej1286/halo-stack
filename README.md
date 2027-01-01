# Halo Stack

A private, self-hosted personal AI assistant. Your **memory lives on your own Windows PC**. You talk to it from an
**Android app** (chat or hands-free voice calls), from a **web version** of the same app and, when they arrive,
from **Brilliant Labs Halo** smart glasses.

```mermaid
flowchart LR
    subgraph You
        G[Halo glasses]
        P[Android app]
        W[Web app in any browser]
    end
    G -- Bluetooth --> P
    P -- Tailscale, encrypted --> B
    W -- Tailscale, encrypted --> B
    subgraph PC["Your Windows PC (always on)"]
        B[Brain: Python + FastAPI, port 8765]
        L[Local models on the GPU: llama.cpp + Ollama]
        M[(memoria.db: memory, graph, history)]
        D[Your documents library]
        V[Voice: Whisper + neural voices]
    end
    B --- L
    B --- M
    B --- D
    B --- V
    B -- optional --> C[Cloud models: free tiers, Claude Pro]
    B -- optional --> S[Gmail, Calendar, Drive, WhatsApp, Discord, bank read-only, web search]
```

## What it does

- **Remembers you.** Facts, people, documents and conversations go into one SQLite file on your PC. Nothing is
  deleted automatically: repeated or merged facts are hidden (restorable) and outdated ones are kept as history.
- **Answers with your own data.** It searches your memory and your saved documents by meaning (Spanish questions
  find English documents) and by exact words (receipt numbers, dates), and says where each fact came from.
- **Uses the cheapest model that can do the job.** Small talk and personal questions stay on the local model;
  harder ones go to free cloud tiers or your Claude Pro subscription; if one fails, the next one answers.
- **Truthful by design.** Facts about the world are checked on the internet first; if it cannot verify
  something, it says so instead of guessing.
- **Speaks.** Voice calls in Latin American Spanish with barge-in, earpiece mode and notes when you hang up.
- **Tells you only what matters.** It checks your mail, WhatsApp groups and calendar periodically and sends a
  notice only when it is new, relevant and not a repeat. No scheduled summaries.
- **Checks itself.** A nightly audit traces each memory to its source, and a common sense exam measures whether
  answers behave like a good human assistant, judged by the local model.

## Minimum hardware

| Part | Minimum | Recommended (tested) |
|---|---|---|
| PC (server) | Windows 10 64-bit, 4 CPU cores, 16 GB RAM | Windows 11 64-bit, 8+ cores, 32 GB RAM |
| GPU | None (everything falls back to the CPU, slower) | NVIDIA RTX with 8 GB VRAM (tested: RTX 4060 Laptop) |
| Disk | 35 GB free | 60 GB free on an SSD |
| Power and network | Always on, plugged in, internet | Same, stable broadband |
| Phone | Android 8 or newer | Samsung Galaxy S23 Ultra |
| Watch (optional) | Wear OS 3 or newer | Galaxy Watch |
| Glasses (optional) | Brilliant Labs Halo | Not yet tested (hardware pending) |

Full details in [Installation > System requirements](docs/INSTALLATION.md#1-system-requirements).

> **Tested on Windows only.** Every test so far was run with the server (the brain) on Windows 11. The installer,
> the scheduled task, the firewall rule and the power settings are written for Windows; other operating systems are
> not supported or tested.

## Language

Halo Stack was built for **Spanish by default** (Latin American Spanish): the assistant's instructions, the app's
screens, the voice and the speech recognition hints are set up for Spanish. It can be used in **any other
language**: the language models and the memory search are multilingual, so you can talk to it and save documents
in other languages. To make it answer and speak in another language by default, change in `config.toml` the
assistant's `instrucciones`, the recognition language `[voz] idioma` and the voice `[voz] kokoro_voz` (see
[Configuration](docs/CONFIGURATION.md)). The app's screens stay in Spanish.

## Start here

| I want to... | Read |
|---|---|
| Install everything on a new PC, step by step | [Installation](docs/INSTALLATION.md) |
| Move to another PC, phone, pair of glasses or watch | [Moving to new hardware](docs/MOVING.md) |
| Learn how to use the app | [User guide](docs/USER_GUIDE.md) |
| Install, write and share apps for the glasses | [Apps](docs/APPS.md) |
| Understand how it works inside | [Architecture](docs/ARCHITECTURE.md) |
| Understand the memory and its rules | [Memory](docs/MEMORY.md) |
| See the models, routing and tools | [Models & tools](docs/MODELS.md) |
| Change a setting | [Configuration](docs/CONFIGURATION.md) |
| Call the HTTP or WebSocket API | [API](docs/API.md) |
| Know what leaves the PC | [Security & privacy](docs/SECURITY.md) |
| Build, test and release | [Development](docs/DEVELOPMENT.md) |
| Fix a problem | [Troubleshooting](docs/TROUBLESHOOTING.md) |
| See what changed and when | [Changelog](docs/CHANGELOG.md) |

## Repository layout

| Folder | What it is |
|---|---|
| `servidor/` | The PC brain (Python 3.12, FastAPI). Runs all the time. Tests in `servidor/tests`. |
| `app/` | The Android app (Flutter). The same code is compiled to the web app. |
| `reloj/` | Companion watch app. |
| `instalar/` | Windows installer and updater (`instalar.bat`, `actualizar.bat`, `conectar-claude-pro.bat`). |
| `tools/` | Build helpers used by CI. |
| `docs/` | This documentation. |
| `.github/workflows/` | CI: builds the APK, the watch app and the web app on every push. |

> Code, comments and on-screen texts are in Spanish (the assistant speaks Latin American Spanish). The
> documentation is in English.

## Status

Working: chat, voice calls, hybrid memory with knowledge graph, document library search by meaning, automatic
model routing with fallback, web research, Google tools, WhatsApp and Discord reading, read-only bank balances,
notifications filter, encrypted full backups, web app with live sync, tour of the house by rooms, virtual glasses emulator (phone camera and
microphone, simulated display on the PC). Pending: real-world testing with the Halo glasses (hardware not yet
received).

## License

Personal project. No license granted for redistribution unless stated otherwise. The Halo glasses scripts under
`app/assets/halo/` are Brilliant Labs' Apache-2.0 code (see `NOTICE.txt`).
The test picture `servidor/cerebro/prueba_taza.jpg` is by Rachel Michetti (CC0, from scikit-image).
