# AI usage log: SteelSight detection app

How AI was used on the SteelSight detection app (the Windows desktop app that runs the cameras, YOLO and InsightFace, and writes to the ERP's Supabase database; it also used EasyOCR until 23 November). The full conversations are in the transcripts for [11 November](../transcript/11-11-2026.md), [12 November](../transcript/12-11-2026.md), [17 November](../transcript/17-11-2026.md), [21 November](../transcript/21-11-2026.md), [23 November](../transcript/23-11-2026.md), [24 November](../transcript/24-11-2026.md), [30 November](../transcript/30-11-2026.md) and [1 December](../transcript/1-12-2026.md). The 17, 21, 23 and 24 November sessions, the first 30 November session and the second 1 December session also changed the ERP; that work is logged in the ERP's `chatlog/ai-log.md`, copied here as `chatlog/ai-log.md`.

| | |
|---|---|
| Tool | Claude Code (Opus 5.5) |
| Dates | 2026-11-11 to 2026-12-01 |
| Branch | `refactor/python-packages` |

Earlier detection sessions (4, 6, 7 and 9 November) aren't in this log. The 9 November work is in commits `57283ce` and `3ad38af`.

## Summary by request

Times are UTC+7. Nothing from these two days is committed yet.

### 2026-11-11

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 19:16 | Connect the Hikvision DS-7108 NVR, PoE switch and 4 MP cameras over the LAN, and estimate detection range for InsightFace, YOLO26 hard hat and vest, and EasyOCR on vest numbers | New "Đầu ghi NVR" camera source that finds the NVR's channels, main stream (`/Streaming/Channels/101`) as the default, `tests/test_hikvision.py`, hardware setup steps and a range table | Not committed |
| 19:26 | Confirmed the camera is the DS-2CD1T41G2-LIU, and asked why the range is only about 6 m | Explanation that `detect_imgsz` 416 is the limit, not the camera, with a table of options: 640, tiling, two stage, longer lens | None |
| 19:29 | Check whether an RTX 4060 laptop (6 GB, 16 GB RAM) can run 4 cameras: 2 at the gate, 1 on a pole, 1 over the class | GPU, VRAM, RAM, CPU and network budget, settings for each camera, and a bug found: two gate cameras on one door would record each check-in twice | None |
| 19:32 | Make the shared-memory fix for the two gate cameras | `RepeatBook` shared by all gate cameras, so only the first camera records a crossing; 2 new tests | Not committed |
| 19:41 | Ask what settings to change for better detection | Camera web-page settings (H.264, H.264+ off, shutter 1/250 s, WDR), app settings, placement and demo-day checklist | None |
| 19:43 | Update `settings.json` | `data/settings.json`: TensorRT engine instead of a `.pt` path from another machine, `detect_imgsz` 640, half precision on | Not in git |

### 2026-11-12

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 13:05 | A screen for workers to see whether their check-in or check-out worked, with the gate camera's live view, the date and time, and a table of No., worker name, check-in and check-out times in HH:MM:SS, read from Supabase | `/gate` page, `steelsight/gate/board.py` reading today's `check_in` rows, success banner that waits for the row to appear in Supabase, 7 tests | Not committed |
| 13:14 | Same request again, saying the screen belongs to the detection app and the ERP shouldn't be edited unless needed | ERP migration `V13` and the 2 ERP doc edits removed; the screen reads names using the ERP login from `.env`, and falls back to employee codes | Not committed |
| 13:24 | Make the gate screen a separate window from the guard, HSE and admin dashboard, and asked whether detection needs write permission | Gate screen opens as its own window (full screen on a second monitor), launch token can now open a page other than `/`; explanation that detection already writes check-ins, and that sync wasn't switched on | Not committed |
| 13:32 | Use the ERP login instead of creating another database user | ERP sync and the gate screen both connect with `DB_URL`, `DB_USERNAME` and `DB_PASSWORD`; a bug where the sync dropped the username and password was fixed before finishing; 1 new test | Not committed |
| 13:36 | Write an AI log and transcripts like the ERP's | This log, `transcript/11-11-2026.md` and `transcript/12-11-2026.md` | Not committed |
| 13:45 | Check that faces are pulled from Supabase Storage and that check-in and violation photos are pushed there, and save YOLO person-box crops of check-in and check-out for the gate screen | Confirmed the face pull (every 30 s) and photo push already existed; found the `detection-snapshots` bucket missing, so the app now creates it (private) on first upload; check-out crops are uploaded to `check-outs/<date>/<check_in id>.jpg`; the gate screen shows the crop in the banner and in each row; 5 tests | Not committed |
| 14:00 | Rewrite how to set up and run the app, including creating the models, and keep the gate screen as a second window even with only 1 screen | `docs/SETUP.md` (models and training, TensorRT engine, install, `.env`, cameras, the two windows, troubleshooting), `QUICK_REFERENCE.md` and `docs/README.md` updated; the gate screen opens at startup, full screen on a second monitor or side by side with the dashboard on one monitor; 3 tests | Not committed |
| 14:10 | Asked whether port 5432 is blocked and how to test it, whether it conflicts with the local PostgreSQL, whether the `.env` URL is wrong, and why Render can connect | Confirmed from Windows that 443 is open and 5432 and 6543 are blocked; PowerShell and login test commands; explained there's no conflict with the local PostgreSQL 18 on `127.0.0.1:5432`; checked `.env` (masked) and found it correct; a phone hotspot worked | None |
| 14:30 | Asked whether using the ERP login breaks ADR-004 | Yes: the shared-database part is kept, but the least-privilege role isn't | None |
| 14:35 | Go back to `steelsight_detection`, add the `full_name` grant, and explain how to set up the role in Supabase | ERP: migration `V13__detection_reads_worker_name.sql`, `schema_checks.sql`, ADR-004 and the IAM TDS updated. Detection: connects only as the limited role through `DETECTION_DB_HOST`, `DETECTION_DB_USER` and `DETECTION_DB_PASSWORD` (or `STEELSIGHT_DB_URL`), and ignores the ERP owner login; `docs/SETUP.md` section 4 and `QUICK_REFERENCE.md` rewritten; the integration check passes 24/24 including V13 | Not committed |
| 15:20 | Docker is up, so test everything | Full ERP suite: 266 of 267 passed, including `SchemaChecksSqlTest` with V13; the one failure was a shift test with a fixed date that went into the past on 11 November; detection unit tests 84/84 | None |
| 15:35 | Explained how Flyway applies migrations, then asked to fix the date test in the ERP | The edit-shift test now uses a date a week ahead in site time; full ERP suite 267/267 | Not committed |
| 15:50 | Check 3 CodeRabbit review comments on the ERP and fix only real problems | All 3 confirmed. A sign-in checked against an old password could keep its session if the password changed mid-sign-in: `FirstSignInHandler` now re-reads the hash after the session is registered and refuses the sign-in if it changed, with `FirstSignInHandlerTest`. The `email`/`phone_number` schema check is split in two. The 9 November transcript gets a dated correction: HMAC timestamps only limit replays to the window. Full ERP suite 270/270 | Not committed |

### 2026-11-17

Nothing from this day is committed yet. "ERP" in a row means the change was in the ERP repository.

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 09:44 | Asked whether InsightFace can recognise a face from any angle | Not from every angle; options ranked: several photos per worker, skip turned faces, check more often, camera placement, a bigger model | None |
| 09:46 | Implement the turned-face rule and faster re-checks | `estimate_yaw` from the 5 landmarks, "Unknown" only after 3 straight-on misses, re-check 0.4 s while unrecognised and 5 s after | Not committed |
| 09:56 | Add more face photos per worker in the ERP | ERP migration V14 and extra angles (see the ERP log); the gallery keeps every vector and counts workers, not vectors; integration check extended | Not committed |
| 10:42 | How OCR reads the vest number | Explanation of the pipeline, from the YOLO vest box to the link made at the gate | None |
| 10:46 | Add a column to the gate screen for the vest linked to each person | "Số áo" column from `check_in.ppe_linking_id` → `ppe_vest`, shown as the printed number | Not committed |
| 10:51 | Does OCR run on the face scanner too? | Yes: OCR runs on every camera, faces only on gate and scanner cameras | None |
| 10:54 | Let OCR read a number on paper | `VEST_OCR_REQUIRE_VEST_BOX = False`: without a vest box, the upper body is read | Not committed |
| 11:02 | The CSS is broken | First looked at the ERP's Tailwind build; the developer meant the detection dashboard, whose files weren't changed; suggested a hard reload, which fixed it | None |
| 11:14 | InsightFace has a hard time recognising faces | Local gate events showed matches at 0.45–0.64, at the 0.45 cutoff; enrollment photos taken differently from the camera suspected | None |
| 11:19 | The blue face box appears but no name | The face is found and matching fails; on-screen diagnostic under the face box: closest worker, score, angle | Not committed |
| 11:24 | Maybe faces shouldn't be skipped | Turned faces are matched again; only straight-on misses count toward "Unknown" (ADR-116) | Not committed |
| 11:31 | Camera at 2.5 m tilted 30°, person 1.8 m tall 1.5 m away | The face is seen from about 29° above; table of camera height and distance; lower the camera, stand further back, or enroll from the camera | None |
| 11:40 | So at 2.5 m only the tilt needs changing? | No: the angle depends on height and distance, not tilt; distances with matching tilts | None |
| 11:52 | Save the faces from Supabase on the machine for offline use | `face_cache` table and `GalleryCache`, vectors only, replaced on every sync, loaded at startup (ADR-117) | Not committed |
| 11:59 | No face from the ERP; about 700 queued and 600 failed | Supabase blocked on this network; every failed violation came from cameras with no ERP code, and the ERP `camera` table is empty; camera ID generator fixed (`hash()` changed every run) | Not committed |
| 12:04 | Add a way to clear the ERP queue and stop sending bad events | "Xoá sự kiện bị từ chối" and "Xoá vi phạm đang chờ gửi" buttons; violations only from cameras with a known ERP code (ADR-119) | Not committed |
| 12:07 | Still no faces from the ERP | The ERP had 2 enrolled faces; the sync loop sent the queue before loading faces and a send error skipped the load; the loop now loads first (ADR-119) | Not committed |
| 12:28 | A paper "3" isn't read, and a "0" appears | Face cut out of the crop, zero-only reads ignored | Not committed |
| 12:51 | The paper "3" is read as "4" | OCR debug mode: candidates on the video and the last 40 crops saved | Not committed |
| 13:04 | Reads "3" standing still but "2" during check-in | The crop cut the digit at 80% of the person box (real model: cut 3 → "7" at 99%); crop to the bottom of the person, camera text bands blanked, majority vote, debug keeps only useful crops (ADR-118) | Not committed |
| 13:12 | Scanner re-scan time 15 s as a setting, and a field to fix a wrong vest number | Re-scan setting in seconds, default 15; "Sửa số áo" on worker cards and clickable vest numbers on the gate screen, with a `vest_fix` event to the ERP (ADR-120) | Not committed |
| 13:36 | Small camera previews fail to load; full screen works | Previews held MJPEG streams and used up the browser's connections; they now fetch still frames (ADR-121) | Not committed |
| 13:40 | `/doctor` | Claude Code setup checked; auto mode made the default in `~/.claude/settings.json`; unused skills and plugins kept, as the developer chose | Not in git |
| 13:46 | Write the logs, transcript and documents, in step with the ERP documents | ADR-116 to ADR-121, `DETECTION-MODULE-MAP.md`, the IDG, SYN and WEB TDS and Test-Specs, this log, `transcript/17-11-2026.md`, and the ERP documents copied here | Not committed |

### 2026-11-21

The session was opened in the ERP's folder. Nothing from this day is committed yet. "ERP" in a row means the change was in the ERP repository.

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 12:58 | Update the database design document for new tables | No shared tables changed; this app's new tables are local SQLite. `docs/erp_docs/database-design.md` kept identical to the ERP's through the day | Not committed |
| 13:07 | Compare both programs with the SRS | Review in the ERP log; for this app: no recorded-video analysis, only gate and zone camera roles, local desktop accounts, no zone speakers, licensing and Telegram code the SRS removed | None |
| 13:49 | Make sure the gate workflow works, with the worker's name or missing PPE spoken | Enrolment and gallery traced and already working. Gate and scanner now say "Xin chào {tên}, đã chấm công vào." plus "Vui lòng đội mũ bảo hộ…" for missing PPE, and "Tạm biệt {tên}, đã chấm công ra."; `GATE_REQUIRE_PPE` on by default; gate cameras' safety speech off; each worker's lines made ahead when faces load; 6 tests | Not committed |
| 13:49 | Telegram messages for check-ins (ERP side in the ERP log) | `tg` queue lane and `erp-telegram` thread; after a gate check-in or check-out is saved in the ERP, a message to the worker's linked chat, with any missing PPE; `missing_ppe` in the gate payload; `TELEGRAM_BOT_TOKEN` read from `.env`; 7 tests; `erp_integration_check.py` covers V15–V17 (35 checks) | Not committed |

### 2026-11-23

The session was opened in the ERP's folder; the ERP side is in the ERP log. Nothing in this repository is committed yet. Up to 20:15, Claude didn't know this folder existed, so the ERP work at first only wrote a contract for this app (`docs/detection-app-contract.md` in the ERP).

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 20:15 | Can Claude reach this app's folder | Found it, and checked it against ERP V19–V22 without changing anything: nothing breaks (the `telegram_chat_id` read already copes with the column being gone), with a list of what still follows the old design | None |
| 20:32 | Update the desktop app to match the SRS | One `NO_HARD_HAT_AND_VEST` row when both are missing (BR-45, CR-06); a matched face sent as `suggested_user_id` with its similarity, never as the person (BR-47, BR-48), and face matching on PPE cameras too (`FACE_ON_PPE_CAMERAS`); the speaker no longer names anyone. Removed vest reading and links (CR-01), burst alerts (CR-02), Telegram and the old 3-second throttle; old queued events dropped or converted. SRS timings: reminder 1.5 s, violation after 10 s without a hard hat or 3 s without a vest, 60 s cooldown per person, item and camera, 2 face matches 1 s apart, 5-minute rescan, shift attach within 60 minutes, a flat 15-minute login lock, reconnect every 5 s. Evidence photos go to `evidence-photos`. An "on site now" count replaces the vest-link KPI. `SETUP.md`, `QUICK_REFERENCE.md`, `SYSTEM_OVERVIEW.md` updated; `erp_integration_check.py` rewritten | Not committed |
| 22:05 | Update the docs, and the tech stack now that OCR is gone | EasyOCR removed from `requirements.txt`, `setup.ps1` and `steelsight.spec`; new ADR-123 (no vest numbers; a face is only a suggestion), ADR-106, 118, 120 and 122 marked superseded, ADR-104 and 107 amended; `DETECTION-MODULE-MAP.md`, `TECHNICAL_ARCHITECTURE.md`, `REQUIREMENTS_SPECIFICATION.md` and `USE_CASES_AND_ACTORS.md` rewritten where they described the old design; `docs/erp_docs/` copies of the tech stack, deployment guide, database design and user guide synced with the ERP | Not committed |
| 22:32 to 23:01 | Zalo QR code and check-in notices (ERP) | ERP-side only; the `docs/erp_docs/` copies were synced again, and the integration check passed against V1–V23 | Not committed |

### 2026-11-24

The session was opened in the ERP's folder; nothing in this app's code changed.

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 10:15 | Write the chat log and the previous session's transcript | The 23 November entries in this log, and copies of the ERP's `transcript/23-11-2026.md` and `chatlog/ai-log.md` | Not committed |
| 11:06 | Zalo bot commands (ERP) | `docs/erp_docs/user-guide.md` synced with the ERP's, which now lists `/lich` and `/chamcong` | Not committed |
| 13:53 | Write today's chat log and transcript | This update, and copies of the ERP's `transcript/24-11-2026.md` and `chatlog/ai-log.md` | Not committed |

### 2026-11-25

The session was opened in the ERP's folder. Only one test script in this app changed.

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 11:02 | Check Report 4 against the code and this app | This app no longer matches Report 4: it is a Windows desktop app (not Docker), with no EasyOCR, vest links, burst alerts or licensing, and its packages are `core`, `vision`, `people`, `gate`, `safety`, `records`, `erp` and `web`. The licensing removal was confirmed | None |
| 11:30 | ERP migration V26 | `tests/erp_integration_check.py`: the vest check now confirms the ERP has no `ppe_linking` table, and the header says V1..V26. Run against the ERP's migrations with Docker: 22 of 22 | Not committed |
| 11:51 | Write today's logs and the design documents | This update; copies of the ERP's `transcript/25-11-2026.md` and `chatlog/ai-log.md`; `docs/erp_docs/` synced with the ERP's docs, plus its new system, detailed, integration, and security and report design and the detection-app contract | Not committed |
| 12:50 | Report 5 (test documentation) for the ERP | This app's pytest suite ran twice on Linux with CPU libraries: 166 of 167, then 167 of 167. The failure is `test_vest_ocr.test_debug_mode_shows_every_candidate_and_keeps_only_recent_crops`, flaky because five debug crops saved in the same millisecond share a file name; it tests the vest OCR code the app no longer uses (CR-01). Listed as DEF-04 in Report 5 | None |
| 14:17 | A local version of the ERP | `docs/local-run.md` (copied to `docs/erp_docs/`) shows how to point this app at the local database with `STEELSIGHT_DB_URL` and the `CAM-01` code | None |
| 20:20 | Today's logs | This update, and copies of the ERP's `transcript/25-11-2026.md` and `chatlog/ai-log.md` | Not committed |

### 2026-11-30

The session (09:06 to 17:54) was opened in the ERP's folder; this app's work ran from 11:55 to 17:14, between ERP requests that are in the ERP's log. The developer committed the work up to 14:40 in `4dd362a` at 15:31, and the camera names, zone alerts and Supabase freeze fix in `7ea4ceb` at 16:17.

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 11:55 | The gate screen says "Vui lòng nhìn vào camera" when someone isn't recognised after 10 s | A per-person timer in the scanner, a `gate_prompt` event and an amber banner; 2 tests | Replaced at 12:02 |
| 12:02 | Always show that text on the banner instead | The 10 s prompt removed; "Vui lòng nhìn vào camera" is the banner's resting text, and results still show for 8 s (20 s for a save error) | `4dd362a` |
| 12:13 | Show the rescan protection on the gate screen: what was recorded and when to scan again | A `gate_rescan` event with the name, last action and time, next action and time to scan again; an amber banner for 10 s. The "scan again from" time is rounded up to the minute instead of down. A test | `4dd362a` |
| 13:00 | The app doesn't get the test webcam | Windows lists the webcam but won't start its stream (`0xC00D3704`), even outside the app; probably another program holding it | None |
| 13:05 | The webcam freezes a few seconds after starting | The webcam gave no frames at all, even outside the app, so the freeze couldn't be watched; a test plan once it works again | None |
| 13:07 | Deleting the webcam from the list hangs | `CaptureWorker.stop()` called `release()` while the capture thread was stuck in `read()`, which waits forever on Windows; it now gives up after 3 s. `tests/test_capture_stop.py` | `4dd362a` |
| 13:16 | The settings page shows no cameras | Nothing was deleted: the app wasn't running, and the page hides the failed request | None |
| 13:21 | Another camera streams but doesn't render | Checked while the app ran without a log; it started working again by itself. Pointed out the `C@echo off` typo in `run.bat` | None |
| 13:51 | No PPE detection on the face scanner (person boxes only, so gate cameras report no violations), one save button for cameras, and no gate type in the list | Scanner and gate cameras keep only person boxes, skip `SafetyMonitor` and check in without the PPE wait; its two settings removed. One **Lưu camera** button saves every change and restarts the engine once. The type list offers only zone and face scanner (an existing gate camera keeps its type). 2 tests in `test_engine_flow.py` | `4dd362a` |
| 14:21 | "Chấm công" only for people with a shift; check-in from 60 min before to 5 min after the start; check-out only after the shift end | Three questions, then built from the answers: shifts read from Supabase (yesterday to tomorrow, refreshed every 5 min); a scan in the window checks in to that shift; a rescan before the shift end is ignored with "chấm công ra từ HH:MM"; anyone else gets plain VÀO / RA, still saved to the ERP. 4 scanner tests, speech, rescan and sync tests updated | `4dd362a` |
| 15:36 | Edit each camera's name, and name notifications by zone | A name field per camera, saved with **Lưu camera**; each row shows its ERP zone. Violation alerts, the speaker and scanner messages use the camera's ERP zone, falling back to its name. `tests/test_camera_place.py` (3) | `7ea4ceb` |
| 16:07 | Camera tiles freeze when Supabase is unreachable, while violations still count | The gate list held a lock while Supabase hung, so its requests used up the server's worker threads, which the tiles also need. `/stream/N/still` made async, one Supabase read at a time for the gate list, TCP keepalives on both connections. 3 tests in `test_gate_board.py`, `test_live_still.py` updated | `7ea4ceb` |
| 17:08 | Heavy camera delay when the ERP isn't connected; a queue piling up | Not the queue: reading the outbox costs the same at any size, no network call runs on the frame path, and the sync thread pauses the app by at most 36 ms. Most likely the gate-list problem fixed at 16:07 | None |
| 17:11 | FPS is normal but the delay is noticeable | Each camera tile shows the frame's age when encoded (**trễ**) and the frames read per second (**đọc**), to find where the delay is. `tests/test_frame_age.py` | Not committed |

### 2026-12-01

The sessions were opened in the ERP's folder. Only the second one (15:15 to 16:52) changed this app; the rest of the day is in the ERP's log.

| Time | What the developer asked for | What was produced | Commit |
|---|---|---|---|
| 15:53 | How does a worker allowed to leave early check out, when this app only records a check-out after the shift end | Confirmed: `decide()` in `gate/scanner.py` (from `4dd362a`) refuses any check-out before the shift end, while SRS BR-29 allows one 5 minutes after the check-in. Only scanner cameras do this; gate-line cameras record any crossing. Explained what happens to a worker who leaves early with approved time off | None |
| 15:59 | Make an exception for people who asked for time off, waiting or approved; the Admin decides whether it is paid | Before the shift end, the scanner checks out a person with a time off request for that shift and marks the event `early`; everyone else is still refused. `erp/sync.py` loads those shifts through the ERP's new `time_off_shift_ids()` (V33) every `TIME_OFF_REFRESH_SECONDS` (30 s), and at once after a refused scan. Gate screen texts for both cases. An ERP without V33 is noticed once and early check-outs stay refused. `ADR-124`. 6 new tests in `test_scanner.py` and `test_sync.py` | Not committed |
| 21:39 | Today's logs | This update, and copies of the ERP's `transcript/1-12-2026.md` and `chatlog/ai-log.md` | Not committed |


### 2026-11-11

- The camera model is the Hikvision DS-2CD1T41G2-LIU (4 MP).
- The demo uses 4 cameras: 2 at the gate for check-in, 1 on a pole behind the gate for PPE, and 1 over the whole classroom.
- Both gate cameras watch the same door for the demo, sharing one repeat memory. Later the plan is 1 camera per lane.
- `data/settings.json` was changed to use the TensorRT engine at 640 with half precision.

### 2026-11-12

- The worker gate screen is part of the detection app, not the ERP.
- The ERP is only edited when a detection feature can't work without it. The `full_name` grant was first approved, then dropped for this reason.
- The gate screen is a separate window from the dashboard used by guards, HSE and admins.
- Check-out photos go to Storage only, at a fixed path, with no ERP column for now.
- The gate screen shows check-in and check-out photos on the banner and on every row of the table, so they're visible to everyone at the gate.
- The gate screen stays a separate window even with one monitor, placed beside the dashboard.
- For the capstone demo, the detection app first used the ERP's own database login, to avoid another database user. This was reversed the same day because it broke ADR-004: the app now connects only as `steelsight_detection`.
- The ERP gets migration V13 so the detection role can read `full_name` for the gate screen. This is an ERP edit the gate screen needs, done the way ADR-004 requires.

### 2026-11-17

- A worker can have face photos from several angles (ERP ADR-026).
- Turned faces are not skipped; only straight-on misses count toward "Unknown" (ADR-116).
- Faces are kept on the machine for offline use (ADR-117).
- OCR may read a number on paper when there's no vest.
- The scanner's re-scan window is 15 seconds, as a setting.
- A wrong vest number can be corrected by hand, on the dashboard and on the gate screen (ADR-120).
- The ERP queue can be cleared from the app.
- At the `/doctor` check: auto mode as the default permission mode; unused skills, plugins and connectors kept.
- After "this didn't work too well": a vest correction for a vest the ERP doesn't have is now linked here and cleared in the ERP, with a warning, instead of refused (ADR-120 amended).
- OCR is stricter: 3 reads in a row of the same number, each at 0.90 or more (ADR-118 amended).
- The developer asked whether OCR is the right approach. Recommended printed ArUco markers. Decided in plan mode: keep both readers with a setting, markers by default; up to 99 vests (`DICT_4X4_100`) (ADR-122). Added `steelsight/people/marker.py`, the "Cách đọc số áo" setting, `scripts/make_vest_markers.py` and `tests/test_vest_marker.py`. No new package. 153 tests pass.

### 2026-11-21

- No recorded-video analysis: the footage stays on the switch.
- The zone-to-team fallback for violations without a vest number is left out for now; vest reading stays as it is.
- At check-in, the gate says the worker's name, or what PPE they're missing.
- Workers who linked Telegram get their check-ins and check-outs there. It's optional.
- Claude's suggestions, accepted: this app sends the gate messages itself because it's awake at the gate and the ERP may be asleep; a message is queued only after the visit is saved in the ERP, so a retried event sends nothing twice.
- Claude's choices, reported: the gate waits up to 5 s for a helmet and vest and still checks the worker in (SRS EX-05); one sentence per pass, so gate cameras' safety monitor stays silent while still recording violations; the chat lookup is skipped without a bot token, and turns itself off if the ERP doesn't have V17 yet.

### 2026-11-23

- Update this app to match the SRS, the same way as the ERP.
- Claude's choices, reported: the ERP already works out the gate suggestion (CAM-01 within 30 s) when HSE reviews, so this app only sends face matches; the vest code and its tests, which were the developer's uncommitted work, were unhooked but not deleted; ADR-120 and ADR-122 got only a status line; the old Telegram and burst-alert settings in `data/settings.json` were checked and don't override the new defaults.

### 2026-11-30

- The gate screen always says "Vui lòng nhìn vào camera", instead of only after 10 s without recognition.
- The face scanner and gate cameras run no PPE detection and report no violations; zone cameras do that.
- One save button for every camera change; no gate type for new cameras.
- From the questions at 14:22: a worker with a shift who scans outside the check-in window gets a plain VÀO, not refused; a rescan before the shift end records nothing; people with no shift are still saved to the ERP as visits.
- Cameras can be renamed, and notifications are named by the ERP zone.
- Claude's choices, reported: the "scan again from" time rounds up to the minute; an existing gate camera keeps its type and line button so saving doesn't change it; scanner check-ins skip the PPE wait, which would otherwise always report missing gear; camera status messages keep the camera name, since they are about one camera; the gate list answers from its last result while one Supabase read is in progress.

### 2026-12-01

- Before the shift ends, the face scanner checks out only a person with a time off request for that shift, waiting or approved; whether it is paid, unpaid or rejected stays the Admin's decision in the ERP. A deliberate deviation from SRS BR-29 (ADR-124).
- Claude's choices, reported: the app reads requests through a function that returns shifts, so the detection role still can't read the `ticket` table (ADR-110); a refused early scan reloads the list at once, so a request sent at the gate works on the next scan; against an ERP without V33 the app keeps refusing every early check-out.

## Problems and how they were handled

### 2026-11-11

| Problem | Outcome |
|---|---|
| The model numbers given for the camera and switch couldn't be found | The developer confirmed the camera; ranges use the field of view of its closest sibling, the DS-2CD1041G2-LIU |
| The two new gate tests failed at first, with even the first camera recording nothing | A check-in waits for a vest number, and the tests didn't give one; the tests now supply vest numbers and turn off the PPE wait, and 65 tests passed |

### 2026-11-12

| Problem | Outcome |
|---|---|
| The detection role can't read `full_name` | First solved with an ERP migration, then reverted after the developer asked not to edit the ERP; the ERP login can read names |
| The dashboard's tab handler would have caught the new gate link and hidden every view | Limited to tabs that have a `data-view` |
| This network blocks Postgres ports 5432 and 6543 to Supabase (HTTPS works) | Couldn't see real data or a real write; the code was checked with unit tests and by calling the routes directly |
| `starlette.testclient` needs `httpx2`, which isn't installed | Called the route functions directly instead of installing packages |
| Windows Python's console couldn't print Vietnamese error text from WSL | Printed with `ascii()` |
| The sync connection dropped the username and password after switching to `DB_URL` | Fixed before reporting, with a test |
| Using the ERP owner login broke ADR-004's least-privilege role | Reverted to `steelsight_detection`; the app now ignores the owner login, with a test |
| The ERP's `SchemaChecksSqlTest` needs Docker, which wasn't running | Checked V13 with `tests/erp_integration_check.py` on a throwaway Postgres in WSL instead |
| Supabase had no `detection-snapshots` bucket, so every check-in and violation upload would have been rejected and the row dropped | The app checks for the bucket once per run and creates it as private if missing |
| Some of Claude's progress notes weren't in the saved session file yet | Filled in from the live conversation in the 12 November transcript |

### 2026-11-17

| Problem | Outcome |
|---|---|
| Supabase's port 5432 was blocked on the school network | Checked the ERP data when the connection worked; the offline gallery copy now covers the blocked case |
| Windows ran out of memory several times while loading models or running tests ("paging file is too small", "Arena alloc failed") | Retried later; the snapshot face comparison could not be run. The paging file should be made larger |
| The first OCR change read a face as "0" and could cut the digit | Found with the real EasyOCR model on synthetic frames, then fixed (ADR-118) |
| The 40-crop debug buffer filled with empty crops from every camera within seconds | Only crops that read something are kept |
| The sync loop loaded faces only after sending the queue | Order changed, with a test that fails on the old order |
| `jq` isn't installed in WSL | The `/doctor` check read settings with Python, printing only the keys it needed |
| A permission check stopped a local web server for a dashboard screenshot | Diagnosed from the code instead |
| The session ran out of context and stopped in the middle of the marker work | Resumed after compaction; the earlier "1 error during collection" came from a half-applied edit to a test and was gone on the rerun |
| The marker generator crashed printing Vietnamese text on the Windows console (cp1252) | The pages were already written; the script now switches its output to UTF-8 |

### 2026-11-21

| Problem | Outcome |
|---|---|
| A new test expected a check-in after 5 s, but with no vest number read the gate waits its 8 s identify window | The test was wrong; moved to 8.5 s |
| `erp_integration_check.py` reuses `today` for the gate screen rows | The new V17 checks build their own date |
| `.venv` is a Windows environment | Ran pytest with `.venv/Scripts/python.exe` from WSL; the integration check in a separate Linux venv with pgserver |

### 2026-11-23

| Problem | Outcome |
|---|---|
| `.venv` is a Windows environment | A separate Linux venv for pytest and the integration check. Baseline before the changes: 161 passed, and 1 vest OCR test failed (a timing or order issue, in code being removed) |
| Claude deleted `tests/test_vest_fix.py`, which was one of the developer's untracked files, so git can't restore it | Reported to the developer. It only tested the manual vest-number fix, which no longer exists. `test_burst_alert.py` and `records/notify.py` were committed, so git can bring them back |
| The integration check failed depending on the time of day: the ERP limits shift length, and closed the seeded visit 4 hours after its shift | The ERP was right (BR-35); the seeded shifts are now placed around the current time |
| A new line split an existing comment in the capture code | Moved below the comment |

### 2026-11-30

| Problem | Outcome |
|---|---|
| `.venv` is a Windows environment | pytest ran through its Windows Python |
| Two tests expecting the 300 s rescan window failed on every run, because the local `data/settings.json` set it to 30 s | Unrelated to the changes; left as they are |
| The developer had uncommitted edits in `board.py`, `gate.html`, `test_gate_board.py` and `run.bat` | Built beside them; at 12:02 only Claude's own edits were taken back out |
| The webcam sent no frames even outside the app, so the freeze couldn't be reproduced | The hang it caused on delete was fixed; the freeze itself wasn't found |
| The app runs under `pythonw` with no log, and its API needs a sign-in | The cause of the 13:21 stall wasn't found; suggested starting it from a console |
| A test's fake camera had no `get()` method, which the capture thread calls | Added to the fake |
| An import check matched a `datetime` mention later in `sync.py` | The import added properly |
| A test lists every query the reference refresh may run | The new shift query added to it |
| The developer stopped a network check of the IP cameras at 13:24 | It started working again, so it wasn't needed |

### 2026-12-01

| Problem | Outcome |
|---|---|
| `.venv` is a Windows environment | pytest ran through its Windows Python |
| `test_default_rescan_window_is_5_minutes` fails on this laptop: the local `settings.json` under ProgramData sets the rescan window to 120 s, and the test expects the default 300 | Unrelated to the change; left as it is |
| The developer's uncommitted changes were already in `engine.py`, `capture.py`, `app.js` and `test_frame_age.py` | Not touched; the new changes sit beside them, so commit carefully |

## Open items

- The 1 December scanner rule and ADR-124 aren't committed, and some of the same files carry earlier uncommitted changes.
- Deploy the ERP with V33 before relying on the rule; until then the scanner refuses every early check-out.
- A worker who leaves early with no time off request still gets no check-out, and a later Missing check-out explanation would set the check-out to the shift end. The ERP's user guide tells the Admin to reject it; nothing enforces this.
- Try the rule at the real scanner: a refused early scan, sending "Xin nghỉ phép" on the ERP, then scanning again within 30 s.
- The 30 November frame-age measurement (`engine.py`, `capture.py`, `app.js`, `tests/test_frame_age.py`) isn't committed. Note **trễ** and **đọc** with the ERP connected and disconnected to find where the camera delay comes from.
- Try on the real kiosk: the resting banner, the rescan banner, the shift-based check-in window and rescans held until the shift end.
- Check that the camera tiles keep moving when the internet is cut for a minute (the 16:07 fix only applies after a restart).
- The webcam's freeze after a few seconds wasn't explained; "Webcam 0" was still in `data/cameras.json` at the end of the session.
- The settings page shows an empty camera list when the server is down; a "can't reach the server" message was offered.
- The app writes no log under `pythonw`; a log file was offered.

- Remove `people/vest.py`, `people/marker.py` and their tests, including the flaky `test_vest_ocr` debug-crop test (Report 5, DEF-04).
- The ERP's V26 dropped `ppe_vest`, `ppe_linking`, both `ppe_linking_id` columns and `safety_alert`, and added `zone.code` (GATE-IN, GATE-PPE, AREA-A …). This app doesn't use the dropped parts. Its camera settings should choose the zone by `zone.code`, as SRS 3.2.30 says.

- The 23 November work isn't committed: the SRS changes, the removed features, the docs and the rewritten integration check.
- Deploy the ERP (V21 at least) before this version, because it writes `suggested_user_id`.
- Try it with real cameras and a GPU: the new timings, face suggestions on PPE cameras, and the 5-minute rescan at the gate.
- BR-42 is only partly done: every non-gate camera speaks its reminder, but the SRS wants speech only at CAM-02 and a screen highlight at CAM-03/04, which needs another camera role.
- BR-75 is only partly done: a camera shows Offline as soon as frames stop, not after 10 s.
- `people/vest.py`, `people/marker.py`, `scripts/make_vest_markers.py` and their tests are unhooked but still in the folder. Delete them if vest numbers are gone for good.
- `03_implement/STEELSIGHT-DET-*` and `04_testing/STEELSIGHT-DET-*` still mention OCR and vest links, and this repo's copy of `STEELSIGHT-PPE-IMP-001_TDS.md` wasn't touched because it had the developer's edits.
- ~~Put the ERP's `TELEGRAM_BOT_TOKEN` in this app's `.env`.~~ Telegram was removed on 23 November; the ERP sends gate notices on Zalo (V23).
- The 21 November work isn't committed, in either repository.
- Try the gate on the real camera: the 5 s PPE wait, and how the greeting and reminder sound. If `data/settings.json` has `gate_require_ppe`, it overrides the new default.
- Violations at gate cameras are still recorded, just not spoken. Decide whether gate cameras should record PPE violations at all.
- The 17 November work isn't committed, in either repository.
- Create the cameras in the ERP (`camera` table is empty), then set each camera's "Mã ERP"; until then no violation reaches the ERP. Clear the old failed and pending violations with the new buttons.
- Run the app once on a network that allows port 5432, so the offline face copy is saved.
- Upload LEFT/RIGHT photos for each worker, ideally snapshots from the scanner camera; consider lowering the scanner camera to about 1.8–2.0 m.
- Check the face diagnostic line and the OCR debug crops on the real camera, then turn both off (`face_debug_overlay`, `vest_ocr_debug`).
- ~~Decide whether vest corrections on the gate screen should be limited to staff.~~ The vest fix button was removed on 23 November.
- Increase the Windows paging file.
- ~~Print vest markers (`docs/SETUP.md` 4.4), test them on the real camera, and record the measured range in SETUP.md.~~ Vest numbers were removed on 23 November.
- ~~Register the vests in the ERP's `ppe_vest` (it's empty).~~ No longer used.
- Turn on "Bật đồng bộ ERP" in Settings. Until then, gate check-ins stay in the local queue and the gate screen shows "chưa lưu được".
- Run the app on a network that allows port 5432 out to Supabase, then check that a check-in appears on the gate screen.
- No camera has the "Cổng" (gate) role yet. Set the 2 gate cameras to that role, give them ERP camera codes, and draw the gate lines.
- Rebuild the TensorRT engine on the laptop with `.venv\Scripts\python.exe scripts\build_engine.py`, since `settings.json` now points at it at 640.
- Change the `192.168.1.102` camera from the sub stream (`/Streaming/Channels/102`) to the main stream (`101`).
- Open the gate window on the demo PC with two monitors to check it goes full screen on the second one. It hasn't been launched yet.
- Run `ALTER ROLE steelsight_detection LOGIN PASSWORD '…';` in Supabase's SQL editor, and put the `DETECTION_DB_*` lines in `.env` (`docs/SETUP.md` 4.1 and 4.2). Remove the ERP's `DB_*` lines from the detection `.env`; they're ignored now, but the gate PC doesn't need the owner password.
- Deploy the ERP with V13, so the gate screen shows names instead of employee codes. The full ERP suite passes (267/267) with Docker.
- The ERP doesn't show check-out photos. They're in Storage at `check-outs/<date>/<check_in id>.jpg` for when that page is built.
- Photos on the gate screen come from crops saved on this PC. Visits recorded by another PC or entered by hand show no photo.
- Measure real detection range in the room on rehearsal day, for the report.
