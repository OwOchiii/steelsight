# SteelSight Detection: Requirements Specification

## 1. Introduction

### 1.1 Purpose

This document lists the requirements of the SteelSight PPE detection software and records, for each one, whether the current code meets it. It replaces version 1.0, whose requirements were written before face ID and the timer rules existed. Since version 4.0 the SRS of 23/11/2026 is the source of truth: no vest numbers (CR-01), no burst alerts (CR-02), no Telegram.

### 1.2 Scope

The detection software watches site cameras, finds people missing a hard hat or vest, records check-ins by face and violations for HSE review (with a suggested person when a face matched), and alerts on-site staff. The Steelsight ERP (`docs/erp_docs/`) is out of scope, except for the integration requirements in section 4.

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
| Suggestion | The person whose face the camera matched, sent with its similarity; never a decision (SRS BR-47) |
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
| FR-1.8 | Alert when a camera goes offline | Partial | Shown Offline on the dashboard and reconnected every 5 s (SRS BR-75); no separate alert |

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
| FR-3.2 | Keep the same ID for a person across cameras | Not met | Cross-camera identity comes only from a matched face |
| FR-3.3 | Keep IDs across an engine restart | Not met | IDs restart at 1 |

### 2.4 Violation rules

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-4.1 | Raise a violation only after an item has been missing continuously for a set time | Met | 10 s for a hard hat, 3 s for a vest (SRS BR-43) |
| FR-4.1a | Give a quick spoken reminder before it becomes a violation | Met | 1.5 s, once per missing episode, not stored |
| FR-4.2 | Clear the timer as soon as the item is seen | Met | Positive box only |
| FR-4.3 | Don't judge people too small to see clearly | Met | Under 40 px tall |
| FR-4.4 | Combine missing hard hat and missing vest into one violation | Met | `missing_both`, sent as `NO_HARD_HAT_AND_VEST` (SRS BR-45) |
| FR-4.5 | Leave strangers to the HSE Officer | Met | No `intruder` guess any more; HSE confirms a stranger in the ERP (SRS BR-52) |
| FR-4.6 | Record the same tracked person and item at most once per cooldown on each camera | Met | 60 s (SRS BR-44) |
| FR-4.8 | Store the real detection confidence | Partial | Taken from the NoHelmet or NoVest box. Timer-only violations store the YOLO threshold instead |
| FR-4.9 | Make the rule timings adjustable from the UI | Met | Hard hat, vest and cooldown seconds on the settings screen |

### 2.5 Identification

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-5.1 | Faces are enrolled in the ERP; detection computes the vector | Met | `face_embedding` PENDING → READY or FAILED (`sync.process_enrolments`) |
| FR-5.2 | Refuse a face that already belongs to another worker | Met | Checked against the gallery at the match threshold |
| FR-5.3 | Recognise enrolled workers without slowing detection | Met | Separate thread; 2 votes at cosine ≥ 0.45 |
| FR-5.4 | Confirm a face by 2 matches at least 1 s apart (SRS BR-28) | Met | Gate and scanner cameras for attendance |
| FR-5.5 | Suggest the person on PPE cameras | Met | Face matching on PPE cameras (`FACE_ON_PPE_CAMERAS`); sent as `suggested_user_id` + similarity (SRS BR-47) |
| FR-5.6 | Never decide who violated | Met | No `user_id` is written; the ERP starts every violation `PENDING_REVIEW` (SRS BR-48) |
| FR-5.7 | Vest numbers | Removed | SRS CR-01; see ADR-123 |
| FR-5.11 | Show worker names | Met | Full names readable since ERP V13 |

