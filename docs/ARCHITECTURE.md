# Architecture

This page explains, step by step, how a question becomes an answer, and what each part of the brain does. File
names refer to `servidor/cerebro/` unless they start with `app/`.

## 1. The big picture

```mermaid
flowchart TB
    subgraph Devices
        H[Halo glasses<br/>Bluetooth LE]
        A[Android app<br/>Flutter]
        Web[Web app<br/>same Flutter code]
        R[Watch app<br/>Wear OS]
    end
    H <--> A
    R <--> A
    A <-->|WebSocket /ws + HTTP<br/>inside Tailscale| S
    Web <-->|same| S
    subgraph Brain["PC brain (FastAPI, port 8765)"]
        S[servidor.py + rutas/<br/>API, WebSocket, sync]
        AS[asistente.py + charla/<br/>context, answers, learning]
        SE[selector.py<br/>picks the model]
        PR[proveedores.py<br/>talks to every model]
        HE[herramientas.py<br/>tools: web, Google, WhatsApp, Composio]
        ME[memoria.py + conocimiento.py<br/>memory + knowledge graph]
        BI[document library<br/>words + meaning]
        VO[voz.py / habla.py<br/>speech in and out]
        PA[proactivo.py + filtro_avisos.py<br/>notices]
    end
    S --> AS
    AS --> SE --> PR
    AS --> HE
    AS --> ME
    AS --> BI
    S --> VO
    PA --> S
    PR --> LM[Local: llama.cpp Gemma 4 26B<br/>Ollama Qwen 3.5 9B fallback]
    PR --> CL[Cloud: free tiers, Claude Pro]
    HE --> NET[Internet, Google APIs, WhatsApp Web, Discord, Plaid]
```

The **web app** is the same Flutter code compiled for the browser and served at `/web`. Phone-only parts
(Bluetooth glasses, calls, the Android foreground service) are replaced by stubs at compile time.

## 2. How a text question is answered

```mermaid
sequenceDiagram
    participant U as You (app)
    participant S as servidor.py
    participant A as asistente.py
    participant M as Memory + library
    participant P as Model
    participant T as Tools
    U->>S: {"t":"pregunta", "texto": ...}
    S->>A: responder()
    A->>A: pause background work, direct commands ("recuerda", "olvida")
    A->>A: selector: kind of question and model
    A->>M: hybrid search: memory (vectors + words + graph) and documents (words + meaning)
    opt money question
        A->>A: balances of the account asked about, budget already calculated
    end
    opt needs current facts
        A->>T: web search / research first
    end
    A->>P: fixed system message (cacheable) + short recent chat + context + question
    loop up to a few rounds
        P->>T: tool call (Gmail, Drive, WhatsApp, web...)
        T-->>P: result
    end
    P-->>A: answer, streamed
    A->>A: checks: no invented names or figures, no narration, style
    A-->>U: phrases as they come
    A->>M: save the exchange, learn lasting facts later in a pause
```

Steps in detail:

1. **Routing (`selector.py`, under 1 ms, rules only).** The question is classified (chat, personal, Google, current
   events, photo, complex, short...) and a provider is chosen. Personal and small-talk questions stay local.
2. **Context (`asistente._contexto`).** Only what this question needs is sent:
   - the most relevant memories (hybrid search), marked with how sure they are (confirmed, your own words, to
     confirm, no longer valid);
   - pages of your saved documents that really match: at most 6 pieces and 14,000 characters, ranked by how rare
     and how many of the question words they contain, fused with a search by meaning (`multilingual-e5-large`), so
     a Spanish question finds an English document;
   - for money questions, only the account asked about, and the weekly free budget already calculated
     (`presupuesto.py`), so the model never does its own arithmetic.
3. **Answer.** The model streams the answer. Models with tools may call them for a few rounds. If a cloud model
   fails, the next one in line answers, from the beginning if something was already said.
