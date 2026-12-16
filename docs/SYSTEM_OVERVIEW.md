# SteelSight Detection: System Overview

This document describes the PPE detection software as the code stands today, in `steelsight/`. It is the detection half of Steelsight. The ERP half (`docs/erp_docs/`, repository `steelsight_erp`) runs on Render. The two share one Supabase database, as drawn in `steelsight_architecture_v2.drawio`.

## 1. Summary

SteelSight is a Windows desktop app that watches site cameras and does two jobs. Since the SRS of
23/11/2026 it reads no vest numbers (CR-01), sends no burst alerts (CR-02) and sends no messages
itself: the ERP does all of that.

1. **Gate check-in and check-out (CAM-01).** Only the attendance camera records attendance (BR-27).
   - A person is confirmed by face (InsightFace) after 2 matches at least 1 second apart, each with
     similarity 0.45 or more (BR-28).
   - No gate record today, or the last one is OUT: the scan is a **check-in**. The last record is IN and
     at least 5 minutes old: it's a **check-out**. Within 5 minutes the scan is ignored and the gate
     screen says when to scan again (BR-29).
2. **PPE violations.** On every camera, at any time of day (BR-40, CR-04), one YOLO model finds people,
   hard hats and vests.
   - After 1.5 s without an item, one spoken reminder ("Vui lòng đội mũ bảo hộ."). Nothing is stored (BR-42).
   - 10 s without a hard hat or 3 s without a vest becomes a violation (BR-43); both missing is **one**
     `NO_HARD_HAT_AND_VEST` violation (BR-45).
   - The violation goes to the ERP as `PENDING_REVIEW` with no person. A face the camera matched is sent
     only as a **suggestion** with its similarity (BR-47); the HSE Officer decides (BR-48). The ERP
     alerts the HSE Officer on duty for every violation by a database trigger (BR-54).

Every ERP write goes through a local **outbox** first (BR-74). The app keeps working with no internet,
and it sends what it saved, in order and without duplicates, once the connection is back.

The app runs on the demo laptop as a FastAPI server bound to `127.0.0.1:8765`. Its dashboard opens in a native window (pywebview and WebView2), or in a browser if that fails.

## 2. Capabilities

| Area | What the code does | Main module |
| --- | --- | --- |
| Video input | Webcams, RTSP/RTMP/HTTP cameras that reconnect on their own, and video files | `capture.py` |
| PPE detection | One YOLO model with 5 classes (Helmet, NoHelmet, Vest, NoVest, Person), batched across cameras | `detector.py` |
| Backends | PyTorch `.pt`, ONNX Runtime `.onnx` (CUDA, DirectML or CPU), TensorRT `.engine` | `detector.py`, `optimizer.py` |
| Tracking | Greedy IoU tracker, one per camera | `tracker.py` |
| Camera roles | `gate` (gate line) or `scanner` (kiosk) record attendance; `zone` checks PPE only; each has an ERP `camera_code` | `config.py`, `web/server.py` |
| Gate | Foot point crossing a virtual line, or a face kiosk; check-in or check-out; debounced | `gate/monitor.py`, `gate/scanner.py` |
| Face ID | SCRFD and ArcFace (`buffalo_l`) matched against the ERP's `face_embedding` gallery: attendance on gate cameras, suggestions on PPE cameras | `faceid.py`, `identity.py` |
| Violation rules | Reminder at 1.5 s; violation at 10 s (hard hat) or 3 s (vest); one type for both; 60 s cooldown per tracked person, item and camera | `safety/monitor.py` |
| ERP sync | Outbox with event IDs; psycopg to Supabase as `steelsight_detection`; photos to the `evidence-photos` bucket | `outbox.py`, `sync.py`, `mapping.py` |
| Face enrolment | Picks up `face_embedding` PENDING rows, computes the vector, writes READY or FAILED | `sync.py`, `faceid.py` |
| Voice and beep | Vietnamese sentence on the laptop speaker (edge-tts, then SAPI); browser mp3 fallback; `winsound` beep | `tts.py`, `alarm.py`, `app.js` |
| Local history | SQLite: violations, gate log, outbox | `db.py`, `storage.py` |
| Housekeeping, reports | 30-day evidence cleanup and warning below 5 GB free (BR-76), daily Excel | `maintenance.py`, `report.py` |
| Login | PBKDF2 accounts; **switched off in this demo build** (section 9) | `auth.py` |

## 3. Architecture