### 2.6 Gate check-in and check-out

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-6.1 | Tell entering from leaving at one gate camera | Met | Virtual line with an inside point; dead band; stepping back cancels |
| FR-6.2 | Record a check-in when an enrolled worker enters | Met | `check_in` with `method FACE`, `face_similarity`, `shift_id`, camera, zone, snapshot |
| FR-6.3 | Record a check-out when they leave, including for lunch | Met | `check_out_at`; each return is a new visit |
| FR-6.4 | Recover from a missed exit | Met | The ERP flags the visit Incomplete 20 minutes after the shift and closes it 4 hours after (`close_stale_check_ins()`, SRS BR-35); the next entry closes an open visit as `auto_closed` |
| FR-6.5 | Ignore repeated crossings and scans | Met | Gate line: same worker and direction within 30 s. Kiosk: within 5 minutes, and the screen says when to scan again (SRS BR-29) |
| FR-6.6 | Show the day's gate log | Met | Workers & Gate tab, `/api/attendance` |
| FR-6.7 | Record the PPE worn on arrival | Met (optional) | `gate_require_ppe`: waits up to 5 s for the hard hat and vest, then checks in anyway and writes what was missing to `check_in.note`. Reminder at 1.5 s and violation at 10 s (hard hat) or 3 s (vest) still apply |
| FR-6.9 | A hard hat carried in the hand doesn't count as worn | Met | Its centre must be in the top 35% of the person box |
| FR-6.8 | Late and early tags that allow a lunch break | Met (ERP) | The ERP pays the overlap of all visits with the shift (SRS BR-31 to BR-33) |

### 2.7 Alerts

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-7.1 | Speak a Vietnamese alert naming the camera, never a person | Met | Server speaker; edge-tts with cache, then SAPI. Windows only |
| FR-7.2 | Don't repeat the same sentence too often | Met | 8 s per sentence |
| FR-7.3 | Play an alert in the browser when the server didn't speak | Met | mp3 for the three missing-PPE types |
| FR-7.4 | Show new violations on the dashboard immediately | Met | WebSocket, every 0.5 s |
| FR-7.5 | Beep on the server | Met | `winsound`; Windows only |
| FR-7.6 | Alert HSE for each violation | Met by the ERP | A database trigger alerts the HSE Officer on duty (SRS BR-54); Telegram and burst alerts are removed (CR-02) |

### 2.8 Records and reports

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-8.1 | Store every violation with type, severity, time, camera, confidence, photo and identity | Met | `violations` table |
| FR-8.2 | Save a cropped photo of each violation | Met | 15% padding, organised by year and day |
| FR-8.3 | Store the detection box | Met | Sent to the ERP as % of the frame |
| FR-8.4 | Show violation history with photos and the suggestion | Met | History shows "Gợi ý: <name>" when a face matched |
| FR-8.5 | Delete old evidence and rows automatically | Met | 30 days by default |
| FR-8.6 | Warn when the disk is nearly full | Met | Below 5 GB free |
| FR-8.7 | Build a daily Excel report with photos | Partial | Built at 01:00 for the day before; leaves out the suggested person |
| FR-8.8 | Email the daily report | Met | SMTP, off by default |
| FR-8.9 | Write every violation to the ERP | Met | Outbox → `violation` with `event_id`, snapshot in Supabase Storage |

### 2.9 Access

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| FR-9.1 | Require sign-in for every page and API | Disabled | Middleware returns before checking |
| FR-9.2 | Store passwords as salted slow hashes | Met | PBKDF2-HMAC-SHA256, 200,000 iterations |
| FR-9.3 | Lock out repeated failed sign-ins | Met (unused) | After 5 failures, doubling from 5 s up to 15 min |

## 3. Non-functional requirements