4. **Checks.** A fact the answer names that is not in its sources is flagged; progress narration ("let me
   check...") is removed; general advice uses general knowledge instead of "I have nothing on record".
5. **Learning.** The exchange is saved; lasting facts are extracted later, when you are not talking.

## 3. Which model answers

```mermaid
flowchart LR
    Q[Question] --> C{Kind}
    C -- small talk, personal --> L[Local: Gemma 4 26B<br/>or Qwen 3.5 9B]
    C -- needs mail, Drive, web, hard --> F[Free cloud tier<br/>Gemini, Groq, OpenRouter, Z.ai, Cloudflare]
    C -- needs tools and quality --> CP[Claude Pro via Claude Code<br/>Haiku model]
    F -- fails or out of quota --> N[next provider]
    CP -- fails --> N
    N --> L
```

Background jobs (nightly audit, exams, consolidation, research extraction) never use your personal Claude
account: they use the local model or free tiers. See [Models & tools](MODELS.md).

## 4. Voice call

```mermaid
sequenceDiagram
    participant Ph as Phone
    participant B as Brain
    Ph->>Ph: 16 kHz mic with echo cancellation, own voice detector
    Ph->>B: audio_inicio, PCM chunks, audio_fin
    B->>B: Whisper large-v3-turbo on the GPU (names from the graph as hints)
    B->>B: answer as text, cut into short phrases
    loop each phrase
        B->>B: Microsoft neural voice (online), Kokoro as fallback
        B-->>Ph: {"t":"audio", "pcm": ...}
    end
    Ph->>B: hang up (POST /llamada/fin)
    B->>B: summary and lasting facts of the call
```

During a call the big local model is unloaded so the GPU stays free for your voice and Whisper; it comes back 10
minutes after the call.

## 5. Notices: only what matters

```mermaid
flowchart TD
    E[Every 2 h: mail, WhatsApp groups, calendar, deadlines] --> S1{System notice?}
    S1 -- yes --> X[not pushed]
    S1 -- no --> S2{Said in the last 72 h?}
    S2 -- yes --> X
    S2 -- no --> S3{Urgent?}
    S3 -- yes --> P[push to the phone]
    S3 -- no --> S4{Local model: worth it for you?}
    S4 -- yes --> P
    S4 -- no --> Z[kept for when you ask]
```

There are no scheduled summaries: Halo checks periodically and sends something only when it is new and useful.
WhatsApp group messages related to your own topics (learned from your memory) are picked out and turned
into ideas by the local model (`grupos_utiles.resumir`): what can be learned, in other words, keeping times, dates, documents and
results. A point copied from a message or with a name or number that is not in the messages is asked for again and, if it stays
wrong, dropped. A month
must also keep the year its message gave it. Messages are never delivered as they are: if the local model does not answer, it
tries again later. New messages are turned into ideas every 20 minutes when the PC is free, so "¿qué se habló en mis grupos?"
is answered with the stored summary and ideas, without another model; a question about something specific still reads the messages.

## 6. Research tool

`investigacion.py` answers questions that need several sources: plan, search (Tavily first, if configured), read
pages (direct, then Jina Reader, then the built-in browser; PDFs with pypdf), extract facts with a background
model, consolidate, and hand the result to the answering model with its sources, so it does not search again.

## 7. Memory upkeep (background, only when the PC is idle)

```mermaid
flowchart LR
    N[New facts] --> M[(memoria.db)]
    M --> AU[Audit: trace each fact to its source]
    M --> CO[Consolidate: merge repeats, never over 500 letters]
    M --> DI[Split mixed blocks into single facts, verified]
    M --> EX[Exams: facts and common sense, local judge]
    CO -->|originals| H[hidden, restorable]
    DI -->|originals| H
```

Background work pauses when free RAM is low or you are on a call. Nothing is deleted automatically; see
[Memory](MEMORY.md).

## 8. Latency (measured on an RTX 4060 Laptop)

| Step | Time |
|---|---|
| Model routing | < 1 ms |
| Memory search (hybrid) | ~0.2 s including the query vector |
| Speech to text, 11 s of audio | ~0.5 s |
| Text to speech, 2.5 s of voice | ~0.2 to 0.4 s |
| First audio of a call answer, no web search | ~1.5 s |
| Research with several sources | ~1 to 2 min |

Measure your own with `POST /interno/rapidez/medir` (also every night at 5:30; result in `rapidez_medida.json`). The first word is the first one of the answer itself, never a notice like
"Lo averiguo…". Each question also carries `consultas` (searches) and `agente` (plans, searches, repeated, failed, emails opened at once, seconds).

## 9. Design decisions

- **One SQLite file** (WAL mode) instead of a vector database: no extra service, crash-safe, easy backups; vectors
  are kept in RAM as an int8 matrix.
- **Embeddings on the CPU** so the GPU's 8 GB stay for the language model, Whisper and the voice.
- **Rule-based routing**: it costs nothing and never adds latency.
- **Learning in pauses**, cancelled by new input, so memory work never slows a conversation.
- **Tailscale** instead of an open port: free, encrypted, works on mobile data.
- **Secrets stay on the PC**: the phone keeps only the access token; Google, WhatsApp, Discord, bank and Claude
  sessions never leave the PC, not even in backups.
- **Same text for every model**: `config.CARACTER` (tone and common sense rules) goes in the fixed system message,
  so any model behaves alike, and the fixed part can be cached.

## 10. Virtual glasses (emulator)

`emulador.py` relays between the phone service *Lentes virtuales* (`app/lib/servicios/lentes_virtuales_servicio.dart`;
its screen is only a view, and the camera is native, `CamaraVirtual` in `tools/parchar_android.py`, so both survive a
locked screen under a camera and microphone foreground service) and the PC page `emulador.html`. The phone sends camera images, microphone audio and the simulated display text;
its questions go through the normal glasses path (`origen: halo`, flag `virtual`), and every answer event is also
copied to the page, plus the brain's own activity log lines. The page's buttons travel back to the phone. The app
(web and phone) shows a **Ver el emulador de los lentes** link that detects whether it talks to the server on the
same PC (opens `http://127.0.0.1:8765/emulador`) or from a distance (opens the server's address with the token). `Emulador.difundir` never waits for a page: each one has a queue
and a task, and only the newest image stays in it, sent when the page says that it drew the previous one. See the
[User guide](USER_GUIDE.md#virtual-glasses-emulator-no-hardware-needed).

### Apps and objects

`apps_lentes.py` manages the apps in `HaloStack/apps` and `apps_corredor.py` runs one of them in the official emulator, in
its own process (JSON lines over stdin and stdout). See [APPS.md](APPS.md).

**What is true and what is only an idea.** The name that the detector gives is an idea: until Claude or the user confirms it, it is "to be confirmed", it
does not train and answers say "me pareció ver". The name lives in one place, the profile (`aprender.db`); `objetos.db` keeps only where a thing was seen and
takes its name from the profile (`tomar_nombres`). `revision.py` runs every day when no camera is connected: it makes a copy, removes what nobody confirmed in
a week without a clear picture (a month if it has a large one, blurred or dark), views that look more like another profile, loose files and rooms that the user never showed. What the user named is never touched.
`videos.py` learns from recorded videos: the sharpest frame of every 0.7 s that differs from the last one, plus the timed transcript (rooms and names).
Videos never say where something is now.

`objetos.py` looks at the camera with D-FINE trained on Objects365 (ONNX, Apache 2.0, downloaded once to
`HaloStack/vision`): the extra-large model on the GPU at most every 0.4 s when 2.9 GB are free, otherwise the medium one on
the CPU every 1.5 s (if it had to load on the CPU, it moves to the GPU when there is room). An image that barely changed is not looked at again for 3 s. OWLv2 (also Apache 2.0) searches by words
for about 60 everyday things; it runs on the GPU every 0.9 s when at least 2 GB are free, otherwise on the CPU every 9 s. After a failure of the
card (`tarjeta.py`) all the ONNX models of the camera are dropped and the same image is looked at on the CPU, for 15 minutes, the time the local model keeps the card. Its
result replaces D-FINE's for keys, wallet, glasses, remote, earbuds and watch; for the rest, two boxes on the same spot keep
one name. The words added to OWLv2 are not stated below 0.6 (it called colorful key rings lighters); training mode collects
them to be confirmed. Recognition stops for 10 s after each question, so the answer has the GPU. Compare
models with `objetos_medir.py`. `ensenar_objetos.py` keeps the user's own photos and marks in `HaloStack/vision/mias`
until the daily training uses them. A thing is noted when it appears in two consecutive images; the place comes from fixed rules (the
furniture under it, what is close to it in the same image, the room learned in the tour), never from a language model. When the camera moves, the boxes OWLv2 found before are discarded and it searches again. Sightings go to `objetos.db` and a
cropped picture to `HaloStack/vistas`, apart from the memory. It pauses during calls (and frees the
GPU) or with little free RAM.

A direct question ("¿dónde están mis llaves?") is answered at once from `objetos.db`, without a model. For a loosely worded
one, `Objetos.contexto` gives the model up to 25 of the latest sightings, the closest to the words of the question first.
When the question clearly points at something seen, the web search and the agent are skipped, and the answer is not cached.

`subtitulos.py` writes on the display what is said in English. The microphone stream is cut by voice level (300 ms kept from before the voice, a
phrase ends after 0.6 s of silence or, if it reaches 9 s, at its quietest moment). The phrase in progress is transcribed again every 0.5 s with the
local Whisper; the language is detected once per phrase and other languages are skipped until the next pause. In silence it does not use the GPU.
`/interno/subtitulos/medir` measures the delay with made-up phrases at real speed.

`papeles.py` reads what the user shows. When a sheet covers at least 5% of two images in a row, it asks the phone for one photo
of about 5 megapixels (`emu_foto`; the video is 640x480), reads it on the PC with RapidOCR in the orientation that reads best, and
sends the cropped paper with that text to Claude (work account, 40 a day) for the kind, issuer, date, total and details. Every
amount is looked up in the OCR text; if it is not there it is marked as to confirm. Without Claude, the OCR result stays. The
text, not the photo, goes to `papeles.db` and to the archivist (`adjuntos/`), which files the facts in the memory and the
library. `Papeles.contexto` puts the shown paper in the question, or says that a sheet was seen but could not be read.

`casa.py` knows the parts of the house. During the tour it stores up to 90 different DINOv2 fingerprints of the whole image per
part (numbers, no pictures) in `vision/casa/casa.db`. Afterwards each image votes for the part whose three closest views are
the most similar, with a minimum similarity and a margin over the second one, and the votes of the last 6 seconds must agree.
Its exam compares each view with the others, without those taken in the same 4 seconds. With 12 scenes from public photos, views
of the other side of the same scene were placed right 99% of the time and none was placed wrong; the exam of each house is the one that counts. It also counts
the furniture and appliances seen in each part, for questions such as "what is in the kitchen". What the user says is in a part (`dichas`) and which parts are walked one after the other (`pasos`) are kept too, and crops seen
during the tour remember their part (`grupos.zona`), so they join its list once they have a verified name. `Casa.responder`
answers where a presented thing or a part is, without a model. Spoken orders go through
`Estado._orden_camara`, before any model. With the glasses on, `lo_que_dice_con_lentes` also accepts free speech, and the prompt tells the
model that the microphone is always open and that it must not invent anything about the house.

`aprender.py` is the training mode. A name from the detector is only shared by crops that look alike, and Claude checks each of
those groups once, only while the work account is in its hours (`ponerse_al_dia` asks every 20 minutes for what is waiting; a call
that fails is not counted in the daily limit and is not repeated for 10 minutes); until then the training does not use them nor delete their pictures. A group is the profile of one object. `rebuscar` sends Claude up to 3 confirmed views and up to 9 candidates (views added by similarity and
the closest crops of other groups, same name first) and joins only the ones it says are the same object; the rest are noted in `comparadas` and not
asked again. A profile is complete with 4 confirmed views whose similarity is below 0.93, or when the user says so; the training deletes only
the pictures of complete profiles and keeps their fingerprints. What the user points at (`ensenar_caja`) wins: similar views filed under another name are removed from it. It crops what the detectors propose (never people, nor what covers a face or torso) and
compares each crop with what it already knows using DINOv2 small (Apache 2.0). On 106 crops of 24 public photos, the same thing
moved, turned, darker and blurred was recognized 9 times in 10, and crops of different photos matched only for the same cup and for
keys with other keys; CLIP could not tell them apart. A crop that is blurred by movement or taken in the dark (`se_distingue`: strongest edge against the
contrast, and the brightest part) is not compared, named nor asked about; a stored one counts as a tiny picture (`lado` = 1), so it waits for a better look. `/interno/aprender/huellas` repeats the measurement:

```mermaid
flowchart LR
    I[Camera image] --> D[D-FINE + OWLv2<br/>low threshold]
    D --> C[Crops, no people]
    C -- blurred or dark --> X[Ignored until<br/>a better look]
    C --> S{Similar to<br/>something known?}
    S -- yes --> K[Uses that name]
    S -- no, detector sure --> A[Identified by the detector]
    S -- no --> G[Grouped with similar crops]
    G --> Q[Sheet of 9 crops<br/>to Claude, work account]
    Q -- sure --> A
    Q -- not sure --> U[Set aside:<br/>the user teaches it]
    U --> A
    A --> K
```

A new name works from the next image, because recognition is by similarity. What is kept for good from each example is its
fingerprint (768 numbers, 3 KB), never the camera image. New views of a known thing add only a fingerprint, up to 40 per thing;
after that, a new view replaces the most repeated one that Halo added by itself.

Once a day (`entrenar`: between 2 and 6 a.m., or when the PC is free if it was off) it trains on the PC, without any cloud
model: it adjusts how fingerprints are compared so that light, angle and background weigh less, and takes a five-part exam
with confirmed examples only. The adjustment is used only if it scores better than comparing without it. When everything was
saved, the crops of identified and dismissed things and the approved photos are deleted; an error deletes nothing. Crops that nobody identified in 30 days
are deleted too. Since the fingerprints stay, each training starts again from everything learned. This trains the comparison, not the detectors: a
thing that neither D-FINE nor OWLv2 outlines cannot be learned this way.

## 11. Halo glasses protocol

The glasses run Brilliant Labs' open-source Noa scripts unchanged (`app/assets/halo/`, Apache-2.0, see
`NOTICE.txt`). `app/lib/servicios/halo_movil.dart` talks to them like the Noa app:

- On connect it asks for the version (`0x16`); scripts are uploaded in 512-byte chunks (`subir_scripts.dart`)
  only when they differ, then Lua restarts.
- Phone to glasses: button subscribe `0x10`, microphone on/off `0x11`/`0x12`, photo `0x14`, speaker start/stop
  `0x40`/`0x41`, volume `0x80+n`, layout `0x60`, HUD text `0x71`, HUD font `0x75`.
- Glasses to phone: microphone LC3 `0x05`/`0x06`, photo `0x07`/`0x08`, button `0x0B`, battery `0x0C`,
  wake `0xFE`.
- Speaker: the PC voice (24 kHz PCM) is resampled to 16 kHz, encoded to LC3 and paced to the audio
  characteristic.
- Firmware updates use mcumgr with the bundled image (`app/assets/firmware/halo/`, 0.8.36). The scripts are those of Noa 1.0.5.