```mermaid
flowchart LR
    subgraph Site[Demo laptop · Windows desktop app]
        GC[Attendance camera CAM-01] & ZC[PPE cameras CAM-02..04] --> CW[CaptureWorker × N]
        CW --> EN[Engine thread<br/>batch YOLO, tracker]
        EN --> FS[FaceService<br/>InsightFace]
        EN --> GM[GateMonitor / ScannerMonitor<br/>check-in, check-out]
        EN --> SM[SafetyMonitor<br/>1.5 s reminder, 10 s / 3 s violation]
        GM & SM --> OB[(Outbox<br/>SQLite)]
        SM --> SP[Speaker · beep]
        SM & GM --> LOC[(Local history<br/>SQLite + JPEGs)]
        OB --> SY[ErpSync thread]
        EN --> WEB[FastAPI + dashboard]
    end
    SY -->|psycopg · TLS · steelsight_detection| PG[(Supabase PostgreSQL<br/>check_in, violation,<br/>face_embedding)]
    SY -->|HTTPS| ST[(Supabase Storage<br/>evidence-photos, face-photos)]
    PG -->|READY embeddings, cameras| SY
    PG -->|trigger: VIOLATION_ALERT| ERP[ERP on Render<br/>HSE review, Zalo]
```

Face recognition runs on its own thread, so a slow model never holds up the YOLO loop. The engine, the web layer and the sync threads share data only through thread-safe structures and SQLite.

## 4. Per-frame pipeline

For each new frame from camera *i*, the engine:

1. Runs YOLO on up to `BATCH_MAX` frames in one batch.
2. Tracks people, and attaches NoHelmet and NoVest boxes, and Helmet and Vest boxes, to each person.
3. Queues head crops for face recognition (gate cameras, and PPE cameras while `FACE_ON_PPE_CAMERAS` is on) and reads back confirmed identities.
4. **Gate camera only:** `GateMonitor.process` checks for line crossings and records check-ins and check-outs (section 6).
5. `SafetyMonitor.process` applies the violation rules (section 5). Each new violation is:
   - saved locally with its photo;
   - announced with a beep and the speaker;
   - pushed to the dashboard;
   - turned into one ERP row in the outbox.
6. Draws and streams the annotated frame.

## 5. Violation rules

The rules are in `SafetyMonitor` (`safety/monitor.py`) and apply to every camera, the gate included, at any time of day (BR-40).

- **Timers.** Each tracked person has a timer for each item, and it resets whenever that item is seen on them (BR-43). A hard hat counts only when its centre is in the top 35% of the person box (`HELMET_HEAD_ZONE`), so one carried in a hand doesn't count. A person under 40 px tall isn't judged (BR-41).
- **Quick reminder (BR-42).** After `EARLY_WARNING_SECONDS` (1.5 s) with no sighting, the speaker says "Vui lòng đội mũ bảo hộ.", "Vui lòng mặc áo phản quang." or both together. It's said once each time an item goes missing; nothing is stored or sent to the ERP.
- **Violation (BR-43, BR-45).** `HELMET_MISSING_SECONDS` (10 s) without a hard hat or `VEST_MISSING_SECONDS` (3 s) without a vest is a violation: stored, sent to the ERP, and announced as "Cảnh báo! Có người không đội mũ bảo hộ tại *{camera}*." Nobody is named.
- **Cooldown (BR-44).** The same tracked person with the same missing item on the same camera is recorded at most once every `VIOLATION_COOLDOWN_SECONDS` (60 s).
- **Suggestion (BR-47).** If the person's face was confirmed on that camera, the violation carries `worker_id` and `suggestion_similarity`. It's shown on the dashboard as "Gợi ý: …", never as a decision.
- **Turning a local violation into an ERP row** (`erp/mapping.py`):

| Local type | ERP `violation_type` | Person |
| --- | --- | --- |
| `missing_helmet` | `NO_HARD_HAT` | `suggested_user_id` + `suggestion_similarity` (0 to 1) when a face matched, otherwise empty |
| `missing_vest` | `NO_VEST` | Same |
| `missing_both` | `NO_HARD_HAT_AND_VEST` (one row) | Same |
| `intruder` (older history only) | `NO_VEST` | Same; the HSE Officer can confirm a stranger |

