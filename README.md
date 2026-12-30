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

## Start here

| I want to... | Read |
|---|---|
| Install everything on a new PC, step by step | [Installation](docs/INSTALLATION.md) |
| Move to another PC, phone, pair of glasses or watch | [Moving to new hardware](docs/MOVING.md) |
| Learn how to use the app | [User guide](docs/USER_GUIDE.md) |
| Understand how it works inside | [Architecture](docs/ARCHITECTURE.md) |
| Understand the memory and its rules | [Memory](docs/MEMORY.md) |
| See the models, routing and tools | [Models & tools](docs/MODELS.md) |
| Change a setting | [Configuration](docs/CONFIGURATION.md) |
| Call the HTTP or WebSocket API | [API](docs/API.md) |
| Know what leaves the PC | [Security & privacy](docs/SECURITY.md) |
| Build, test and release | [Development](docs/DEVELOPMENT.md) |
| Fix a problem | [Troubleshooting](docs/TROUBLESHOOTING.md) |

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
notifications filter, encrypted full backups, web app with live sync. Pending: real-world testing with the Halo
glasses (hardware not yet received).

## License

Personal project. No license granted for redistribution unless stated otherwise. The Halo glasses scripts under
`app/assets/halo/` are Brilliant Labs' Apache-2.0 code (see `NOTICE.txt`).
