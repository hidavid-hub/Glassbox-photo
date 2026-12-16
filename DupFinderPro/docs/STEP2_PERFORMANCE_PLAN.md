# Step 2 — Performance Optimization Specification

**Goal:** Eliminate every `[API SLOW]` warning observed in the `v9.8.x` diagnostics log without increasing idle RAM usage or violating the Zero-Preview-Bloat rule.

## Measured Bottlenecks from Production Logs

| Endpoint | Observed Latency | Root Cause Verified in Code | Target Latency |
| :--- | :--- | :--- | :--- |
| `GET /api/survey/tile` | **3,075 – 3,445 ms** (9–12 concurrent requests) | Full 24–60 MP JPEG decode (no `img.draft()`), redundant 72 MB `img.copy()`, heavy `LANCZOS` on full sensor dimensions, and 12-way GIL contention in FastAPI sync threadpool. | **< 250 ms** cold (JPEG/RAW), **< 10 ms** cached |
| `GET /api/models/catalog`<br>`GET /api/models`<br>`GET /api/diagnostics` | **2,267 – 5,438 ms** | `get_ocr_backend_info()` and `get_ai_engine_info()` re-probe Windows OCR / Python specs / ONNX providers uncached on every modal open. | **< 25 ms** (cached TTL), **< 400 ms** cold |
| `GET /api/vlm/status` | **2,535 – 2,712 ms** | Synchronous loopback HTTP probe (`127.0.0.1:11434/api/tags`) + `shutil.which("ollama")` executed uncached on every UI status check. | **< 20 ms** (8 s TTL cache), **< 500 ms** forced refresh |
| `GET /api/jobs/status` | **3,164 ms** spike | Declared as sync `def`, forcing it to queue behind 12 image-decoding worker threads in AnyIO's threadpool. | **< 5 ms** (`async def` on event loop) |
| `POST /api/photobook/sequence` | **8,042 – 11,735 ms** | `extract_color_palette()` decodes full-res images **serially** in 1 thread without `img.draft()` before resizing to `64×64`. | **< 1.2 s** cold (30 photos), **< 80 ms** warm |

---

## 2.1 Fast Survey Tile Pipeline (`GET /api/survey/tile`)

### Files Affected
- `DupFinderPro/web_api/server.py` (`get_survey_tile`, lines `6981–7058`)
- `DupFinderPro/utils/image_io.py` (optional helper `open_image_for_thumb(path, target_edge)`)

### Exact Changes
1. **JPEG DCT `draft()` Acceleration (Uncropped Tiles):**
   - When `crop_tuple is None` and the file is a standard JPEG (`raw_img.format == "JPEG"`), read EXIF orientation (`exif.get(274, 1)`) **before** decoding pixels, then call:
     ```python
     raw_img.draft("RGB", (eff_size * 2, eff_size * 2))
     ```
   - Pillow instructs `libjpeg-turbo` to decode directly at `1/2`, `1/4`, or `1/8` DCT scale (`750×500` instead of `6000×4000`), cutting decode time and peak RAM per tile by **8–15×**.
   - **Important:** Do **not** use `draft()` when `crop_tuple is not None` (1:1 Eye-Jump needs full-resolution eye detail!). Even then, crop **first** on `raw_img` (transforming normalized crop coordinates for EXIF orientation or transposing lazily) so you never allocate a full-frame `img.copy()` RGB copy!
2. **Eliminate Unnecessary Full-Frame `img.copy()`:**
   - Replace `img_rgb = img.copy() if img.mode == "RGB" else img.convert("RGB")` with direct crop-then-convert, or `img.thumbnail((eff_size, eff_size), Image.Resampling.BICUBIC)` in place on the `open_image_safe` image handle.
3. **Two-Stage Downscale (`reducing_gap=2.0`):**
   - Pass `reducing_gap=2.0` to `img_rgb.thumbnail((eff_size, eff_size), Image.Resampling.LANCZOS, reducing_gap=2.0)` — Pillow performs a fast integer box pre-shrink followed by Lanczos, running **3–4× faster** with identical sharpness.
4. **Bounded Tile Concurrency Gate (`threading.BoundedSemaphore(4)`):**
   - Add `self._tile_decode_sem = threading.BoundedSemaphore(4)` on `AppContext`.
   - Wrap only the **cache-miss decode block** in `with ctx._tile_decode_sem:`.
   - Why: Decoding 4 tiles at a time finishes all 9 tiles faster than 9 threads thrashing the GIL simultaneously, AND keeps 36+ FastAPI worker threads completely free for `/api/jobs/status`, `/api/exif`, and UI clicks!
5. **Reuse Main Thumbnail Cache for Small Uncropped Tiles:**
   - When `crop_tuple is None` and `eff_size <= 320` (e.g. VLM Compare/Caption/Filter cards requesting `size=140..240`), check `ctx.thumb_cache` as well so already-rendered Library thumbnails return in `< 1 ms`.

---

## 2.2 TTL Caching for Model Catalog, OCR Probe & VLM Status

