# Troubleshooting

## Where to look

| Log | Location |
|---|---|
| Brain | `%USERPROFILE%\HaloStack\logs\cerebro.log` |
| Voice worker (Kokoro) | `%USERPROFILE%\HaloStack\kokoro\kokoro.log` |
| Voice model setup | `%USERPROFILE%\HaloStack\voz.log`, `voz-errores.log` |
| Library install | `%USERPROFILE%\HaloStack\uv.log`, `uv-errores.log` |
| Last update | `%USERPROFILE%\HaloStack\actualizacion.log` |

Useful checks on the PC: `http://127.0.0.1:8765/salud` (is the brain up?) and, with the token, `/estado`, `/memoria/estadisticas`, `/config/voz`.

## The app says "Sin conexion"

1. Is Tailscale on in the phone, logged into the same account as the PC?
2. Is the PC on and awake? (The installer disables sleep on AC power; a laptop on battery may still sleep.)
3. Open `http://127.0.0.1:8765/salud` on the PC. If it does not answer, run `instalar\actualizar.bat`, which restarts the brain.
4. If you changed the token, pair the phone again (Settings > PC > Scan code).

## Answers are slow

- Check `/config/voz`: with a Microsoft voice, `dispositivo` says **Microsoft (internet)**. With Kokoro it should say **GPU (proceso aparte)** and synthesis times should be well below the audio length (e.g. `900 ms / 5.8 s`). If it says CPU, see `kokoro.log`.
- In `/memoria/estadisticas`, `ms_busqueda` should be a few milliseconds and `sin_vector` should be 0. If `embeddings_error` appears, the embedding model failed (it is pinned to CPU; re-run the updater).
- Questions that need the internet take longer by design (search first, then answer with sources).
- Use **Automatic** mode: small talk goes to the fast local model.

## The call cuts me off or interrupts

- Increase the **pause** in the call options (0.6–3 s).
- Turn off **Interrupt by voice** if background noise triggers it.
- In earpiece mode, keep the phone close to the ear (the proximity sensor decides earpiece vs. speaker).

## Memory search returns unrelated results

- Check that `sin_vector` is 0 in `/memoria/estadisticas`; memories without vectors are only found by exact words. They are re-embedded automatically at startup and every night, or via **Optimize now**.
- Duplicates are merged automatically at startup and every night.

## Gemini stopped answering

The free tier has daily limits. When it fails, the next model in the automatic list answers (the local model is always last). Check the key in Settings > Models > Google Gemini (**Test**).

## Google: "falta un permiso" or the button does nothing

