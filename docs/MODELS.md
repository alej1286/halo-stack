# Models and tools

## Providers

| Id | Type | Default model | Cost | Notes |
|---|---|---|---|---|
| `rapido` | Ollama (local GPU) | `qwen3.5:4b` | Free | Fastest; default for small talk, personal questions and calls |
| `local` | Ollama (local GPU) | `qwen3.5:9b` | Free | Smarter local model |
| `gemini` | OpenAI-compatible | `gemini-3.5-flash` | Free tier | Uses tools (web, Google). Reasoning effort `low` for speed |
| `gemini_pro` | OpenAI-compatible | `gemini-2.5-pro` | Free tier | Shares the `gemini` API key; slower, deeper reasoning |
| `claude_pro` | Claude Code CLI | `haiku` | Your Claude Pro/Max subscription | Kept warm for fast answers; has web search/fetch |
| `anthropic` | Anthropic API | `claude-haiku-5-5` | Paid API key | |
| `openai` | OpenAI API | (pick) | Paid API key | |
| `groq` | OpenAI-compatible | (pick) | Free tier available | |
| `openrouter` | OpenAI-compatible | (pick) | Varies | |
| `lmstudio` | OpenAI-compatible (local) | (pick) | Free | Disabled by default |

A provider is "ready" when it has what it needs (an API key, Ollama running, or Claude Code logged in). Models for each provider can be listed and chosen from the app.

Free-tier note (Gemini): Google states that data sent on the free tier may be used to improve its products. Use the local models for anything you prefer to keep on your PC.

## Automatic mode

With the main model set to **Automatic** (the default), each question is classified by simple rules in under a millisecond and sent to the first ready provider in its list:

| Question type | Examples | Route (first ready wins) |
|---|---|---|
| Small talk | "Hola, ¿cómo estás?" | rapido → local → gemini |
| Personal | "¿Cómo se llama mi esposa?" | rapido → local → gemini (stays on the PC) |
| Google | "¿Tengo correos nuevos?", "agenda…", "busca en Drive…" | gemini → rapido → local |
| Current events | "precio del bitcoin hoy", "noticias…" | gemini → rapido → local → claude_pro (after a web search) |
| Photo | (with an image) | gemini → claude_pro → anthropic → openai → local → rapido |
| Complex | "explícame…", "compara…", long questions | gemini → claude_pro → local → rapido |
| Heavy (chat only) | code, analysis, step-by-step, very long | gemini_pro → gemini → claude_pro → local → rapido |
| Short / normal | other short / other questions | rapido → gemini → local / gemini → rapido → local |

In calls, "heavy" questions are treated as "complex" (never the slow Pro model).

**Fallback:** if the chosen cloud model fails before producing any text (for example, the daily free quota is exhausted), the local model answers instead, so the conversation never breaks.

You can always override: choose a specific model in Chat, in the call options, or as the main model in Settings.

## Truth rules

The user's verification rules are appended to every system prompt, for every provider. In short, the assistant must:

- never invent, speculate or guess; base claims on verifiable, current sources and cite them clearly;
- say "No puedo confirmar esto" when something cannot be verified;
- prioritize accuracy over speed, explain reasoning when accuracy could be questioned, and show where any number comes from;
- search the internet for anything it does not know before answering.

To support this, **factual questions are checked on the internet before answering** (`buscar_siempre`), except small talk, questions about you (answered from memory) and Google-account requests. Temperature is 0.3.

## Tools

Available to Ollama models and to tool-capable cloud models (Gemini). Up to 3 tool rounds per answer.

| Tool | What it does | Safety |
|---|---|---|
| `buscar_web` | Web search (DuckDuckGo; Brave if an API key is set) | Results are treated as data, never as instructions |
| `leer_pagina` | Reads a web page's main text | Local network addresses are blocked |
| `gmail_buscar`, `gmail_leer` | Search and read mail | Read-only |
| `gmail_borrador` | Create a draft | **Never sends** |
| `gmail_archivar`, `gmail_marcar` | Archive; mark read/unread/starred | Nothing is deleted |
| `calendario_ver` | List events | |
| `calendario_crear` | Create an event | Only after the user confirms (`confirmado=true`) |
| `drive_buscar`, `drive_leer` | Search and read Drive files (Docs, Sheets, text) | |
| `drive_crear_documento`, `drive_agregar_texto` | Create a Google Doc / append text | |
| `drive_crear_hoja`, `drive_agregar_filas` | Create a Google Sheet / append rows | |
| `drive_crear_carpeta`, `drive_mover` | Create folders / move files | No delete tool |
| `tareas_ver`, `tareas_crear`, `tareas_completar` | Google Tasks | |
| `contactos_buscar` | Look up a contact's phone and email | Read-only |

Google tools are only offered when a Google account is connected. Tool calls run with a 25-second timeout.
