# Configuration

The brain's settings are in `%USERPROFILE%\HaloStack\config.toml`. Most of them can be changed from the app; edit the file only for advanced settings, then restart the brain (or run `actualizar.bat`).

The file is versioned. When a new version adds settings, the brain migrates the file **once** and saves it, so your later choices are never overwritten.

## `[servidor]`

| Key | Default | Meaning |
|---|---|---|
| `puerto` | `8765` | HTTP/WebSocket port |
| `token` | random | Access token required by the app and the API. Generated on first run. Changing it unpairs every device |
| `acceso` | `"tailscale"` | Network mode (the firewall rule only admits the Tailscale range `100.64.0.0/10`) |

## `[modelo]`

| Key | Default | Meaning |
|---|---|---|
| `principal` | `"auto"` | Main model: `auto` (automatic routing) or a provider id |
| `instrucciones` | (built in) | Base system instructions (personality, language) |
| `reglas` | (user's truth rules) | Appended to every system prompt |
| `buscar_siempre` | `true` | Verify factual questions on the internet before answering |
| `preferir_gemini` | `true` | When a Gemini key is saved and the main model is a local one, switch the main model to Gemini (does not apply in `auto`) |
| `max_tokens` | `700` | Maximum answer length |
| `temperatura` | `0.3` | Lower = more precise, less creative |

## `[proveedores.<id>]`

Common keys: `tipo` (`ollama`, `openai`, `anthropic`, `claude_code`), `url`, `api_key`, `modelo`, `nombre`, `activado`.
Extra keys:

| Key | Applies to | Meaning |
|---|---|---|
| `contexto` | Ollama | Context window (4096 keeps it fast and in VRAM) |
| `usa_herramientas` | OpenAI-compatible | The model may call tools (web, Google) |
| `razonamiento` | OpenAI-compatible | `reasoning_effort` sent to the API (`low` for Gemini Flash); dropped automatically if a model rejects it |
| `clave_de` | any | Reuse another provider's API key (`gemini_rapido` and `gemini_pro` use `gemini`'s) |

## `[memoria]`