| ID | Requirement | Status | Notes |
| --- | --- | --- | --- |
| NFR-1 | Stay responsive when a model or camera fails | Met | Errors are caught per step; the raw video keeps streaming |
| NFR-2 | The face model must never slow the detection loop | Met | Bounded queues, one pending job per track |
| NFR-3 | Run on machines without an NVIDIA GPU | Met | CPU, or DirectML for ONNX |
| NFR-4 | Install on a new Windows machine with one script | Met | `setup.bat` |
| NFR-5 | Package as a program that needs no Python | Partial | `.exe` builds, but it downloads the face model on its first run |
| NFR-6 | Keep user data across reinstalls of the packaged app | Met | `%PROGRAMDATA%\SteelSight` |
| NFR-7 | Keep secrets out of API responses | Partial | ERP and SMTP secrets are never returned; `/api/cameras` still returns RTSP URLs with passwords |
| NFR-8 | Store secrets outside plain-text settings | Partial | ERP secrets are only in `.env` or environment variables; SMTP and camera passwords are still in `settings.json` and `cameras.json` |
| NFR-9 | Survive a crash without corrupting data | Met | SQLite WAL; atomic writes of `settings.json` |
| NFR-10 | Never lose an ERP event while offline | Met | SQLite outbox, in-order retry, safe repeats by `event_id` |
| NFR-11 | Vietnamese user interface | Met | UI, alerts and reports are in Vietnamese |
| NFR-12 | Automated tests for the rules and sync | Met | `pytest`, 162 test cases, no GPU or database; plus `tests/erp_integration_check.py` against the real ERP schema |
| NFR-13 | Performance targets | Not specified | No measured benchmarks are recorded. Version 1.0's figures (RTX 3050 Ti) weren't re-measured and are dropped |

## 4. ERP integration requirements

These come from `steelsight_architecture_v2.drawio` and `docs/erp_docs/`. INT-2 to INT-7 were checked against the ERP's real migrations (V1 to V22 plus RLS), connected as `steelsight_detection`, with `tests/erp_integration_check.py` (21 of 21 checks).

| ID | Requirement | Status |
| --- | --- | --- |
| INT-1 | Runtime | Changed by decision: a Windows desktop app instead of Docker; the diagram is updated |
| INT-2 | Write to Supabase PostgreSQL through the session pooler with psycopg, as the limited detection role | Met |
| INT-3 | Never create or alter ERP tables | Met (local tables are in SQLite only) |
| INT-4 | `violation` rows with `camera_id`, ERP types (one `NO_HARD_HAT_AND_VEST`), confidence 0 to 100, box %, `snapshot_path`, `suggested_user_id`, `suggestion_similarity`, `event_id` | Met |
| INT-5 | `check_in` rows with `method FACE`, `face_similarity`, `shift_id` (at most 60 minutes before the shift), snapshot, `event_id` | Met |
| INT-6 | `ppe_linking` rows | Removed (SRS CR-01) |
| INT-7 | Process the ERP face enrolment queue | Met (needs the ERP to upload photos to `face-photos`) |
| INT-8 | Local outbox, safe resend by `event_id` | Met |
| INT-9 | Photos to the `evidence-photos` bucket; enrolment photos downloaded from `face-photos` | Met |
| INT-10 | Burst alerts | Removed (SRS CR-02); the ERP alerts HSE per violation |
| INT-11 | `close_stale_check_ins()` on a timer and before each check-in | Met |
| INT-12 | Tests runnable without a GPU | Met (`pytest`); not yet wired into CI |

## 5. Constraints and assumptions

- **Platform.** Windows 10 or 11 for the full feature set. Audio, the desktop window and the `.exe` are Windows-only. Ubuntu scripts exist for development.
- **Python.** 3.10, as installed by `setup.ps1`.
- **Hardware.** An NVIDIA GPU is needed for TensorRT and recommended for everything else. The ERP plan names an RTX 4060 with 6 GB on the demo laptop.
- **Cameras.** Fixed position and good enough resolution that faces reach 36 px (about 7 m away at most).
- **Network.** Internet is needed on first run to download the InsightFace model, and the first time edge-tts speaks each sentence.
- **Database.** Local SQLite always. The ERP's Supabase database, with secrets in `.env`, when sync is on.
- **ERP data.** Cameras exist in the ERP with their role (ATTENDANCE or PPE) and zone.

## Document control

- Version 4.0, 23 November 2026: matched to the SRS of 23/11/2026 (ADR-123).
- Version 3.0, 6 November 2026: ERP sync, gate and enrolment requirements updated. Version 2.0: as-built rewrite.
