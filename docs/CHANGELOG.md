# Changelog

What changed in the system, newest first. Every change adds a line here and updates the guides it affects
(see [Development > Conventions](DEVELOPMENT.md#conventions)).

## 2027-01-02

- **The email that answers is opened at once.** When Halo looked in your email and found it, it stopped to plan again only to decide to open it. Now, if one clearly fits what was searched, it is
  opened in the same round, two at most, only to read. In a call, where there is a single round, the answer now has the whole email and not only its first words.
  - It never takes room from what already arrived: what is opened goes apart. If it is not clear which one, or you asked for a list, nothing is opened and everything goes as before.
  - Results of a search now always say which emails are promotions; those are not opened.
  - It can be turned off alone: `PUT /funciones/agente/abrir` with `{"activo": false}`.
- **Zero cost only (optional, off by default).** With it on, no request leaves for a model that is not known to be free: chat, photos, voice, background work, tests and retries go through one
  door. Free by the name of the model: allowed. By your account: you confirm it, for 30 days or until the key, account or model changes. Always paid: blocked, even if it gets balance. The
  next model answers, down to the local one, and Halo tells you why. See [Models](MODELS.md#zero-cost-only-optional).
  - A service that answers that you have to pay is blocked until you review it. A used-up free quota is not.
  - Your Claude accounts stay as the main ones: a subscription has a fixed price. They stop at their reserve, and are blocked if extra credits are on.
- **The daily token cap holds with several questions at once.** Each one only saw what was already spent, so five together could pass it. Now the estimate is set aside before sending, and stays
  counted if the answer is cut. The voice of Gemini is counted too.
- **The notice about models no longer says that "all work again"** when the ones that failed were turned off.
- **A question in the first minute after turning on the PC no longer fails.**

## 2027-01-01

- **What Halo finds first is no longer lost.** When it investigates in several sources, the model that answers gets a limited amount of text, and the cut was made from the beginning: with
  four long results, the first search (the most important one) was the one missing. Now every source keeps its share and the short ones go in whole, in the same total size.
    An opened email or document gets more than a list of results.
  - The same search is not done again, and it no longer takes the place of a new one. In the email, capitals, accents and word order do not matter; elsewhere the order can change the meaning.
  - A source that is slow, without connection or without permission is named in the answer as not reviewed, also the web. If it works at a second try, it is not. A wrong name (several chats
    called the same) is not a failure: Halo sees why and can correct it. "I could not look" is not "there is nothing".
  - It can be turned off alone, without reinstalling: `PUT /funciones/agente/evidencia` with `{"activo": false}`.
- **The speed check measures what you really wait.** It took "Lo averiguo…" as the first answer, so the slowest questions looked fast. Now only the first words of the answer that stays count:
  notices do not, and if another model starts over, the clock goes on. Numbers from before this line are not comparable for the first word; the total is.
  - It also writes down how much work an answer took: searches, plans, repeated searches and sources that failed. The log has one line for each question that Halo investigates
    (`[agente] hizo: …`), with counts only, never what was searched.
- **In the tour of the house, "El cuarto" said quietly counts.** One or two words with very little sound were dropped as noise, so Halo kept learning the bedroom as if it were the living
  room. During the tour the name of a part of the house alone is not dropped for being short; anything else that short still is.
  - What was stored under the wrong part can be moved without walking the house again: `casa-correcciones.json` in the Halo folder, read at start
    (`[{"desde", "hasta", "de", "a", "cosas"}]`, times in seconds). It moves the views, what was learned, what you said and where each thing was seen, after a copy. If one line is wrong,
    nothing is changed. Things seen several times may belong to both parts: only the ones listed in `cosas` move, and the log names the rest.
- **A question about you no longer goes to a model that cannot see your data.** With Claude out of quota, a hard question whose answer was in the memory could go to a free model that gets
  the question without your data, and it said "no tengo información". Now those models are skipped, in the first choice and in the fallback.
  - Correcting a memory and the memory audit could also reach one of those models, **with your memories as they are**, if all the others failed. The logs kept (three days) show no case
    in the nightly audits. Now they never do, even if no other model is left.
  - The same for the background work when the local model is not available, and for the screen of the phone when Halo uses it for you (Gemini without confirmed billing).
- **The nightly exam is fair, and its notice reaches you.** It counted right answers as wrong (the short name instead of the full one, a name with a hyphen, or not repeating a
  name already in the question) and asked about facts that the memory had retired. Now it does not, it writes down which model answered each question, and the notice says that
  these are the free models: by day Claude answers most questions. The filter of notices also dropped this one. If the score stays low it is repeated every three days, not every night.
- **Halo checks that it really works, and tells you if something does not.** A few minutes after each new version, and once a day after 6:00, the PC uses Halo as you would: it opens
  the 29 screens of the web (the same code as the phone app), looks at a known picture with the camera models, says a sentence and listens to it, reads the WhatsApp
  list and asks an easy question. What fails is tried twice, and then you get one notice in plain words; the same failure is not repeated for three days, a different one is told at once. It waits until you are not using Halo, changes nothing,
  and never uses your personal Claude account (`chequeo.py`, `pantallas.py`).
  - What could not be checked is written as such, never as good. Not covered: the phone itself (calls, virtual glasses, background), the watch and a voice note of a real group.
  - Run against version 130, it finds the gray Watch card that took a day to be noticed.
- **The nightly check was mute.** It failed on 2026-12-30 and 2027-01-01 and the filter of notices dropped it as "technical data". Now it reaches you: at once if it is the memory file,
  privacy, a service or a question without answer; for the rest (a weak exam, a slow night), only after two nights in a row.
- **A screen that breaks stops the release.** GitHub opens every screen with made-up data before publishing (`tools/probar_pantallas.py`), and a test fails if a new screen is not in the list.
- **Settings > Watch no longer shows an endless gray box.** Flutter remembers by the same key whether a section is open and the position of each
  text field inside it: the fields of the watch card read "open: yes" as their position and broke. Now what is inside each section has its own storage
  (`seccion_ajustes.dart`). The list "Cosas que he visto" opened by itself for the same reason.
  - If any other part of a screen breaks, the app shows a short notice in that place instead of gray, and tells the PC, which writes it in the log
    (`[app] fallo una pantalla`, `POST /sistema/fallo-app`).
- **Training mode learns again, and asks far less.** It stops collecting at 300 things waiting for a name; with the real data of a house there were 306, and 267 of them had
  no picture that could be used: none at all, tiny, blurred by movement or taken in the dark. So nothing new was learned. Now:
  - Blurred and dark crops of what the camera sees are not compared, named nor stored. Something dark is no longer called "ropa negra".
  - What only has pictures like that is not asked about and does not count for the limit. With the first good picture it comes back by itself and Claude looks at it again. Blurred and
    dark ones wait 30 days and tiny ones a week, as before; **Limpiar y revisar** removes them at once, after making a copy.
  - The advice of the page no longer asks to name everything: only what matters to you.
  - Of 110 crops classified by eye, 43 of the 49 good ones pass, and 14 of the 61 bad ones. The exam changes little (77% to 79%); what improves it is joining the same
    thing saved under two names, which Claude does in the hours of the work account.
- **Voice notes in busy WhatsApp groups, again.** The log of the PC showed why they still failed: away from the view, WhatsApp keeps the row of the message in its
  place but empty inside, so Halo found the row without its play button. Now it brings the message to the center and waits up to 4 seconds for its buttons.
  A test page that behaves like that gives the same error as the real one without the fix; not tried yet with a real group.
- **The glasses and the emulator mark things again.** Opening the app starts the camera and the speech recognizer at the same time. If the PC has another
  copy of NVIDIA cuDNN in its PATH (from another program), the camera took that one, and then the speech recognizer pointed Windows to the copy of Halo in the
  middle of the loading: two versions mixed, and recognition failed or hung. Now Halo always loads its own copy first. Tried on the graphics card of
  the PC: the mixed order hung for 4 minutes; the three possible orders with the fix recognize in about 46 ms.
  - If the card fails anyway, all the models leave it at once and the same image is looked at on the processor. Before, they fell one by one and
    more than a minute went by without any box. The same when a model does not fit on the card while loading.
  - The boxes stay on the screen according to the slowest recent look: on the processor they were erased in between.
  - The log says where each model was loaded (`[objetos] listos`).

## 2026-12-31

- **Third round: seen in the log of the PC.** Every fix has a test that fails without it; none of it was tried yet with a real
  graphics card failure or a real group.
  - **The camera recovers by itself.** When the graphics card failed, the object recognizer stayed half dead and failed once a minute until a restart. Now
    the model is loaded again, on the processor for 15 minutes (slower, but it sees), and then the card is tried again. The same for the local backup
    voice, the text reader of papers and pictures, and the videos of your things, which lost the whole video. The local voice no longer loses a sentence.
  - **Voice notes in busy WhatsApp groups.** WhatsApp only draws the messages in view: with many new ones, the row of the note was gone when Halo went to
    play it. Now it scrolls back to it and only takes audio that really played after pressing that note, never a file that WhatsApp downloaded by
    itself (it could be the note of another person): if it is not sure, it says that it could not hear it. Each note keeps WhatsApp busy 30 seconds at
    most, and the log tells the causes apart, without names or phone numbers.
  - **An answer is never left half said.** If a model fails in the middle, the next one answers from the beginning and Halo says so, instead of showing a
    technical error. It also notices an answer that stops without an error. During a call the notice is spoken at once and the new answer gets its own
    22 seconds.
  - **An action is not done twice.** If a model fails after doing something (an event, a reminder), no other one repeats it: Halo says that it may already be
    done and asks you to check. After tools that only look, the next model answers as always.
  - **Security, buttons that move money:** in the browser of the phone, a button whose name was only in its label or value, or at the end of a long text,
    could be pressed without asking, and so could one pressed in the same step that opened the page. On the PC, the Enter key did the same. Now both browsers
    share one rule: every name a button has is read, Enter is judged like a click, nothing is pressed on a page that asks for a card, and a button without
    a name asks first. What is typed never lands in another field if the page changes.
  - What it cannot see is listed in [Security](SECURITY.md#buttons-in-web-pages).
  - Halo says that it pressed a button only when it did. With several buttons of the same name (one "Delete" per row) it presses the one you approved,
    and none if the page changed and it cannot tell them apart.
- **Second review: failures that only showed up at bad moments.** Every fix of the server has a test that
  fails without it. In the app only the connection and the updater have tests; the call screen and the glasses are checked by the compiler and by hand.
  - **WhatsApp and Discord come back by themselves.** If the PC started without internet, the blank page passed for a good one and WhatsApp stayed
    dead until a restart. If the hidden browser closed, the next reading waited for itself forever.
  - **It never opens the chat of someone else.** Asking for "Ana" opened "Mariana" if she was first in the list, and marked it as read. Now it looks for
    the same name, then the whole word, and if several chats fit it asks which one.
  - A question about WhatsApp gets in between two voice notes, instead of waiting for all the notes of a group. The list no longer stays filtered on
    groups when the time runs out.
  - **An important email or message is no longer lost because the model was busy.** Mail, WhatsApp, groups and Discord were marked as seen before being
    judged, so a call or low memory at that moment meant no alert, ever. Now they wait for the next check (one day at most, counted
    for each message), and one email that always makes the model fail does not hold back the others. The attachments are
    not saved twice. The same for the matters it follows from your mail, and one you close while it is thinking stays closed.
  - **Calls:** "Reviso tu WhatsApp…" and similar phrases no longer count as the answer, so the 22 second limit works again. What Halo promises to send as a
    message always arrives, also to say that it could not get it. A background task no longer takes the call out of its fast mode.
  - **Phone app, calls:** touching the screen silences Halo at once (it kept talking until the end of what had already arrived, and could hear itself). If the
    network changes just when you finish speaking, what you said is sent again by itself. If the network drops while Halo is answering, the answer
    continues where it was, by text and by voice, instead of asking you to repeat, and what is sent again is not done twice. After 45 seconds
    without network it stops waiting and says that it may already be done. With a weak signal the app waits longer for a long sentence to go up.
    A real phone call pauses Halo, which continues when it ends.
    The first call is also protected with the screen off.
  - **Phone app:** an update never closes the app during a call or with the virtual glasses on: it waits and installs later. The connection no longer stays in
    "Conectando", **Parar** always ends the question, and reading aloud continues with the phone locked after a call.
  - **Web:** an open page reloads itself when the PC installs a new version. The mark it compared was the same in every version.
  - **Glasses:** if they disconnect in the middle of a question they are prepared again when they come back, and that question no longer
    cuts off the next one.
  - The tests of the app now run in every build.
  - Closing the large local model no longer freezes the whole server for some seconds (it happened when a call started).
  - **Security:** a link prepared by another website could run code inside the Google page of the PC and take the access token. What comes in the address is
    now shown as text, and no other site can put a page of Halo inside its own.
  - **Security:** an email or a page with hidden instructions could make Halo send a value of the vault to a stranger inside a web address. Now that
    never happens, and outside government sites Halo asks before typing one, naming it; the "sí" is only for that value on that site, and if the page
    moved meanwhile it says that nothing was typed. The "sí" for a calendar event is checked by the code, and several events need only one.
  - **Restoring a backup restores everything.** The databases of the camera, the papers and the house could keep the newer data on top of the restored one.
    Now everything that is going to change is saved first (`respaldos/antes-de-restaurar-*.zip`), and an error halfway never leaves Halo without memory.
    A damaged small database no longer stops the rest from being restored.
    The backup also includes the matters it follows for you and your group topics.
  - **Memory:** repeating a fact that was marked as past makes it current again (only when you say it), and what had
    replaced it becomes past. Combining a memory file no longer revives what was hidden
    or past, and a past fact no longer appears as a contradiction, where choosing it left no current version.
  - **Money:** a monthly pay or bill that arrives some days early or late (the salary of the 1st paid on December 31) is counted in its own month, so the free
    budget is right at the end of the month and of the year. If one bank asks you to sign in again, the others are still updated, the answer says which
    data is old, and Halo tells you.
  - Halo does not open addresses of your other Tailscale devices, and a Discord request that never answers no longer blocks the rest.
  - A second disconnection of Google or WhatsApp months later is reported again.
  - Questions that Halo asks itself (looking for gaps in the memory, the automatic case check) never use the personal Claude account.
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
