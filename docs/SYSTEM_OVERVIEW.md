# SteelSight Detection: System Overview

This document describes the PPE detection software as the code stands today, in `steelsight/`. It is the detection half of Steelsight. The ERP half (`docs/erp_docs/`, repository `steelsight_erp`) runs on Render. The two share one Supabase database, as drawn in `steelsight_architecture_v2.drawio`.

## 1. Summary

SteelSight is a Windows desktop app that watches site cameras and does three jobs.

1. **Gate check-in and check-out.** A virtual line is drawn on the gate camera.
   - A worker crossing **inward** is recognised by face (InsightFace). The number printed on their vest is read (EasyOCR). The app records a **check-in** in the ERP and **links that vest to that worker**.
   - A worker crossing **outward**, for lunch or to go home, is recognised by face or by the vest number on their back. The app records a **check-out** and **ends the vest link**.
2. **PPE violations.** On every camera, one YOLO model finds people and their hard hats and vests. After 1.5 s without a hard hat or vest, the speaker gives a quick reminder ("Vui lòng đội mũ bảo hộ."), and nothing is stored. After 10 s it's a violation. The app names them through the active vest link, so zone cameras never need to see a face. It saves a photo, speaks a Vietnamese alert on site, and writes the violation to the ERP.
3. **Burst alerts.** When one camera sees too many violations within a minute, the app calls the ERP's alert API, which notifies the HSE officers.

Every ERP write goes through a local **outbox** first. The app keeps working with no internet, and it sends what it saved, in order and without duplicates, once the connection is back.

The app runs on the demo laptop as a FastAPI server bound to `127.0.0.1:8765`. Its dashboard opens in a native window (pywebview and WebView2), or in a browser if that fails.

## 2. Capabilities

| Area | What the code does | Main module |
| --- | --- | --- |
| Video input | Webcams, RTSP/RTMP/HTTP cameras that reconnect on their own, and video files | `capture.py` |
| PPE detection | One YOLO model with 5 classes (Helmet, NoHelmet, Vest, NoVest, Person), batched across cameras | `detector.py` |
| Backends | PyTorch `.pt`, ONNX Runtime `.onnx` (CUDA, DirectML or CPU), TensorRT `.engine` | `detector.py`, `optimizer.py` |
| Tracking | Greedy IoU tracker, one per camera | `tracker.py` |
| Camera roles | `gate` (face recognition and gate line) or `zone` (violations only); each has an ERP `camera_code` | `config.py`, `web/server.py` |
| Gate | Foot point crossing a virtual line; check-in with vest link, or check-out with unlink; debounced | `gate.py` |
| Face ID | SCRFD and ArcFace (`buffalo_l`) on gate cameras only, matched against the ERP's `face_embedding` gallery | `faceid.py`, `identity.py` |
| Vest number | EasyOCR, digits only, confirmed by vote, looked up in the active vest links | `vest.py`, `identity.py` |
| Violation rules | Spoken reminder at 1.5 s; violation at 10 s without a hard hat or vest; identification; 60 s cooldown per person and item | `safety.py` |
| ERP sync | Outbox with event IDs; psycopg to Supabase as `steelsight_detection`; snapshots to Supabase Storage; burst alerts to the ERP API | `outbox.py`, `sync.py`, `erp_mapping.py` |
| Face enrolment | Picks up `face_embedding` PENDING rows, computes the vector, writes READY or FAILED | `sync.py`, `faceid.py` |
| Voice and beep | Vietnamese sentence on the laptop speaker (edge-tts, then SAPI); browser mp3 fallback; `winsound` beep | `tts.py`, `alarm.py`, `app.js` |
| Local history | SQLite: violations, gate log, active vest links, outbox | `db.py`, `storage.py` |
| Housekeeping, reports, Telegram | 30-day evidence cleanup, low-disk warning, daily Excel, optional Telegram | `maintenance.py`, `report.py`, `notify.py` |
| Login and licence | PBKDF2 accounts and four licence modes; **switched off in this demo build** (section 9) | `auth.py`, `license*.py` |

## 3. Architecture

