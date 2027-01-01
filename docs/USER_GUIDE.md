# User guide

The app has three tabs: **Chat**, **Memory** and **Settings**. The web app shows the same screens, without the phone-only features.

## Chat

- Type a question and tap **Send**, or tap the **microphone** to dictate (phone only).
- Tap the **camera** to attach a photo (on the web: pick an image file). The assistant sees it and answers about it.
- The top bar shows the PC connection, the glasses status and the **model selector**:
  - **Automatic** (recommended): the PC picks the best model for each question. See [Models](MODELS.md#automatic-mode).
  - Or choose a specific model for every question.
- While an answer is streaming you can tap **Stop**.
- History loads from the PC, so the same conversation appears on every device. Questions asked on another device appear automatically.

Each answer is labelled with the model that produced it.

### Documents

- **Attach** (paperclip button): PDF, Word (.docx), Excel (.xlsx), text/CSV or a photo, up to 10 MB. The assistant explains what it is, the important dates, amounts and deadlines, and what you need to do. Scanned PDFs are read as images. Uploaded files are kept on the PC in `HaloStack\adjuntos`.
- **Create**: ask for it, e.g. "hazme un PDF con…" or "pásalo a Word". The assistant writes the document and the chat shows a button to open it. Files are saved on the PC in `HaloStack\documentos` (with a `.md` copy of the text).

### Voice commands (in chat or in a call)

| Say or type | Effect |
|---|---|
| `recuerda que …` / `apunta …` / `anota …` / `guarda …` / `memoriza …` | Saves that fact to memory immediately |
| `olvida …` / `borra …` / `elimina …` | Deletes the matching memory |

## Voice call (phone only)

Tap the green **phone** icon in Chat. It is a hands-free conversation in Latin-American Spanish:

- Just talk. When you pause, the assistant answers with a natural Latin American voice (pick it in the call options; Cuban, US Latino and Mexican voices, plus local Kokoro voices). If you continue your sentence while it is thinking, it waits and merges what you said.
- **Earpiece mode:** hold the phone to your ear and the voice switches to the earpiece (only you hear it) and the screen turns off; move it away and it returns to the loudspeaker. The screen shows "Auricular: solo tu escuchas".
- **Interrupt:** tap the screen while it is talking. With *Interrupt by voice* on, you can interrupt just by speaking.
- **Screen off or another app:** the call keeps going if you lock the phone or open Waze; a "Llamada con Halo" notification stays while it lasts.
- **A real phone call comes in:** Halo stops talking and listening, and continues when that call ends.
- **The network changes while you talk:** what you had just said is sent again when the connection returns; you do not have to repeat it.
- **Hang up** with the red button, or say goodbye. When you hang up, the PC writes a short summary of the call and saves any new facts about you.
- **Options** (gear icon): pause length before it answers (0.6–3 s), interrupt by voice, PC voice on/off, voice (Dora, Alex, Santa), and model.
- If the PC is unreachable, the phone's own text-to-speech is used as a fallback.

The memory also learns *during* the call, in long silences, so nothing is lost if the call drops.

## Memory

- **List and search** everything the assistant knows about you. Search uses meaning, exact words and the relationship graph together.
- **Pin** a memory to make it permanent: pinned memories are never compacted and are always given to the model.
- **Edit** or **delete** any memory. Changes sync to every device instantly.
- **Maps:** two visual views of the memory:
  - **Graph:** people, places and things and how they are related ("Ana — wife of — You").
  - **Vectors:** memories placed by similarity of meaning; close dots talk about similar things.
- **Storage:** how much space the memory uses (database, photos, backups), search speed, and:
  - **Export** the whole memory as one file (memories, graph, conversations and photos).
  - **Import** a file, either *merging* with the current memory or *replacing* it.
  - **Optimize now** (runs the nightly maintenance immediately).

## Settings

The sections of **Ajustes** are accordions ordered by importance, the same on the phone and on the web:

- **Lo principal**, large and with strong color: *Lentes Halo* (cyan, aligned to the right so it stands out), *Tu PC*
  (orange), *Modelos* (purple) and *Celular* (green, phone only).
- **De uso diario**, soft color: *Voz* (red), *Cuentas de Google* (blue), *Reloj* (yellow) and *Uso de la PC* (pink).
- **Avanzado**, muted: *Más herramientas*, *Búsqueda web gratis*, *Navegador de Halo*, *Versión* and *Mantenimiento*.

Two sections next to each other never have similar colors. The search box at the top opens the matching section.

- **PC:** connection status, pairing (scan QR or by hand) and **Use on the web** (copies a private link to open this app in a browser).
- **Google accounts:** connect Gmail, Calendar, Drive, Tasks and Contacts with the Google account on your phone (**Continue with Google**). If new permissions are needed, a **Grant new permissions** button appears.
- **Halo glasses** (phone only): connect, microphone gain, keep connected with the screen off.
- **Models:** choose **Automatic** or a main model; add API keys (Gemini, OpenAI, Anthropic, Groq, OpenRouter, LM Studio); pick each provider's model from a list; test a provider.
- **Voice:** phone text-to-speech voice and speed (used when the PC voice is not available).
- **Phone (messages, calls, Waze)** (phone only): turn on Contacts, SMS, Calls, **Read and reply to messages** (Android notification access for "Halo Stack") and **Open apps from Halo** (display over other apps). Then you can say "mándale un WhatsApp a Ana que voy en camino", "mándale un SMS a…", "llama a…", "llévame a 123 Main St" (opens Google Maps and Waze; say "en Waze" for only one) or "¿qué me escribió Carlos?". Halo always asks before sending or calling; you answer "sí". Replies to a chat that just wrote to you go out directly (like replying from a smartwatch); a new WhatsApp chat opens with the message ready and you tap send. If Android greys out notification access ("restricted setting"), open App info for Halo Stack → ⋮ → **Allow restricted settings** first.
- **Updates** (phone only): **Update automatically** (on by default) and **Update now**. Every 3 hours the PC checks GitHub for a new release and downloads the APK and the web version; connected phones then update themselves. The first update asks you to confirm (and to allow Halo Stack to install apps); after that, Android 12+ installs updates without asking. Updates never start during a call. When an update finishes, a notification lets you reopen the app.

## Halo glasses

Once paired (Settings > Halo glasses > Connect lenses), the app installs the glasses software the first
time (about a minute) and afterwards only when it changes.

| Gesture | Action |
|---|---|
| Single tap | Talk (tap again to finish). While it is speaking: stop talking |
| Long press | Photo + question about what you see; if an answer has more pages, next page |

- The answer is spoken through the glasses' speaker with the PC voice and then shown on the display
  (pages of about 8 lines). Turn off **Answers with voice on the glasses** to use only the display.
- Settings also has glasses **volume**, **text size** and **microphone gain**, and shows the battery
  (with a phone alert at 20 %) and the firmware version.
- **Firmware update:** when the app carries a newer firmware than the glasses, an **Update** button appears.
  The glasses must be charging or have at least 20 % battery; it takes a few minutes. Don't turn them off.
- The glasses software (scripts and firmware) comes from Brilliant Labs' open-source Noa app; see
  `app/assets/halo/NOTICE.txt`.

## Virtual glasses (emulator, no hardware needed)

To develop and test without the Halo glasses, the phone can play their part. It is part of the same app, not a
separate one: open **Ajustes > Lentes Halo > Lentes virtuales (emulador)** on the phone, and on the server PC open
<http://127.0.0.1:8765/emulador>. The option is shown only while no real Halo glasses have been paired with the app.

On the phone the emulator opens inside the app, so that the camera keeps sending images. Uploading files (**Subir fotos**, **Foto del papel**)
is done from the PC or a browser.

**Ver el emulador de los lentes** (in **Ajustes > Lentes Halo**, on the phone and in the web version) opens the
emulator page for you. It detects where you are using the app from and tells you before you tap:

- **Servidor local (esta PC):** the web version is open on the server PC, so it opens `http://127.0.0.1:8765/emulador`.
- **Servidor a distancia (por Tailscale):** you are on another computer or on the phone, so it opens the same page
  on the server PC's address, with your token so it lets you in.

**It keeps running until you press *Detener emulador*** (red button on the phone screen, or on the PC page). Once it is
on you can turn the phone screen off, leave that screen or use another app: camera and microphone run in an Android
foreground service, with a permanent notification. If something interrupts it (another app takes the camera, the
connection drops, the server restarts) it recovers by itself. When the page says *Celular: conectado*, press **Activar
sonido**, then **Toque: preguntar** (Space) and speak.

- It has to be turned on from the phone: Android does not let an app start the camera from the background.
- Swiping Halo Stack away from the recent apps, or restarting the phone, does turn it off.
- Camera and microphone stay on all that time, so it uses battery: keep the phone charging in long sessions. The app
  does not update itself while the emulator is on.

**Microphone meter:** the vertical bar next to the video goes up and down with what the phone hears; the white line marks
the peak. Below it says *voz* (someone is speaking), *oyendo* (background only) or *sin sonido* (nothing arrives).

**Recognize objects:** turn on **Reconocer objetos** (on the page or in **Ajustes > Lentes Halo**) to see what the model
recognizes, with boxes and percentages. The first time it downloads the recognizer. With **Recordar dónde quedan mis
cosas** it notes where it last saw keys, wallet, glasses, remote, phone and other things; then ask "¿dónde están mis
llaves?". It tells what it saw, not whose it is, and it can miss small, covered or badly lit things. Everything stays on
the PC, people are never recorded, and **Olvidar** deletes a thing. It only knows what passed in front of the camera
while this was on. Small things it is not sure about (a charger, medicine, a
lighter) are not named until training mode confirms them. You do not need the exact word: "¿y la cosa esa de cargar el teléfono?" or "¿qué había en la mesa?"
also use what it saw.

Each name has its own color, and its number in the image is the same as in the list below. A solid line is a thing it
remembers and a dashed line is furniture (**Mostrar muebles** hides it). When names do not fit without covering each other,
only the number is drawn. It says that one thing is next to another only when they are really close and both appear in two
images in a row.

**When it gets a name wrong:** touch the thing in the image (the image freezes), write what it is and press **Enseñar**. Or
point the camera at it, in the center, and say "esto es el termostato". Your word wins over the recognizer. Do it two or
three times from different sides. **Congelar imagen** stops the image so you can look at it calmly.

**Introduce your house** (**Recorrido por la casa**), so that it knows every part, what is in it and where each thing is:

1. Turn on the virtual glasses on the phone, choose the mode **Siempre escuchando** and, at the front door, say "te presento
   mi casa" (or "empieza el recorrido").
2. Walk through it naming each part: "esta es la entrada", "ahora pasamos a la sala", "aquí queda la cocina". Show each one
   slowly for about 30 seconds from several sides: walls, doors and furniture. The page counts the views (40 is good) and says when to move on.
3. Point at what you want it to remember and say it: "aquí está el termostato". It learns where it is and how it looks. If you
   name several at once ("aquí tengo la cafetera y aquí está la tostadora") it notes the place, not how they look.
4. Say "eso es todo". The list shows how often it recognizes each part, what is in it and what is next to it; repeat the parts below 80%.

You can also just talk with the virtual glasses on: "en la sala" starts the tour, "acá está la cama" is noted in that part, and "por acá se
accede al cuarto" notes that both are next to each other. If you show something before saying where you are, it asks. It answers "Te sigo" to
what is not a question; to ask during the tour, say "Halo" or ask normally. If you say nothing for 90 seconds it stops learning that part, and after 5 minutes the tour ends.

Then ask "¿dónde está el termostato?", "¿en qué parte está la cafetera?", "¿qué hay en la cocina?" or "¿dónde queda el baño?" (it answers which
parts are next to it, from the order of the tour). During the tour training mode is on, so other things it saw join their room when Claude or
you name them; afterwards it goes back to how you had it.

It needs at least two parts. You can also write the name and press **Estoy aquí: aprender**. Repeating a part adds to what it
knows; if you change the furniture, show it again. After that the place of your things comes from the tour ("en el cuarto"); before it, no room is said, only what the thing is on. You
can also ask "¿qué hay en la cocina?". When it is not sure where it is, it does not say a room. Two rooms that look alike can be
confused: show what makes them different. No pictures of the house are kept, only numbers.

**Subtitles** (**Subtítulos** under the simulated display, its switch in **Ajustes > Lentes Halo > Apps de los lentes**, or say "activa los subtítulos"): when someone nearby speaks English, what
they say appears in writing on the display while they speak, and stays a few seconds after they stop. Spanish and other languages are ignored.
Say "apaga los subtítulos" to stop. The sound is transcribed on your PC; neither the audio nor the text is saved or sent anywhere. While it is
on, Halo does not answer English speech unless it hears its name. It needs the microphone of the virtual glasses, so it does not work if you muted it on
the page. During a phone call Android silences the microphone for other apps, so calls are not subtitled yet.

**Papers you show it** (**Papeles que le muestras**): hold an invoice, receipt, letter or form in front of the camera, close,
straight and still for a couple of seconds. Halo takes one large photo, reads it and says what it understood ("Leí: factura
de ..., total ..."). Then ask "¿cuál es el total de la factura que te mostré?". An amount that the two readers did not read the
same is said as *por confirmar*. If it cannot read the paper it says so, so you can bring it closer; it never makes up what it said.
**Foto del papel** takes the photo with the phone's own camera when you open this page on the phone (on the PC, it picks a file).
**Leer lo que se ve** or "lee este papel" reads at once. **Ver lo leído** lists them, with **Borrar**. The photo is not kept, only
what it says, which also goes to your memory and document library. Reading small print needs the latest app version on
the phone; older ones only send the small video image.

**Training mode** (**Modo entrenamiento** on the page): with recognition on, turn it on and walk the camera around the house.
Halo collects the things it sees. What it already knows is not collected again, what the detector is sure of is saved by
itself, and the rest goes to Claude in sheets of 9 crops (**Que Claude identifique**; your work account, 30 sheets a day at
most). Claude also checks once what the detector was sure of, because it can be wrong with confidence (a lock named as a mirror). **Por identificar** has what is waiting, first what Claude did not know either: write what it is and press **Es
esto**, or **No importa** to stop seeing it. Nothing there is mandatory: name only what matters to you (keys, wallet); Claude looks again at the rest when the camera sees it
better. Move the camera slowly and with light: blurred or dark pictures are ignored. **Ya identificadas** shows everything it learned and who named it, with
**Corregir** and **Borrar**. A name works from then on, also to ask where the thing is. Once a
day, at night or when the PC is free, it trains with everything learned and deletes the images it used, so they do not pile up; **Entrenar ahora**
does it at once. Each thing has a **profile** with several angles under one name. When the camera sees it from another side, Claude compares that view
with the ones already confirmed and joins them if it is the same object. With 4 different angles the profile is complete: it enters the next
training and its pictures are deleted. A profile that is not complete keeps its pictures, because they are needed to
find the other angles. In **Ya identificadas**, **Rebuscar con Claude** looks for more angles of that thing right away (one sheet) and
**Con esto basta** marks it as complete, for flat things or things seen from one side only. Two things you give the same name become one profile.

**Teach it with a video.** In **Ajustes > Lentes Halo**, **Enseñarle con un video o fotos** takes videos recorded with the phone camera. Walk slowly, with
light, 2 to 5 minutes, and talk: "esta es la cocina", "esto es la cafetera", "ahora en la sala". If you did not talk, write which part of the house it is.
Record in 4K or Full HD without HDR. Keep the app open while it uploads. The PC deletes its copy when it finishes; yours stays on the phone.

**Cosas que he visto** marks what is still to be confirmed: the check says that the name is right, the pencil corrects it. **Limpiar y revisar lo
aprendido** removes what nobody confirmed and only has blurry pictures; it also checks itself every day.

The pictures come from large photos that Halo asks the phone for every few seconds, not from the video. Show things from less than about two
meters and hold still for a moment. When a picture is too small to tell what it is, it is not sent to Claude and the page says how many are waiting:
show those things again and their pictures are replaced.

**Organizar todo con Claude** does it all at once: every thing with a picture goes to Claude in sheets of 16, next to the ones that look most
like it. In each sheet Claude says which pictures are the same object seen from another side and what it is called, and Halo joins them in one
profile. Your names always win. Outside the hours of your work account it stays scheduled and starts by itself (60 sheets a day at most when
organizing). A copy of what was learned is kept before starting. To do it by hand, check **Es la misma que otra** on several cards,
write the name and press **Unir**. If a picture is not of that thing, touch it and press **Sacar fotos marcadas**.

**Qué hacer ahora** on the page tells you if there is something
to name, if it is already worth training and which things need more views. Claude only helps during the hours of your work account; what
is seen outside them waits and is asked later, even with the camera off. Below you see the date, the exam result (good: it recognizes 80% or more and confuses 5% or less) and how many images were deleted. After that a thing has no picture,
but it can still be corrected or deleted by name, so review what Claude named the same day. A crop can show a paper or a label;
turn off **Que Claude identifique** if you do not want them to leave the PC.

**Teach it my things** (bottom of the page): write what it is ("mis llaves"), press **Grabar tanda** and show it to the
phone camera from near and far, turned, on different furniture and with different light; blurred and repeated images are
skipped. **Subir fotos** takes pictures you already have. When the photos are marked, **Revisar lo marcado** shows each
one with its boxes: **Está bien**, **Está mal** or **Borrar foto**. Only approved photos are used to train, and they are
deleted afterwards together with the ones marked as wrong.

**Apps:** choose in **En los lentes** which installed app runs on the simulated display. See [APPS.md](APPS.md).

The web version only shows the page; the camera and microphone always come from the phone (**Lentes virtuales**).

**Permissions:** the first time, the screen asks for **Camera** and **Microphone**. If one is missing, a
**Permisos** card at the top shows it with a **Permitir** button. If Android no longer asks, the button opens the
Halo Stack app settings: go to **Permissions**, turn on Camera and Microphone, and come back; it starts by itself.

```mermaid
flowchart LR
    subgraph Phone["Phone: Lentes virtuales"]
        C[Camera, about 3 images/s]
        M[Microphone]
        B[Button: tap / long press<br/>or always listening]
    end
    subgraph PC["PC brain"]
        A[Same path as the real glasses<br/>origin halo]
    end
    subgraph Page["PC page /emulador"]
        V[Live camera]
        O[Hear the phone microphone]
        H[Halo display, simulated 256x256]
        T[What it understood, the answer,<br/>what Halo is doing]
        S[Halo's voice]
    end
    C --> A --> V
    M --> A --> O
    B --> A
    A --> H
    A --> T
    A --> S
    Page -- tap / long press / mode / stop --> Phone
```

| On the phone or on the PC page | Action |
|---|---|
| Tap (PC: button or space bar) | Ask by voice; tap again to finish (it also stops by itself when you go quiet) |
| Long press (PC: button or F) | Photo from the camera + question; with a long answer, next page |
| Mode **Siempre escuchando** | No button: Halo starts listening when you speak and answers when you stop |

- For Halo a virtual question is exactly like one from the real glasses, so what you see is what the glasses would
  do. The answer is shown with the same pages and text box as the real display.
- Halo's voice plays on the PC page (press **Activar sonido** once). Use headphones on the PC: if the phone is
  close to the speakers, it hears its own echo.
- **Silenciar micrófono** (on the page, or the M key; also a switch on the phone screen) stops sending what the
  phone hears to the PC. Your questions still reach Halo. The page remembers your choice.

## What the assistant can do for you

- Answer questions about you from memory ("¿cómo se llama la pediatra de mi hijo?").
- Search the internet and answer current questions **with sources**; if it cannot verify something it says "No puedo confirmar esto".
- **Gmail:** search and read mail, create drafts, archive, mark as read/unread/starred. Sending an email is prepared first and only goes out after you say "sí".
- **Email attachments:** "ábreme los adjuntos del correo de Acme" downloads them into a Google Drive folder called **Halo Temporal**, reads them and explains what they are.
- **WhatsApp on the PC (read-only):** the assistant has its own hidden browser on the PC with your WhatsApp Web linked. Link it once from the PC at `http://127.0.0.1:8765/whatsapp` (scan the QR from WhatsApp → Linked devices, or ask for an 8-character code with your number). Then ask "¿qué me escribió Ana por WhatsApp?", "¿tengo mensajes nuevos en WhatsApp?" or "¿qué dice el grupo Familia?". Sending from the PC is off for now. WhatsApp does not officially allow automation; to keep the risk low the assistant only reads, at human pace, and only when you ask.

  - **Languages:** each message is read to you in the language it was written in, and any reply goes out in that
    same language (someone who wrote in English gets an English reply).
  - **Daily group digest (with voice notes):** every morning at 7:15 (`asistente.resumen_grupos`, empty = off) the
    assistant opens the groups with unread messages, takes everything after "N unread messages", **listens to the
    voice notes** (played muted in the hidden browser, transcribed on the PC with Whisper, Spanish or English
    detected automatically) and prepares a summary in Spanish: **Para ti**, up to 5 ideas about
    your own topics (what changed, how long things take, what was asked in similar cases, useful advice) and why each one
    helps you, then anything else worth knowing, if there is any. It never pastes the messages, and small talk or unanswered questions are
    left out. If nothing is worth it, it says so in one line. New ideas about your topics during the day arrive as an alert,
    at most every 3 hours and without repeating what you were told. Ask any time with "¿qué se habló en mis grupos?" for
    the same kind of summary, or about something specific ("¿qué dijeron en los grupos sobre...?"). Note: opening a group
    marks it as read in WhatsApp, the same as if you opened it.
    When you ask about one person, it opens only the chat with that name; if several fit, it asks which one.
- **Use apps on your phone ("like Muse"):** with **Control the phone** turned on (Settings → Phone; Android Accessibility → Installed apps → Halo Stack), say for example "en mi celular abre Spotify y pon mi lista de favoritos" or "abre la app de Uber y dime cuánto cuesta ir a casa". The PC reads the phone screen and taps, types and scrolls step by step (Claude Pro decides each step). Before tapping anything sensitive — send, pay, buy, confirm, delete, call, post, install — it stops and asks; it continues only after you say "sí". Screen content from other apps is treated as information, never as instructions.
- **Habits:** every night (03:30) it learns your routines from real data: emails that arrive around the same day every month (bills, statements, payroll) and things you ask Halo repeatedly. A routine is only kept if it really repeats (at least 3 times). If a monthly email is late, you get an alert ("todavía no llega…").
- **Same personality with every model:** whichever model answers (Gemini, Groq, Claude, local), the same
  rules go with it: common sense (it notices when something doesn't add up), practical, natural and calm,
  honest when it couldn't check something, and it never sends, buys or deletes anything without your "sí".
  It talks like someone who knows you on the phone: it uses what you already told it, warns you when it
  matters, and never shows machine output. Tool failures reach the model as an internal note (it tries another
  way, or says in plain words that it couldn't check and will try later); error messages, codes and stray code
  blocks never reach you unless you asked for code.
- **Alerts with restraint:** Halo behaves like an attentive person, not a sensor. It waits while you are
  talking, stays quiet from 22:30 to 07:00 (only urgent things get through; the rest appears in the morning
  summary), sends at most 4 alerts per hour (the rest come together later), never repeats an alert and
  joins several alerts into one. It also watches **WhatsApp** (only the previews of unread chats, so
  nothing is marked as read) and **Discord** (new mentions of you in your servers) and only alerts when
  someone needs something from you, there is a deadline, a payment, an appointment or something you were
  waiting for.
  If the model could not judge something (a call, low memory, no internet), it stays pending and is
  looked at again in the next check, for up to a day.
- **Alerts (proactive):** every 10 minutes the PC checks new mail (not promotions or social). Important mail — something you were expecting, a bill, a payment, a delivery, an appointment, a deadline — becomes an alert in the chat and in the phone notification; its attachments are saved to *Halo Temporal*. About 30 minutes before each calendar event you get a reminder (with the place). Every morning (07:30 by default) you get a summary of your calendar, tasks (overdue ones marked ⚠️) and unread mail, built only from real data, plus up to 3 suggestions for the day. Alerts arrive as their own phone notification with sound. Attachments in *Halo Temporal* older than 30 days go to the Drive trash (recoverable there for 30 days).
- **Calendar:** show events; create events only **after you confirm**.
- **Drive:** search and read files; create Google Docs and Sheets, append text or rows, create folders, move files. It never deletes.
- **Tasks:** list, create and complete tasks.
- **Contacts:** look up phone numbers and emails.


## Discord (your account)

The assistant uses **your own Discord account** through Discord Web, opened in a second tab of the same hidden
browser it uses for WhatsApp (it shows up as "Opera"). It sees every server you are in, including communities
where you are not an admin.

1. On the PC, open `http://127.0.0.1:8765/discord`.
2. On your phone: **Discord > your profile > Settings > Scan QR Code**, and scan the code on that page.

The session stays saved on the PC and the tab opens by itself when the PC starts.

**Search (fast, live, no copies).** Ask things like "¿Qué fue lo último que escribió Ana en Discord?" or open
questions such as "¿El vendedor prometió algo sobre los lentes que todavía no cumple?". The assistant asks Discord for
the results the same way Discord's own page does when you use its search box: 25 messages at a time, over the whole
history, filtered by person, words, channel or date (up to 200 messages per question). Nothing is copied to the PC;
every question is searched live. The page's session header is only read in memory while the tab is open and is
never saved. If that is not available, it falls back to typing in the search box like a person (slower).

**Summaries in Spanish.** "¿De qué se está hablando en Discord?" reads #general of the Brilliant Labs server (the Halo glasses community) by default (or
the channel/server you name) and summarizes it in Spanish.

**Posting your concern in English.** "Déjales saber en Discord que me preocupa ..." drafts the message in English
for #general of Brilliant Labs (or the channel you name), reads it back to you and **only posts it after you say "sí"**. That
"yes" is checked by the code, not by the model, and expires after 3 minutes. Defaults can be changed in the config
(`discord.servidor_defecto`, `discord.canal_defecto`).

Discord's rules do not allow automating personal accounts, so there is a small risk for the account. To keep it
low, the assistant only acts when you ask, waits between pages and posts only what you approve.

## Your bank accounts (Plaid, read-only)

1. Create a Plaid account (free trial) and turn on two-factor authentication so the Production secret is shown.
2. On the PC, open http://127.0.0.1:8765/plaid, paste the Client ID and Production secret, and press "Conectar un banco".
3. Sign in to your bank inside Plaid's own window. Halo never sees your bank password.

Keys and bank access are stored only on the PC (`plaid.json`), never in the repo or the phone. Halo only reads balances and transactions; it cannot move money. Ask things like "¿cuánto gasté este mes?", "¿cuál es mi saldo?", "¿qué suscripciones pago?".

## Several files at once

In the chat, tap the paperclip and pick up to 10 files at once (PDF, Word, Excel, text, photos; 10 MB each, 30 MB total). With no question, the assistant says what each file is, pulls out the useful details (dates, deadlines, amounts, case or account numbers, people), flags what doesn't match or is due soon, relates them to each other and to what it already knows about you, and lists what you need to do, most urgent first. Photos and scans among several files are first turned into text by a model that can see images. A single photo still goes straight to the model.

Scanned PDFs and photos are read with OCR on the PC (RapidOCR, no internet or quota), every page up to 20 per file. Every file you upload is also read once in the background and its lasting details (case and receipt numbers, dates, statuses, people, addresses) are saved to memory, so the assistant knows them later without you sending them again.

Large files (up to 150 MB each, for example a FOIA with hundreds of scanned pages) are uploaded to the PC over HTTP before the question is sent. The assistant answers right away from the first pages and says the rest is being read in the background; the file cabinet then reads the whole document (up to 800 pages), saves what matters in parts, and sends you an alert with the key findings when it finishes.

## Hearing your messages

- Settings > Voice > "Leerme en voz alta lo que llega": **Avisos** reads Halo's alerts (important emails, morning summary, group summary); **Avisos y mensajes** also reads new WhatsApp and SMS messages from people (groups come in the group summary). It works with the phone locked, because the app keeps its background service running while this is on. "Solo con audífonos o Bluetooth" keeps it private.
- Every answer in the chat has a speaker button to hear it.
- Say or type "léeme el último correo de …" or "léeme los mensajes de …": you get the real text, read out in full, not a summary.

## Memory log and graph

- Every memory created, updated or deleted is logged (by database triggers, so nothing escapes) with when, from where and why. Memory > history icon shows the log; when you open the app it tells you how many were created, updated and deleted since last time.
- Every few hours (and once a day over everything) the assistant removes duplicates, merges what talks about the same thing, dates old facts and drops what has no value. The graph is rebuilt in batches with the best model: duplicate entities are merged, junk words removed, and loose entities are connected to the right person, place or case (or at least to whoever they appear with).

- The knowledge graph (people, places, cases and how they relate), the memory log and all memories live in the same database file (`memoria.db`). Export (Memory > storage icon) gives one .zip with that database, the text of your documents and your photos; import can merge it or replace everything (a copy of the current memory is saved first).
- Relations that can only have one current value (address, job, lawyer, car) keep the history: the old ones become "vivio_en", "trabajo_en", "fue_abogada_de"…, decided with what you said first.
- Once a day the assistant looks for gaps in your memory (missing dates, case statuses, contradictions), searches for them itself in your mail, Drive, calendar, WhatsApp and documents as if you had asked, saves what it finds and sends you an alert with what it found and what it could not find, so you can tell it.

## Google Keep

Google does not let apps read Keep notes of a personal account. Export them once with Google Takeout (takeout.google.com, select only Keep) and attach the .zip in the Halo chat: every note is read, its useful details go to memory and its text to the document library. Repeat when you add important notes.

## Several Claude Pro accounts

You can add a second (or third, or more) Claude Pro account. Halo uses account 1 first. When it reaches its plan limit, Halo moves on to account 2 automatically, and so on. The free models are used only after all of them.

- **Add an account:** Settings > Your Claude Pro > **Add another Claude Pro account**. A window opens on the PC. Choose "Claude account with subscription", sign in with the other account in the browser, and type `/exit` when it says "Login successful". Each account keeps its own session in its own folder (`HaloStack\claude-pro-2`, and so on).
- **Usage:** each account shows its own 5-hour and weekly bars.
- **Remove an account:** use the trash icon. Account 1 can't be removed.
- **Background work** (reading documents, ordering memory, filling gaps) uses the free models first. This saves your Claude Pro limits for your own questions.

## WhatsApp groups: checked facts

Group chats often mention news, rules, deadlines or prices. Halo picks out only those facts and ignores gossip, opinions and private plans. It checks each one on the internet, preferring official sources. Each fact is then marked **Confirmed**, **False**, **Partly true** or **I can't confirm this**, with the exact source link so you can check it yourself. A link that didn't appear in the search results is never accepted.

## Disconnected WhatsApp or Discord

If WhatsApp or Discord gets logged out of the assistant, you get an alert. To link it again, open `http://127.0.0.1:8765/whatsapp` (or `/discord`) on the PC and scan the code.

## Halo checks itself

After each new version and once a day, when you are not using it, the PC tries the screens, the camera, the voice, WhatsApp and a question. You only hear about it if something does
not work. It does not check the phone itself, the watch or the real glasses.

## Reliable memory

- **Every fact has a source and a confidence level.** "Confirmed" means you said it, it came from one of your documents, or it came from a direct email or chat. "To confirm" means it came from a group or the system inferred it. Answers say where a fact comes from, and anything "to confirm" is never presented as certain.
- **Your rules run before anything is saved.** The built-in rules are:
  - What someone else tells in a group is never yours.
  - No gossip.
  - No passwords, card numbers or Social Security numbers.
  - Names are kept exactly as you write them.

  Anything that breaks a rule is held back with the reason. You can rescue it if it is valid.
- **Add your own rules.** Write "regla: ..." in the chat, or use Memory > Reliability > Add. Adding a rule re-checks the whole memory against it.
- **Audit.** Once a day the system checks new facts against your rules and fixes what breaks them, and it saves a report. Memory > Reliability shows confirmed, to-confirm, corrected and held-back counts, plus the last report.
- **Corrections.** When you correct something ("corrección: ..."), the change is made before the answer, and the answer tells you exactly what changed.
- **Instant answers.** Fixed facts (your name, your child's or your spouse's name) are answered straight from memory, without a model.