### Files Affected
- `DupFinderPro/backend/ocr_engine.py` (`get_ocr_backend_info`)
- `DupFinderPro/backend/ai_embeddings.py` (`get_ai_engine_info`)
- `DupFinderPro/backend/vlm_copilot.py` (`probe_local_vlm`)
- `DupFinderPro/web_api/server.py` (`/api/vlm/status`, `/api/models/catalog`)

### Exact Changes
1. **`get_ocr_backend_info()` Cache (`30 s` TTL + Invalidation Hook):**
   - Cache the returned dictionary in `_OCR_INFO_CACHE: tuple[float, str, dict[str, Any]]` keyed by `preferred_engine` for `30.0` seconds (`time.monotonic()`).
   - Provide `invalidate_ocr_backend_cache()` and call it immediately after `install_rapidocr_isolated()` or `PATCH /api/settings` (`ocr_engine`).
2. **`get_ai_engine_info()` Provider Probe Cache:**
   - Cache `ort.get_available_providers()` once per process in `_AVAILABLE_ORT_PROVIDERS: Optional[list[str]] = None` (hardware execution providers do not change mid-process).
3. **`probe_local_vlm()` Short TTL Cache (`8 s` TTL + `force: bool = False`):**
   - Cache `(timestamp, result_dict)` keyed by `(clean_provider, clean_url)` for `8.0` seconds when `reachable=True` (and `2.5` seconds when `reachable=False`).
   - Add `force: bool = False` query parameter on `GET /api/vlm/status?force=true`:
     - Normal modal opens use cached status (`< 5 ms`).
     - Clicking **Test Connection**, **Refresh**, **Start Local Ollama**, **Pull**, or **Remove** passes `force=true` (or calls `invalidate_vlm_probe_cache()`) for instant live verification.

---

## 2.3 Non-Blocking `GET /api/jobs/status` (`< 5 ms` Under Heavy Load)

### Files Affected
- `DupFinderPro/web_api/server.py` (`get_unified_jobs_status`, line `8818`)
- `DupFinderPro/web_ui/app.js` (`_headerJobTimer`, line `7602`)

### Exact Changes
1. **Convert `def get_unified_jobs_status()` → `async def get_unified_jobs_status()`:**
   - Every operation inside `get_unified_jobs_status()` is purely an in-memory `dict` copy under microsecond `threading.Lock`s (zero disk I/O, zero SQLite queries, zero subprocesses).
   - Running as `async def` on the Uvicorn asyncio event loop completely bypasses threadpool queueing when 12 thumbnails/tiles are decoding in worker threads!
2. **Adaptive Frontend Polling Interval (`web_ui/app.js`):**
   - Poll `/api/jobs/status` every `1500 ms` **only while at least one background job is active** (or within 5 s of starting a job), and back off to `6000 ms` (pausing completely when `document.hidden` is true) when idle.

---

## 2.4 Parallel & Pre-Warmed Photobook Palettes (`POST /api/photobook/sequence`)

### Files Affected
- `DupFinderPro/backend/photobook_sequencer.py` (`extract_color_palette`, `sequence_photobook`)
- `DupFinderPro/backend/library_sync.py` (optional lightweight piggyback)

### Exact Changes
1. **Fast Decode in `extract_color_palette()`:**
   - When opening a JPEG for `64×64` k-Means palette extraction, call `img.draft("RGB", (256, 256))` before `.convert("RGB")` + `.resize((64, 64), Image.Resampling.BILINEAR)`.
   - Decoding a `256×256` DCT block instead of `6000×4000` drops per-photo cold extraction from `~220 ms` to **`~12 ms`**.
2. **Batch `HashCache` Lookup + Bounded 4-Thread Pool in `sequence_photobook()`:**
   - First check `HashCache` (`palette:v1`) for all candidate paths.
   - For cache misses only, compute palettes concurrently with `concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(misses)))`, then batch-write new `palette:v1` entries into `HashCache`.
3. **Result:** Cold sequencing of 40 photos drops from `~11.7 s` to **`< 0.9 s`**; second run hits `HashCache` in **`< 50 ms`**.

---

## Acceptance Tests for Step 2 (`tests/test_step2_performance.py`)

1. `test_survey_tile_crop_and_uncropped_jpeg_draft_parity`: Verifies `/api/survey/tile` returns valid JPEG bytes for both uncropped (`draft` fast-path) and normalized `crop=0.2,0.2,0.4,0.4` requests, preserving EXIF orientation.
2. `test_vlm_and_ocr_status_ttl_cache_and_invalidation`: Verifies back-to-back calls to `probe_local_vlm()` and `get_ocr_backend_info()` hit the TTL cache (`0` extra network/subprocess calls) and `force=True` / invalidation refreshes immediately.
3. `test_jobs_status_is_async_and_fast`: Confirms `/api/jobs/status` responds in `< 50 ms` even while tile decode workers are active.
4. `test_photobook_parallel_palette_cache_roundtrip`: Confirms parallel cold extraction + warm `HashCache` hit produce deterministic spreads identically to single-threaded execution.