```mermaid
flowchart LR
    subgraph Site[Demo laptop · Windows desktop app]
        GC[Gate camera] & ZC[Zone cameras] --> CW[CaptureWorker × N]
        CW --> EN[Engine thread<br/>batch YOLO, tracker]
        EN -->|gate only| FS[FaceService<br/>InsightFace]
        EN --> VS[VestService<br/>EasyOCR]
        EN --> GM[GateMonitor<br/>line crossing]
        EN --> SM[SafetyMonitor<br/>1.5 s reminder, 10 s violation]
        GM -->|link / unlink| LB[(LinkBook<br/>active vest links)]
        VS -->|vest number → worker| LB
        GM & SM --> OB[(Outbox<br/>SQLite)]
        SM --> SP[Speaker · beep]
        SM & GM --> LOC[(Local history<br/>SQLite + JPEGs)]
        OB --> SY[ErpSync threads]
        EN --> WEB[FastAPI + dashboard]
    end
    SY -->|psycopg · TLS · steelsight_detection| PG[(Supabase PostgreSQL<br/>check_in, ppe_linking,<br/>violation, face_embedding)]
    SY -->|HTTPS| ST[(Supabase Storage<br/>snapshots, face photos)]
    SY -->|HTTPS · X-Api-Key| ERP[ERP on Render<br/>/api/v1/detection/alerts]
    PG -->|READY embeddings, vests,<br/>cameras, active links| SY
    ERP --- PG
```

Face recognition and OCR run on their own threads, so slow models never hold up the YOLO loop. The engine, the web layer and the sync threads share data only through thread-safe structures and SQLite.

## 4. Per-frame pipeline

For each new frame from camera *i*, the engine:

1. Runs YOLO on up to `BATCH_MAX` frames in one batch.
2. Tracks people, and attaches NoHelmet and NoVest boxes, and Helmet and Vest boxes, to each person.
3. **Gate camera only:** queues head crops for face recognition and reads back confirmed identities.
4. Queues vest crops for OCR. A confirmed vest number gives the worker who is linked to it now.
5. **Gate camera only:** `GateMonitor.process` checks for line crossings and records check-ins and check-outs (section 6).
6. `SafetyMonitor.process` applies the violation rules (section 5). Each new violation is:
   - saved locally with its photo;
   - announced with a beep and the speaker;
   - pushed to the dashboard;
   - turned into ERP rows in the outbox;
   - counted towards a burst alert.
7. Draws and streams the annotated frame.

## 5. Violation rules

The rules are in `SafetyMonitor` (`safety.py`) and apply to every camera, the gate included.

- **Timers.** Each tracked person has a timer for each item, and it resets whenever that item is seen on them. A hard hat counts only when its centre is in the top 35% of the person box (`HELMET_HEAD_ZONE`), so one carried in a hand doesn't count. A remembered vest number doesn't count as wearing a vest. A person under 40 px tall isn't judged.
- **Quick reminder.** After `EARLY_WARNING_SECONDS` (1.5 s) with no sighting, the speaker says "Vui lòng đội mũ bảo hộ.", "Vui lòng mặc áo phản quang." or both together.
  - It's said once per person each time an item goes missing, and again only after the item has been seen and then lost.
  - Nothing is stored or sent to the ERP.
  - The three sentences are generated at startup, so they play straight away.
  - Switch: `EARLY_WARNING_ENABLED`.
- **Violation.** When `HELMET_MISSING_SECONDS` or `VEST_MISSING_SECONDS` (10 s) pass with no sighting, it's a violation: stored, sent to the ERP, and spoken with the person's identity.
- **Identification**, in order:

| Subject | When | Spoken |
| --- | --- | --- |
| `worker` | Face confirmed (gate camera), or a vest number with an active link | "Cảnh báo! Công nhân *{employee code}* không đội mũ bảo hộ." |
| `vest` | Vest number read but not linked to anyone | "Cảnh báo! Người mặc áo số *{n}* không đội mũ bảo hộ." |
| `intruder` | No vest and no identity | "Phát hiện người lạ xâm nhập … *{camera}*" |
| `unknown` | Wearing a vest whose number isn't read yet (waits up to 2 s) | Generic sentence |

- **Cooldown.** The same person and item is recorded at most once every `VIOLATION_COOLDOWN_SECONDS` (60 s), across all cameras.
- **Turning a local violation into ERP rows** (`erp_mapping.py`):

| Local type | ERP `violation_type` | Who |
| --- | --- | --- |
| `missing_helmet` | `NO_HARD_HAT` | Through the vest link (the ERP trigger fills `user_id`), or `user_id` from the face |
| `missing_vest` | `NO_VEST` | Same |
| `missing_both` | **Two rows:** `NO_HARD_HAT` and `NO_VEST`, sharing one photo | Same |
| `intruder` | `NO_VEST` | Empty, for HSE to assign |

