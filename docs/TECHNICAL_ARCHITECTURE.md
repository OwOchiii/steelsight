# SteelSight Detection: Technical Architecture

This document describes how the code in `steelsight/` is built: modules, threads, data structures, local storage, the ERP sync and the web layer. Read `SYSTEM_OVERVIEW.md` first for what the system does.

## 1. Module map

| Layer | Module | Responsibility |
| --- | --- | --- |
| Entry points | `run.py` | Starts uvicorn on `config.HOST:PORT` and opens the browser |
| | `desktop.py` | Starts uvicorn on a free loopback port in a thread and opens a pywebview window, falling back to the browser. Entry point of the `.exe` |
| | `scripts/build_engine.py` | Builds a TensorRT engine from the current `.pt` if CUDA is present; always exits 0 |
| Web | `web/app.py`, `web/state.py`, `web/routes/*` | FastAPI app, `AppState` (lifecycle, gate factory, violation → ERP), REST, MJPEG, WebSocket |
| | `web/static/` | `index.html`, `login.html`, `app.js` (including the gate-line editor), `app.css`, alert mp3s |
| Processing | `engine.py` | `Engine` (realtime loop thread) and `EventBus` |
| | `capture.py` | `CaptureWorker`: one thread per source, keeps the latest frame |
| | `render.py` | Draws boxes and labels |
| Domain | `domain.py` | `Detection`, `Violation` (with `camera_code`, `frame_size`, `suggestion_similarity`), `ViolationType`, `Severity` |
| | `detector.py` | `Detector`: one YOLO model, batch inference, backends and metadata |
| | `tracker.py` | `SimpleTracker`: greedy IoU tracker |
| | `safety/rules.py` | Box-to-person association (`associate_violations`, `associate_ppe`) |
| | `safety/monitor.py` | `SafetyMonitor` (SRS timer rules), `CooldownBook`, Vietnamese sentences |
| | `gate/monitor.py`, `gate/scanner.py` | `GateLine` (geometry), `GateMonitor` (line crossing: check-in, check-out), `ScannerMonitor` (face kiosk, BR-29) |
| Identity | `faceid.py` | `FaceRecognizer` (InsightFace), `FaceService` (track voting; `embed_photo` for ERP enrolment) |
| | `identity.py` | `ErpGallery` (READY embeddings from the ERP), `GalleryCache` (offline copy), `LinkBook` (old vest links; no longer written) |
| ERP | `erp/mapping.py` | Pure mapping to ERP rows: types (one `NO_HARD_HAT_AND_VEST` for both), 0 to 100 confidence, box %, suggestion similarity 0 to 1, stable event IDs |
| | `erp/outbox.py` | `Outbox` (SQLite queue, lane `db`; old `api`/`tg` rows are discarded at start), `SyncGate` (only queues while sync is on) |
| | `erp/sync.py` | `ErpSync` (psycopg handlers, reference refresh, enrolment, `close_stale_check_ins`), `StorageClient` |
| Persistence | `db.py` | Local SQLite engine and tables (violations, gate_events, active_links, outbox), add-column migration |
| | `storage.py` | `Storage`: violation rows, evidence JPEGs, gate log |
| | `config.py` | Defaults, `settings.json` overrides, `.env` secrets, paths, cameras, models, disk |
| Background services | `tts.py`, `alarm.py`, `maintenance.py`, `report.py`, `reporter.py` | Speech, beep, evidence retention, Excel report, central reporting |
| Tools | `optimizer.py`, `discovery.py` | ONNX and TensorRT export; ONVIF and RTSP scan |
| Security | `auth.py` | Accounts and sign-in (bypassed in this demo build) |
| Tests | `tests/` | `pytest` unit tests (162 cases, no GPU); `erp_integration_check.py` against the ERP's real schema (21 checks) |

## 2. Threads and concurrency

### 2.1 Threads