`user_id`, `review_status` and `subject` are never written: the ERP trigger starts every violation as `PENDING_REVIEW` with no person and takes the zone from the camera (BR-48). Confidence is sent as 0 to 100 and the box as a % of the frame. The photo is uploaded to `evidence-photos/violations/<day>/<id>.jpg`. The row's `event_id` is derived from the local violation ID, so a retry never creates a duplicate. For a CAM-02 violation the ERP itself suggests the person CAM-01 recorded within 30 seconds (BR-46).

## 6. Gate: check-in and check-out

The gate camera has `role: "gate"`, an ERP `code`, and a `gate_line` of three points as fractions of the frame. Points `a` and `b` define the line, and `inside` is any point on the site side. Draw it in Settings → Camera → *Vạch cổng*. A face kiosk (`role: "scanner"`) needs no line.

- **Crossing.** The foot point of each tracked person is compared with the line. Movement within `GATE_LINE_MARGIN` (2% of the frame) of the line is ignored. Changing side starts a crossing towards the inside (`in`) or the outside (`out`). Crossing back before the crossing is recorded cancels it.
- **Entering (`in`)** needs a confirmed face within `GATE_IDENTIFY_SECONDS` (8 s). No face means nothing is recorded, and a notice appears on the dashboard. Then it saves a snapshot and queues a `gate_in` event. In one transaction, the sync:
  1. runs `close_stale_check_ins()`;
  2. closes any visit the worker left open, such as an exit nobody saw (`auto_closed`);
  3. inserts `check_in` with `method FACE`, `face_similarity` 0 to 100, the person's shift if it starts at most 60 minutes later (BR-30), the gate camera and zone, and the snapshot.
- **Leaving (`out`)** is recorded as soon as the face is confirmed. In the ERP it sets `check_out_at` on the open visit.
- **Kiosk (BR-29).** The last record today decides: none or OUT is a check-in; IN and at least `SCANNER_TOGGLE_SECONDS` (5 minutes) old is a check-out; sooner is ignored, and the screen says "có thể quét lại từ HH:MM".
- **Optional PPE wait (`GATE_REQUIRE_PPE`).** On entry, the gate waits up to `GATE_PPE_WAIT_SECONDS` (5 s) from the crossing to see a hard hat **on the head** and a vest. Either way the worker is checked in with the crossing time; if something is still missing, `check_in.note` says so, for example "Vào thiếu mũ bảo hộ". The rule timers run separately.
- **Repeats.** The same worker crossing the same way within `GATE_REPEAT_SECONDS` (30 s) is ignored.
- **Breaks.** Going out and coming back makes two visits on the same shift, as the ERP intends.
- **Messages.** The app sends none. The ERP saves every notice in the web app and then sends it on Zalo (BR-15).

## 7. Identity data

- **Faces** come from the ERP.
  - The ERP queues a photo as a `face_embedding` PENDING row.
  - The sync downloads the photo from the `face-photos` bucket, or from a local path on a development machine. It finds the largest face, refuses one that matches another worker (BR-12), and writes READY with a 512-d vector and `model_name = buffalo_l`, or FAILED with the reason.
  - Every 5 minutes, or on *Nạp lại dữ liệu ERP*, READY rows for active workers are loaded into the gallery, with full names (ERP V13). A copy is kept on disk for offline start.
- **Cameras** are loaded from `camera`. Settings shows whether each camera's code exists in the ERP.

## 8. Sync and outbox

All events go through one lane, `db` (`violation`, `gate_in`, `gate_out`), sent by the `erp-sync` thread with psycopg, one transaction per event, strictly in order. Events left in the old `api` (burst alert) and `tg` (Telegram) lanes by an older version are deleted when sync starts.

- **Temporary failure** (network, timeout, HTTP 5xx): the event stays first in the lane and is retried with backoff of up to 60 s (BR-74). The header chip shows *ERP: mất kết nối · chờ N*.
- **Rejected by the ERP** (unknown camera code, a constraint or trigger error, no permission): the event is marked failed and the lane moves on. Settings lists failed events, and *Gửi lại sự kiện bị từ chối* re-queues them once the cause is fixed.
- **Retries are safe.** Every insert uses `ON CONFLICT (event_id) DO NOTHING`, and every handler first checks whether its `event_id` already exists.
- **Every 10 minutes** the sync calls `close_stale_check_ins('Asia/Ho_Chi_Minh')`, as the ERP requires.
- **Permissions.** The SQL uses only the columns granted to `steelsight_detection` (V1, V2, V13 and V21 of the ERP). The detection app never creates or alters ERP tables.

## 9. Configuration and security

