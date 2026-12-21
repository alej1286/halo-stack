# Installation

This guide sets up the whole stack: the **PC brain**, the **Android app**, remote access with **Tailscale**, and the optional **Google**, **Gemini** and **Claude Pro** connections.

## 1. Requirements

| Part | Minimum | Recommended (tested) |
|---|---|---|
| PC | Windows 10/11 64-bit, 16 GB RAM | Windows 11, 32 GB RAM |
| GPU | Optional (everything falls back to CPU) | NVIDIA RTX with 8 GB VRAM (tested: RTX 4060 Laptop) |
| Disk | ~20 GB free (models) | SSD |
| Phone | Android 8+ | Samsung Galaxy S23 Ultra |
| Network | Internet for the first install | Always-on PC, plugged in |
| Accounts | A free Tailscale account | GitHub (to build your own APK), Google (for Gemini and Google tools) |

The PC must stay on: it is the server. The installer configures it to **not sleep while plugged in**.

## 2. Install the PC brain

1. Download this repository as a ZIP (`Code > Download ZIP`) and extract it, for example to `Documents\HaloStack-instalador`.
2. Double-click **`instalar\instalar.bat`**. It runs `instalar.ps1`, which:
   1. Copies the brain to `%USERPROFILE%\HaloStack\cerebro-app` (data lives in `%USERPROFILE%\HaloStack`).
   2. Installs **uv** and creates a Python 3.12 environment with all libraries (`uv sync`).
   3. Installs **Ollama** (via `winget`) and downloads the local models **Qwen 3.5 4B** (fast) and **Qwen 3.5 9B** (smart).
   4. Downloads the memory embedding model and the speech models (**Whisper large-v3-turbo** on the GPU, **small** as CPU fallback, **Kokoro** voice).
   5. Installs **Tailscale** (you log in once).
   6. Opens the Windows firewall for port **8765** on the Tailscale network only.
   7. Sets the power plan so the PC does not sleep while plugged in.
   8. Optionally installs **Claude Code** (to use a Claude Pro subscription).
   9. Registers the scheduled task **"Halo Stack"** so the brain starts automatically at logon and restarts if it stops.
   10. Waits until the brain answers on `http://127.0.0.1:8765/salud`.
3. When it finishes, open **http://127.0.0.1:8765/vincular** on the PC. It shows a **QR code** for pairing the phone.

> The installer is safe to run again. It never deletes your memory.

## 3. Remote access (Tailscale)

Tailscale creates a private, encrypted network between your devices, so the phone can reach the PC from anywhere without opening ports to the internet.

1. On the PC, log in to Tailscale when the installer asks.
2. On the phone, install **Tailscale** from Google Play and log in with the **same account**.
3. Keep Tailscale on in the phone (it uses very little battery).

The PC is reachable at `http://<pc-name>.<your-tailnet>.ts.net:8765`. The pairing QR already contains this address.

## 4. Install the Android app

- **From your PC:** with the phone on the same Tailscale network, open `http://<pc-name>.<your-tailnet>.ts.net:8765/app` in the phone browser and tap **Download**.
- **From GitHub Releases:** download the latest `HaloStack-N.apk` from the repository's Releases page.

Allow installing from your browser when Android asks. New versions install over the old one (same signing key), keeping your settings.

**Pair the app:** open it, go to **Settings > PC > Scan code**, and scan the QR from `http://127.0.0.1:8765/vincular`. You can also type the address and token by hand (**By hand**).

## 5. Web app (optional)

The same app runs in any modern browser, served by your PC:

- On the PC itself: open **http://127.0.0.1:8765/web**. It connects automatically.
- On another computer or tablet with Tailscale: in the phone app, tap **Settings > PC > Use on the web**. A private link is copied to the clipboard; open it in the browser. The link contains your access token: don't share it.

The web app has chat, memory, maps, storage and settings. Voice calls, dictation, the glasses and QR scanning are phone-only.

## 6. Gemini (free cloud model, recommended)

1. On the phone, open **https://aistudio.google.com/apikey** with your Google account and tap **Create API key**.
2. In the app: **Settings > Models > Google Gemini**, paste the key and save.

The key enables **Gemini 4 Hydrogen** and **Gemini 3.8 Flash**, which the automatic mode uses for email/Drive tasks, current events, photos and hard questions. Optionally, also add a free **Groq** key (console.groq.com > API Keys) in Settings > Models > Groq: it answers normal questions very fast. Note: on Google's free tier, the data you send may be used by Google to improve its products. Personal and small-talk questions stay on the local model in automatic mode.

## 7. Google account tools (Gmail, Calendar, Drive, Tasks, Contacts)

This needs a Google Cloud project with OAuth clients. You do it once.

1. In **Google Cloud Console**, create a project (e.g. `Halo Stack`).
2. Enable these APIs: Gmail, Google Calendar, Google Drive, Google Docs, Google Sheets, Google Tasks, People.
3. **Google Auth Platform > Branding:** app name `Halo Stack`, your email as support and contact. **Audience:** External. Add your own Gmail under **Test users**.
4. **Clients > Create client > Web application** named `Halo Stack PC`, with the authorized redirect URI `http://127.0.0.1:8765/google/callback`. Click **Download JSON**. The brain imports `client_secret_*.json` from your Downloads folder automatically and moves it into `%USERPROFILE%\HaloStack\google` (only files whose `project_id` starts with `halo-stack`).
5. **Clients > Create client > Android** named `Halo Stack Android`, with package `com.alejandro.halo_stack` and the **SHA-1 fingerprint** of your APK signing key (see [Development](DEVELOPMENT.md#signing-key-fingerprint)).
6. In the app: **Settings > Google accounts > Continue with Google**, pick your account, and accept. Google shows "Google hasn't verified this app": tap **Advanced > Go to Halo Stack** (it is your own app).

Alternative without the phone: open `http://127.0.0.1:8765/google` on the PC and use **Connect my Google account**.

While the project is in Google's *Testing* mode, Google may require you to reconnect periodically. Publishing to production requires completing the Branding page.

## 8. Claude Pro (optional)

If you have a Claude Pro/Max subscription, the brain can use it through **Claude Code** on the PC:

1. Double-click **`instalar\conectar-claude-pro.bat`** (copied to `%USERPROFILE%\HaloStack`). It uses a separate configuration folder, so it does not change any other Claude Code setup on the PC.
2. Choose *Claude account with subscription*, log in in the browser, then type `/exit`.

"Claude (your Pro subscription)" then appears as a model. It uses your subscription limits, for you only, from your PC.

## 9. Updating

- **Brain:** replace the files in your installer folder with the new version and double-click **`instalar\actualizar.bat`**. It stops the brain, copies the new code, updates libraries, checks the voice models (logs in `%USERPROFILE%\HaloStack\voz.log`), copies the new APK and web app, and restarts the brain. Your memory is untouched.
- **App:** the app notices when the PC has a newer APK and offers to download it. Install it over the old one.

## 10. Uninstalling

1. In Task Scheduler, delete the task **Halo Stack**.
2. Delete `%USERPROFILE%\HaloStack` (this deletes your memory: export it first from the app if you want to keep it).
3. Optionally uninstall Ollama, Tailscale and Claude Code from Windows Settings.
4. Uninstall the app from the phone.
