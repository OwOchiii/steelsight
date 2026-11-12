# SteelSight Detection: Quick Reference

Facts for day-to-day work on the detection app, taken from the code. For explanations, see `SYSTEM_OVERVIEW.md` and `TECHNICAL_ARCHITECTURE.md`.

## Run it

| Task | Command |
| --- | --- |
| First install (Windows) | `setup.bat` |
| First install (Ubuntu) | `bash setup.sh` |
| Desktop window (Windows) | `run.bat`, or `.venv\Scripts\python desktop.py` |
| Browser, for development | `python run.py`, which opens `http://127.0.0.1:8765` |
| Build TensorRT engine for this GPU | `python scripts/build_engine.py` |
| Package as `.exe` | `build_exe.ps1`, which builds `dist\SteelSightAI\SteelSightAI.exe` |
| Unit tests (no GPU, no database) | `.venv\Scripts\python -m pytest -q tests` |
| Check the sync SQL against the ERP schema (Linux or WSL) | See the header of `tests/erp_integration_check.py` |

## Connect to the ERP

Full steps are in `SETUP.md` section 4. In short:

1. In Supabase's SQL editor, once: `ALTER ROLE steelsight_detection LOGIN PASSWORD '…';`. The role, its grants and RLS policies come from the ERP's migrations (ADR-004; V13 adds `full_name`).
2. In the ERP, make sure the cameras (`camera.camera_code`) and vests (`ppe_vest.vest_code`) exist.
3. Create `.env` beside the app (or in `data/`). It's git-ignored:

   ```dotenv
   DETECTION_DB_HOST=<pooler-host>
   DETECTION_DB_USER=steelsight_detection.<project-ref>
   DETECTION_DB_PASSWORD=<that password>
   SUPABASE_URL=https://<project-ref>.supabase.co
   SUPABASE_SERVICE_KEY=<server key>
   SUPABASE_FACE_BUCKET=face-photos
   STEELSIGHT_DETECTION_API_KEY=<same value as the ERP>
   ```

   `STEELSIGHT_DB_URL` (a full `postgresql://` URL) takes priority if set. The ERP's owner login (`DB_URL`, `DB_USERNAME`, `DB_PASSWORD`) is never used. The `detection-snapshots` bucket is created automatically, as private, on the first upload.

4. Restart the app. In Settings → *Camera của bạn*, give every camera its ERP code, set the gate camera's role to *Cổng*, and draw its line with *Vạch cổng*.
5. Settings → *Đồng bộ ERP*: switch it on and save. The header chip should show **ERP ✓**.

## Files

| Path | What it is |
| --- | --- |
| `steelsight/core/config.py` | Every default value |
| `.env` or `data/.env` | ERP secrets (never in `settings.json`) |
| `data/settings.json` | Your overrides |
| `data/cameras.json` | `[{name, id, source, role, code, gate_line}]` |
| `data/violations.db` | Local SQLite: `violations`, `gate_events`, `active_links`, `outbox` |
| `data/evidence/<YYYY>/<YYYY-MM-DD>/` | Violation photos |
| `data/attendance/<YYYY-MM-DD>/` | Gate photos (`in_…`, `out_…`) |
| `data/reports/`, `data/tts_cache/`, `data/users.db` | Excel reports, voice cache, accounts (unused while login is bypassed) |
| `models/*.pt`, `*.onnx`, `*.engine` | YOLO models. With no `model_path` set, `best.engine` and then `best.pt` are used; `yolo26n.pt` is the last fallback |
| `models/insightface/`, `models/easyocr/` | Face and OCR models, downloaded on first use |

