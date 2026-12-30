# Moving to new hardware

How to change the **PC**, the **phone**, the **glasses** or the **watch** without losing anything. Screen names
are written as they appear in the app (**Ajustes** = Settings, **Memoria** = Memory).

```mermaid
flowchart TD
    Q{What are you changing?}
    Q -- PC --> PC1[Backup .halo on the old PC] --> PC2[Install on the new PC] --> PC3[Restore the backup] --> PC4[Reconnect the accounts that never travel] --> PC5[Pair the phone again]
    Q -- Phone --> PH1[Install Tailscale + the app] --> PH2[Scan the pairing QR] --> PH3[Turn on the fingerprint for the vault] --> PH4[WhatsApp on the new phone: link again]
    Q -- Glasses --> G1[Turn off the old pair] --> G2[Ajustes > Lentes Halo > Conectar lentes] --> G3[Scripts and firmware update by themselves]
    Q -- Watch --> W1[Pair the watch to the phone] --> W2[Ajustes > Reloj > Instalar en el reloj]
```

## What travels in a backup and what does not

A backup is **one encrypted `.halo` file** with the whole system, made from **Memoria > Bóveda > Copias de
seguridad** (to Google Drive and/or a folder you choose). It is encrypted with AES-256-GCM using the vault's master
key; it opens with your **vault password** or with your **phone fingerprint**.

| Travels in the `.halo` | Never travels (stays on the old PC; you reconnect it) |
|---|---|
| The whole database: memory, knowledge graph, conversations, vault | Google sign-ins |
| Attachments, documents, document library, photos, audits, glasses apps, things seen, papers shown to the camera, photos to teach it, what training mode learned and the parts of the house | WhatsApp and Discord sessions |
| Settings and what Halo learned (habits, notices, triage) | Bank access (Plaid) |
| | Claude sign-ins (Claude Pro) |
| | Downloaded models (they are downloaded again) |

Keys pasted in **Ajustes** (Gemini, Groq, Tavily...) travel inside the settings, except the Discord token and the
Composio key, which are entered again.

## Change of PC

```mermaid
sequenceDiagram
    participant Old as Old PC
    participant Cloud as Drive or your folder
    participant New as New PC
    participant App as Phone app
    Old->>Cloud: Copias de seguridad > make a copy now (.halo, encrypted)
    New->>New: instalar.bat (see Installation)
    New->>Cloud: Copias de seguridad > restore (vault password or fingerprint)
    Cloud-->>New: memory, documents, settings
    App->>New: scan the new pairing QR
    New->>New: reconnect Google, WhatsApp, Discord, bank, Claude Pro
```

1. **On the old PC**, make a fresh copy: **Memoria > Bóveda > Copias de seguridad**, make one now, and run the
   restore test (**Prueba de restauración**). Keep the old PC as it is until the new one works.
2. **On the new PC**, follow [Installation](INSTALLATION.md) steps 1 to 4 (requirements, `instalar.bat`,
   Tailscale, app pairing). The new PC has a new Tailscale name, so the phone needs the new QR from
   `http://127.0.0.1:8765/vincular`.
3. **Restore:** in the app, **Memoria > Bóveda > Copias de seguridad**, pick the copy and tap **Restaurar**. If the
   vault says it is locked because the database comes from another PC, open it with your fingerprint or your
   password. Halo saves a copy of whatever was there before restoring.
4. **Big local model:** run [Installation step 5](INSTALLATION.md#5-big-local-model-recommended) again. It is
   downloaded and measured for the new PC's GPU and RAM.
5. **Reconnect** what never travels: Google (**Ajustes > Cuentas de Google**), WhatsApp and Discord (tap the
   *el acceso caducó* notice and scan the QR), the bank (`http://127.0.0.1:8765/plaid`), Claude Pro
   (`conectar-claude-pro.bat`), the Discord token and the Composio key.
6. **Check:** ask something only your memory knows, and something from one of your documents. The document search
   vectors are rebuilt in the background when the PC is idle (about 1.5 s per page on the CPU).
7. When everything works, turn off the old PC's scheduled task **Halo Stack**, and only then wipe it.

> Without a `.halo` copy you can still move by hand: stop the brain, copy the whole `%USERPROFILE%\HaloStack` folder
> to the same place on the new PC, then run `instalar.bat` there. Sign-ins may still need reconnecting.

## Change of phone

1. On the new phone install **Tailscale** (same account) and the **app** ([Installation step 4](INSTALLATION.md#4-phone-app-and-pairing)).
2. Pair it: **Ajustes > Tu PC > Escanear codigo** with the QR from `http://127.0.0.1:8765/vincular`.
3. Turn on the fingerprint for the vault on the new phone (**Memoria > Bóveda**). The old phone kept its key in its
   own secure chip; it does not move. Your **vault password** is what lets the new phone take over.
4. **WhatsApp:** if you move WhatsApp to the new phone, its linked devices are reset. When the app shows
   *WhatsApp: el acceso caducó*, tap it and link again (QR or phone-number code).
5. Watch: pair it to the new phone, and reinstall the watch app if needed (see below).
6. On the old phone, uninstall the app. If the phone was lost, change the access token so the old app can no
   longer connect (see [Security](SECURITY.md)).

## Change of glasses (Halo)

```mermaid
sequenceDiagram
    participant App as Phone app
    participant H as New Halo glasses
    App->>H: Bluetooth scan (12 s) and connect
    App->>H: ask for the version
    H-->>App: firmware, app and script versions
    App->>H: upload the Lua scripts if they differ (512-byte chunks), restart Lua
    App->>H: offer a firmware update if the bundled one is newer
```

1. Turn the old glasses **off** (the app connects to the first Halo it finds).
2. Turn the new ones on. The first time, hold the button about 5 seconds.
3. In the app: **Ajustes > Lentes Halo > Conectar lentes**. The app remembers the new pair.
4. The app uploads its scripts when they differ and offers **Actualizar** if the bundled firmware is newer. Do not
   turn the glasses off or close the app during a firmware update.
5. Set the voice, volume and text size in the same section.

Nothing is stored on the glasses: memory and settings stay on the PC, so changing glasses loses nothing.

## Change of watch

1. Pair the new watch to your phone with the Galaxy Wearable (or Wear OS) app.
2. Install the Halo watch app from the PC over Wi-Fi: [Installation > Smart watch](INSTALLATION.md#smart-watch-optional).
3. Your WhatsApp voice notes, written out as text, show up again on the watch. Nothing is lost: the notes come
   from the PC.