Confidence is sent as 0 to 100 and the box as a % of the frame. The photo is uploaded to `detection-snapshots/violations/<day>/<id>.jpg`. Each row's `event_id` is derived from the local violation ID, so a retry never creates a duplicate.

- **Burst alert.** If a camera produces at least `BURST_VIOLATION_LIMIT` (5) ERP rows within `BURST_WINDOW_SECONDS` (60 s), the app queues `POST /api/v1/detection/alerts` with the count, window, time and camera code. It then stays quiet for a window. The ERP adds a 15-minute limit on HSE notices.

With `VEST_ID_ENABLED` false, the older rule set in `rules.py` is used instead. It reports on NoHelmet and NoVest boxes straight away, throttled by `VIOLATION_THROTTLE_SECONDS`.

## 6. Gate: check-in, vest link, check-out

The gate camera has `role: "gate"`, an ERP `code`, and a `gate_line` of three points as fractions of the frame. Points `a` and `b` define the line, and `inside` is any point on the site side. Draw it in Settings → Camera → *Vạch cổng*.

- **Crossing.** The foot point of each tracked person is compared with the line. Movement within `GATE_LINE_MARGIN` (2% of the frame) of the line is ignored. Changing side starts a crossing towards the inside (`in`) or the outside (`out`). Crossing back before the crossing is recorded cancels it.
- **Entering (`in`)** waits up to `GATE_IDENTIFY_SECONDS` (8 s) for:
  - **a confirmed face, which is required.** No face means nothing is recorded, and a notice appears on the dashboard;
  - **a confirmed vest number.** It's recorded without one if the time runs out.

  Then it saves a snapshot, updates the local link book, and queues a `gate_in` event. In one transaction, the sync:
  1. runs `close_stale_check_ins()`;
  2. closes any visit the worker left open, such as an exit nobody saw, as an estimate (`auto_closed`);
  3. ends the worker's old vest link, and the vest's old link;
  4. inserts the new `ppe_linking` row (the vest is matched by digits, so OCR `12` matches `V-012`);
  5. inserts `check_in` with `method FACE`, `face_similarity` 0 to 100, today's `shift_id`, the gate camera and zone, the vest link and the snapshot.
- **Leaving (`out`)** is recorded as soon as the person is identified, by face or by the vest number on their back. In the ERP it sets `check_out_at` on the open visit and `unlinked_at` on the active link.
- **Optional PPE wait (`GATE_REQUIRE_PPE`, off by default).**
  - On entry, the gate waits up to `GATE_PPE_WAIT_SECONDS` (5 s) from the crossing to see a hard hat **on the head** and a vest.
  - Either way the worker is checked in, with the crossing time.
  - If something is still missing, `check_in.note` says so, for example "Vào thiếu mũ bảo hộ".
  - The rule timers run separately. At 1.5 s he hears "Vui lòng đội mũ bảo hộ." If the hat is on within 10 s, there's no violation. After 10 s he gets the named alert and a `NO_HARD_HAT` row.
- **Repeats.** The same worker crossing the same way within `GATE_REPEAT_SECONDS` (30 s) is ignored.
- **Lunch.** Going out and coming back makes two visits, as the ERP intends. Each return can come with a different vest.

## 7. Identity data

- **Faces** come from the ERP.
  - The ERP queues a photo as a `face_embedding` PENDING row.
  - The sync downloads the photo from the `face-photos` bucket, or from a local path on a development machine. It finds the largest face, refuses one that matches another worker, and writes READY with a 512-d vector and `model_name = buffalo_l`, or FAILED with the reason.
  - Every 5 minutes, or on *Nạp lại dữ liệu ERP*, READY rows for active workers are loaded into the gallery.
  - The detection role may only read `employee_code`, not names, so the app shows and speaks employee codes.
- **Vest links** are kept locally in `active_links`, so they survive a restart and work offline. When nothing is waiting in the outbox, they're replaced by the ERP's active `ppe_linking` rows. A worker has at most one vest and a vest at most one worker.
- **Vests and cameras** are loaded from `ppe_vest` and `camera`. Settings shows whether each camera's code exists in the ERP.

## 8. Sync and outbox

| Lane | Events | Sent by |
| --- | --- | --- |
| `db` | `violation`, `gate_in`, `gate_out` | `erp-sync` thread, psycopg, one transaction per event, strictly in order |
| `api` | `alert` | `erp-api` thread, HTTPS. A sleeping ERP on Render never holds up the `db` lane |