In the packaged `.exe`, `data/` is `%PROGRAMDATA%\SteelSight\`.

## Detection classes and violation types

YOLO classes: `Helmet` · `NoHelmet` · `Vest` · `NoVest` · `Person`.

| Local type | Severity | Label | ERP rows |
| --- | --- | --- | --- |
| `missing_helmet` | warning | Thiếu mũ bảo hộ | `NO_HARD_HAT` |
| `missing_vest` | warning | Thiếu áo phản quang | `NO_VEST` |
| `missing_both` | critical | Thiếu cả mũ và áo | `NO_HARD_HAT` + `NO_VEST` |
| `intruder` | critical | Người lạ xâm nhập | `NO_VEST`, no worker |

## Configuration keys

The `UI` column says whether the settings screen saves the key. Set any other key in `data/settings.json`.

### Model and performance

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `model_path` | `models/best.engine` | Model file | Model picker |
| `confidence_threshold` | 0.35 | YOLO confidence cut-off | Yes |
| `detect_imgsz` | 320 | Inference size; changing it reloads the model | Yes |
| `device` | `auto` | `auto`, `cpu` or `cuda:N` | No |
| `use_half_precision` | true | FP16 for `.pt` on CUDA | No |
| `batch_max` | 4 | Frames per inference batch | No |
| `engine_target_fps` | 20 | Engine loop rate cap | No |
| `stream_fps_cap`, `stream_width`, `stream_jpeg_quality` | 15, 800, 80 | Dashboard stream | FPS only |
| `track_iou_threshold`, `track_max_age` | 0.3, 30 | Tracker | No |

### Violation rules and alerts

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `early_warning_enabled` | true | Quick spoken reminder before a violation (not stored) | Yes |
| `early_warning_seconds` | 1.5 | Time without a hard hat or vest before the reminder | Yes |
| `helmet_missing_seconds` | 10.0 | Time without a hard hat before it's a violation (stored, named alert) | Yes |
| `vest_missing_seconds` | 10.0 | Time without a vest before it's a violation | Yes |
| `violation_cooldown_seconds` | 60.0 | Same person and item: record and speak at most this often | Yes |
| `vest_id_wait_seconds` | 2.0 | Extra wait for OCR before alerting about an unknown vest wearer | No |
| `safety_min_person_px` | 40 | People shorter than this aren't judged | No |
| `helmet_head_zone` | 0.35 | A hard hat counts as worn only if its centre is in this top fraction of the person box (not one held in a hand) | No |
| `vest_id_enabled` | true | Vest OCR and the timer rules; false gives the older rule set | No |
| `violation_throttle_seconds`, `torso_vest_inference` | 3.0, true | Older rule set only | Throttle only |
| `save_evidence`, `alarm_sound` | true, true | Photos, server beep | Yes |
| `tts_enabled`, `tts_voice`, `tts_repeat_gap_seconds` | true, `vi-VN-HoaiMyNeural`, 8.0 | Voice on the server speaker | No |

### Face ID (gate cameras)

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `face_id_enabled` | true | Face recognition on gate cameras | Yes |
| `face_match_threshold` | 0.45 | Cosine similarity needed for a vote | Yes |
| `face_model_pack` | `buffalo_l` | InsightFace pack; also the ERP `model_name` | No |
| `face_det_threshold`, `face_det_size`, `face_min_px` | 0.5, 320, 36 | Face detection | No |
| `face_recheck_seconds`, `face_confirm_hits` | 1.0, 2 | Voting | No |

### Vest number OCR

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `vest_ocr_min_conf` | 0.45 | Minimum OCR confidence | No |
| `vest_number_min_digits` / `max_digits` | 1 / 4 | Accepted length | No |
| `vest_ocr_min_px` | 48 | Smallest vest crop | No |
| `vest_ocr_recheck_seconds`, `vest_ocr_confirm_hits` | 0.6, 2 | Voting | No |

### Gate

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `gate_line_margin` | 0.02 | Dead band around the line, as a fraction of the frame | No |
| `gate_identify_seconds` | 8.0 | Wait after crossing for a face (in) or an identity (out) | No |
| `gate_repeat_seconds` | 30.0 | Ignore the same worker crossing the same way again within this time | No |
| `gate_require_ppe` | false | When entering, wait for the hard hat and vest to be seen before checking in. Check-in still happens on timeout, with the crossing time, and a note of what was missing | Yes |
| `gate_ppe_wait_seconds` | 5.0 | How long to wait, counted from the crossing | Yes |
| `gate_window_on_start` | true | Desktop app: open the worker gate screen window at startup when a camera has the gate role. Full screen on a second monitor; side by side with the dashboard on one monitor | No |

The line itself is set for each camera in `cameras.json` as `gate_line: {a: [x, y], b: [x, y], inside: [x, y]}`, using fractions of the frame. Draw it in Settings.

### ERP sync

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `erp_sync_enabled` | false | Queue and send events to the ERP | Yes |
| `site_time_zone` | `Asia/Ho_Chi_Minh` | Passed to `close_stale_check_ins()`; must match the ERP's `APP_TIME_ZONE` | Yes |
| `burst_violation_limit` / `burst_window_seconds` | 5 / 600 | Alert HSE when one camera reaches this many ERP rows in this window | Yes |
| `snapshot_bucket` / `face_photo_bucket` | `detection-snapshots` / `face-photos` | Supabase Storage buckets | No |
| `reference_refresh_seconds` | 300 | Reload cameras, vests, faces and links | No |
| `close_stale_interval_seconds` | 600 | Call `close_stale_check_ins()` | No |
| `enroll_poll_seconds` | 30 | Check `face_embedding` PENDING | No |
| `sync_retry_max_seconds` | 60 | Maximum backoff | No |
| `alert_timeout_seconds` | 90 | Allows Render to wake up | No |

Secrets come only from the environment or `.env`: `DETECTION_DB_HOST`, `DETECTION_DB_USER`, `DETECTION_DB_PASSWORD` (or `STEELSIGHT_DB_URL`), `SUPABASE_URL`, `SUPABASE_FACE_BUCKET`, `SUPABASE_SERVICE_KEY`, `STEELSIGHT_ERP_URL`, `STEELSIGHT_DETECTION_API_KEY`.

### Cameras, storage, reports, notifications, server

| Key | Default | Effect | UI |
| --- | --- | --- | --- |
| `ip_camera_user`, `ip_camera_password`, `ip_camera_rtsp_path`, `ip_camera_rtsp_port`, `webcam_index` | `admin`, empty, `/Streaming/Channels/102`, 554, 0 | Defaults for adding and scanning cameras | No |
| `evidence_retention_days`, `disk_min_free_gb` | 30, 5.0 | Cleanup and disk warning | Yes |
| `daily_report_*`, `report_embed_evidence`, `report_email_enabled`, `smtp_*`, `report_email_*` | | Daily Excel report and email | Yes |
| `telegram_*` | off | Telegram | Yes |
| `report_enabled`, `central_url`, `site_*`, `report_send_evidence` | off | Central server reporting | No |
| `host` / `port` | `127.0.0.1` / 8765 | `run.py` only | No |
| `license_mode` and licence keys | `off` | Not enforced in this build | No |

## HTTP API

Every route is open in this build, because the login check is bypassed. Bodies are JSON.

### Live

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/` | Dashboard |
| GET | `/stream/{cam_index}` | MJPEG stream |
| WS | `/ws` | Every 0.5 s: `{stats, events, snapshot}` |
| GET | `/api/state` | Snapshot, including `erp`, `face_id` and `vest_id` status |