| Thread | Created by | Work | Shares data through |
| --- | --- | --- | --- |
| uvicorn main and threadpool | `run.py` or `desktop.py` | Async routes; sync routes in FastAPI's threadpool | Reads `AppState` |
| Detector load | `Detector(async_load=True)` | Loads and warms the model, then calls `AppState._start_engine` | `_ready_evt` |
| `steelsight-engine` | `Engine.start` | Realtime loop (section 3) | Frame buffer, stats dict, `EventBus` |
| Capture × N | `CaptureWorker.start` | `cv2.VideoCapture.read()` in a loop; reconnects | `(version, frame)` under a lock |
| `faceid-load`, `faceid-worker` | `FaceService.start` | Loads InsightFace; detects and embeds head crops | `queue.Queue(maxsize=16)`, track state under a lock |
| `erp-sync` | `ErpSync.start` | Drains the `db` lane; reference refresh (5 min); `close_stale_check_ins` (10 min); enrolment poll (30 s). Idle while sync is off | `Outbox` (SQLite), `ErpReference`, gallery callback |
| `steelsight-tts`, `tts-prewarm` | `Speaker.start`, `prewarm` | Synthesises and plays speech one sentence at a time | `queue.Queue(maxsize=6)`; when full, the oldest sentence is dropped |
| `steelsight-maintenance` | `Maintenance.start` | Retention and disk check every 1,800 s | `EventBus` |
| Daily report | `DailyReport.start` | Checks every 60 s; runs once a day after `DAILY_REPORT_HOUR` | `EventBus` |
| `steelsight-reporter` | `Reporter.start` (only if configured) | Reads `EventBus`, POSTs to the central server | Its own `seq` cursor |
| Export | `AppState.export_model` | ONNX or TensorRT export with the engine stopped | `EventBus` (`export` events) |
| Beep | `alarm.alert` | One short `winsound` call | None |

### 2.2 Rules that keep it safe

- **The engine never blocks on identity.** `FaceService.update` and `VestService.update` only queue a crop (`put_nowait`), at most one pending job per track, and return the latest known result for each track. A full queue means the crop is skipped this frame.
- **Latest frame only.** Capture threads overwrite one slot. The engine processes a camera only when its frame `version` has changed, so a slow pass never builds a backlog.
- **The web layer polls.** `/stream/{i}` reads `engine.frame(i)` about 20 times a second and sends only new versions. `/ws` calls `bus.since(seq)` every 0.5 s. No asyncio queues cross threads.
- **Gallery swaps are atomic.** `ErpGallery.set_rows` builds new arrays and assigns them in one step, so `match()` never sees a half-updated gallery.
- **One local SQLAlchemy engine.** `db.get_engine()` (SQLite) is created once, under a lock. `Storage`, `LinkBook` and `Outbox` each open short transactions. The ERP connection (psycopg) is used only by the `erp-sync` thread.
- **Failures stay local.** Every per-camera step in `Engine._process`, and every model call, is wrapped in `try/except`. An error is printed and that step returns an empty result, so the video keeps streaming.

## 3. Realtime engine (`engine.py`)

```text
loop until stopped:
    for each camera i:
        (ver, frame) = capture[i].read_latest()
        skip if no frame, or if the source is live and ver hasn't changed
    if nothing new: sleep 10 ms and loop
    bmax = min(BATCH_MAX, detector.max_batch)
    for each chunk of up to bmax frames:
        detections = detector.predict_batch(chunk)     # empty lists on error
        for each frame in chunk: _process(i, frame, detections)
    sleep to hold ENGINE_TARGET_FPS
```

`_process(i, frame, detections)`:

1. Person boxes go to `SimpleTracker.update`, which returns `[(bbox, track_id)]`.
2. `associate_violations` gives `{track_id: {ViolationType: conf}}`, and `associate_ppe` gives `{track_id: {"helmet"|"vest": conf}}`.
3. **Gate cameras, and PPE cameras while `FACE_ON_PPE_CAMERAS` is on:** `FaceService.update(i, frame, tracked, now)` gives `{track_id: {worker_id, name, score, unknown, face_bbox}}`. Here `worker_id` is `str(app_user.id)`.
4. `SafetyMonitor.process` applies the SRS timers (section 6). A confirmed face becomes the violation's suggestion (`worker_id`, `suggestion_similarity`).
5. **Gate:** `GateMonitor.process(tracked, identities, {}, frame, now)`.
6. For each new violation: set `camera_code` (from the camera's `code`, else its `id`) and `frame_size`; then `storage.insert`, `on_violation(v)` (`AppState._to_erp`), the beep, and a `violation` event.
7. Draw the frame and encode it as JPEG at the stream rate.

`Engine` also offers `frame(i)`, `stats`, `open_video(i, path)` to replace a source with a file, and `latest_raw(i)`, which returns a raw frame for the gate-line editor (`/api/cameras/{i}/frame`).

Per-camera stats are `online`, `fps` (measured every 10 processed frames), `persons` and `violations`. `violations` counts people with a negative box in this frame, not stored violations.

## 4. Detector (`detector.py`)

### 4.1 Loading and fallback

1. If the model is `.onnx`, CUDA is missing and DirectML is available, `onnxruntime.InferenceSession` is patched to use `DmlExecutionProvider` first. This is for AMD and Intel GPUs.
2. A `.engine` without CUDA switches to the `.pt` file with the same name, or to `FALLBACK_MODEL` (`models/yolo26n.pt`).
3. The load order is: the requested file, then the `.pt` with the same name, then `FALLBACK_MODEL`. The first one that loads is used, so the app always starts. An engine built on a different GPU or TensorRT version fails to load and falls through to the `.pt`.
4. `_configure_backend` sets the device, half precision, `imgsz` and batch size:

| Backend | Device | imgsz | Batch |
| --- | --- | --- | --- |
| `.engine` | `cuda:0`, FP16 fixed at build time | Read from the engine's JSON header. If dynamic, `DETECT_IMGSZ` capped at 2 × the build size; if static, the build size | Dynamic: up to `min(BATCH_MAX, built batch)`. Static: exactly the built batch, and smaller batches are padded |
| `.onnx` | CUDA if `onnxruntime-gpu` and torch both see CUDA; otherwise CPU, using DirectML when available | The input height if fixed; otherwise `DETECT_IMGSZ` | The input batch if fixed (padded); otherwise `BATCH_MAX` |
| `.pt` | `resolve_device()`: `DEVICE=auto` gives `cuda:0` when available, otherwise CPU | `DETECT_IMGSZ` | `BATCH_MAX`; FP16 when `USE_HALF_PRECISION` and on CUDA |

5. Warm-up runs dummy frames at batch 1 and at the maximum batch. Class names are read again after warm-up for exported models, then indexed: the class named `person` is tracked, and names with `nohelmet`, `nonhelmet` or `novest` map to violation types. `DEFAULT_NAMES = [Helmet, NoHelmet, Vest, NoVest, Person]` is used until real names are read.

### 4.2 Inference

`predict_batch(frames)` calls `model.predict(frames, conf=CONFIDENCE_THRESHOLD, imgsz, device, half)`. It converts `boxes.data` rows `[x1, y1, x2, y2, conf, cls]` into `Detection` objects, with integer pixel coordinates in the original frame. It returns one list for each input frame and drops padded results.

### 4.3 Export (`optimizer.py`)

| Format | Settings | Notes |
| --- | --- | --- |
| ONNX | `dynamic=True`, FP32, `simplify=True`, at `DETECT_IMGSZ` | Portable to ONNX Runtime GPU, CPU or DirectML |
| TensorRT | `dynamic=True`, `batch=BATCH_MAX`, `half=True`, `workspace=2` GB, at `DETECT_IMGSZ` | Needs CUDA and `tensorrt` 10.x. Tied to the GPU and TensorRT version that built it, so always build it on the target machine |

`POST /api/export` stops the engine to free VRAM, exports in a thread with progress as `export` events, then switches to the new model. The source `.pt` is the one with the current model's name, or `models/best.pt`.

## 5. Tracking and association

### 5.1 `SimpleTracker` (`tracker.py`)

- For each frame, it scores every pair of detection and track by IoU, keeps pairs at or above `TRACK_IOU_THRESHOLD` (0.3), and matches them greedily from the highest score.
- An unmatched detection starts a new track with the next integer ID. An unmatched track ages by one frame and is dropped after `TRACK_MAX_AGE` (30) frames.
- It has no motion model and no re-identification. IDs restart at 1 when the engine restarts or a camera's source changes, and `FaceService` and `VestService` reset their per-camera state at the same moment.

### 5.2 Association (`rules.py`)

The overlap score is `IoU(a, b) + 1.0 if the centre of a is inside b`.

| Function | Input boxes | Attached when | Output |
| --- | --- | --- | --- |
| `associate_violations` | NoHelmet, NoVest | Best person with score ≥ 0.02 | `{pid: {type: max conf}}` |
| (torso inference, only when `TORSO_VEST_INFERENCE`) | Vest, NoVest | No Vest box overlaps the lower 65% of the person (≥ 0.05) **and** a NoVest box touches the person (≥ 0.02) | Adds `missing_vest` |
| `associate_ppe` | Helmet, Vest | Best person with score ≥ 1.0, so the centre must be inside the person. For a Helmet, the centre must also be in the top `HELMET_HEAD_ZONE` (35%) of the person box | `{pid: {"helmet"|"vest": max conf}}` |

## 6. Safety rules (`safety/monitor.py`)

`SafetyMonitor` exists once per camera. `CooldownBook` is shared, but its keys include the camera, so the cooldown is per tracked person, item and camera (BR-44). Per-track state is `first_seen`, `last_seen`, `last_helmet`, `last_vest`, `reminded`. State is dropped after 10 s without a sighting.

For each tracked `(bbox, pid)`:

```text
if bbox height < SAFETY_MIN_PERSON_PX: hold both timers, skip          # BR-41
if "helmet" in ppe:  last_helmet = now                                  # hat centre in the top 35%
if "vest" in ppe:    last_vest = now
remind once per missing item after EARLY_WARNING_SECONDS (1.5 s)        # BR-42, nothing stored
no_helmet = now - last_helmet >= HELMET_MISSING_SECONDS (10 s)          # BR-43
no_vest   = now - last_vest   >= VEST_MISSING_SECONDS (3 s)
if neither: skip

keys  = ["t:<cam>:<pid>"]
flags = {helmet if no_helmet, vest if no_vest} minus those still cooling (60 s)   # BR-44
if no flags: skip
type  = missing_both if both flags, else missing_vest or missing_helmet         # BR-45
suggestion = identities[pid].worker_id and .score, if a face was confirmed      # BR-47
mark cooldown; save evidence; speak "Cảnh báo! Có người … tại <camera>"; emit Violation
```

A new track starts with `last_helmet` and `last_vest` set to the moment it first appeared, so nobody is reminded in their first 1.5 s on camera. The speaker never names a person: the HSE Officer confirms who it was in the ERP (BR-48).

## 7. Identity and gate

### 7.1 `FaceRecognizer` and `FaceService` (`faceid.py`)

- **Model.** `FaceAnalysis(name=FACE_MODEL_PACK, allowed_modules=[detection, recognition])` in `models/insightface/models/buffalo_l`. The provider is CUDA, then DirectML, then CPU. Detection size is 320 for live head crops and 640 for enrolment photos.
- **Per-track voting**, keyed by `(cam, pid)`. Head crops are queued, at most one pending job per track. A match at or above `FACE_MATCH_THRESHOLD` is a vote, counted only if it is at least `FACE_CONFIRM_GAP_SECONDS` (1 s) after the last counted vote; `FACE_CONFIRM_HITS` (2) votes confirm the track (BR-28). A confirmed track is checked again every 5 s. State is dropped after 30 s unseen.
- **`embed_photo(img, user_id)`** finds the largest face of at least 40 px and refuses one that matches a **different** worker at the threshold. It returns a normalised 512-d list, or the reason it failed.

### 7.2 `ErpGallery` (`identity.py`)

- **`ErpGallery.set_rows([(user_id, employee_code, full_name, vector)])`** builds a normalised N × 512 matrix and swaps it in atomically. `match()` is one matrix product. `GalleryCache` keeps a copy on disk so the gate works after an offline start.
- `LinkBook` and `people/vest.py` (EasyOCR and ArUco vest numbers) are still in the code but no longer wired in (SRS CR-01).

### 7.3 `GateLine`, `GateMonitor` and `ScannerMonitor` (`gate/`)

- **`GateLine(a, b, inside)`** uses fractions of the frame. `signed_distance(p)` is the cross product divided by the line length. `inside_sign` is the sign for the `inside` point. `side(p, margin)` gives +1, −1, or 0 inside the dead band.
- **Per track** it remembers the last non-zero side of the foot point `((x1+x2)/2/W, y2/H)`.
  - A change of side starts a pending crossing: `in` if the new side is `inside_sign`, otherwise `out`.
  - A crossing in the opposite direction before the pending one commits cancels it.
- **While pending**, each frame adds what's known: the face worker and best score, and whether a hard hat and vest were seen.

| Direction | Commits when | On timeout (`GATE_IDENTIFY_SECONDS`) |
| --- | --- | --- |
| `in` | A confirmed face (and, when `GATE_REQUIRE_PPE` is on, hard hat **and** vest seen, or `GATE_PPE_WAIT_SECONDS` passed: then the note lists what was missing) | No face: nothing, plus a `system` notice |
| `out` | A confirmed face | Nothing, plus a `system` notice |

- **On commit:** skip it if the same worker and direction committed within `GATE_REPEAT_SECONDS`. Otherwise save a crop to `attendance/<day>/`, queue `gate_in` (event ID = the `check_in.event_id`) or `gate_out`, write `gate_events`, and push a `gate` event.
- **`ScannerMonitor`** (kiosk, no line) decides from the last local gate record today: none or `out` is a check-in; `in` at least `SCANNER_TOGGLE_SECONDS` (300 s) old is a check-out; sooner is ignored and the screen shows when to scan again (BR-29).
- **Tracking limit.** The IoU tracker needs boxes to overlap from frame to frame. At 20 fps a walking person does. A detector that drops a person for more than 30 frames gives them a new track, which loses the side they started on.

## 8. Persistence and ERP sync

### 8.1 Local SQLite (`db.py`, `data/violations.db`)

WAL mode. `migrate()` runs `create_all` and then adds missing columns, so old files keep working. Times are naive local ISO strings.

| Table | Columns | Purpose |
| --- | --- | --- |
| `violations` | `id` (UUID), `ts`, `type`, `severity`, `confidence` (0 to 1), `location` (camera name), `person_id`, `evidence_path`, `worker_id`, `worker_name`, `vest_number`, `subject_type`, `identity_source`, `camera_code` | Dashboard history and the Excel report |
| `gate_events` | `event_id` PK, `ts`, `direction`, `user_id`, `employee_code`, `vest_code` (always empty now), `camera`, `face_score`, `snapshot_path`, `note` | Check-in tab, kiosk IN/OUT decision, `on_site` count |
| `active_links` | `vest_code` PK, `user_id` unique, `employee_code`, `link_id`, `link_event_id`, `linked_at` | Old vest links; no longer written |
| `outbox` | `seq` PK, `event_id` unique, `lane`, `kind`, `payload` (JSON), `created_at`, `status` (pending, done or failed), `attempts`, `next_try`, `last_error`, `done_at` | ERP queue |

### 8.2 Outbox semantics (`outbox.py`)

- `head(lane)` returns the oldest **pending** event of that lane, or `None` if that event is still waiting for its retry time. A later event never overtakes an earlier one in the same lane.
- `mark_done`, `mark_retry(delay)` and `mark_failed`; `requeue_failed()` moves every failed event back to pending.
- `SyncGate.put` queues only while `ERP_SYNC_ENABLED`.

### 8.3 Handlers (`sync.py`), as `steelsight_detection`

Each event runs in **one transaction**, committed by `ErpSync.apply`.

| Kind | Statements |
| --- | --- |
| `violation` | Skip if `violation.event_id` exists → upload the photo (`x-upsert`) → `INSERT … (suggested_user_id, suggestion_similarity, camera_id, violation_type, …) SELECT … FROM camera WHERE camera_code = …` with `ON CONFLICT (event_id) DO NOTHING`. Never `user_id`, `review_status` or `subject`: the ERP trigger starts it `PENDING_REVIEW` with no person and takes the zone from the camera. 0 rows and no existing row means **permanent: unknown camera**. An old queued payload with `user_id` is sent as the suggestion |
| `gate_in` | Skip if `check_in.event_id` exists → upload → `close_stale_check_ins(tz)` → close the worker's open visit at the new time + 1 min (`auto_closed`) → insert `check_in` with `note` (shift: the worker's non-cancelled shift running at `at`, or starting within 60 minutes, BR-30; zone and camera from `camera_code`) |
| `gate_out` | `check_out_at = GREATEST(at, check_in_at + 1 s)` on the open visit that started before `at` |
| `vest_fix` (old queue only) | Done without any SQL (CR-01) |

