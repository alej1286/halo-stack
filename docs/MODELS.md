# Models and tools

## Providers

| Id | Type | Default model | Cost | Notes |
|---|---|---|---|---|
| `local_moe` | llama.cpp (GPU + RAM) | Gemma 4 26B-A4B (~11 GB) | Free, unlimited | The main local model once activated ([Installation step 5](INSTALLATION.md#5-big-local-model-recommended)); unloaded during calls and when RAM is low |
| `local` | Ollama (local GPU) | `qwen3.5:9b` | Free, unlimited | Private; fallback when `local_moe` is not available |
| `rapido` | Ollama (local GPU) | `qwen3.5:4b` | Free, unlimited | Only used if `local` is missing (switching models costs 5-8 s) |
| `gemini` | OpenAI-compatible | `gemini-4-hydrogen` | Free tier | Google's best free model. Uses tools (web, Google). Reasoning `low` |
| `gemini_rapido` | OpenAI-compatible | `gemini-3.8-flash` | Free tier | Shares the `gemini` key; faster, higher daily limits |
| `gemini_pro` | OpenAI-compatible | `gemini-4-hydrogen` | Free tier | Shares the `gemini` key; same model with reasoning `high` |
| `claude_pro` | Claude Code CLI | `haiku` | Your Claude Pro/Max subscription | Kept warm for fast answers; has web search/fetch and every Halo tool through MCP |
| `anthropic` | Anthropic API | `claude-haiku-5-5` | Paid API key | |
| `openai` | OpenAI API | (pick) | Paid API key | |
| `groq` | OpenAI-compatible | `openai/gpt-oss-120b` | Free tier (about 1,000 requests/day) | Very fast; uses tools. Reasoning `low` |
| `openrouter` | OpenAI-compatible | (pick) | Varies | |
| `gemini_gratis` | OpenAI-compatible | `gemini-3.5-flash-lite` | Free (project without billing) | Only used after you confirm the condition in the app |
| `openrouter_gratis` | OpenAI-compatible | `:free` models | $0 | Rate limited per minute and per day |
| `zai_gratis` | OpenAI-compatible | `glm-4.7-flash` | $0 | One request at a time |
| `cloudflare_gratis` | OpenAI-compatible | Workers AI | Daily free quota | Needs the account ID; skipped for very long contexts |
| `openai_gratis` | OpenAI API | mini model | Daily free tokens | No tools; own daily cap |
| `lmstudio` | OpenAI-compatible (local) | (pick) | Free | Disabled by default |

A provider is "ready" when it has what it needs (an API key, Ollama running, or Claude Code logged in). Models for each provider can be listed and chosen from the app.

Free-tier note (Gemini): Google states that data sent on the free tier may be used to improve its products. Use the local models for anything you prefer to keep on your PC.

```mermaid
flowchart LR
    Q[Question] --> R[selector.py rules, under 1 ms]
    R --> L1[first ready provider of its list]
    L1 -- fails --> L2[next one]
    L2 -- fails --> LL[local model]
```

## Automatic mode

With the main model set to **Automatic** (the default), each question is classified by simple rules in under a millisecond and sent to the first ready provider in its list. The lists are ordered best-first among **free** options (plus your Claude Pro subscription). `local` means the local model on your PC.

| Question type | Examples | Route (first ready wins) |
|---|---|---|
| Small talk | "Hola, ¿cómo estás?" | local → gemini_rapido → groq |
| Personal | "¿Cómo se llama mi esposa?" | local → claude_pro → gemini (stays on the PC when possible) |
| Short | "¿Qué es la fotosíntesis?" | local → groq → gemini_rapido |
| Normal | other questions | groq → gemini_rapido → gemini → claude_pro → local |
| Current events | "precio del bitcoin hoy", "noticias…" | gemini → groq → gemini_rapido → claude_pro → local (after a web search) |
| Your accounts | "¿Tengo correos nuevos?", "agenda…", Drive, WhatsApp, Discord | claude_pro (Sonnet) → gemini → gemini_rapido → groq → local |
| Summaries | WhatsApp or mail summaries | claude_pro (Sonnet) → gemini_rapido → gemini → groq → local |
| Photo | (with an image) | gemini → gemini_rapido → claude_pro → anthropic → openai → local |
| Complex | "explícame…", "compara…", long questions | claude_pro (Sonnet) → gemini → gemini_pro → groq → local |
| Heavy (chat only) | code, analysis, step-by-step, very long | claude_pro (Sonnet) → gemini_pro → gemini → groq → local |

Claude Pro answers with Haiku by default and with **Sonnet** for complex and heavy questions, your accounts and summaries.

### Claude Pro quota guard

**How much of your plan you have used:** on every answer, Claude Code reports your plan's real usage (the
percentage of the 5-hour window and of the week, and when each one renews). Halo keeps the latest value and shows
it as two bars in Settings → Your Claude Pro; ask "¿cuánto Claude llevo?" to hear it. It covers everything that
uses the plan (Halo, the Claude app and Claude Code). If the plan reports that a limit was reached, Halo stops using
Claude until it renews and keeps going with the other models.

Your Claude Pro limits (a 5-hour window and a weekly limit) are shared by Halo, the Claude app and Claude Code. In
Halo the memory work (listening, transcription, saving memories, learning habits) runs on the PC and never uses
Claude. `cerebro/cuota.py` counts Halo's Claude answers and chooses where Claude goes, by mode (Settings → Models →
Your Claude Pro, or say "pon Claude en modo ahorro"):

