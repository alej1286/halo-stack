# Installation from scratch

This guide sets up the whole stack on a new PC: the **brain**, the **phone app**, remote access, the **local
models** and every optional connection. Each step says how to check that it worked. If you are moving an existing
installation to new hardware, read [Moving to new hardware](MOVING.md) instead: you install, then restore a backup.

```mermaid
flowchart TD
    A[1. Check the requirements] --> B[2. Run instalar.bat]
    B --> C{Brain answers at 127.0.0.1:8765/salud?}
    C -- no --> T[Troubleshooting]
    C -- yes --> D[3. Tailscale on PC and phone]
    D --> E[4. Install the app and scan the pairing QR]
    E --> F[5. Big local model, optional but recommended]
    F --> G[6. Free cloud models and web search keys]
    G --> H[7. Google account]
    H --> I[8. WhatsApp, Discord, bank, Composio, Claude Pro: optional]
    I --> J[9. Vault password and automatic backups]
    J --> K[10. Final check]
```

> Screen names are written as they appear in the app (in Spanish): **Ajustes** = Settings, **Memoria** = Memory.

## 1. System requirements

> **Tested on Windows only:** every test so far ran with the server on Windows 11 (RTX 4060 Laptop, 32 GB RAM).
> Other operating systems are not supported.

### PC (the brain)

| Part | Minimum (works, slower) | Recommended (tested) | Why |
|---|---|---|---|
| Operating system | Windows 10 64-bit | Windows 11 64-bit | The installer, the scheduled task and the firewall rule are for Windows |
| CPU | 4 cores | 8+ cores | Memory and document search vectors are computed on the CPU |
| RAM | 16 GB | 32 GB | The big local model keeps its "experts" in RAM; Halo pauses it below 1.5 GB free and brings it back above 8 GB free |
| GPU | None (all falls back to the CPU) | NVIDIA RTX with 8 GB VRAM (tested: RTX 4060 Laptop) with a current driver | Local model, Whisper speech recognition and the backup voice |
| Disk | 35 GB free | 60 GB free on an SSD | Gemma 4 26B ~11 GB, Ollama Qwen 3.5 models, voice and embedding models, memory, documents, daily backups |
| Power | Plugged in, always on | Same | The PC is the server; Windows is set not to sleep while plugged in |
| Network | Internet during the install | Stable broadband | Model downloads, cloud models, web search, Google |

Software the installer adds by itself: **uv** with Python 3.12, **Ollama**, **Tailscale**, optional **Claude
Code**. The big local model step adds **llama.cpp** (CUDA build). Nothing else has to be installed by hand.

### Phone, web, watch and glasses

| Device | Requirement |
|---|---|
| Phone | Android 8 or newer, with Tailscale. Tested: Samsung Galaxy S23 Ultra |
| Web app | Any current Chrome, Edge or Firefox; on another device, Tailscale |
| Smart watch (optional) | Wear OS 3 or newer (for example Galaxy Watch 4 or newer), paired to the same phone, on the same Wi-Fi as the PC to install |
| Glasses (optional) | Brilliant Labs Halo, Bluetooth LE, paired from the phone app |

### Accounts

| Account | Needed? | Cost |
|---|---|---|
| Tailscale | Yes (remote access) | Free |
| Google | For Gmail, Calendar, Drive and Gemini | Free |
| GitHub | Only to build your own APK | Free |
| Gemini, Groq, OpenRouter, Z.ai, Cloudflare, Tavily | Optional cloud models and web search | Free tiers |
| Claude Pro / Max, Composio, Plaid | Optional | Your own plans |

## 2. Install the brain

1. Download this repository (`Code > Download ZIP`) and extract it, for example to
   `Documents\HaloStack-instalador`.
2. Double-click **`instalar\instalar.bat`** and accept the administrator prompt (needed once, for the firewall and
   power settings). It runs `instalar.ps1`:

```mermaid
flowchart LR
    s1[Copy the brain to %USERPROFILE%\HaloStack\cerebro-app] --> s2[Install uv and Python 3.12 libraries]
    s2 --> s3[Install Ollama and the Qwen 3.5 4B and 9B models]
    s3 --> s4[Download memory embeddings and voice models]
    s4 --> s5[Install Tailscale]
    s5 --> s6[Firewall: port 8765 only on Tailscale]
    s6 --> s7[Power plan: no sleep while plugged in]
    s7 --> s8[Optional: Claude Code]
    s8 --> s9[Scheduled task Halo Stack: starts at logon, restarts if it stops]
    s9 --> s10[Wait for /salud]
```

3. **Check:** open <http://127.0.0.1:8765/salud> on the PC. It must answer. Logs are in
   `%USERPROFILE%\HaloStack\logs\cerebro.log`.

Where things live:

| Path | Contents |
|---|---|
| `%USERPROFILE%\HaloStack\cerebro-app` | The brain's code (replaced on every update) |
| `%USERPROFILE%\HaloStack\config.toml` | Settings and keys (never sent to the phone or GitHub) |
| `%USERPROFILE%\HaloStack\memoria.db` | The memory (SQLite) |
| `%USERPROFILE%\HaloStack\biblioteca` | Text of your saved documents and their search vectors |
| `%USERPROFILE%\HaloStack\respaldos` | Automatic daily copies of the memory |
| `%USERPROFILE%\HaloStack\logs` | Logs |

> The installer is safe to run again. It never deletes your memory.

## 3. Remote access with Tailscale

Tailscale is a free private network between your devices: the phone reaches the PC from anywhere, without opening
any port to the internet.

1. Log in to Tailscale on the PC when the installer asks.
2. On the phone, install **Tailscale** from Google Play and log in with the **same account**. Keep it on.
3. **Check:** in the phone browser, open `http://<pc-name>.<your-tailnet>.ts.net:8765/salud`.

## 4. Phone app and pairing

1. Get the APK in one of two ways:
   - From the PC: open `http://<pc-name>.<your-tailnet>.ts.net:8765/app` in the phone browser and tap
     **Download**.
   - From GitHub: the latest `HaloStack-N.apk` on the repository's **Releases** page.
2. Install it (allow your browser to install apps when Android asks). New versions install over the old one.
3. On the PC, open <http://127.0.0.1:8765/vincular>: it shows a **QR code** with the address and the access token.
4. In the app: **Ajustes > Tu PC > Escanear codigo** and scan it (**A mano** lets you type them).
5. **Check:** write "hola" in the chat. The answer comes from your PC.

```mermaid
sequenceDiagram
    participant PC as PC /vincular
    participant App as Phone app
    PC->>App: QR with address + access token
    App->>PC: WebSocket /ws with the token
    PC-->>App: ready, sync of chat and settings
```

