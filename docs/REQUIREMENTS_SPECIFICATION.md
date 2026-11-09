# SteelSight Detection: Requirements Specification

## 1. Introduction

### 1.1 Purpose

This document lists the requirements of the SteelSight PPE detection software and records, for each one, whether the current code meets it. It replaces version 1.0, whose requirements were written before face ID, vest OCR and the timer rules existed.

### 1.2 Scope

The detection software watches site cameras, finds people missing a hard hat or vest, names them by face or vest number, records violations and check-ins, and alerts on-site staff. The Steelsight ERP (`docs/erp_docs/`) is out of scope, except for the integration requirements in section 4.

### 1.3 Status values

| Status | Meaning |
| --- | --- |
| **Met** | The code does this today |
| **Partial** | The code does some of it; the note says what is missing |
| **Not met** | Required, but not in the code |
| **Disabled** | The code exists but is switched off in this build |

### 1.4 Terms

| Term | Meaning |
| --- | --- |
| PPE | Personal protective equipment: here, hard hat and high-visibility vest |
| Track | A person followed across frames by one camera's tracker, with an integer ID |
| Check-in | The first face recognition of a worker on a given day, stored with their PPE state |
| Vest link | The day's association between a vest number and a worker |
| Cooldown | The minimum time between two records of the same person and missing item |

## 2. Functional requirements

### 2.1 Video input

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-1.1 | Accept webcams by index, RTSP/RTMP/HTTP streams, and video files | Met | `capture.py` |
| FR-1.2 | Always process the newest frame, without building a buffer delay | Met | One-slot buffer; RTSP opened with `nobuffer`, `low_delay`, TCP |
| FR-1.3 | Reconnect a dropped live stream without user action | Met | Retries every 2 s with no limit |
| FR-1.4 | Add, remove, test and list cameras from the UI | Met | `/api/cameras`, `/api/cameras/test` |
| FR-1.5 | Find IP cameras on the local network | Met | ONVIF WS-Discovery and a port-554 scan, then each URL is probed |
| FR-1.6 | Replace one camera with a video file for testing | Partial | `Engine.open_video` exists, but no API or UI calls it |
| FR-1.7 | Report each camera as online or offline | Met | `stats[i].online` over the WebSocket |
| FR-1.8 | Alert when a camera goes offline | Not met | The Telegram notifier expects such an alert, but nothing creates one |

### 2.2 Detection

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-2.1 | Detect Helmet, NoHelmet, Vest, NoVest and Person | Met | Class names read from the model file |
| FR-2.2 | Detect gloves and safety harness | Not met | Required by the ERP (`NO_GLOVES`, `NO_HARNESS`); no such classes in the model |
| FR-2.3 | Use one model for every camera, in one batch | Met | Up to `BATCH_MAX` (4) frames per forward pass |
| FR-2.4 | Run on PyTorch, ONNX Runtime or TensorRT, chosen by file extension | Met | DirectML for ONNX on AMD and Intel GPUs |
| FR-2.5 | Always start with a working model when the chosen one fails | Met | Falls back to the `.pt` with the same name, then `yolo26n.pt` |
| FR-2.6 | Switch model while running | Met | `/api/model` |
| FR-2.7 | Export to ONNX and to TensorRT from the UI | Met | `/api/export`; TensorRT needs CUDA |
| FR-2.8 | Confidence threshold and input size adjustable | Met | Settings screen |

### 2.3 Tracking

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-3.1 | Give each person a stable ID within a camera | Met | Greedy IoU; tracks dropped after 30 frames unseen |
| FR-3.2 | Keep the same ID for a person across cameras | Not met | Cross-camera identity comes only from face or vest number |
| FR-3.3 | Keep IDs across an engine restart | Not met | IDs restart at 1 |

### 2.4 Violation rules

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-4.1 | Raise a violation only after an item has been missing continuously for a set time | Met | 10 s each for hard hat and vest |
| FR-4.1a | Give a quick spoken reminder before it becomes a violation | Met | 1.5 s, once per missing episode, not stored |
| FR-4.2 | Clear the timer as soon as the item is seen | Met | Positive box only; a remembered vest number doesn't count |
| FR-4.3 | Don't judge people too small to see clearly | Met | Under 40 px tall |
| FR-4.4 | Combine missing hard hat and missing vest into one critical violation | Met | `missing_both` |
| FR-4.5 | Report an unidentified person with no vest as an intruder | Met | `intruder`, critical |
| FR-4.6 | Record the same person and item at most once per cooldown, across all cameras | Met | 60 s, keyed on track, worker ID and vest number |
| FR-4.7 | Wait briefly for OCR before alerting about an unknown vest wearer | Met | Up to 2 s |
| FR-4.8 | Store the real detection confidence | Partial | Taken from the NoHelmet or NoVest box. Timer-only violations store the YOLO threshold instead |
| FR-4.9 | Make the rule timings adjustable from the UI | Met | Hard hat, vest and cooldown seconds on the settings screen |