The GREATEST guard keeps the ERP's strict check (`check_out_at > check_in_at`) true even with clock skew. The app sends no messages: the ERP alerts the HSE Officer on duty for each violation (trigger, BR-54) and sends worker notices on Zalo.

**Error classes.** psycopg `OperationalError` and `InterfaceError`, plus `TransientError`, mean: keep the event, back off (doubling to 60 s), and reconnect. Any other psycopg error (constraint, trigger `RAISE`, privilege), or a `PermanentError`, marks the event failed.

### 8.4 Reference refresh and enrolment

| Query | Feeds |
| --- | --- |
| `SELECT camera_code, id, zone_id FROM camera` | `ErpReference.cameras` and the *có trên ERP* marker in Settings |
| `face_embedding READY` with `model_name = FACE_MODEL_PACK`, joined to active, non-deleted `app_user` (`employee_code`, `full_name`) | `ErpGallery.set_rows` |
| `face_embedding PENDING` (5 at a time) | Download from `FACE_PHOTO_BUCKET` (or a local path) → `FaceService.embed_photo` → `UPDATE … READY / FAILED WHERE id = … AND status = 'PENDING' AND source_file_path = …`, so a photo replaced in the meantime isn't overwritten |

### 8.5 Files under `DATA_DIR`

| Path | Content |
| --- | --- |
| `settings.json`, `cameras.json` | Settings, and cameras with `role`, `code` and `gate_line` |
| `.env` (optional, also beside the app) | ERP secrets |
| `evidence/<YYYY>/<YYYY-MM-DD>/…jpg` | Violation crops (also uploaded to `evidence-photos/violations/<day>/<id>.jpg`) |
| `attendance/<YYYY-MM-DD>/{in,out}_<user>_<time>.jpg` | Gate snapshots (check-ins uploaded to `evidence-photos/check-ins/<day>/<event>.jpg`) |
| `reports/`, `tts_cache/`, `users.db` | As before |