| Mode | Claude first for | Halo's own cap (5 h / week) | Model |
|---|---|---|---|
| Ahorro | complex and heavy questions | 12 / 80 | always Haiku |
| Equilibrado (default) | your accounts, summaries, complex, heavy (summaries go to free models first in weekday peak hours, 5–11 am Pacific) | 35 / 250 | Sonnet for hard and account questions; Haiku from 80% of the cap |
| Maximo | almost everything | none (only the plan's limit) | Sonnet for hard and account questions |

When a question type doesn't go to Claude first, Claude stays as a fallback just before the local model. If Claude
reports that the plan limit was reached, Halo stops using it until it resets (or for 1 hour if no time is given)
and carries on with the other models. `GET /claude/cuota` shows usage; `PUT /claude/cuota {"modo": ...}` changes
the mode.

### Zero cost only (optional)

Off by default. When it is on, no request goes to a model that is not known to be free, wherever it comes from: chat, photos, voice, background work, tests and retries all leave through the same
door (`cerebro/costo_cero.py`, called by `proveedores.responder` and by the Gemini voice). It does not change your models or their order: the ones that cannot be used are skipped and the next one
answers, down to the local model.

| State | Which | What happens |
|---|---|---|
| Allowed | Your Claude accounts (a subscription has a fixed price); local models; OpenRouter `:free`; Z.ai Flash | Used as always, in the same place: Claude stays the main one |
| Allowed while your review lasts | Gemini (and its voice), Groq, Cloudflare, a model on another machine | You check in the service's own page that the account cannot charge, and confirm it. 30 days; a new key, account or model needs a new review |
| Blocked | OpenAI, Mistral, the Anthropic API, any paid model; a Gemini key with billing confirmed in Settings; an account you said not to use | Never used, even if the account gets balance |

- **A service that answers "you have to pay"** (HTTP 402, no credits) is blocked with its whole account until you review it. A used-up free quota is not that: it comes back by itself.
- **Claude** stops at the reserve of the [quota guard](#claude-pro-quota-guard), as always. If it ever reports that extra credits are on (they are charged apart), that account is blocked until you
  turn them off and review it. When there is no recent reading of the plan, Halo asks for it, which is free; an account connected with a token cannot give it, and is used all the same: there, Halo only learns
  that extra credits are on from an answer, so check once in Claude's settings that they are off.
- **Ollama** can also serve models that run in its own cloud. Halo asks Ollama (once an hour for each model) and those need your review; if it does not say, only a model that it already called local is used. Any other program on the PC counts as local: if it forwards to a
  paid service, Halo cannot know.
- **Automatic model choice** only goes on where the name of the model says that it is free. In the rest it would cancel your review.
- **If you fixed a model by hand** and it cannot be used, the question is answered as in automatic mode.
- **Brave search** is not used; Tavily stays, with Halo's own monthly cap below its free quota. Listing the models of a service or the name of an account costs nothing and still works.
- Cloudflare confirmed in Settings counts from the first time you turn this on. Turning it off and on does not extend a review.
- Halo tells you which models stay out when you turn it on, and later when one stops being used. There is no screen for this in the app yet: it is turned on and reviewed through the API. `GET /costo-cero` shows all of them, also before turning it on ([API](API.md#status-and-configuration)).
- If its file is damaged, nothing from the cloud is used until you review it again. It does not travel in the backups, and restoring one does not turn this off.
- It knows what the services say and what you confirmed, not your bills: a review that is wrong can still cost money.

The daily token cap of a profile (`tope_tokens_dia`) is set aside before sending, always, so several questions at once cannot pass it together. An answer that is cut stays counted with the estimate; one that never left (no internet) does not.

### Claude Pro with Halo's tools (MCP)

Claude Code gets the same tools as every other model (Gmail, Calendar, Drive, tasks, WhatsApp, Discord, the phone,
reminders) through a small MCP server, `cerebro/mcp_halo.py`. Claude Code starts it with `--mcp-config`
(`mcp-halo.json` in the data folder, local only) and only `mcp__halo` tools plus web search/fetch are allowed; no
files or commands. Each tool call goes back to the running brain (`/interno/herramienta`, this PC only, with the
token), so the same Google/WhatsApp/Discord sessions and the same "¿lo mando?" → "sí" confirmations apply. MCP is an
open standard, so the same server works for any other MCP client later.

Free models are limited (Gemini can time out; Groq allows 8,000 tokens per minute), so tool questions go to Claude Pro
first and only fall back to them, waiting a few seconds when a free service asks to.

In calls, speed comes first: normal → groq → gemini_rapido → local; current events → groq → gemini_rapido → gemini → local; complex and heavy → groq → gemini → claude_pro → local.

**Questions about you:** when the answer is in your memory, the models that may train on what they receive are skipped, also for hard questions. They never see your data, so they used to answer "no tengo información" about something Halo knows.

**Fallback:** if the chosen model fails before producing any text (for example, a free daily quota is used up), the **next provider in the same list** answers, and the local model is always last, so the conversation never breaks. If it fails in the middle of the answer, the next one starts it again from the beginning and Halo says "Se me cortó. Va de nuevo, completa."; this is not done when a tool that changes something was already used: Halo says that it may be done and asks the user to check. An answer that ends without its closing mark (`[DONE]`, `finish_reason`, `done`, `message_stop`, `result`) counts as a failure. A cloud model that answers "busy" (503) is skipped for 3 minutes, one out of quota (429) for 10 minutes, and one that sends nothing for 12 seconds for 2 minutes (when one Google model is busy, the other Google models are skipped too), so the next questions go straight to a model that works.

**Per-minute limits:** Groq (and OpenAI) report in every answer how many tokens are left in the current minute. When the next request would not fit, it is not sent at all (no wasted round trip ending in a 429): the brain waits a few seconds if that is enough, otherwise the next provider answers right away. In the middle of a tool round, a short wait (up to 8 s) is taken so the round can finish.

**Gemini tool calls:** Gemini 3+ requires its reasoning signature (`thought_signature`) to be sent back with tool calls. The brain keeps it whether it arrives on the tool call or on the text before it, and if it never arrives it sends Google's documented placeholder, so tool questions no longer fail with `400 Function call is missing a thought_signature`.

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
| `calendario_crear` | Create an event | Only after the user says "sí", checked by the code |
| `drive_buscar`, `drive_leer` | Search and read Drive files (Docs, Sheets, text) | |
| `drive_crear_documento`, `drive_agregar_texto` | Create a Google Doc / append text | |
| `drive_crear_hoja`, `drive_agregar_filas` | Create a Google Sheet / append rows | |
| `drive_crear_carpeta`, `drive_mover` | Create folders / move files | No delete tool |
| `tareas_ver`, `tareas_crear`, `tareas_completar` | Google Tasks | |
| `contactos_buscar` | Look up a contact's phone and email | Read-only |

| `investigar` | Research with several sources: plan, search, read pages, extract facts, consolidate (see [Architecture](ARCHITECTURE.md#6-research-tool)) | Extraction runs on background models, never your Claude account |
| `composio_buscar`, `composio_usar` | Your apps connected in your personal Composio account | Anything other than reading asks for your confirmation |
| WhatsApp, Discord readers | Read groups and chats through their web versions on the PC | Suggested replies are only shown to you; Halo never sends |
| Bank (`finanzas_*`) | Balances, movements, recurring payments, weekly free budget (Plaid) | Read-only: never moves money |

Web search uses Tavily first when a key is set (with a monthly cap below the free 1,000), and pages that block
direct reading are read through Jina Reader. Google tools are only offered when a Google account is connected.

The exact order of each route lives in `RUTAS` in `servidor/cerebro/selector.py`; the table above is a summary.
