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
| Domain | `domain.py` | `Detection`, `Violation` (with `camera_code`, `frame_size`, `link`), `ViolationType`, `Severity` |
| | `detector.py` | `Detector`: one YOLO model, batch inference, backends and metadata |
| | `tracker.py` | `SimpleTracker`: greedy IoU tracker |
| | `rules.py` | Box-to-person association; `CameraViolationState` (older rule set) |
| | `safety.py` | `SafetyMonitor` (timer rules), `CooldownBook`, Vietnamese sentences |
| | `gate.py` | `GateLine` (geometry), `GateMonitor` (crossing state machine: check-in and link, check-out and unlink) |
| Identity | `faceid.py` | `FaceRecognizer` (InsightFace), `FaceService` (track voting; `embed_photo` for ERP enrolment) |
| | `identity.py` | `ErpGallery` (READY embeddings from the ERP), `LinkBook` (active vest links, persisted) |
| | `vest.py` | `VestOCR` (EasyOCR), `VestService` (per-track OCR voting, link lookup) |
| ERP | `erp_mapping.py` | Pure mapping to ERP rows: types, 0 to 100 confidence, box %, vest keys, stable event IDs, `BurstCounter` |
| | `outbox.py` | `Outbox` (SQLite queue with lanes `db` and `api`), `SyncGate` (only queues while sync is on) |
| | `sync.py` | `ErpSync` (psycopg handlers, reference refresh, enrolment, `close_stale_check_ins`), `StorageClient`, `post_alert` |
| Persistence | `db.py` | Local SQLite engine and tables (violations, gate_events, active_links, outbox), add-column migration |
| | `storage.py` | `Storage`: violation rows, evidence JPEGs, gate log |
| | `config.py` | Defaults, `settings.json` overrides, `.env` secrets, paths, cameras, models, disk |
| Background services | `tts.py`, `alarm.py`, `maintenance.py`, `report.py`, `notify.py`, `reporter.py` | Speech, beep, evidence retention, Excel report, Telegram, central reporting |
| Tools | `optimizer.py`, `discovery.py` | ONNX and TensorRT export; ONVIF and RTSP scan |
| Security | `auth.py`, `license*.py` | Accounts and licence modes (bypassed in this demo build) |
| Tests | `tests/` | `pytest` unit tests (60 cases, no GPU); `erp_integration_check.py` against the ERP's real schema |

## 2. Threads and concurrency

### 2.1 Threads