`Maintenance` still deletes only evidence older than the retention period. Done outbox rows aren't purged automatically yet: `Outbox.purge_done()` exists but isn't scheduled.

## 9. Events (`EventBus`)

The bus is a `deque(maxlen=400)` of `(seq, event)`. Each client keeps its own `seq`. Kinds:

| Kind | Producer | Payload |
| --- | --- | --- |
| `violation` | Engine | `Violation.to_event()`: `id, type, label (Vietnamese), severity, time, ts_iso, camera, person_id, confidence, evidence (URL), worker_id, worker_name (the suggestion), suggestion_similarity, subject_type, identity_source, spoken` |
| `gate` | GateMonitor | `event_id, direction (in or out), user_id, employee_code, vest_code, camera, face_score, ts, time, snapshot_path, note` |
| `system` | AppState, Maintenance | `message` |
| `export` | AppState | `message, done, ok` |
| `alert` | Maintenance, AppState | `level, category (disk or gate), message` |

The dashboard and Reporter read the same bus independently.

## 10. Web layer (`web/app.py`, `web/state.py`, `web/routes/`)

### 10.1 `AppState` lifecycle

`startup()`: back up `users.db`, start loading the `Detector` (the engine starts when it's ready), start face, TTS and ERP sync services, pre-generate the reminder and alert sentences for each camera, then start the reporter, maintenance and daily report.

Runtime operations, all serialised by `_lock`:

| Operation | Effect |
| --- | --- |
| `switch_model(path)` | Saves `model_path`, stops the engine, loads a new `Detector`, restarts the engine when it's ready |
| `apply_settings(updates)` | Saves; restarts the reporter for `report_*`, `central_*` or `site_*`; reloads the model for `detect_imgsz` |
| `set_cameras(list)` | Saves `cameras.json`; restarts the engine if the model is ready |
| `export_model(fmt)` | Section 4.3 |
| `snapshot()` | State for the UI: cameras (without sources), model, public settings, today's counts, `on_site`, report, disk, daily report, face, ERP, TTS and database status |

### 10.2 Endpoints

`QUICK_REFERENCE.md` has the full list. Static mounts are `/static`, `/evidence` and `/attendance-img` (gate snapshots). `/stream/{i}` is `multipart/x-mixed-replace` with boundary `steelsight-frame`. `/ws` sends `{stats, events, snapshot}` every 0.5 s.

### 10.3 Auth middleware

`auth_guard` first requires the per-launch token cookie (`web/access.py`, ADR-115; `/ws` checks it too). It then returns `call_next(request)`, so the login logic below it never runs (marked `BẢN DEMO`). When restored, public paths are `/login`, `/logout`, `/api/login`, `/api/auth-status`, `/api/setup` (creates the first admin while no account exists), `/favicon.ico` and `/static/*`. Other API, stream and evidence requests would get 401 JSON, and pages would redirect to `/login`.

## 11. Configuration (`config.py`)

1. Module constants are the defaults.
2. On import, `load_user_settings()` reads `settings.json` (UTF-8 with or without a BOM). For each key in `_OVERRIDABLE`, it converts the value to the type of the default and assigns the module global. `model_path` is always resolved again: exact path, then project-relative, then `models/<file name>`, then `models/best.engine`, then `models/best.pt`, then `models/yolo26n.pt`.
3. Code reads `config.X` when it needs it, so most changes apply without a restart. The exceptions are values read once at load time: `FACE_MODEL_PACK`, `FACE_DET_SIZE`, `DEVICE` (cached by `resolve_device`), `HOST` and `PORT`.
4. `POST /api/settings` writes only keys in its own `allowed` set. Token and password fields are skipped when empty, so a blank form field doesn't erase a saved secret.

Setting `YOLO_AUTOINSTALL=false` stops ultralytics from installing packages through pip at runtime.

## 12. Resilience

| Failure | Behaviour |
| --- | --- |
| RTSP stream drops | `online` turns false; the capture thread waits `CAMERA_RECONNECT_SECONDS` (5 s, BR-75) and reopens, with no limit on retries. RTSP uses TCP, `nobuffer`, `low_delay` and a 5 s socket timeout |
| Video file ends | The capture thread stops; the cell keeps its last frame |
| Model fails to load | Falls through to the `.pt` with the same name, then to `yolo26n.pt` |
| Inference raises | That batch gets empty detections; raw video keeps streaming |
| InsightFace missing or failing | Status `error` with a message in `/api/state`; detection and safety rules carry on, with no check-ins and no suggestions |
| Internet or Supabase down | ERP events wait in the outbox (SQLite). The header shows the queue length; they're sent in order once the connection is back |
| ERP rejects an event | Marked failed, shown in Settings, and can be re-queued after the cause is fixed. Later events carry on |
| ERP on Render asleep | No effect: the app writes to Supabase directly, and the HSE alert is a database trigger |
| Local SQLite write fails | Printed; that local row is lost (rare: local disk) |
| edge-tts offline | Uses the cached mp3 if there is one, otherwise Windows SAPI |
| Disk low | One `alert` event when free space drops below 5 GB (BR-76) |
| Process killed | SQLite uses WAL; `settings.json` is written atomically |

Logging is `print()` to stdout. The windowed `.exe` sends stdout to `os.devnull` and writes `startup_error.log` beside the `.exe` only for a crash at startup.

## 13. Build and packaging

| Script | What it does |
| --- | --- |
| `setup.bat` or `setup.ps1` | 7 steps: find or install Python 3.10, create `.venv`, check for `nvidia-smi`, install PyTorch (CUDA cu128, then cu126, or CPU), install `requirements.txt` plus `-gpu` or `-cpu`, check `torch.cuda`, build the TensorRT engine, create a desktop shortcut |
| `setup.sh`, `run.sh` | Ubuntu equivalents; `run.sh` opens the dashboard in a browser |
| `run.bat` | Starts the app from `.venv` |
| `build_exe.ps1` with `steelsight.spec` | PyInstaller one-folder windowed build to `dist\SteelSightAI\SteelSightAI.exe`, bundling `steelsight/web/static` and `assets/steelsight.ico`. Copies the top-level `models/*.pt` and `*.onnx` and `data/settings.json` and `cameras.json` beside the `.exe`. It doesn't copy `.engine` files, or the `models/insightface/` folder, so the packaged app downloads that model on its first run and needs internet then |

Dependency notes from `requirements*.txt`:

- Install CUDA torch before `ultralytics`, otherwise pip pulls in CPU torch.
- Pin `onnxruntime-gpu` below 1.23 for CUDA 12, and `tensorrt` to 10.8 or later but below 11.
- `psycopg[binary]` talks to Supabase; no ODBC driver is needed.

## 14. Extension points

| Change | Where |
| --- | --- |
| New PPE class (for example gloves or harness) | Train the model; map the name in `detector.violation_for_name`, add a `ViolationType` and labels (`domain.py`, `report.py`), positive-class handling in `associate_ppe`, and a timer and flag in `SafetyMonitor` |
| New ERP write | A handler in `ErpSync.apply`, granted columns only, keyed by `event_id`; queue it with `SyncGate.put`; add a fake-connection test and a case in `tests/erp_integration_check.py` |
| Gloves or harness | Out of scope (OR-04); the ERP would need new violation types first |
| New notification channel | Add it in the ERP, which owns every notice (web first, then Zalo); the detection app sends none |
| New setting | Add a constant and an `_OVERRIDABLE` entry in `config.py`; to make it editable in the UI, also add it to `public_settings()` and the `allowed` set in `api_settings` |

## Document version

- Version 3.0, 6 November 2026: ERP sync, gate and local store. Version 2.0: rewritten from the code.