### Workers, gate and ERP

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/workers` | Workers with a READY face from the ERP, and their current vest |
| GET | `/api/attendance?day=YYYY-MM-DD` | Local gate log for the day: `events`, `entries`, `exits`, `active_links` |
| GET | `/gate` | Worker gate screen (`?kiosk=1` hides the link back to the dashboard, `?cam=N` picks the gate camera) |
| GET | `/api/gate-board` | Today's visits from Supabase with local photo URLs, the gate cameras, and connection status |
| POST | `/api/gate-window` | Open the gate screen as its own desktop window; `ok: false` in a browser |
| GET | `/api/vest` | Active vest links |
| GET | `/api/faceid/status` | Face model status and gallery size |
| GET | `/api/erp/status` | Sync state, outbox counts, recent failed events |
| POST | `/api/erp/refresh` | Reload ERP reference data now |
| POST | `/api/erp/retry` | Re-queue failed events |

### Violations and reports

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/violations?limit=200` | Newest local violations (at most 1,000) |
| DELETE | `/api/violations` | Delete every local violation row (the UI asks first; the ERP is unaffected) |
| POST | `/api/report/run` `{day?}` · GET `/api/reports` · GET `/api/reports/download?name=` | Excel reports |
| POST | `/api/notify/test` | Telegram test message |