### 2.5 Identification

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-5.1 | Faces are enrolled in the ERP; detection computes the vector | Met | `face_embedding` PENDING → READY or FAILED (`sync.process_enrolments`) |
| FR-5.2 | Refuse a face that already belongs to another worker | Met | Checked against the gallery at the match threshold |
| FR-5.3 | Recognise enrolled workers without slowing detection | Met | Separate thread; 2 votes at cosine ≥ 0.45 |
| FR-5.4 | Recognise faces only at the gate camera | Met | Cameras with `role: gate` |
| FR-5.5 | Read the vest number from a distance | Met | EasyOCR, digits only, 1 to 4 digits, 2 matching reads |
| FR-5.6 | Link the vest to the worker when they enter | Met | Gate `in`: face and vest number → `ppe_linking` |
| FR-5.7 | Unlink the vest when they leave | Met | Gate `out`, identified by face or by the vest number on the back → `unlinked_at` |
| FR-5.8 | One vest per worker and one worker per vest at a time | Met | Locally (`LinkBook`) and in the ERP (old links ended in the same transaction) |
| FR-5.9 | Name the worker on every violation where possible | Met | Through the active vest link (ERP trigger), or the face on the gate camera |
| FR-5.10 | Link or unlink a vest by hand | Not met | Belongs in the ERP; detection no longer has a manual endpoint |
| FR-5.11 | Show worker names | Partial | The detection role can read only `employee_code` |

### 2.6 Gate check-in and check-out

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-6.1 | Tell entering from leaving at one gate camera | Met | Virtual line with an inside point; dead band; stepping back cancels |
| FR-6.2 | Record a check-in when an enrolled worker enters | Met | `check_in` with `method FACE`, `face_similarity`, `shift_id`, camera, zone, vest link, snapshot |
| FR-6.3 | Record a check-out when they leave, including for lunch | Met | `check_out_at`; each return is a new visit |
| FR-6.4 | Recover from a missed exit | Met | The next entry closes the open visit as `auto_closed`; `close_stale_check_ins()` closes it after the day |
| FR-6.5 | Ignore repeated crossings | Met | Same worker and direction within 30 s |
| FR-6.6 | Show the day's gate log | Met | Workers & Gate tab, `/api/attendance` |
| FR-6.7 | Record the PPE worn on arrival | Met (optional) | `gate_require_ppe`: waits up to 5 s for the hard hat and vest, then checks in anyway and writes what was missing to `check_in.note`. Reminder at 1.5 s and violation at 10 s still apply |
| FR-6.9 | A hard hat carried in the hand doesn't count as worn | Met | Its centre must be in the top 35% of the person box |
| FR-6.8 | Late and early tags that allow a lunch break | Not met (ERP) | ERP change: judge by the first check-in and last check-out of the day |

### 2.7 Alerts

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-7.1 | Speak a Vietnamese alert naming the worker, vest number or camera | Met | Server speaker; edge-tts with cache, then SAPI. Windows only |
| FR-7.2 | Don't repeat the same sentence too often | Met | 8 s per sentence |
| FR-7.3 | Play an alert in the browser when the server didn't speak | Partial | mp3 for the three missing-PPE types; no intruder sound |
| FR-7.4 | Show new violations on the dashboard immediately | Met | WebSocket, every 0.5 s |
| FR-7.5 | Beep on the server | Met | `winsound`; Windows only |
| FR-7.6 | Send violations to Telegram with the photo | Met | Off by default; 30 s per camera and type |
| FR-7.7 | Alert HSE when violations come in bursts | Met | `POST /api/v1/detection/alerts` and a dashboard popup, when one camera reaches 5 ERP rows in 10 minutes |

### 2.8 Records and reports

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-8.1 | Store every violation with type, severity, time, camera, confidence, photo and identity | Met | `violations` table |
| FR-8.2 | Save a cropped photo of each violation | Met | 15% padding, organised by year and day |
| FR-8.3 | Store the detection box | Met | Sent to the ERP as % of the frame |
| FR-8.4 | Show violation history with photos and identity | Met | History tab shows the worker or vest number |
| FR-8.5 | Delete old evidence and rows automatically | Met | 30 days by default |
| FR-8.6 | Warn when the disk is nearly full | Met | Below 5 GB free |
| FR-8.7 | Build a daily Excel report with photos | Partial | Built at 01:00 for the day before; leaves out worker and vest number |
| FR-8.8 | Email the daily report | Met | SMTP, off by default |
| FR-8.9 | Write every violation to the ERP | Met | Outbox → `violation` with `event_id`, snapshot in Supabase Storage |

