# Memory

All memory lives in `%USERPROFILE%\HaloStack\memoria.db` (SQLite, WAL mode) plus the small databases of the camera, what it learned, the house and the papers (same mode, opened by `base.py`), `fotos\` (WebP) and `respaldos\` (backups).

## The rules the memory follows

These are the owner's rules, enforced in code:

1. **Nothing is deleted automatically.** Background jobs hide or retire; only you delete, by hand, in the app.
2. **Every fact keeps its source** (a message, a document page, a mail, a note), and the audit traces it.
3. **What you said yourself is never rewritten** by a background job.
4. **Your rejections are kept** (`descartadas`): a fact you discarded is not learned again.
5. **People you marked as different** are never merged in the knowledge graph.
6. **Before changing the database schema**, a `.zip` copy goes to `respaldos\`.

## The life of a memory

```mermaid
stateDiagram-v2
    [*] --> por_confirmar: learned, needs checking
    [*] --> confirmado: you said it, or a source backs it
    por_confirmar --> confirmado: audit finds the source / you confirm
    [*] --> cuarentena: a new fact the learning rules did not accept (kept apart)
    cuarentena --> confirmado: rescued when a source appears
    confirmado --> no_vigente: a newer fact replaces it (kept as history)
    confirmado --> oculto: repeated, merged or split (content lives in another memory)
    oculto --> confirmado: restored (mem.mostrar)
    no_vigente --> [*]: only you delete
    oculto --> [*]: only you delete
```

| State | Seen by searches? | Meaning |
|---|---|---|
| confirmed / your own | yes | backed by a source or said by you |
| to confirm | yes, marked | learned but not yet traced to a source |
| no longer valid (`vigente_hasta` set) | yes, as history | was true before; answers say it as the past |
| hidden (`clase = 'oculto'`) | no | its content is in another memory; restorable |
| quarantine (own table) | no | a new fact that was not accepted; rescued if a source appears |

## What is stored

| Table | Content |
|---|---|
| `recuerdos` | Facts and notes about you. Columns: text, type (`hecho` fact / `nota` note / `diario` daily summary), origin (`usuario` said by you / `auto` learned), weight (times confirmed), pinned flag, created/used timestamps, embedding model name, **int8 vector** |
| `recuerdos_fts` | FTS5 full-text index over the memories (accent-insensitive), kept in sync by triggers |
| `entidades`, `relaciones`, `menciones` | Knowledge graph: people, places, organizations, pets, events; typed relations between them ("wife_of", "works_at"…); which memory mentions which entity |
| `conversaciones` | Every question/answer with origin (phone, call, glasses, web), model used, photo, timing |
| `archivo` | Conversations older than 60 days, one compressed (zlib) row per day, after being summarized |
| `meta` | Internal settings and maintenance timestamps |

### Why it stays small

- Vectors come from `intfloat/multilingual-e5-large` (1,024 numbers) quantized to **int8** (1 KB per memory instead of 4 KB).
- No duplicates: before inserting, the memory checks exact text (ignoring accents and case) and semantic similarity (cosine ≥ 0.90). A duplicate only increases the weight of the existing memory.
- **No detail is lost:** if a new statement is a subset of an existing memory, the existing one is reinforced; if it adds detail, the existing memory is replaced by the more complete version; if it differs in a detail, both are kept.
- Old conversations are summarized per day and compressed; photos older than 30 days are reduced to 512 px.

## Retrieval (hybrid search)

For each question the brain asks memory for the best 6 memories (`recuerdos_por_pregunta`), fusing three rankings with **Reciprocal Rank Fusion** (k = 60):

1. **Meaning:** the question's embedding vs. all memory vectors (matrix product in RAM), on a calibrated scale (minimum 0.12).
2. **Exact words:** FTS5 match on the distinctive words of the question (filler words such as "del", "los", "que" are ignored) — catches names, numbers and acronyms.
3. **Graph:** entities named in the question, relation types mentioned ("esposa", "jefe"…), and entities of the top vector hits, expanded 1–2 hops. Also returns readable relations ("Ana — esposa de — Tú") for the prompt.

Typical time: ~0.2 s including the question's vector.

**Pinned memories** (your name, family, work…) are always placed in the fixed system message instead of being retrieved per question, so the model always knows them and can reuse its prompt cache (no extra latency).

## Continuous learning

The memory keeps itself up to date while you talk:

- **When:** after any exchange where you talk about yourself ("mi", "tengo", "trabajo", "quiero"…) or mention a person/place already in the graph.
- **How:** in a pause (8 s in chat, 25 s in calls), the local model reads the exchange plus the related memories (with their ids) and returns JSON:
  - `hechos`: new lasting facts, written in third person;
  - `corrige`: memories that changed (e.g. a new job) with their new text. Corrections are only accepted for memories the model was shown and on the same topic, so they cannot overwrite unrelated facts.
- **Never in your way:** any new question, or the moment you start speaking in a call, cancels the background work; it resumes later.
- **Calls:** facts are learned during the call and, on hang-up, a summary of the whole call is saved as a note.
- **Graph linking:** new memories are linked to entities and relations in the background.
- **Explicit:** "recuerda que…" saves immediately as said by you; "olvida…" deletes.

## Your documents library

Documents you save (PDFs, scans read with OCR, Word files) are stored as text in `biblioteca\*.txt.gz`. For each
question Halo picks the pages that really match:

```mermaid
flowchart LR
    Q[Question] --> W[Words: rare words weigh more,<br/>Spanish to English equivalents, acronyms,<br/>document name counts]
    Q --> V[Meaning: e5 vectors of each page piece]
    W --> F[Rank fusion, meaning x2]
    V --> F
    F --> O[At most 6 pieces, 3 per document,<br/>14,000 characters, the part that answers]
