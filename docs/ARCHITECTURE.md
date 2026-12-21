# Architecture

## Components

```
┌──────────────────────── Phone (Android, Flutter) ────────────────────────┐
│ Chat · Voice call · Memory · Settings                                     │
│ Halo glasses over Bluetooth (Noa protocol: LC3 mic+speaker, HUD, camera)  │
│ Mic capture with echo cancellation + own voice-activity detector          │
│ Proximity sensor → earpiece routing in calls                              │
└───────────────┬───────────────────────────────────────────────────────────┘
                │ WebSocket + HTTPS-less HTTP inside Tailscale (WireGuard-encrypted)
┌───────────────▼──────────────────── PC brain (Python, FastAPI, port 8765) ─┐
│ servidor.py   HTTP API, WebSocket, pairing pages, web app, live sync       │
│ asistente.py  Builds context, streams answers, learns in the background    │
│ selector.py   Automatic model routing (rules, < 1 ms)                      │
│ calculo.py    Exact arithmetic (safe parser, no web search, no guessing)   │
│ proveedores.py Ollama · Claude Code · Anthropic · OpenAI-compatible (Gemini…)│
│ herramientas.py Web search, page reader, Google tools                       │
│ google_cuenta.py OAuth (PKCE loopback + phone server auth code)             │
│ memoria.py    SQLite memory: vectors (int8) + FTS5 + archive                │
│ conocimiento.py Knowledge graph (entities, relations, mentions)             │
│ embeddings.py fastembed multilingual MiniLM on CPU                          │
│ voz.py        faster-whisper (GPU int8_float16, CPU fallback)              │
│ habla.py      Microsoft neural voices (online) + Kokoro TTS fallback        │
│ mantenimiento.py Nightly compaction, archiving, backups                     │
└───────────────┬───────────────────────────────────────────────────────────┘
                │
     Ollama (Qwen 3.5 4B / 9B on the GPU) · Internet (search, Gemini, Google APIs)
```

The **web app** is the same Flutter code compiled for the browser and served by the brain at `/web`. Phone-only modules (Bluetooth glasses, Android foreground service) are swapped for stubs at compile time with conditional imports.

## Request flow (text question)

1. The client sends `{"t":"pregunta", "id", "texto", "origen", "proveedor"}` over the WebSocket.
2. `asistente.responder()`:
   1. Pauses background learning (the question has priority).
   2. Handles direct commands (`recuerda…`, `olvida…`).
   3. **Automatic mode:** `selector.elegir()` classifies the question (chat, personal, google, current, photo, complex, heavy, short, normal) and picks a provider.
   4. If the question needs current facts, it runs a **web search first** and adds the results to the context.
   5. Builds the prompt: the fixed system message (instructions, truth rules, style, pinned facts — cacheable by the model) + recent conversation (45 min) + the last user message with date, retrieved memories, graph relations and web results.
   6. Streams the answer. Models with tools (Ollama, Gemini) can call web/Google tools for up to 3 rounds.
   7. If a cloud model fails before saying anything (e.g. quota exhausted), the local model answers instead.
3. The exchange is saved in `conversaciones`; other devices get a `sync` notice.
4. If the question was about you or someone known, it is queued for **background learning**.

## Voice call flow

1. The phone records 16 kHz mono PCM with Android's voice-communication source (hardware echo cancellation and noise suppression) and its own voice-activity detector decides when you finished.
2. It streams `audio_inicio` + binary PCM chunks + `audio_fin`.
3. The brain transcribes with **Whisper large-v3-turbo** on the GPU (names from the knowledge graph are given as hints), detects incomplete sentences and waits 0.8 s if needed.
4. The answer is streamed as text and cut into short phrases; each phrase is synthesized with a **Microsoft neural voice** (free Edge voices, online; Latin American accents) or, as fallback, **Kokoro** (separate process, GPU) and sent as `{"t":"audio", "pcm": base64}` while the next phrase is still being generated.
5. On hang-up (`POST /llamada/fin`), the brain summarizes the call and extracts lasting facts.

## Latency budget (measured on an RTX 4060 Laptop)

| Step | Time |
|---|---|
| Model routing | < 1 ms |
| Memory retrieval (hybrid) | ~1–2 ms (+ ~10 ms to embed the query on CPU) |
| Speech-to-text, 11 s of audio | ~0.5–0.6 s |
| Text-to-speech, 2.5 s of voice | ~0.2–0.4 s |
| First audio of a call answer (no web search) | ~1.5 s |
| First audio with a web search | ~3 s ("Déjame buscarlo" plays at ~0.3 s) |

## Design decisions

- **One SQLite file** (WAL mode) instead of a separate vector database: zero extra services, crash-safe, trivial backup/export, and fast enough because vectors are kept in RAM as an int8 matrix.
- **Embeddings on the CPU** so the GPU's 8 GB stay free for the language model, Whisper and Kokoro.
- **Kokoro in its own process:** inside the server, other CUDA libraries (Whisper's) made it fall back to the CPU; a separate process gets the GPU reliably and does not compete for Python's GIL.
- **fastembed pinned to CPU** for the same reason (cuDNN version conflict inside the server process).
- **Rule-based model routing** instead of asking a model which model to use: it costs nothing and never adds latency.
- **Learning in pauses, cancelled by new input**, so memory updates never slow down a conversation; in calls it waits for a longer silence because Whisper shares the GPU.
- **Tailscale** instead of exposing a port: free, encrypted, no router configuration, works on mobile data.
- **The phone never stores secrets other than the access token;** Google refresh tokens and API keys live only in the PC's config.

## Halo glasses protocol

The glasses run Brilliant Labs' open-source Noa scripts unchanged (`app/assets/halo/`, Apache-2.0, see
`NOTICE.txt`). `app/lib/servicios/halo_movil.dart` talks to them the same way the Noa app does:

- On connect it asks for the version (`0x16`): the reply carries firmware, app and package versions; the
  scripts are uploaded (in 512-byte chunks, `subir_scripts.dart`) only when they differ, then Lua restarts.
- Phone → glasses: button subscribe `0x10`, microphone on/off `0x11`/`0x12`, photo `0x14`, speaker start/stop
  `0x40`/`0x41`, volume `0x80+n`, layout `0x60`, HUD text `0x71`, HUD font `0x75`. All sends go through one
  queue with retries.
- Glasses → phone: microphone LC3 `0x05`/`0x06`, photo `0x07`/`0x08`, button `0x0B` (1 tap, 3 long press),
  battery `0x0C`, wake `0xFE`.
- Speaker: the PC voice (24 kHz PCM) is resampled to 16 kHz, encoded to LC3 (10 ms, 40-byte frames) and paced
  to the Audio TX characteristic after 200 ms of silence.
- Firmware updates use mcumgr with the bundled image (`app/assets/firmware/halo/`).

## Personality and proactivity

`config.CARACTER` is added to the system message of every request, so every provider gets the same
common-sense and tone rules. `proactivo.py` decides what is worth telling you (mail, WhatsApp previews,
Discord, calendar) and `Proactivo.avisar` applies the restraint rules: no repeats within 24 h, quiet hours,
a per-hour limit, grouping, and a single "meanwhile" message for what had to wait.