| Key | Default | Meaning |
|---|---|---|
| `embeddings` | `fastembed:sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Embedding model (`fastembed:` runs on CPU; `ollama:` uses Ollama) |
| `recuerdos_por_pregunta` | `6` | Memories retrieved per question |
| `minutos_de_contexto` | `45` | Minutes of recent conversation included in each prompt |
| `aprender` | `true` | Learn facts from conversations in the background |
| `pausa_para_aprender` | `8` | Seconds of quiet before learning in chat (calls wait 25 s) |
| `dias_conversaciones` | `60` | After this, conversations are summarized per day and archived |
| `dias_fotos` | `30` | After this, photos are reduced |
| `lado_foto` / `lado_foto_vieja` | `1024` / `512` | Longest side (px) for new / old photos (WebP) |
| `copias_seguridad` | `3` | Backups kept |
| `hora_mantenimiento` | `3` | Hour of the nightly maintenance |

## `[herramientas]`

| Key | Default | Meaning |
|---|---|---|
| `internet` | `true` | Enable web search and page reading |
| `google` | `true` | Enable Google tools (when an account is connected) |
| `brave_api_key` | `""` | Optional Brave Search API key (more stable search) |
| `navegacion` | `ambos` | Routes on the phone: `ambos` (Google Maps, then Waze in front), `waze` or `maps`. Saying "en Waze" or "en Google Maps" overrides it |

## `[asistente]`

Proactive alerts. All optional.

| Key | Default | Meaning |
|---|---|---|
| `vigilar_correo` | `true` | Check new mail and alert about important messages |
| `cada_minutos` | `10` | How often to check |
| `guardar_adjuntos` | `true` | Save attachments of new mail to the Drive folder *Halo Temporal* |
| `resumen_manana` | `"07:30"` | Time of the daily summary (empty string to turn it off) |
| `avisar_citas_min` | `30` | Remind you this many minutes before each calendar event (0 = off) |
| `dias_temporal` | `30` | Attachments older than this in *Halo Temporal* go to the Drive trash |
| `sugerencias` | `true` | Up to 3 suggestions in the morning summary |
| `habitos` | `true` | Learn habits every night |
| `hora_habitos` | `"03:30"` | When to learn habits (`GET /asistente/habitos` shows them, `POST` learns now) |
| `consulta` | `in:inbox newer_than:2d -category:promotions -category:social -category:forums` | Gmail search used to find new mail |
| `vigilar_whatsapp` | `true` | Alert about important unread WhatsApp chats (reads previews only) |
| `vigilar_discord` | `true` | Alert about important new Discord messages in the bot's servers |
| `horas_tranquilas` | `"22:30-07:00"` | Quiet hours: only urgent alerts; the rest wait (empty string = no quiet hours) |
| `max_avisos_hora` | `4` | At most this many alerts per hour; extra ones are delivered together later |

`POST /asistente/revisar` checks mail immediately; `POST /asistente/resumen` sends the daily summary now.

## `[whatsapp]`

| Key | Default | Meaning |
|---|---|---|
| `activo` | `false` | Start the assistant's own WhatsApp Web browser with the PC (set to `true` the first time you open `/whatsapp`) |
| `enviar` | `false` | Sending messages from the PC (not available yet) |
| `motor` | `"chrome"` | Engine of the assistant's hidden WhatsApp browser (own profile in `HaloStack\whatsapp`, separate from your own browsers): `chrome` (the installed Chrome) or `""` (Playwright Chromium) |
| `identidad` | `"opera"` | How it identifies itself to WhatsApp: `opera` (shows as "Opera (Windows)" in WhatsApp → Linked devices, easy to tell apart from your Edge or Chrome), `edge` or `chrome` |

The browser profile (your linked session) is stored in `HaloStack\whatsapp`. To unlink, remove "Halo Stack"/Chrome from WhatsApp → Linked devices on your phone.

## `[voz]`

| Key | Default | Meaning |
|---|---|---|
| `whisper` | `large-v3-turbo` | Speech-to-text model on the GPU |
| `whisper_cpu` | `small` | Fallback model on the CPU |
| `dispositivo` | `auto` | `auto`, `cuda` or `cpu` |
| `idioma` | `es` | Recognition language |
| `beam` | `1` | Beam size (1 = fastest) |
| `vad` | `false` | Extra voice-activity filter in Whisper (the phone already detects speech) |
| `voz_pc` | `true` | Natural PC voice in calls |
| `kokoro_voz` | `es-CU-BelkysNeural` | Call voice. Microsoft (online): `es-CU-BelkysNeural`, `es-CU-ManuelNeural`, `es-US-PalomaNeural`, `es-US-AlonsoNeural`, `es-MX-DaliaNeural`, `es-MX-JorgeNeural`. Kokoro (local): `ef_dora`, `em_alex`, `em_santa`. If a Microsoft voice fails twice in a row, Kokoro is used for 10 minutes |
| `velocidad` | `1.05` | Speech speed |
| `habla_proceso` | `true` on Windows | Run Kokoro in a separate process (needed for GPU speed) |

## Data folder

`%USERPROFILE%\HaloStack\`

| Path | Content |
|---|---|
| `config.toml` | Settings (contains API keys and the token: keep private) |
| `memoria.db` (+ `-wal`, `-shm`) | Memory database |
| `fotos\` | Photos (WebP) |
| `respaldos\` | Nightly backups |
| `google\` | Google OAuth client and token (private) |
| `kokoro\` | Voice model files and `kokoro.log` |
| `logs\cerebro.log` | Brain log |
| `voz.log`, `uv.log`, `actualizacion.log` | Installer/updater logs |
| `app\` | APK served to the phone |
| `web\` | Web app served at `/web` |
| `cerebro-app\` | The brain's code and Python environment |
| `claude-pro\` | Separate Claude Code configuration for the Pro subscription |


## `[discord]`

| Key | Default | Meaning |
|---|---|---|
| `token` | `""` | Token of your Discord bot. Set it from `http://127.0.0.1:8765/discord` on the PC (it is checked before saving and never sent to the app) |