```

Long pages and documents without pages are cut into pieces of about 3,000 characters so a huge text cannot win
just by size. Page vectors are built once, in the background, only when the PC is idle
(`biblioteca\vectores.npz`); until then the search uses words only.

## Checks that keep it honest

| Job | What it does | Uses |
|---|---|---|
| Source audit (`auditar_memoria.py`) | Traces each memory to messages, notices, Keep notes, documents and mail; unbacked ones go to "to confirm", never deleted | local search, no model |
| Split (`dividir.py`) | Long mixed memories (600+ letters) become single facts; verified that no name, date or number is lost or added, else untouched | local model |
| Consolidate (`consolidar.py`) | Merges repeats; refuses merges over 500 letters; originals hidden | local model |
| Facts exam (`examen.py`) | Asks questions with known answers, only about current facts, and writes down which model answered each one | free cloud models and the local one, never your personal Claude account: it measures the backup models, not what Claude answers by day |
| Common sense exam (`sentido.py`) | Checks behavior: answers what was asked, no invention, no narration, no unrequested data, clarifies ambiguity | local model as judge |

Your own exam cases live only on the PC (`examen_sentido.json`), never in the repository.

## Maintenance (every night at 3:00)

1. Summarizes conversations older than 60 days into one note per day and archives the raw text compressed.
2. Reduces photos older than 30 days.
3. Re-embeds memories without a vector (e.g. if the embedding model was unavailable) and **merges duplicates**.
4. Removes orphan graph entities.
5. Compacts the database (incremental vacuum, FTS optimize, `PRAGMA optimize`, WAL checkpoint).
6. Writes a compact backup (`VACUUM INTO`) and a daily `.zip` copy in `respaldos\`.

It can also be run on demand from **Memory > Storage > Optimize now**. At startup the brain also re-embeds missing vectors and merges duplicates.

## Export and import

- **Export** creates one file with the database and photos.
- **Import** either **merges** (memories, conversations, daily archive and photos, without duplicates; the graph is rebuilt in the background for the imported memories) or **replaces** (an exact copy of the imported file; a copy of the current memory is saved first).
- Both use one-time links valid for 10 minutes, so the phone browser can download/upload the file directly.