- **Secrets** go only in a `.env` file beside the app or in `data/`, or in environment variables. `.env` is git-ignored. They are never written to `settings.json`, and the API never returns them.
  - `STEELSIGHT_DB_URL`: the Supabase session pooler URL for `steelsight_detection`, with `sslmode=require`.
  - `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`: Storage.
  - `SUPABASE_EVIDENCE_BUCKET` (default `evidence-photos`) and `SUPABASE_FACE_BUCKET` (default `face-photos`): the same names as the ERP's.
- **Switch:** Settings → *Đồng bộ ERP*, saved as `erp_sync_enabled`. It's **off by default**. While it's off, no events are queued.
- **Other settings:** `QUICK_REFERENCE.md` lists every key.
- **Security in this build:**
  - Login checks are bypassed on purpose (`DEMO_README.md`: this is a demo copy, not for shipping).
  - The server listens on `127.0.0.1` only.
  - `/api/cameras` returns RTSP URLs, which include camera passwords.

## 10. Comparison with the SRS (23/11/2026)

| Topic | Status |
| --- | --- |
| Writes `check_in` and `violation` to Supabase with `event_id` | **Done**, checked against the ERP's real migrations V1 to V22 as `steelsight_detection` (`tests/erp_integration_check.py`, 21 of 21) |
| One violation for both items, suggestion instead of a person (BR-45, BR-47, BR-48, CR-05, CR-06) | **Done** |
| No vest numbers (CR-01), no burst alert (CR-02), no Telegram | **Done** |
| Timers 1.5 s / 10 s / 3 s, cooldown 60 s per tracked person and camera (BR-42 to BR-44) | **Done** |
| Face confirmed by 2 matches 1 s apart (BR-28); kiosk IN/OUT with 5 minutes (BR-29) | **Done** |
| Attach to a shift at most 60 minutes before it (BR-30, CR-17) | **Done** (the ERP trigger applies the same window) |
| Local outbox, offline operation, retry up to 60 s (BR-74) | **Done** |
| Login: PBKDF2, 12-hour session, 15-minute lock after 5 failures (BR-73) | **Done** in `auth.py`; still bypassed in this demo build |
| Camera reconnect every 5 s (BR-75) | **Done**; a camera shows Offline as soon as frames stop, not after 10 s |
| Clock on the gate screen (CR-22) | **Done** |
| Spoken reminder at CAM-02, screen highlight only at CAM-03/04 (BR-42) | Partly: every non-gate camera speaks; there is no separate CAM-02 role yet |
| Gloves and harness | Out of scope (OR-04) |

## 11. Known issues and open items

1. **The ERP tags lunch exits early and late.** This is the open item in the ERP log. The plan is to change the ERP to judge a day by its first check-in and last check-out. That change belongs in the ERP repository.
2. **No face photo pipeline in the ERP yet.** The ERP has `app_user.face_file_path` and `face_embedding`, but no upload screen or bucket for face photos. Until it does, enrolment works only with a `source_file_path` that exists on the laptop.
3. **Storage buckets.** The app creates the private `evidence-photos` bucket on the first upload; `face-photos` comes from the ERP setup. Without Storage settings the rows are still written, without photos.
4. **Camera codes must match.** A camera whose `code` isn't in the ERP's `camera` table gets its violations rejected. They're listed in Settings and can be re-sent.
5. **Old settings files.** A `settings.json` saved by an older version may still hold `snapshot_bucket: detection-snapshots` or `scanner_toggle_seconds: 15`; those values override the new defaults until changed.
6. **The daily Excel report** still leaves out the suggested person.
7. **Camera-offline alerts** are still never sent.
8. **Old vest code** was deleted on 13/12/2026 (ADR-123). The unused columns `violations.vest_number` and `gate_events.vest_code` remain so old local databases still open.
9. **Login checks are off** (section 9).
10. **Not run in this session with real cameras and GPU.** The engine, gate and sync logic are covered by tests and by the integration check against the ERP schema. A walk-through at the real gate is still needed to tune the line margin and timings.

## Document version

- Version 4.0, 23 November 2026: matched to the SRS of 23/11/2026 (no vest numbers, no burst alert, no Telegram; suggestions; one type for both items; SRS timings).
- Version 3.0, 6 November 2026: ERP sync, gate check-in and check-out, outbox and enrolment added.
- Version 2.0, earlier on 6 November 2026: rewritten from the code. Version 1.0, 3 October 2026: original.