- On the web, Google is connected from the phone (the state then syncs).
- If the app shows **Grant new permissions**, tap it: a newer version requested additional access.
- "esa API de Google no esta activada": enable the API in the Google Cloud project (see [Installation](INSTALLATION.md#7-google-account-tools-gmail-calendar-drive-tasks-contacts)).
- New Android OAuth clients can take from a few minutes to a few hours to start working.

## The web app shows "not installed"

Run `instalar\actualizar.bat` with the `web\` folder from the latest release next to `instalar\` and `servidor\`.

## Updater fails

- `uv-errores.log` shows library problems; most are temporary download failures — run it again.
- The PC must be unlocked for the updater window to run; the brain keeps working meanwhile.


## The phone chat stays "thinking" forever

Since app 24 this cannot happen silently: the app checks the connection every 10 seconds, resends a question that got no answer (up to 2 times) and, if the PC still does not answer, shows "No pude llegar a tu PC. Revisa que Tailscale este encendido en el celular." When you come back to the app it checks the connection within 3 seconds.

On the PC, `logs/cerebro.log` shows every connection (`[ws] conectado/desconectado`), every question (`[pregunta]`) and every answer (`[respuesta] proveedor tipo ms`). If a question does not appear there, it never reached the PC.


## The local model (Ollama) stopped

The brain checks Ollama every minute. If it does not answer twice in a row it starts `ollama serve` again (hidden, with the speed settings) and loads the model back into the GPU; `logs/cerebro.log` shows `[guardian] Ollama no contestaba: lo arranco de nuevo` and then `[guardian] Ollama de vuelta`. It tries at most once every 5 minutes.

## In a voice call, Halo stops hearing you after the greeting

The `record` package pauses recording by default when another sound takes audio focus, and Halo's own voice does
that when it starts speaking. The call screen now records with `audioInterruption: none` and
`audioRouteChange: follow`. It also checks the microphone every second and reopens it if no audio arrives for 2 s.
Each reopen is logged on the PC as `[llamada] {"evento": "microfono_detenido", ...}` in `logs/cerebro.log`.

## The voice sounds choppy or robotic

Answers used to be split into short pieces (even at commas), and each piece was synthesized separately, which resets
the intonation. Now only the first piece is cut early, so the voice starts fast. The rest goes out as whole
sentences, and sentences that are waiting are joined into a single synthesis of up to about 400 characters.

## Web searches return "No results found"

Search engines block for a while when they get many queries in a row. Two changes keep your own searches working:
the background check of claims made in your WhatsApp groups now runs at most every 30 minutes (3 claims at most,
none repeated in the same day), and background searches wait 10 minutes when the engines block. Your own searches
try Google and Bing if the first round fails, and repeated searches within 30 minutes come from memory.

## The app reconnects right after waking up, or a background web tab reconnects every minute

Android and browsers pause app timers while asleep or in a background tab. The connection watchdog now notices a
late tick, asks the PC again and waits 15 seconds before treating the connection as dead.


## English words sound wrong or are not understood

- Recognition: Spanish is the default, but if you clearly speak English the sentence is transcribed in English. English names inside a Spanish sentence are guided by the recognition prompt.
- Voice: the Microsoft Cuban voices read English names with Spanish sounds. The Gemini voices (picker in the call screen, entries starting with Gemini) pronounce English correctly and stream audio as it is generated. They use the free Gemini key; if the free quota runs out, that sentence falls back to the Microsoft voice for 15 minutes.
- To compare voices: `POST /voz/muestra {"voz": "...", "texto": "..."}` saves a WAV in `HaloStack/voces-muestra`; `POST /voz/transcribir {"archivo": "name.wav"}` shows what the recognizer hears.


## Local voice (no internet, no quota)

- Voices starting with "Local" run on the PC GPU through a separate service (`voz_local_servicio.py`, own uv environment, 127.0.0.1:8766, token in `HaloStack/voz-local/servicio.token`). Typical use: about 1.9 GB RAM and 2.7 GB of GPU memory; first sound about 0.8 to 1 s.
- The voices are original, designed from a text description (`HaloStack/voz-local/referencia-*.wav`, made with `POST /voz/local/probar {"fase": "disenar"}`).
- While the service loads (about 35 s) or if it fails, that sentence uses the backup voice (`voz.respaldo_local`, a Gemini voice by default) and then Microsoft, so Halo never goes silent. The service is reused across brain restarts; choosing a non-local voice shuts it down to free memory.
- Logs: `HaloStack/voz-local/servicio.log` and `servicio-uv.log`.


## "Algo de Halo no funciona"

That notice comes from the check of use. The detail is in `HaloStack\chequeo.json` and in the log (`[chequeo]`). To run it again on the PC, with the token:
`POST /interno/chequeo` (a few minutes, sends no notice); `GET /interno/chequeo` shows the last one.

- "no lo puedo comprobar" means that the check could not run (for example, no browser to open), not that the part is broken.
- It uses the voice that answers while the local voice is not loaded; the local voice and the phone are not covered.

## The camera stops recognizing things, or a voice note of a group is not heard

- **Camera:** look for `[objetos]` in `logs/cerebro.log`. After a failure of the graphics card (usually no free memory) the recognizer loads again by itself,
  on the processor for 15 minutes, so it is slower for a while. The first time it may download the processor models.
  `[objetos] listos` says whether each model is on the card or on the processor. `Failed to initialize CUDNN Frontend` means two versions of cuDNN were
  mixed: Halo loads its own first (`tarjeta.preparar`), so call it before anything new that uses the card.
- **Voice notes in groups:** `no pude escuchar una nota de voz` says why: the row was not found, it has no play button, the click did not go in, or no audio
  arrived. The note is not tried again for 6 hours, and the summary says that it could not be heard.

## A part of a screen does not show

The app puts a short notice in that place and the PC writes the reason in `logs/cerebro.log`: look for `[app] fallo una pantalla`. Before 2027-01-01 it was
a gray box and nothing was written. Anything that scrolls or has a text field inside something that opens and closes needs its own `PageStorage`, as in
`seccion_ajustes.dart`.

## WhatsApp voice notes on the phone and watch

- Personal (non-group) WhatsApp voice notes: when the notification arrives, the app reads the file WhatsApp already saved on the phone (no chat is opened, so nothing is marked as read), the PC transcribes it with Whisper and sends back a notification with the text and an "Escuchar" button. Needs "Leer y responder mensajes" and "Notas de voz de WhatsApp" (All files access) in the app settings.
- Watch app (`reloj/`, Wear OS, same application id and signing key as the phone app): when it is installed, the phone sends each transcribed voice note to the watch over a direct Bluetooth channel (Wear OS ChannelClient, only when the watch is connected by Bluetooth, nothing goes through Wi-Fi or the cloud); the watch shows it and plays it on the watch speaker (or earbuds paired to the watch). The phone notification is then not duplicated on the watch. Without the watch app, the phone notification is mirrored and "Escuchar" plays on the phone.
- Installing the watch app: app Settings > "Reloj (Galaxy Watch)". On the watch enable Developer options (Settings > About watch > Software > tap Software version 5 times), then Developer options > ADB debugging and Wireless debugging (same Wi-Fi as the PC) > Pair new device. Type the pairing IP:port, the 6-digit code and the connect IP:port in the card. The PC downloads Google's platform-tools once and installs `HaloReloj.apk`. Wi-Fi is only needed for this one-time install (Wear OS 3+ has no Bluetooth debugging); it can be turned off afterwards. If pairing fails with a protocol fault, the pairing dialog on the watch was closed or timed out: open Pair new device again and keep the screen on. Open "Halo" on the watch once and allow notifications.
- Transcriptions stay only in RAM (last 100 messages), never on disk or in memory.