### 2.9 Access and licensing

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-9.1 | Require sign-in for every page and API | Disabled | Middleware returns before checking |
| FR-9.2 | Store passwords as salted slow hashes | Met | PBKDF2-HMAC-SHA256, 200,000 iterations |
| FR-9.3 | Lock out repeated failed sign-ins | Met (unused) | After 5 failures, doubling from 5 s up to 15 min |
| FR-9.4 | Enforce a licence | Disabled | `license_mode` defaults to `off`, and the middleware is bypassed |

## 3. Non-functional requirements

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| NFR-1 | Stay responsive when a model or camera fails | Met | Errors are caught per step; the raw video keeps streaming |
| NFR-2 | Face and OCR models must never slow the detection loop | Met | Bounded queues, one pending job per track |
| NFR-3 | Run on machines without an NVIDIA GPU | Met | CPU, or DirectML for ONNX |
| NFR-4 | Install on a new Windows machine with one script | Met | `setup.bat` |
| NFR-5 | Package as a program that needs no Python | Partial | `.exe` builds, but it downloads the face and OCR models on its first run |
| NFR-6 | Keep user data across reinstalls of the packaged app | Met | `%PROGRAMDATA%\SteelSight` |
| NFR-7 | Keep secrets out of API responses | Partial | ERP, SMTP and Telegram secrets are never returned; `/api/cameras` still returns RTSP URLs with passwords |
| NFR-8 | Store secrets outside plain-text settings | Partial | ERP secrets are only in `.env` or environment variables; SMTP, Telegram and camera passwords are still in `settings.json` and `cameras.json` |
| NFR-9 | Survive a crash without corrupting data | Met | SQLite WAL; atomic writes of `settings.json` |
| NFR-10 | Never lose an ERP event while offline | Met | SQLite outbox, in-order retry, safe repeats by `event_id` |
| NFR-11 | Vietnamese user interface | Met | UI, alerts and reports are in Vietnamese |
| NFR-12 | Automated tests for the rules and sync | Met | `pytest`, 60 test cases, no GPU or database; plus `tests/erp_integration_check.py` against the real ERP schema |
| NFR-13 | Performance targets | Not specified | No measured benchmarks are recorded. Version 1.0's figures (RTX 3050 Ti) weren't re-measured and are dropped |

## 4. ERP integration requirements

These come from `steelsight_architecture_v2.drawio` and `docs/erp_docs/`. INT-2 to INT-7 were checked against the ERP's real migrations (V1 to V9 plus RLS), connected as `steelsight_detection`, with `tests/erp_integration_check.py` (20 of 20 checks).

| ID | Requirement | Status |
| --- | --- | --- |
| INT-1 | Runtime | Changed by decision: a Windows desktop app instead of Docker; the diagram is updated |
| INT-2 | Write to Supabase PostgreSQL through the session pooler with psycopg, as the limited detection role | Met |
| INT-3 | Never create or alter ERP tables | Met (local tables are in SQLite only) |
| INT-4 | `violation` rows with `camera_id`, ERP types, confidence 0 to 100, box %, `snapshot_path`, `event_id` | Met |
| INT-5 | `check_in` rows with `method FACE`, `face_similarity`, `shift_id`, snapshot, `event_id` | Met |
| INT-6 | `ppe_linking` rows with `linked_at` and `unlinked_at` against `ppe_vest` | Met |
| INT-7 | Process the ERP face enrolment queue | Met (needs the ERP to upload photos to `face-photos`) |
| INT-8 | Local outbox, safe resend by `event_id` | Met |
| INT-9 | Snapshots to Supabase Storage; enrolment photos downloaded from it | Met (buckets must exist) |
| INT-10 | Burst alerts with `POST /api/v1/detection/alerts` and `X-Api-Key` | Met in code and unit tests; not yet run against a live ERP |
| INT-11 | `close_stale_check_ins()` on a timer and before each check-in | Met |
| INT-12 | Tests runnable without a GPU | Met (`pytest`); not yet wired into CI |

## 5. Constraints and assumptions

- **Platform.** Windows 10 or 11 for the full feature set. Audio, the desktop window and the `.exe` are Windows-only. Ubuntu scripts exist for development.
- **Python.** 3.10, as installed by `setup.ps1`.
- **Hardware.** An NVIDIA GPU is needed for TensorRT and recommended for everything else. The ERP plan names an RTX 4060 with 6 GB on the demo laptop.
- **Cameras.** Fixed position and good enough resolution that faces reach 36 px and vest number areas 48 px.
- **Vests.** A number of 1 to 4 digits printed large on the vest.
- **Network.** Internet is needed on first run to download the InsightFace and EasyOCR models, and the first time edge-tts speaks each sentence.
- **Database.** Local SQLite always. The ERP's Supabase database, with secrets in `.env`, when sync is on.
- **ERP data.** Cameras and vests exist in the ERP; vest numbers are printed large, front and back.

## Document control

- Version 3.0, 6 November 2026: ERP sync, gate and enrolment requirements updated. Version 2.0: as-built rewrite.