| Thread | Created by | Work | Shares data through |
| --- | --- | --- | --- |
| uvicorn main and threadpool | `run.py` or `desktop.py` | Async routes; sync routes in FastAPI's threadpool | Reads `AppState` |
| Detector load | `Detector(async_load=True)` | Loads and warms the model, then calls `AppState._start_engine` | `_ready_evt` |
| `steelsight-engine` | `Engine.start` | Realtime loop (section 3) | Frame buffer, stats dict, `EventBus` |
| Capture × N | `CaptureWorker.start` | `cv2.VideoCapture.read()` in a loop; reconnects | `(version, frame)` under a lock |
| `faceid-load`, `faceid-worker` | `FaceService.start` | Loads InsightFace; detects and embeds head crops | `queue.Queue(maxsize=16)`, track state under a lock |
| `vest-ocr-load`, `vest-ocr` | `VestService.start` | Loads EasyOCR; reads vest crops | `queue.Queue(maxsize=8)`, track state under a lock |
| `erp-sync` | `ErpSync.start` | Drains the `db` lane; reference refresh (5 min); `close_stale_check_ins` (10 min); enrolment poll (30 s). Idle while sync is off | `Outbox` (SQLite), `ErpReference`, gallery, `LinkBook` callbacks |
| `erp-api` | `ErpSync.start` | Drains the `api` lane (burst alerts) to the ERP REST API | `Outbox` |
| `steelsight-tts`, `tts-prewarm` | `Speaker.start`, `prewarm` | Synthesises and plays speech one sentence at a time | `queue.Queue(maxsize=6)`; when full, the oldest sentence is dropped |
| `steelsight-maintenance` | `Maintenance.start` | Retention and disk check every 1,800 s | `EventBus` |
| Daily report | `DailyReport.start` | Checks every 60 s; runs once a day after `DAILY_REPORT_HOUR` | `EventBus` |
| Notifier | `Notifier.start` (only if configured) | Reads `EventBus`, sends Telegram messages | Its own `seq` cursor |
| `steelsight-reporter` | `Reporter.start` (only if configured) | Reads `EventBus`, POSTs to the central server | Its own `seq` cursor |
| Licence heartbeat | `LicenseClient.start` (online mode only) | Heartbeat to the vendor server | Status fields |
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
3. **Only if camera *i* has a `GateMonitor`:** `FaceService.update(i, frame, tracked, now)` gives `{track_id: {worker_id, name, score, unknown, face_bbox}}`. Here `worker_id` is `str(app_user.id)`.
4. `VestService.update` gives `{track_id: {vest_number, vest_conf, has_vest_box, ocr_pending, worker_id, name, link}}`. The worker and link come from `LinkBook.worker_for(vest_number)`.
5. `SafetyMonitor.process` runs, or `CameraViolationState.process` when vest ID is off. A violation keeps `link` only when the link's worker is the identified worker.
6. **Gate:** `GateMonitor.process(tracked, identities, vest_info, frame, now)`.
7. For each new violation: set `camera_code` (from the camera's `code`, else its `id`) and `frame_size`; then `storage.insert`, `on_violation(v)` (`AppState._to_erp`), the beep, and a `violation` event.
8. Draw the frame and encode it as JPEG at the stream rate.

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
| `vest.vest_boxes_by_pid` | Vest | Centre inside the person; if several people qualify, the smallest one | `{pid: largest vest bbox}` for OCR |

## 6. Safety rules (`safety.py`)

`SafetyMonitor` exists once per camera. `CooldownBook` is shared by all of them. Per-track state is `first_seen`, `last_seen`, `last_helmet`, `last_vest` and `cond_since`. State is dropped after 10 s without a sighting.

For each tracked `(bbox, pid)`:

```text
if bbox height < SAFETY_MIN_PERSON_PX: hold both timers, skip
if "helmet" in ppe:                              last_helmet = now
if "vest" in ppe or vest_info.has_vest_box:      last_vest = now
no_helmet = now - last_helmet >= HELMET_MISSING_SECONDS
no_vest   = now - last_vest   >= VEST_MISSING_SECONDS
if neither: clear cond_since, skip
cond_since = cond_since or now

identity:  face.worker_id  -> (wid, name, "face")
           vest.worker_id  -> (wid, name, "vest")
           otherwise       -> (None, None, "none")
subject:   wid -> worker | vest_number -> vest | no_vest -> intruder | otherwise unknown
if unknown and now - cond_since < VEST_ID_WAIT_SECONDS: skip   # give OCR time

keys  = ["t:<cam>:<pid>"] + (["w:<wid>"] or ["v:<vest>"] if known)
flags = {helmet if no_helmet, vest if no_vest} minus those still cooling on any key
if no flags: skip
type  = intruder if "vest" in flags and subject == intruder
        missing_both if both flags, else missing_vest or missing_helmet
mark cooldown(keys, flags); save evidence; speak; emit Violation
```

The default timer values are only a first sighting window. A new track starts with `last_helmet` and `last_vest` set to the moment it first appeared, so nobody is reminded in their first 1.5 s on camera, or reported in their first 10 s. The reminder (`_remind`) runs before the violation check and keeps a per-track `reminded` set, which is cleared for an item when that item is seen.

`CameraViolationState`, the older rule set, is described in `SYSTEM_OVERVIEW.md` section 6.

## 7. Identity and gate

### 7.1 `FaceRecognizer` and `FaceService` (`faceid.py`)

- **Model.** `FaceAnalysis(name=FACE_MODEL_PACK, allowed_modules=[detection, recognition])` in `models/insightface/models/buffalo_l`. The provider is CUDA, then DirectML, then CPU. Detection size is 320 for live head crops and 640 for enrolment photos.
- **Per-track voting**, keyed by `(cam, pid)`. Head crops are queued, at most one pending job per track. A match at or above `FACE_MATCH_THRESHOLD` is a vote; `FACE_CONFIRM_HITS` votes confirm the track. A confirmed track is checked again every 5 s. State is dropped after 30 s unseen.
- **`embed_photo(img, user_id)`** finds the largest face of at least 40 px and refuses one that matches a **different** worker at the threshold. It returns a normalised 512-d list, or the reason it failed.

### 7.2 `ErpGallery` and `LinkBook` (`identity.py`)

- **`ErpGallery.set_rows([(user_id, employee_code, vector)])`** builds a normalised N × 512 matrix and swaps it in atomically. `match()` is one matrix product.
- **`LinkBook`** is a write-through cache of the `active_links` table: `worker_for(vest_number)`, `link_of_user`, `link(...)` (which removes links clashing on vest or worker first), `unlink_user`, and `seed(rows)` (replace everything with the ERP's active links). Vests are keyed by `erp_mapping.vest_key`: digits only, leading zeros dropped.

### 7.3 `VestOCR` and `VestService` (`vest.py`)

- EasyOCR digits-only reads on the Vest box plus 8%. The crop is enlarged so its short side reaches about 192 px, then converted to grey with CLAHE. A read is kept with 1 to 4 digits and confidence of at least 0.45. 2 matching reads out of the last 6 confirm it. A confirmed track is read again every 4 × 0.6 s.
- `VestService` doesn't link vests. Linking is done only by the gate.

### 7.4 `GateLine` and `GateMonitor` (`gate.py`)

- **`GateLine(a, b, inside)`** uses fractions of the frame. `signed_distance(p)` is the cross product divided by the line length. `inside_sign` is the sign for the `inside` point. `side(p, margin)` gives +1, −1, or 0 inside the dead band.
- **Per track** it remembers the last non-zero side of the foot point `((x1+x2)/2/W, y2/H)`.
  - A change of side starts a pending crossing: `in` if the new side is `inside_sign`, otherwise `out`.
  - A crossing in the opposite direction before the pending one commits cancels it.
- **While pending**, each frame adds what's known: the face worker and best score, the vest number, and the worker from the vest link.

| Direction | Commits when | On timeout (`GATE_IDENTIFY_SECONDS`) |
| --- | --- | --- |
| `in` | Face **and** vest number (and, when `GATE_REQUIRE_PPE` is on, hard hat **and** vest seen since the crossing) | Face only: check-in without a vest, with a note of any missing PPE. The timeout is `max(GATE_IDENTIFY_SECONDS, GATE_PPE_WAIT_SECONDS)` with the PPE wait on. No face: nothing, plus a `system` notice |
| `out` | Face **or** vest-link worker | Nothing, plus a `system` notice |

- **On commit:** skip it if the same worker and direction committed within `GATE_REPEAT_SECONDS`. Otherwise save a crop to `attendance/<day>/`, update `LinkBook`, queue `gate_in` (event ID = the `check_in.event_id`, plus a separate `link_event_id`) or `gate_out`, write `gate_events`, and push a `gate` event.
- **Tracking limit.** The IoU tracker needs boxes to overlap from frame to frame. At 20 fps a walking person does. A detector that drops a person for more than 30 frames gives them a new track, which loses the side they started on.

## 8. Persistence and ERP sync

### 8.1 Local SQLite (`db.py`, `data/violations.db`)

WAL mode. `migrate()` runs `create_all` and then adds missing columns, so old files keep working. Times are naive local ISO strings.

| Table | Columns | Purpose |
| --- | --- | --- |
| `violations` | `id` (UUID), `ts`, `type`, `severity`, `confidence` (0 to 1), `location` (camera name), `person_id`, `evidence_path`, `worker_id`, `worker_name`, `vest_number`, `subject_type`, `identity_source`, `camera_code` | Dashboard history and the Excel report |
| `gate_events` | `event_id` PK, `ts`, `direction`, `user_id`, `employee_code`, `vest_code`, `camera`, `face_score`, `snapshot_path`, `note` | Check-in tab |
| `active_links` | `vest_code` PK, `user_id` unique, `employee_code`, `link_id`, `link_event_id`, `linked_at` | `LinkBook` |
| `outbox` | `seq` PK, `event_id` unique, `lane`, `kind`, `payload` (JSON), `created_at`, `status` (pending, done or failed), `attempts`, `next_try`, `last_error`, `done_at` | ERP queue |

### 8.2 Outbox semantics (`outbox.py`)

- `head(lane)` returns the oldest **pending** event of that lane, or `None` if that event is still waiting for its retry time. A later event never overtakes an earlier one in the same lane.
- `mark_done`, `mark_retry(delay)` and `mark_failed`; `requeue_failed()` moves every failed event back to pending.
- `SyncGate.put` queues only while `ERP_SYNC_ENABLED`.

### 8.3 Handlers (`sync.py`), as `steelsight_detection`

Each event runs in **one transaction**, committed by `ErpSync.apply`.

| Kind | Statements |
| --- | --- |
| `violation` | Skip if `violation.event_id` exists → upload the photo (`x-upsert`) → `INSERT … SELECT … FROM camera WHERE camera_code = …`, with `ppe_linking_id = COALESCE(link_id, (SELECT id FROM ppe_linking WHERE event_id = link_event_id))` and `ON CONFLICT (event_id) DO NOTHING`. 0 rows and no existing row means **permanent: unknown camera** |
| `gate_in` | Skip if `check_in.event_id` exists → upload → `close_stale_check_ins(tz)` → close the worker's open visit at the new time + 1 min (`auto_closed`) → look up the vest by digits → end active links of the worker or vest (`unlinked_at = GREATEST(at, linked_at + 1 s)`) → insert `ppe_linking` → insert `check_in` with `note` (shift: the worker's non-cancelled shift running at `at`, or starting within 2 h; zone and camera from `camera_code`) |
| `gate_out` | `check_out_at = GREATEST(at, check_in_at + 1 s)` on the open visit that started before `at`; `unlinked_at` likewise on the active link |
| `alert` (api lane) | `POST {ERP}/api/v1/detection/alerts` `{eventId, violationCount, windowSeconds, detectedAt, cameraCode}` with `X-Api-Key`. 201 or 200 is done; 400 is permanent; 401, 403, 5xx and the network are retried |

The GREATEST guards keep the ERP's strict checks (`check_out_at > check_in_at`, `unlinked_at > linked_at`) true even with clock skew.

**Error classes.** psycopg `OperationalError` and `InterfaceError`, plus `TransientError`, mean: keep the event, back off (doubling to 60 s), and reconnect. Any other psycopg error (constraint, trigger `RAISE`, privilege), or a `PermanentError`, marks the event failed.

### 8.4 Reference refresh and enrolment

| Query | Feeds |
| --- | --- |
| `SELECT camera_code, id, zone_id FROM camera` | `ErpReference.cameras` and the *có trên ERP* marker in Settings |
| `SELECT id, vest_code FROM ppe_vest` | `ErpReference.vests` (keyed by digits) |
| `face_embedding READY` with `model_name = FACE_MODEL_PACK`, joined to active, non-deleted `app_user` (`employee_code`) | `ErpGallery.set_rows` |
| Active `ppe_linking` with `ppe_vest` and `app_user` | `LinkBook.seed`, **only when the `db` lane is empty**, because otherwise the ERP is behind the laptop |
| `face_embedding PENDING` (5 at a time) | Download from `FACE_PHOTO_BUCKET` (or a local path) → `FaceService.embed_photo` → `UPDATE … READY / FAILED WHERE id = … AND status = 'PENDING' AND source_file_path = …`, so a photo replaced in the meantime isn't overwritten |

### 8.5 Files under `DATA_DIR`

| Path | Content |
| --- | --- |
| `settings.json`, `cameras.json` | Settings, and cameras with `role`, `code` and `gate_line` |
| `.env` (optional, also beside the app) | ERP secrets |
| `evidence/<YYYY>/<YYYY-MM-DD>/…jpg` | Violation crops (also uploaded to `detection-snapshots/violations/<day>/<id>.jpg`) |
| `attendance/<YYYY-MM-DD>/{in,out}_<user>_<time>.jpg` | Gate snapshots (check-ins uploaded to `detection-snapshots/check-ins/<day>/<event>.jpg`) |
| `reports/`, `tts_cache/`, `users.db`, `license.key` | As before |

`Maintenance` still deletes only evidence older than the retention period. Done outbox rows aren't purged automatically yet: `Outbox.purge_done()` exists but isn't scheduled.

## 9. Events (`EventBus`)

The bus is a `deque(maxlen=400)` of `(seq, event)`. Each client keeps its own `seq`. Kinds:

| Kind | Producer | Payload |
| --- | --- | --- |
| `violation` | Engine | `Violation.to_event()`: `id, type, label (Vietnamese), severity, time, ts_iso, camera, person_id, confidence, evidence (URL), worker_id, worker_name, vest_number, subject_type, identity_source, spoken` |
| `gate` | GateMonitor | `event_id, direction (in or out), user_id, employee_code, vest_code, camera, face_score, ts, time, snapshot_path, note` |
| `system` | AppState, Maintenance | `message` |
| `export` | AppState | `message, done, ok` |
| `alert` | Maintenance, AppState | `level, category (disk or gate), message` |

The dashboard, Notifier and Reporter all read the same bus independently.

## 10. Web layer (`web/app.py`, `web/state.py`, `web/routes/`)

### 10.1 `AppState` lifecycle

`startup()`: back up `users.db`, start loading the `Detector` (the engine starts when it's ready), start face, TTS, vest and ERP sync services, pre-generate the intruder sentence for each camera, then start the reporter, licence client, maintenance, notifier and daily report. Rebuild the local account from an offline licence if `users.db` is empty.

Runtime operations, all serialised by `_lock`:

| Operation | Effect |
| --- | --- |
| `switch_model(path)` | Saves `model_path`, stops the engine, loads a new `Detector`, restarts the engine when it's ready |
| `apply_settings(updates)` | Saves; restarts the reporter for `report_*`, `central_*` or `site_*`, the notifier for `telegram_*`, and the licence client for `license_*`, `vendor_*` or `account_*`; reloads the model for `detect_imgsz` |
| `set_cameras(list)` | Saves `cameras.json`; restarts the engine if the model is ready |
| `export_model(fmt)` | Section 4.3 |
| `snapshot()` | State for the UI: cameras (without sources), model, public settings, today's counts, report, licence, disk, Telegram, daily report, face, vest, TTS and database status |

### 10.2 Endpoints

`QUICK_REFERENCE.md` has the full list. Static mounts are `/static`, `/evidence` and `/attendance-img` (gate snapshots). `/stream/{i}` is `multipart/x-mixed-replace` with boundary `steelsight-frame`. `/ws` sends `{stats, events, snapshot}` every 0.5 s.

### 10.3 Auth middleware

`auth_guard` first requires the per-launch token cookie (`web/access.py`, ADR-115; `/ws` checks it too). It then returns `call_next(request)`, so the login and licence logic below it never runs (marked `BẢN DEMO`). When restored, public paths are `/login`, `/logout`, `/api/login`, `/api/auth-status`, `/api/activate`, `/api/activate-offline`, `/api/machine-id`, `/favicon.ico` and `/static/*`. Other API, stream and evidence requests would get 401 or 403 JSON, and pages would redirect to `/login`.

## 11. Configuration (`config.py`)

1. Module constants are the defaults.
2. On import, `load_user_settings()` reads `settings.json` (UTF-8 with or without a BOM). For each key in `_OVERRIDABLE`, it converts the value to the type of the default and assigns the module global. `model_path` is always resolved again: exact path, then project-relative, then `models/<file name>`, then `models/best.engine`, then `models/best.pt`, then `models/yolo26n.pt`.
3. Code reads `config.X` when it needs it, so most changes apply without a restart. The exceptions are values read once at load time: `FACE_MODEL_PACK`, `FACE_DET_SIZE`, `DEVICE` (cached by `resolve_device`), `HOST` and `PORT`.
4. `POST /api/settings` writes only keys in its own `allowed` set. Token and password fields are skipped when empty, so a blank form field doesn't erase a saved secret.

Setting `YOLO_AUTOINSTALL=false` stops ultralytics from installing packages through pip at runtime.

## 12. Resilience

| Failure | Behaviour |
| --- | --- |
| RTSP stream drops | `online` turns false; the capture thread waits 2 s and reopens, with no limit on retries. RTSP uses TCP, `nobuffer`, `low_delay` and a 5 s socket timeout |
| Video file ends | The capture thread stops; the cell keeps its last frame |
| Model fails to load | Falls through to the `.pt` with the same name, then to `yolo26n.pt` |
| Inference raises | That batch gets empty detections; raw video keeps streaming |
| InsightFace or EasyOCR missing or failing | Status `error` with a message in `/api/state`; detection and safety rules carry on without that identity source |
| Internet or Supabase down | ERP events wait in the outbox (SQLite). The header shows the queue length; they're sent in order once the connection is back |
| ERP rejects an event | Marked failed, shown in Settings, and can be re-queued after the cause is fixed. Later events carry on |
| ERP on Render asleep | Alerts wait in the `api` lane, with a 90 s timeout per call; database writes don't depend on it |
| Local SQLite write fails | Printed; that local row is lost (rare: local disk) |
| edge-tts offline | Uses the cached mp3 if there is one, otherwise Windows SAPI |
| Disk low | One `alert` event when the level is crossed, also sent to Telegram if enabled |
| Process killed | SQLite uses WAL; `settings.json` is written atomically |

Logging is `print()` to stdout. The windowed `.exe` sends stdout to `os.devnull` and writes `startup_error.log` beside the `.exe` only for a crash at startup.

## 13. Build and packaging

| Script | What it does |
| --- | --- |
| `setup.bat` or `setup.ps1` | 7 steps: find or install Python 3.10, create `.venv`, check for `nvidia-smi`, install PyTorch (CUDA cu128, then cu126, or CPU), install `requirements.txt` plus `-gpu` or `-cpu` (EasyOCR with `--no-deps`), check `torch.cuda`, build the TensorRT engine, create a desktop shortcut |
| `setup.sh`, `run.sh` | Ubuntu equivalents; `run.sh` opens the dashboard in a browser |
| `run.bat` | Starts the app from `.venv` |
| `build_exe.ps1` with `steelsight.spec` | PyInstaller one-folder windowed build to `dist\SteelSightAI\SteelSightAI.exe`, bundling `steelsight/web/static` and `assets/steelsight.ico`. Copies the top-level `models/*.pt` and `*.onnx` and `data/settings.json` and `cameras.json` beside the `.exe`. It doesn't copy `.engine` files, or the `models/insightface/` and `models/easyocr/` folders, so the packaged app downloads those models on its first run and needs internet then |

Dependency notes from `requirements*.txt`:

- Install CUDA torch before `ultralytics`, otherwise pip pulls in CPU torch.
- Pin `onnxruntime-gpu` below 1.23 for CUDA 12, and `tensorrt` to 10.8 or later but below 11.
- Install `easyocr` with `--no-deps` so it doesn't replace OpenCV or torch.
- `psycopg[binary]` talks to Supabase; no ODBC driver is needed.

## 14. Extension points

| Change | Where |
| --- | --- |
| New PPE class (for example gloves or harness) | Train the model; map the name in `detector.violation_for_name`, add a `ViolationType` and labels (`domain.py`, `notify.py`, `report.py`), positive-class handling in `associate_ppe`, and a timer and flag in `SafetyMonitor` |
| New ERP write | A handler in `ErpSync.apply`, granted columns only, keyed by `event_id`; queue it with `SyncGate.put`; add a fake-connection test and a case in `tests/erp_integration_check.py` |
| Gloves or harness | Also map the new local type in `erp_mapping.ERP_TYPES` (`NO_GLOVES`, `NO_HARNESS`) |
| New notification channel | A class that reads `EventBus` with its own `seq`, like `Notifier` |
| New setting | Add a constant and an `_OVERRIDABLE` entry in `config.py`; to make it editable in the UI, also add it to `public_settings()` and the `allowed` set in `api_settings` |

## Document version

- Version 3.0, 6 November 2026: ERP sync, gate and local store. Version 2.0: rewritten from the code.