### Cameras, model and settings

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/cameras` | Cameras with `role`, `code`, `gate_line`, `erp_known` (includes sources and passwords) |
| POST | `/api/cameras` `{set}` / `{remove}` / `{add}` | Replace, remove or add; restarts the engine |
| POST | `/api/cameras/config` `{id, role?, code?, gate_line?}` | Change a camera's ERP settings; `gate_line: null` removes the line |
| GET | `/api/cameras/{i}/frame` | One raw JPEG frame (for the line editor) |
| POST | `/api/cameras/test` · `/api/scan` | Test a source; scan the LAN |
| POST | `/api/model` `{name}` · `/api/export` `{format}` | Switch model; export to ONNX or TensorRT |
| POST | `/api/settings` `{...}` | Save keys marked UI above (secrets are ignored) |

## WebSocket event kinds

`violation` · `gate` (`in` or `out`) · `system` · `export` · `alert` (disk, gate not configured).

## Useful SQL

The local SQLite database is `data/violations.db`:

```sql
-- Who is on site now, by vest
SELECT vest_code, user_id, employee_code, linked_at FROM active_links ORDER BY linked_at;

-- What's waiting for, or was rejected by, the ERP
SELECT lane, kind, status, attempts, last_error FROM outbox WHERE status <> 'done' ORDER BY seq;

-- Today's gate log
SELECT ts, direction, employee_code, vest_code, note FROM gate_events
WHERE ts >= date('now', 'localtime') ORDER BY ts;
```

In Supabase, as the ERP owner:

```sql
-- Today's visits recorded by detection
SELECT u.employee_code, c.check_in_at, c.check_out_at, c.auto_closed, v.vest_code
FROM check_in c JOIN app_user u ON u.id = c.user_id
LEFT JOIN ppe_linking l ON l.id = c.ppe_linking_id LEFT JOIN ppe_vest v ON v.id = l.ppe_vest_id
WHERE c.event_id IS NOT NULL AND c.check_in_at >= date_trunc('day', now())
ORDER BY c.check_in_at;

-- Violations waiting for HSE to identify the worker
SELECT id, violation_type, detected_at FROM violation WHERE user_id IS NULL ORDER BY detected_at DESC;
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Header says **ERP: thiếu .env** | Neither `DETECTION_DB_HOST` + `DETECTION_DB_USER` nor `STEELSIGHT_DB_URL` is set. Put `.env` beside the app or in `data/`, then restart |
| **ERP: mất kết nối** | Hover the chip for the error. Check internet access, the pooler host and port 5432, the role password, and whether the Supabase project is paused (free tier). Events wait in the outbox |
| Events listed as rejected in Settings | Usually an unknown camera code: add it to the ERP `camera` table or fix the camera's code, then press *Gửi lại sự kiện bị từ chối* |
| ERP violations have no photo | Storage isn't configured (`SUPABASE_URL` and `SUPABASE_SERVICE_KEY`), or the `detection-snapshots` bucket is missing |
| Nobody is checked in at the gate | The camera role is *Cổng*, the line is drawn, and `face_id.workers > 0` in `/api/state` (faces READY in the ERP). The person must walk across the line, not stand on it |
| Check-in but no vest link | The vest number wasn't confirmed within 8 s, or no `ppe_vest` row matches its digits |
| Violations in a zone have no worker | The worker's vest isn't linked (they weren't read at the gate), or the number wasn't read in the zone |
| ERP shows "early" and then "late" around lunch | Known ERP rule issue; see `SYSTEM_OVERVIEW.md` §11 |
| `face_embedding` stays PENDING | Storage isn't configured, or the photo isn't in `face-photos`. Download errors are retried every 30 s |
| Camera tile stays black | Test the URL. Common Hikvision paths are `/Streaming/Channels/101` and `/102`. Encode `@` in passwords as `%40` |
| `.engine` isn't used | Built on another GPU or TensorRT version; rebuild with `scripts/build_engine.py` |
| Low FPS | Use the TensorRT engine, lower `detect_imgsz`, or use a smaller model |
