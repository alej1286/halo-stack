# Memory

All memory lives in `%USERPROFILE%\HaloStack\memoria.db` (SQLite, WAL mode) plus `fotos\` (WebP) and `respaldos\` (backups).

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

- Vectors are 384 numbers quantized to **int8** (384 bytes per memory instead of 1.5 KB).
- No duplicates: before inserting, the memory checks exact text (ignoring accents and case) and semantic similarity (cosine ≥ 0.90). A duplicate only increases the weight of the existing memory.
- **No detail is lost:** if a new statement is a subset of an existing memory, the existing one is reinforced; if it adds detail, the existing memory is replaced by the more complete version; if it differs in a detail, both are kept.
- Old conversations are summarized per day and compressed; photos older than 30 days are reduced to 512 px.

## Retrieval (hybrid search)

For each question the brain asks memory for the best 6 memories (`recuerdos_por_pregunta`), fusing three rankings with **Reciprocal Rank Fusion** (k = 60):

1. **Meaning:** the question's embedding vs. all memory vectors (matrix product in RAM), similarity ≥ 0.30.
2. **Exact words:** FTS5 match on the distinctive words of the question (filler words such as "del", "los", "que" are ignored) — catches names, numbers and acronyms.
3. **Graph:** entities named in the question, relation types mentioned ("esposa", "jefe"…), and entities of the top vector hits, expanded 1–2 hops. Also returns readable relations ("Ana — esposa de — Tú") for the prompt.

Typical time: ~1–2 ms plus ~10 ms to embed the question.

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

## Maintenance (every night at 3:00)

1. Summarizes conversations older than 60 days into one note per day and archives the raw text compressed.
2. Reduces photos older than 30 days.
3. Re-embeds memories without a vector (e.g. if the embedding model was unavailable) and **merges duplicates**.
4. Removes orphan graph entities.
5. Compacts the database (incremental vacuum, FTS optimize, `PRAGMA optimize`, WAL checkpoint).
6. Writes a compact backup (`VACUUM INTO`) and keeps the last 3.

It can also be run on demand from **Memory > Storage > Optimize now**. At startup the brain also re-embeds missing vectors and merges duplicates.

## Export and import

- **Export** creates one file with the database and photos.
- **Import** either **merges** (memories, conversations, daily archive and photos, without duplicates; the graph is rebuilt in the background for the imported memories) or **replaces** (an exact copy of the imported file; a copy of the current memory is saved first).
- Both use one-time links valid for 10 minutes, so the phone browser can download/upload the file directly.
