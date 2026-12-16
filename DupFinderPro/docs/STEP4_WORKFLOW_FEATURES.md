# Step 4 — Workflow & UX Feature Enhancements Specification

**Goal:** Deliver three high-leverage workflow features that build directly on existing `v9.8.1` infrastructure (`vlm_copilot.py`, `xmp_writer.py`, `library_store.py`, and server-persisted `survey_marks`) without adding external dependencies or UI clutter.

---

## 4.1 1-Pass VLM Enrich: AI Title + Description + Tags Together

### Motivation
Currently, enriching selected photos with both captions (`dc:title`, `dc:description`) and subject keywords (`dc:subject` / `lr:hierarchicalSubject`) requires two separate dialogs (**AI Captions** + **Auto-Tag**). A single VLM vision pass already "sees" the entire image and can emit concise tags alongside the title and description at near-zero extra latency (~20 extra output tokens).

### Backend Design (`backend/vlm_copilot.py`, `web_api/server.py`, `web_api/schemas.py`)
1. **Extend `caption_photos_vlm(..., include_tags: bool = True)`:**
   - Prompt requests compact JSON:
     ```json
     {
       "title": "Evening Light by the Lake",
       "description": "Calm alpine lake reflecting warm sunset clouds.",
       "tags": ["sunset", "lake", "mountains", "reflection"]
     }
     ```
   - Sanitize `tags`: lowercase/trimmed, 2–32 chars each, strip leading `#`, max `8` tags, filter out placeholders (`"..."`, `"tag1"`).
   - Keep `num_predict` tightly bounded (`200` concise / `320` detailed) and `think: false` active.
2. **Atomic Apply Endpoint (`POST /api/xmp/enrich` or extend `POST /api/xmp/metadata`):**
   - Accept optional `tags: Optional[list[str]] = None` per item (or batch items map `items: list[XmpEnrichItem]`).
   - Wrap sidecar updates in a single composite undoable command (`WriteXmpEnrichCommand` combining `write_xmp_metadata_atomic` + `write_xmp_tags_atomic` with a single pre-write byte snapshot per `.xmp` file!) so **`Ctrl+Z` undoes Title, Description, AND Tags in one step**.
   - Mirror `xmp_title`, `xmp_description`, and `xmp_tags` immediately into `library.db` via `upsert_xmp_metadata_by_path()`.

### Frontend Design (`web_ui/vlm.js`)
- In **Local VLM Co-Pilot — AI Captions (.xmp)**:
  - Add checkbox **`Also suggest XMP Tags`** (checked by default).
  - Add a compact **Tags** column showing editable/toggleable tag chips per photo (plus `+ tag` input).
  - Clicking **`Save Checked to .xmp (Ctrl+Z Undo)`** writes Title, Description, and checked Tags in one atomic sidecar write and refreshes the Library Grid + Inspector immediately.

---

## 4.2 Persisted VLM Benchmark Results & Smart Model Recommendation

### Motivation
In `v9.8.1`, clicking **`⚡ Test`** or **`⚡ Benchmark Installed`** measures real hardware speed (`infer_sec`, `tokens_per_sec`, `load_sec`, `speed_tier`), e.g. `lfm3-vl:2b` (`0.86 s`, `30.6 tok/s`) vs. `qwen3.5:0.8b` (`3.17 s`, `14.5 tok/s`). Currently those results live in an in-memory `Map` in `vlm.js` and disappear when the app restarts.

### Design (`web_api/server.py`, `web_ui/vlm.js`)
1. **Persist in `settings.json` (`vlm_benchmarks` dict):**
   - In `POST /api/vlm/benchmark`, when `res["ok"] is True`, store under `ctx.settings["vlm_benchmarks"][eff_model.lower()]`:
     ```json
     {
       "infer_sec": 0.86,
       "load_sec": 0.03,
       "tokens_per_sec": 30.6,
       "speed_tier": "fast",
       "sample_reply": "A red house with a brown roof...",
       "tested_at": "2026-12-11T14:22:18Z"
     }
     ```
   - Include `"benchmarks": ctx.settings.get("vlm_benchmarks", {})` in `GET /api/vlm/status`.
   - Remove a model's benchmark entry automatically when `POST /api/vlm/models/delete` deletes that model.
2. **UI Polish (`web_ui/vlm.js`):**
   - Hydrate `benchmarkResults` from `statusData.benchmarks` on startup so every previously tested model card immediately displays its measured speed badge (`⚡ 0.9s · 30.6 tok/s · Fast`).
   - After **`⚡ Benchmark Installed`** finishes, if the fastest model is `≥ 1.5×` faster than the currently active model, show a non-intrusive inline banner (or toast action button): **`Use Fastest (lfm3-vl:2b · 0.9s)`** for 1-click switching.

---

## 4.3 `★ Winners` Filter Facet in Library Mode

### Motivation
Now that Knockout Survey and VLM Compare winners are persisted server-side in `library.db` (`survey_marks` table, Step 1), photographers can mark winners across multiple shoots over days — and need a 1-click way in **Library Mode** to display **only their saved `★ Winners`** (to export to a folder, build a Photobook, or send to Lightroom/darktable).

### Backend Design (`backend/library_store.py`, `web_api/server.py`)
1. **`LibraryStore.query_items(..., survey_mark: Optional[str] = None)`:**
   - Add optional filter `survey_mark` (`"winner"` or `"loser"`).
   - When `survey_mark in ("winner", "loser")`, add a fast indexed subquery clause:
     ```sql
     canonical_path IN (SELECT canonical_path FROM survey_marks WHERE mark = ?)
     ```
     *(On Windows, add an expression index `CREATE INDEX IF NOT EXISTS idx_survey_marks_mark ON survey_marks(mark, canonical_path COLLATE NOCASE)` and normalize paths via `_canonical_path()` inside `replace_survey_marks()` so joins match 100% reliably regardless of drive-letter casing.)*
2. **`LibraryStore.get_facets()`:**
   - Include `"winners_count"` and `"losers_count"` from `SELECT mark, COUNT(*) FROM survey_marks GROUP BY mark` inside `facets["culling"]`.
3. **`GET /api/library/query` (`web_api/server.py`):**
   - Accept optional query parameter `survey_mark: Optional[str] = Query(default=None)` (`"winner"` | `"loser"`).

### Frontend Design (`web_ui/library.js`)
- In the **Left Facets Sidebar** (under **Smart Culling**, shown whenever `winners_count > 0` or `this.winnerPaths.size > 0`):
  - Render a green/gold **`★ Winners (<count>)`** facet pill (`data-cull-toggle="winners"`).
- Also add a clickable **`★ <N> Winners`** chip in the Library status bar next to `Clear Survey Marks` so clicking it toggles the `survey_mark=winner` filter in 1 click, ready for **`Photobook…`**, **`Copy to Folder…`**, or **`Send to LR / DT`**.

---

## Acceptance Tests for Step 4 (`tests/test_step4_workflows.py`)

1. `test_vlm_caption_with_tags_and_single_step_undo`: Verifies 1-pass VLM JSON (`title` + `description` + `tags`) writes `.xmp` atomically, mirrors all 3 fields to `library.db`, and restores exact pre-edit bytes on a single `POST /api/actions/undo`.
2. `test_vlm_benchmark_persists_in_settings_and_clears_on_delete`: Verifies benchmark metrics survive app recreation via `settings.json` and clean up on model delete.
3. `test_library_query_winners_facet_filter`: Marks 2 winners and 1 loser via `PUT /api/survey/marks`, queries `GET /api/library/query?survey_mark=winner`, and verifies exact 2-item match + `facets.culling.winners_count == 2`.
