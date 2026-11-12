# AI usage log: SteelSight detection app

How AI was used on the SteelSight detection app (the Windows desktop app that runs the cameras, YOLO, InsightFace and EasyOCR, and writes to the ERP's Supabase database). The full conversations are in the transcripts for [11 November](../transcript/11-11-2026.md) and [12 November](../transcript/12-11-2026.md).

| | |
|---|---|
| Tool | Claude Code (Opus 5.5) |
| Dates | 2026-11-11 to 2026-11-12 |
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

## Decisions made by the developer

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

## Open items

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
