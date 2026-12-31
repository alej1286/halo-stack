# Changelog

What changed in the system, newest first. Every change adds a line here and updates the guides it affects
(see [Development > Conventions](DEVELOPMENT.md#conventions)).

## 2026-12-31

- **Full review of the code, the database and the repository:**
  - A website opened in the PC browser can no longer call the pages that work without a token or watch the virtual glasses.
  - The small databases use the same safe mode as the memory, are copied while in use without losing the last changes, and give back free space.
  - Background tasks can no longer disappear halfway, and their failures are written in the log. Download bars are no longer logged as errors.
  - Empty groups of pictures are removed and no longer created.
  - **Glasses:** scripts of Noa 1.0.5 and firmware 0.8.36. A repeated message or a failed reconnection no longer leaves the connection stuck.
  - `servidor.py` (5,051 lines) and `asistente.py` (4,479) are now small files that join the modules of `rutas/` and `charla/`.
    Same routes and same behavior: every moved function was compared with the old one.
  - **Two questions at once no longer mix.** A question asked while Halo was researching or taking its exam could use the document or the
    search of the other one.
  - **WhatsApp voice notes in groups:** the audio is taken from what is really playing. WhatsApp often downloads it before the click, and Halo
    was waiting for a new file that never came. Videos are no longer taken for voice notes, and a failure says why in the log.
  - **Graph:** a car or an insurance plan first read in a document keeps the right type, so the nightly tidy-up no longer sees its relation as
    reversed. The nightly check does not count repeated history (facts no longer valid) as an error.
  - The helper processes (documents, PC usage) close together with the brain.
  - The app uses the new `material_ui` package that replaces the Material library of Flutter.
  - The code has no warnings of its own. Tests of the server and of the glasses app (official emulator) run on every push; a warning stops the build.
- **Teach it with videos** recorded with the phone camera: it hears which room you name and what each thing is, and learns from the sharp frames.
- **What it saw can be confirmed or corrected** from the list, not only deleted. A name that nobody confirmed is shown as a question and said as "me pareció ver".
- When Claude looks at a thing and is not sure what it is, the name of the detector no longer passes as confirmed.
- **What it learned stays clean:** one place for each name, a daily check with a copy first, and nothing trains without confirmation.
- A thing no longer jumps from the table to the sofa every second.
- **Sharper pictures to learn from.** Training mode cut the things out of the 640x480 video, and half of the cuts were under 134 pixels: nobody could tell
  what they were. Now it asks the phone for a large photo (about 5 megapixels) and cuts from it, with some of the surroundings. What is still too
  small is not sent to Claude: it waits, and its picture is replaced when the camera sees it again.
- **The camera and calls keep working in the background.** Android rejected the whole background service because one of its types needs a Bluetooth
  permission that is only given when the glasses are paired. Now that type is not asked for the camera, the app has the permission from the
  installation, and if Android still says no it tries with the essential types and the log says why.
- **Organizar todo con Claude**: one button sends every pending or doubtful thing to Claude in sheets of 16; in each one it joins the pictures of the
  same object from different sides and names it. It can be scheduled outside the hours of the work account. You can also join several cards by
  hand and take a wrong picture out of a profile.
- Long requests to Claude no longer stop the video of the emulator page.

## 2026-12-30

- **The emulator opens inside the app on the phone.** In the phone browser the app went to the background, and a few seconds later the camera
  stopped sending images. The app also tells the server whether it is on screen and what failed, for the log.
- **The emulator no longer freezes the phone.** Opening its page on the same phone stopped everything, because each message waited for the
  page. Now each page has its own queue, keeps only the newest image and gets no video in the background. On a phone it does not play the microphone (echo).
- With a slow network the images no longer pile up: the page asks for the next one when it has drawn the last. While the virtual glasses are on,
  the log says every 10 seconds how many images arrived, how many were drawn and the longest stop.
- Object recognition is loaded when the server starts, instead of the first time the camera is used.
- **The tour starts by itself** when you talk with the glasses on: "en la sala", "acá está la cama", "por acá se accede al cuarto".
  What is not a question is no longer answered with something from the internet, and nothing about your house is made up.
- Teaching the same thing twice makes one profile, not two.
- **Apps de los lentes** also lists what comes with Halo: the subtitles and introducing your house, each with its switch.
- **Live subtitles**: when someone speaks English, it appears in writing on the glasses display while they speak. Local, nothing is saved.
- **Profiles**: Claude joins the views of one object from different angles under one name (**Rebuscar con Claude**, or by itself). Only
  complete profiles have their pictures deleted after the training.
- It only says a room that you introduced. Guessing it from the furniture gave answers such as "on the sofa, in the bathroom".
- Training mode no longer spends the daily Claude sheets when the work account is out of hours: it waits and catches up by itself. The
  page says what to do now: name things, train, or show something from more sides.
- **Introduce your house** walking from the front door ("te presento mi casa", "ahora pasamos a la sala", "aquí está el termostato"): it
  remembers what you say is in each part and which parts are next to each other, and answers where each thing is.
- **Tour of the house**: say "empieza el recorrido", name each part ("esto es la cocina") and show it. Halo then knows which part
  it is looking at, where your things are and what is in each part. It keeps numbers, not pictures.
- **Correct a wrong name** by touching the thing in the image or saying "esto es el termostato". Claude also checks once the
  names the detector gave by itself, which had called a lock a mirror and a thermostat a clock.
- It no longer says a thing is next to another one seen elsewhere: neighbors must be close, in the same image and seen twice.
- Each recognized thing has its own color and a number, and the labels no longer cover each other.
- Settings are ordered by importance, with stronger color for the main sections and clearly different colors between neighbors.
- **Halo reads the papers you show it**: invoices, receipts, letters and forms seen by the camera are read, not only recognized as
  an object, and it answers about them ("the total of the invoice I showed you"). What it cannot read, it says. **Foto del papel** on the emulator page also works from a phone browser.
- WhatsApp group summaries tell the ideas that are useful for you instead of pasting whole messages, and say nothing about what
  adds nothing. Your interests and projects now count as topics too.
- **Training mode**: Halo collects what the camera sees, Claude (work account, crops only) names what it is sure of, and what
  nobody recognizes is set aside in **Por identificar** so you teach it. A new name works from the next image.
- **Daily training** of the recognizer on the PC, used only if it does better in its exam. When it ends, the images it used are
  deleted; only fingerprints (3 KB each) stay, so it improves every day without piling up pictures.
- Object recognition looks for about 60 more everyday things (charger, medicine, cards, tools, baby items...) and leaves the
  doubtful ones for training mode, notes every
  movable thing it recognizes, uses a larger model when the GPU has room, skips images that did not change and gives way
  while Halo answers.
- Loosely worded questions about things ("la cosa esa de cargar el teléfono") are answered with what the camera saw.
- Object recognition finds keys: a second model that searches by words (OWLv2) looks for keys, wallet, glasses, remote,
  earbuds and watch. On 23 public photos it found the keys in 16 of 18 (1 before) and none in the 5 without keys. It also
  stops carrying over the room from a different table.
- **Teach it my things**: record or upload photos of each thing on the emulator page, mark what is in them and approve the
  marks. They stay on the PC and are deleted once the daily training has used them.
- **Apps for the glasses** ([guide](APPS.md)): install from GitHub, a file, a folder dropped on the PC or written in the app;
  see permissions before activating, run in the emulator, edit, remove, recover and export as `.haloapp`. They are plain
  Lua for the official SDK, compatible both ways, and run isolated in a separate process.
- Emulator page: vertical microphone meter with peak mark that tells voice from background sound; the video is shown
  whole; app selector, double tap and head tap buttons.
- **Object recognition** (off by default): boxes and names over the camera image, on the PC only. It remembers where your
  things were last seen, so "¿dónde están mis llaves?" is answered with place, room, what was next to it and when.
- Virtual glasses keep running with the phone screen off, on another screen or in another app (native camera plus an
  Android foreground service), recover by themselves after an interruption, and stop only with **Detener emulador**, on
  the phone or on the PC page.
- Phone connection: an attempt that times out while the PC is starting is now closed, instead of piling up several idle
  connections from the same phone.
- Emulator page: it says so when sound arrives from the phone but the camera image does not. It never shows a frozen image; if the phone sends nothing it says so, lists the steps to start, and the
  buttons explain why nothing happens.
- Settings: every accordion section has its own clear color (left stripe, icon and title) to find it faster.
- Virtual glasses: the screen asks for the camera and microphone permissions and shows a **Permisos** card with a
  **Permitir** button for each one that is missing (it opens Android settings if Android no longer asks); it starts
  by itself when you come back.
- Virtual glasses: the web version now has the **Lentes Halo** section with a **Ver el emulador de los lentes** link,
  also on the phone. It detects local (same PC) or remote (Tailscale) use and opens the right page; from a distance
  the emulator page and its socket require the token.

- Virtual glasses: the phone plays the Halo glasses (camera, microphone, button or always listening) and the server
  PC page `/emulador` shows the live camera, plays the microphone and Halo's voice, simulates the 256x256 display and
  shows what Halo understood, answers and does. Develop without the hardware. Part of the same app, shown only while
  no real glasses are paired; the PC page can mute the phone microphone.

- Guide rewritten with diagrams: installation from scratch with system requirements, moving to a new PC, phone,
  glasses or watch, architecture, memory rules and lifecycle, models and publishing. Front page shows the minimum
  hardware, the default language (Spanish, any language usable) and that all tests ran on Windows.
- Memory: nothing is deleted automatically any more. Repeated, merged and cleaned up memories are hidden
  (restorable); outdated ones are kept as history. Merges are capped at 500 letters. New verified tool splits long
  mixed memories into single facts. Backups can restore memories as hidden.
- Document library searched by meaning (multilingual e5 vectors built in the background) fused with word search;
  Spanish questions find English documents; acronyms and document names count.
- Common sense exam judged by the local model; fixes for general advice, the weekly free budget, single account
  answers and questions that can mean two different people.
- Less context per question (only document pages that match, capped), WhatsApp voice notes fix, Claude Code run
  from a fixed folder so its prompt cache can be reused, Tavily usage shown against the real monthly limit.

## 2026-12-29

- Free web reading (Jina Reader) and web search (Tavily), focused research tool, Composio (personal key),
  notifications sent only when new and useful (no scheduled summaries), load progress estimates.