The **web app** is the same app in a browser: on the PC open <http://127.0.0.1:8765/web>; on another device use
**Ajustes > Tu PC > Usar en la web** in the phone app (the link carries your token: don't share it). Calls,
dictation, the glasses and QR scanning are phone-only.

## 5. Big local model (recommended)

The installer leaves **Qwen 3.5 9B** (Ollama) as the local model. A smarter one, **Gemma 4 26B-A4B** (a
mixture-of-experts model, ~11 GB, run with llama.cpp), answers most questions locally and for free. Halo tests it on
your PC, finds the best split between the GPU and RAM, and keeps the 9B as fallback. In PowerShell on the PC:

```powershell
$cfg = Get-Content "$env:USERPROFILE\HaloStack\config.toml" -Raw
$tok = [regex]::Match($cfg, '(?ms)^\[servidor\].*?^token\s*=\s*"([^"]+)"').Groups[1].Value
$h = @{ Authorization = "Bearer $tok" }
# 1) download llama.cpp + the model, measure and compare (takes a while; nothing changes yet)
Invoke-RestMethod -Method Post -Headers $h "http://127.0.0.1:8765/local/moe/probar?variantes=gemma4"
# 2) watch progress until it says it finished
Invoke-RestMethod -Headers $h "http://127.0.0.1:8765/local/moe"
# 3) put it in use (Qwen 9B stays as fallback)
Invoke-RestMethod -Method Post -Headers $h "http://127.0.0.1:8765/local/moe/activar?modelo=gemma4"
```

Halo then manages it alone: it unloads it during voice calls (the GPU goes to your voice and Whisper) and when free
RAM is low, and brings it back later.

## 6. Free cloud models and web search

All optional, all free. Paste each key in the app: **Ajustes > Modelos** (or the section named).

| Service | Where to get the key | What it adds |
|---|---|---|
| Google Gemini | aistudio.google.com/apikey | Strong model for mail, Drive, photos and hard questions |
| Groq | console.groq.com > API Keys | Very fast answers |
| OpenRouter | openrouter.ai > Keys | Free `:free` models |
| Z.ai | z.ai > API keys | GLM Flash models ($0) |
| Cloudflare Workers AI | dash.cloudflare.com > AI (needs the account ID) | Daily free quota |
| Tavily | app.tavily.com | Web search, 1,000 free searches a month (**Ajustes > Búsqueda web gratis**) |

Pages the brain cannot read directly are read through Jina Reader, which needs no key. On free tiers the provider
may use what you send to improve its products. In automatic mode, personal and small-talk questions stay on the
local model.

## 7. Google account (Gmail, Calendar, Drive, Tasks, Contacts)

Done once, in **Google Cloud Console**:

1. Create a project whose ID starts with `halo-stack`.
2. Enable: Gmail, Google Calendar, Google Drive, Google Docs, Google Sheets, Google Tasks, People.
3. **Google Auth Platform > Branding:** app name, your email as support and contact. **Audience:** External; add
   your own Gmail under **Test users**.
4. **Clients > Create client > Web application** with the redirect URI
   `http://127.0.0.1:8765/google/callback`. **Download JSON**: the brain picks up `client_secret_*.json` from your
   Downloads folder by itself and moves it to `%USERPROFILE%\HaloStack\google`.
5. **Clients > Create client > Android** with package `com.alejandro.halo_stack` and the SHA-1 of your APK
   signing key (see [Development](DEVELOPMENT.md#signing-key-fingerprint)).
6. In the app: **Ajustes > Cuentas de Google**, connect with Google. When Google warns the app is not verified,
   tap **Advanced > Go to Halo Stack** (it is your own app).

On the PC alone you can use <http://127.0.0.1:8765/google> instead. Google tokens stay on the PC.

## 8. Other optional connections

| Connection | How | Notes |
|---|---|---|
| WhatsApp | The app shows *WhatsApp: el acceso caducó*; tap it and scan the QR with WhatsApp > Linked devices, or use the phone-number code | Halo reads; suggested replies are only shown to you |
| Discord | Same notice and QR, scanned with the Discord app | Read-only |
| Bank balances (Plaid) | On the PC open <http://127.0.0.1:8765/plaid> | Read-only: Halo never moves money |
| Composio | **Ajustes > Más herramientas (Composio)**, paste your personal `ck_` key from Composio > Settings > Sessions & API Key | Actions other than reading ask for your confirmation |
| Claude Pro / Max | Double-click `conectar-claude-pro.bat` in `%USERPROFILE%\HaloStack`, log in, type `/exit` | Separate config folder: does not touch other Claude Code setups |

### Smart watch (optional)

The watch app shows your WhatsApp voice notes already written out as text, so you can read them on your wrist. It
is installed from the PC over Wi-Fi, with Android's wireless debugging:

```mermaid
sequenceDiagram
    participant W as Watch
    participant App as Phone app
    participant PC as PC brain
    W->>W: Developer options > Wireless debugging > Pair new device
    W-->>App: you copy: pairing IP:port + 6-digit code, and the connect IP:port
    App->>PC: POST /reloj/instalar (the code goes straight to the PC, not saved)
    PC->>W: pairs, connects and installs HaloReloj-N.apk
    PC-->>App: installed
```

1. On the watch, turn on developer options (on a Galaxy Watch: **Settings > About watch > Software information**,
   tap **Software version** several times). Then turn on **ADB debugging** and **Wireless debugging** (same Wi-Fi
   as the PC).
2. In **Wireless debugging > Pair new device** the watch shows an IP:port and a 6-digit code.
3. In the phone app: **Ajustes > Reloj (Galaxy Watch)**, fill in the pairing IP:port, the code, and the IP:port shown on the
   previous wireless debugging screen. Tap **Instalar en el reloj** (1 to 2 minutes).
4. The watch must be paired to the same phone (Galaxy Wearable / Wear OS app): notes travel from the phone app.
5. Turn wireless debugging off when done.

## 9. Vault and backups

1. **Memoria > Bóveda**: choose a vault password and turn on the fingerprint. The password opens the vault and the
   backups on another PC or if you lose the phone. Write it down somewhere safe.
2. **Memoria > Bóveda > Copias de seguridad**: choose Google Drive and/or a folder. A backup is one encrypted `.halo` file
   with the whole system (see [Moving to new hardware](MOVING.md)).
3. Run the restore test (**Prueba de restauración**) once to check that the copy opens.

## 10. Final check

| Check | Expected |
|---|---|
| <http://127.0.0.1:8765/salud> | Answers |
| Chat "hola" from the phone | Short answer |
| A question about one of your documents | Answer with its source |
| A short voice call | You hear the PC voice |
| `logs\cerebro.log` | `[cerebro] listo`, no tracebacks |

## Updating

- **Brain:** the publishing flow installs new code on the PC by itself (see [Development](DEVELOPMENT.md)). By
  hand: replace the installer folder files and double-click **`instalar\actualizar.bat`**. It stops the brain,
  copies the code, updates the libraries, copies the new APK and web app, and restarts. The memory is untouched.
- **App:** the app sees when the PC has a newer APK and offers it. The web app reloads by itself.

## Uninstalling

1. Make a backup first (**Memoria > Bóveda > Copias de seguridad**) if you may want your memory again.
2. In Task Scheduler, delete the task **Halo Stack**.
3. Delete `%USERPROFILE%\HaloStack`. This deletes your memory.
4. Optionally uninstall Ollama, Tailscale and Claude Code from Windows Settings, and the app from the phone.
