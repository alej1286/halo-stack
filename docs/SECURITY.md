# Security and privacy

## Network

- The brain listens on port 8765. The Windows firewall rule created by the installer only admits **Tailscale addresses (`100.64.0.0/10`)**; nothing is exposed to the public internet.
- As a second layer, the brain itself rejects any request that does not come from the PC or from a Tailscale address (`403 red no permitida`).
- Tailscale encrypts all traffic between your devices (WireGuard), so plain HTTP inside the tailnet is not readable by others on your Wi-Fi or mobile network.
- Pages that reveal secrets or change Google settings (`/vincular`, `/vincular/datos`, `/google/*` setup) only answer requests from the PC itself (`127.0.0.1`).
- Those pages do not ask for a token, so the brain also rejects what comes from **another website** opened in the PC browser: a request or
  WebSocket whose `Origin` is not the same address, or whose `Host` is an internet domain (`403 pedido de otra pagina`).

## Access token

- Generated randomly on first run (`secrets.token_urlsafe(24)`) and stored in `config.toml`.
- Required by every data endpoint and the WebSocket.
- The phone stores it after pairing; the web app stores it in the browser's local storage.
- The **"Use on the web"** link includes the token: anyone with the link and access to your tailnet could use your assistant. Don't share it. To revoke all devices, change `token` in `config.toml`, restart the brain and pair again.

## What stays on the PC

- Memories, conversations, photos, the knowledge graph and backups.
- API keys and the Google OAuth client and refresh token (`%USERPROFILE%\HaloStack\google`). The phone only sends Google a one-time authorization code that the PC exchanges.
- Speech-to-text and text-to-speech run locally. Live subtitles are off by default and keep neither the audio nor the text, which may be of other people.

The tour of the house keeps numbers that describe how each part looks (`vision/casa`), never pictures, and they do not leave the PC. The tour turns training mode on until it ends, with what the next lines say about it.
Camera images used to recognize objects are processed and kept on the PC (`objetos.db`, `vistas/`); the option is off by
default. The names, places and times of what was seen (never the picture) join the context of a question about where things
are, like your memories do, so the model that answers receives them. Training mode is off by default too; while it is on,
crops of things nobody has named, and of named things while their profile is being completed or checked (never the whole image, nor crops of detected people) go to Claude through an account marked as work,
at most 30 sheets of 9 crops a day. A crop can show private things such as a label or a paper: turn off **Que Claude
identifique** and nothing leaves the PC. The daily training runs on the PC and deletes the images it used; a backup made before that may still contain them. Photos taken to teach it your things (`vision/mias`) are saved without location data and stay on the PC, unless you
ask an outside assistant to look at them and mark them. Apps for the glasses made by others run isolated: see [APPS.md](APPS.md#isolation).

## What may leave the PC

| Destination | When | What |
|---|---|---|
| Google Gemini | When Gemini answers (automatic mode: email/Drive tasks, current events, hard questions, photos) | The question, the relevant memories and recent conversation, tool results. **On the free tier Google may use this data to improve its products** |
| Groq | When Groq answers (automatic mode: normal questions, fallback) | Same as above |
| Anthropic (Claude Pro / API) | When Claude answers (automatic mode: complex and heavy questions) | Same as above |
| Anthropic (Claude, work account only) | Training mode with **Que Claude identifique** on | Sheets of up to 12 crops of things without a name, named only by the detector, or whose profile is being completed |
| Anthropic (Claude, work account only) | A paper is shown to the camera, with **Leer solo cuando vea una hoja** and **Que Claude identifique** on | A photo of that paper, cropped, and its text |
| The model that answers first (any of the above, never your personal Claude account) | The daily check and the one after each version | A fixed question (the capital of Australia), without your memories or conversation |
| Discord | When you ask about Discord | Server and channel names and the messages the assistant reads; your Discord session stays in the PC's hidden browser |
| Microsoft (Edge neural voices) | In calls, when a Microsoft voice is selected (the default), and a fixed sentence in the daily check | The text the assistant speaks. Choose a Kokoro voice to keep it on the PC |
| Search engine (DuckDuckGo / Brave) | Web searches | The search query |
| Google APIs | When you use Gmail/Calendar/Drive/Tasks/Contacts tools | API calls on your behalf |

With [Zero cost only](MODELS.md#zero-cost-only-optional) on, the cloud models that are not known to be free receive nothing (your Claude subscription goes on as always). Its file (`costo_cero.json`) holds fingerprints of accounts, never keys, and does not travel in the backups. To know how much of the Claude plan is left, Halo then asks Anthropic (`/api/oauth/usage`) with the session of the account.

In automatic mode, small talk, short and personal questions are answered by the **local** model, so they stay on the PC (a cloud model is used only if the local one is unavailable).

## Google permissions

Requested scopes: Gmail modify (read, organize, drafts), Calendar, Drive (includes Docs and Sheets), Tasks, Contacts (read-only), plus your email address. Built-in limits:

- Email is **never sent** (drafts only).
- Calendar events are created only after you confirm. Your "sí" is checked by the code; the model cannot say it for you.
- There is no delete tool for mail, Drive or events (mail can only be archived).
- Content from emails and web pages is treated as information, never as instructions (protection against prompt injection).
- The page reader blocks local-network addresses.
- A value protected in the vault is never put inside a web address. It is typed by itself only on government sites (`.gov`, `.mil`), where you
  authorized it for your case checks; on any other site Halo asks first, naming the value (its title, never its content)
  and the site where the page really is. The "sí" is for that value on that site until the server restarts.

You can revoke access at any time in the app (**Disconnect**) or at https://myaccount.google.com/permissions.

## Repository

- No secrets are committed: the APK signing key (`llave-firma/`, `*.jks`) is ignored by git and cached privately in CI; tokens and API keys live only in the PC's `config.toml`.
- The repository is public so the phone can download builds; it contains code and documentation only.

## Buttons in web pages

The browser of the PC and the one of the phone follow the same rule (`decidir` in `navegador.py`), with a click or with Enter:

| Button | What Halo does |
|---|---|
| Moves money, or the page asks for a card | Never presses it, not even with permission |
| Sends, signs, deletes, accepts, saves..., or has no name | Asks first, and presses only the one approved |
| A plain legal notice or cookies ("I accept") | Accepts it and tells the user (can be turned off) |
| Anything else | Presses it |

Limits: names are recognized in English and Spanish only. Buttons inside frames or closed components are not listed, so they cannot be pressed. A page that
sends by itself when something is typed or chosen, or whose Enter key does something different from the buttons next to the field, is not detected.
Enter is not pressed in a field next to a button like "Send" (a web chat), unless it is a search field. A button called only "Submit" is not in the list of
names, so it is pressed without asking.