- **Temporary failure** (network, timeout, HTTP 5xx, wrong API key): the event stays first in its lane and is retried with backoff of up to 60 s. The header chip shows *ERP: mất kết nối · chờ N*.
- **Rejected by the ERP** (unknown camera code, a constraint or trigger error, no permission): the event is marked failed and the lane moves on. Settings lists failed events, and *Gửi lại sự kiện bị từ chối* re-queues them once the cause is fixed.
- **Retries are safe.** Every insert uses `ON CONFLICT (event_id) DO NOTHING`, and every handler first checks whether its `event_id` already exists.
- **Every 10 minutes** the sync calls `close_stale_check_ins('Asia/Ho_Chi_Minh')`, as the ERP requires.
- **Permissions.** The SQL uses only the columns granted to `steelsight_detection` in the ERP's V1 and V2 migrations. The detection app never creates or alters ERP tables.

## 9. Configuration and security

- **Secrets** go only in a `.env` file beside the app or in `data/`, or in environment variables. `.env` is git-ignored. They are never written to `settings.json`, and the API never returns them.
  - `STEELSIGHT_DB_URL`: the Supabase session pooler URL for `steelsight_detection`, with `sslmode=require`.
  - `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`: Storage.
  - `STEELSIGHT_ERP_URL` and `STEELSIGHT_DETECTION_API_KEY`: the alert API. The key must match the ERP's.
- **Switch:** Settings → *Đồng bộ ERP*, saved as `erp_sync_enabled`. It's **off by default**. While it's off, no events are queued.
- **Other settings:** `QUICK_REFERENCE.md` lists every key.
- **Security in this build:**
  - Login and licence checks are bypassed on purpose (`DEMO_README.md`: this is a demo copy, not for shipping).
  - The server listens on `127.0.0.1` only.
  - `/api/cameras` returns RTSP URLs, which include camera passwords.

## 10. Comparison with the target architecture

| Topic | Status |
| --- | --- |
| Writes `check_in`, `ppe_linking`, `violation` to Supabase with `event_id` | **Done**, checked against the ERP's real migrations as `steelsight_detection` (`tests/erp_integration_check.py`, 20 of 20) |
| Local outbox, offline operation | **Done** |
| ERP violation types, confidence 0 to 100, box %, `camera_id` from `camera_code` | **Done** |
| Check-in at the gate only, with `shift_id`, `face_similarity`, zone and camera | **Done** |
| Check-out and vest unlink when leaving | **Done** |
| Face enrolment from the ERP queue | **Done** (the ERP doesn't yet upload face photos to a bucket; see section 11) |
| `close_stale_check_ins()` on a timer and before each check-in | **Done** |
| Snapshots in Supabase Storage | **Done** (bucket `detection-snapshots`, which must exist) |
| Burst alert to `/api/v1/detection/alerts` | **Done**; unit-tested only, not yet against a running ERP |
| Runtime | Windows desktop app, by decision. The diagram now says so instead of Docker |
| Gloves and harness | Not detected; the model has no such classes |
| `pytest` in CI | Tests exist (`python -m pytest`, 38 tests, no GPU needed); CI isn't set up for this repository |

## 11. Known issues and open items

1. **The ERP tags lunch exits early and late.** This is the open item in the ERP log. The plan is to change the ERP to judge a day by its first check-in and last check-out. That change belongs in the ERP repository.
2. **No face photo pipeline in the ERP yet.** The ERP has `app_user.face_file_path` and `face_embedding`, but no upload screen or bucket for face photos. Until it does, enrolment works only with a `source_file_path` that exists on the laptop.
3. **Storage buckets must be created.** Create private buckets `detection-snapshots` and `face-photos` (names configurable), or the ERP shows violations without photos. The rows are still written.
4. **Camera codes must match.** A camera whose `code` isn't in the ERP's `camera` table gets its violations rejected. They're listed in Settings and can be re-sent.
5. **Workers show employee codes, not names,** because the detection role can't read `full_name`.
6. **The daily Excel report** still leaves out worker and vest number.
7. **Camera-offline alerts** are still never sent.
8. **No intruder sound in the browser;** only the server speaker announces intruders.
9. **Login and licence checks are off** (section 9).
10. **Not run in this session with real cameras and GPU.** The engine, gate and sync logic are covered by tests and by the integration check against the ERP schema. A walk-through at the real gate is still needed to tune the line margin and timings.

## Document version

- Version 3.0, 6 November 2026: ERP sync, gate check-in and check-out, outbox and enrolment added.
- Version 2.0, earlier on 6 November 2026: rewritten from the code. Version 1.0, 3 October 2026: original.
