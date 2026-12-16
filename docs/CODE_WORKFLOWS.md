# Code Workflows

How the code runs, one workflow at a time: which method calls which, what each one takes, and what it gives back. Written for someone who is new to Python. Every field and argument named here is also explained by a comment in the code.

**How to read it:** learn the [words](#1-words-used-everywhere) first, then follow **one** workflow with the code open beside it. Search for the method name (Ctrl+Shift+F). Line numbers are left out because they change.

| Workflow | Start at |
|---|---|
| [A. App start](#a-app-start) | `desktop.py` → `main` |
| [B. One camera picture](#b-one-camera-picture) | `engine.py` → `Engine._loop` |
| [C. Who is this face?](#c-who-is-this-face) | `people/faceid.py` → `FaceService.update` |
| [D. Face scan: in, out or wait](#d-face-scan-in-out-or-wait) | `gate/scanner.py` → `ScannerMonitor.process` |
| [E. Missing helmet or vest](#e-missing-helmet-or-vest) | `safety/monitor.py` → `SafetyMonitor.process` |
| [F. Sending to the ERP](#f-sending-to-the-erp) | `erp/sync.py` → `ErpSync._db_loop` |
| [G. Enrolling a face](#g-enrolling-a-face) | `erp/sync.py` → `ErpSync.process_enrolments` |
| [H. Updating the screen](#h-updating-the-screen) | `web/routes/live.py` → `ws` |

All paths are inside `steelsight/`, except `desktop.py`.

## 1. Words used everywhere

### Short names

| Name | What it holds | Example |
|---|---|---|
| `i`, `cam`, `cam_index` | Camera number, from 0. In `state.py` and `engine.py`, `cam` can also be the camera's settings (a dict) | `0` |
| `frame` | One picture: a grid of pixels, height × width × 3 colours | shape `(720, 1280, 3)` |
| `full`, `scale` | The original picture, and how many times wider it is than `frame` | `2.0` |
| `bbox` | A rectangle in pixels: left, top, right, bottom | `(350, 200, 450, 700)` |
| `pid` | **Temporary** number for a person on one camera | `1` |
| `worker_id` | Employee's ERP ID as **text** | `"7"` |
| `uid`, `user_id` | The same ID as a **number** | `7` |
| `conf`, `score` | How sure the model is, or how similar the face is, 0 to 1 | `0.62` |
| `now`, `t` | Time in seconds | `1765600000.5` |
| `ts`, `now_dt` | Time as a date and time | `2026-12-13 07:55` |
| `p` | A crossing or scan that is still waiting for a decision | see [D](#d-face-scan-in-out-or-wait) |
| `st` | What is remembered about one person (or one camera's statistics, at the end of `Engine._process`) | see [C](#c-who-is-this-face), [E](#e-missing-helmet-or-vest) |
| `ev` | A finished check-in or check-out | see [D](#d-face-scan-in-out-or-wait) |
| `eid`, `event_id` | Unique ID that stops the ERP saving the same event twice | `"3f2a…"` |

**The most common mix-up:** `pid` is *not* the employee. If An leaves the picture and comes back later, An usually gets a new `pid`, but `worker_id` is still `"7"`.

### Data passed between methods

| Name | Shape | In plain words |
|---|---|---|
| `detections` | `[Detection(cls_id, name, conf, bbox)]` | Everything YOLO found |
| `tracked` | `[(bbox, pid)]` | The people, each with a number |
| `ppe_by_pid` | `{1: {"helmet": 0.88}}` | Person 1 is wearing a helmet; no vest was seen |
| `person_violations` | `{1: {MISSING_HELMET: 0.77}}` | YOLO saw a `NoHelmet` box on person 1 |
| `identities` | `{1: {"worker_id": "7", "name": "An", "score": 0.62, …}}` | Person 1 is An. `worker_id` is `None` until confirmed |

### Python you need here

| Code | Meaning |
|---|---|
| `self.x` | Field `x` of this object (like `this.x`) |
| `_name` | Private by convention: used only inside its own class or file |
| `d.get(k)` | Value for key `k`, or `None` if it isn't there |
| `a or b` | `a`, unless it is empty or `None`; then `b` |
| `Optional[int]` | An `int` or `None` |
| `Callable` | A **function** stored in a variable, to be called later |
| `[x for x in items if ok]` | A new list with only the items that pass |
| `return` inside a check | Stop this method here; nothing below it runs |

## 2. The big picture

```
camera ─► CaptureWorker ─► Engine._loop ─► Detector (YOLO) ─► Engine._process
                                                                  │
                                SimpleTracker gives each person a pid
                                                                  │
                        ┌─────────────────────────────────────────┴──────┐
              scanner / gate camera                                 zone camera
              FaceService: who?                        FaceService: who? (a suggestion)
              ScannerMonitor: in / out / wait          SafetyMonitor: helmet? vest?
                        │                                                │
                        └──► SQLite ──► Outbox ──► ErpSync ──► ERP ◄─────┘
                        └──► EventBus ──► WebSocket ──► screen
```

Several **threads** (parts that run at the same time) do this:

| Thread | Method | Job |
|---|---|---|
| One per camera | `CaptureWorker._run` | Keep only the newest picture |
| `steelsight-engine` | `Engine._loop` | YOLO and all the rules |
| `stream-encode-N` | `StreamEncoder._run` | Draw boxes, make the video picture |
| `faceid-worker` | `FaceService._worker` | Recognise faces |
| `erp-sync` | `ErpSync._db_loop` | Talk to the ERP |
| `steelsight-tts` | `Speaker._run` | Speak through the loudspeaker |

A slow face check or a lost internet connection therefore doesn't stop the video.

## A. App start

| # | Method | Takes | Does |
|---|---|---|---|
| 1 | `main` in `desktop.py` | `--debug` (optional) | Starts the local web server and opens the window |
| 2 | `AppState.__init__` in `web/state.py` | – | Creates every part once: storage, face service, outbox, ERP sync… |
| 3 | `AppState.startup` | – | Starts the background threads and begins loading YOLO |
| 4 | `Detector._load` | model file | Loads YOLO, then calls `on_ready` |
| 5 | `AppState._start_engine` | – | Creates `Engine` with the cameras and parts |
| 6 | `Engine.start` | – | For each camera: capture, tracker, gate or safety rules; then starts `_loop` |
| 7 | `AppState._make_gate` | `i`, `cam` | Looks at `cam["role"]` and chooses the rule |

Step 7 decides what each camera is for:

| `role` | Returns | Camera does |
|---|---|---|
| `"scanner"` | `ScannerMonitor` | Attendance by face ([D](#d-face-scan-in-out-or-wait)) |
| `"gate"` | `GateMonitor` | Attendance when someone crosses a drawn line |
| `"zone"` or empty | `None` | Helmet and vest rules ([E](#e-missing-helmet-or-vest)) |

**Functions passed as values.** `_make_gate` does `s.shifts_of = self.reference.shifts_of`, with no `()`. It hands over the *function itself*, so the scanner can ask for shifts later without knowing about the ERP.

## B. One camera picture

| # | Method | Takes | Gives |
|---|---|---|---|
| 1 | `CaptureWorker.read_latest_pair` | – | `(version, small picture, original, scale)` |
| 2 | `Engine._loop` | – | Collects new pictures from all cameras |
| 3 | `Detector.predict_batch` | `[picture]` | One list of `Detection` per picture |
| 4 | `Engine._process` | `i, frame, detections, full, scale` | Nothing; it runs steps 5 to 9 |
| 5 | `SimpleTracker.update` | `[bbox]` of people | `tracked` |
| 6 | `associate_violations`, `associate_ppe` | `detections, tracked` | `person_violations`, `ppe_by_pid` |
| 7 | `FaceService.update` | `i, full, tracked, now` | `identities` |
| 8 | `ScannerMonitor.process` / `GateMonitor.process` **or** `SafetyMonitor.process` | the data above | Finished check-ins, **or** new violations |
| 9 | `StreamEncoder.submit` | `frame` and results | Nothing; the video is drawn on another thread |

**How the tracker works:** if a box overlaps a box from the last picture enough (`TRACK_IOU_THRESHOLD`), it is the same person and keeps the same `pid`. Otherwise that person gets a new `pid`.

**On scanner and gate cameras**, `_process` throws away helmet and vest boxes. These cameras only record attendance, so the `GATE_REQUIRE_PPE` setting has no effect in the running app.

## C. Who is this face?

| # | Method | Takes | Gives |
|---|---|---|---|
| 1 | `FaceService.update` | `cam, frame, tracked, now` | What is known **so far**, at once |
| 2 | `head_crop` | `frame, bbox` of the person | Picture of the head and chest |
| 3 | `FaceService._worker` | the queue | Runs steps 4 to 6 on its own thread |
| 4 | `FaceRecognizer.largest_face` | head picture | The face and its 512 numbers, or `None` |
| 5 | `ErpGallery.match` | 512 numbers | `("7", "An", 0.62)`: the most similar worker |
| 6 | voting, inside `_worker` | the match | Sets `st["worker_id"]` when confirmed |

A face is confirmed after **2 votes** for the same worker (`FACE_CONFIRM_HITS`), at least 1 second apart, each at 0.45 similarity or higher (`FACE_MATCH_THRESHOLD`).

Step 1 doesn't wait for steps 3 to 6. The answer is `worker_id = None` for the first moments and `"7"` in a later picture.

Fields of `st`, from `_new_track_state`:

| Field | Meaning |
|---|---|
| `votes` | Votes per worker, e.g. `{"7": 1}` |
| `worker_id`, `name` | Confirmed person, or `None` |
| `score` | Similarity of the latest match |
| `misses`, `unknown` | Clear looks that matched nobody; after 3, marked as unknown |
| `pending` | `True` while a picture of this person is in the queue |
| `face_bbox` | Rectangle of the **face** (not the person) |

## D. Face scan: in, out or wait

| # | Method | Takes | Gives |
|---|---|---|---|
| 1 | `ScannerMonitor.process` | `tracked, identities, frame, now` | Skips a person until `worker_id` is known, then creates `p` |
| 2 | `GateMonitor._observe` | `p, face, ppe` | Copies the face into `p` |
| 3 | `ScannerMonitor._try_commit` | `pid, p, now, timed_out` | Calls `decide`, then step 5 or 6 |
| 4 | `ScannerMonitor.decide` | `uid, now_dt` | `{"action": "in" / "out" / "wait", …}` |
| 5 | `ScannerMonitor._not_yet` | `uid, plan` | **wait:** shows "scan again from HH:MM"; saves no attendance |
| 6 | `GateMonitor._commit_in` / `_commit_out` | `uid, p, now` | **in / out:** speaks, queues for the ERP, saves |
| 7 | `GateMonitor._log` | `ev` | `Storage.log_gate` writes SQLite; the `gate` event goes to the screen |

`ScannerMonitor` *extends* `GateMonitor`, so a method that isn't in `scanner.py` is in `monitor.py`.

### What `decide` checks, in order

First it looks up three things: the person's last scan today (`_last_scan`), the shift they may check in to now (`_window_shift`: 60 minutes before the start to 5 minutes after), and whether the last scan was too recent (`too_soon`).

| Last scan today | Situation | Result |
|---|---|---|
| IN | A **different** shift is open for check-in | `in`, to the new shift |
| IN, for a shift | Shift not over, has a time-off request | `out`, early |
| IN, for a shift | Shift not over, no request | `wait`, reason `shift`, until the shift ends |
| IN, for a shift | Shift is over | `out` |
| IN, no shift | Scanned too recently | `wait`, reason `cooldown` |
| IN, no shift | Otherwise | `out` |
| OUT, or none | Scanned too recently | `wait`, reason `cooldown` |
| OUT, or none | Otherwise | `in` (attendance only if a shift is open) |

**Example.** An's shift is 08:00–12:00 and An has no time-off request.

| Time | Result |
|---|---|
| 07:55 | `in`, attendance for the shift |
| 09:00 | `wait`, reason `shift`: "check out from 12:00" |
| 12:05 | `out`, attendance |
| 12:06 | `wait`, reason `cooldown` |

### Fields of `p` (waiting) and `ev` (finished)

| Field of `p` | Meaning |
|---|---|
| `t`, `ts` | When it started, in seconds and as a date and time |
| `crop` | Picture of the person |
| `face`, `score` | `worker_id` and best similarity |
| `direction` | `"in"`, `"out"`, or `None` before `decide` |
| `shift` | `(start, end)` or `None` |
| `attendance` | `True` if it counts as a check-in or check-out for a shift |
| `early` | `True` for leaving early with a time-off request |
| `helmet_seen`, `vest_seen` | Not used by the running app, see [B](#b-one-camera-picture) |

`ev` has `event_id`, `direction`, `user_id`, `employee_code`, `camera`, `face_score`, `ts`, `snapshot_path`, `note`, `attendance`, `early`, `shift_start` and `shift_end`.

**A camera with the `gate` role** differs in one way: `GateMonitor.process` watches the person's feet (`foot_point`) cross the line (`GateLine.side`), and the side they walk to decides in or out. There is no `decide`.

## E. Missing helmet or vest

| # | Method | Takes | Gives |
|---|---|---|---|
| 1 | `associate_ppe` | `detections, tracked` | Who is wearing what. A helmet counts only in the top 35% of the person |
| 2 | `SafetyMonitor.process` | `tracked, ppe_by_pid, person_violations, identities, …` | List of new `Violation` |
| 3 | `SafetyMonitor._remind` | `st, now` | Speaks a reminder once; saves nothing |
| 4 | `CooldownBook.cooling` | `key, flag, now` | `True` if this was reported less than 60 seconds ago |
| 5 | `Storage.save_evidence` | `frame, bbox, …` | Path of the saved photo |
| 6 | `Storage.insert` | `Violation` | Row in SQLite |
| 7 | `AppState._to_erp` | `Violation` | Queues it for the ERP ([F](#f-sending-to-the-erp)) |

**The timer is a subtraction.** Each time a helmet is seen, `st["last_helmet"] = now`. So `now - st["last_helmet"]` is how long it has been missing, and seeing the helmet once resets it to zero.

**Example** with the default settings, no helmet from second 0:

| Second | Result |
|---|---|
| 1.5 | Spoken reminder, nothing saved |
| 10 | Violation: photo, SQLite, ERP, sound |
| 11 to 69 | Still missing, but in the 60-second cooldown |
| 70 | Violation again |

Fields of `st`, from `_new_state`: `first_seen`, `last_seen`, `last_helmet`, `last_vest` (times), `helmet_seen`, `vest_seen` (seen at least once) and `reminded` (items already reminded about).

The person in a violation is only a **suggestion** from the face. An HSE Officer confirms it in the ERP.

## F. Sending to the ERP

Nothing goes straight to the ERP. It is first saved in a local queue, the **outbox**, so it survives a lost connection or an app restart.

| # | Method | Takes | Does |
|---|---|---|---|
| 1 | `Outbox.put` | `kind, payload, event_id` | Saves the event as `pending` |
| 2 | `ErpSync._db_loop` | – | Connects, runs `_timers`, then `_drain_db`, forever |
| 3 | `ErpSync._drain_db` | `conn` | Sends events one by one, oldest first |
| 4 | `Outbox.head` | `lane` | Gives the oldest waiting event |
| 5 | `ErpSync.apply` | `conn, item` | Chooses the handler by `kind` |
| 6 | handler, see below | `conn, p, eid` | Uploads the photo and runs the SQL |
| 7 | `Outbox.mark_done` / `mark_retry` / `mark_failed` | `seq` | Records the result |

In this file `p` is the **payload** (the data to send), not the waiting scan from D.

| `kind` | Created by | Handler | ERP table |
|---|---|---|---|
| `violation` | `AppState._to_erp` | `_violation` | `violation`, new row |
| `gate_in` | `GateMonitor._commit_in` | `_gate_in` | `check_in`, new row |
| `gate_out` | `GateMonitor._commit_out` | `_gate_out` | `check_in`, fills in `check_out_at` |

| Problem | What happens |
|---|---|
| No internet (`TransientError`) | `mark_retry`: the event stays first in line; waits 1, 2, 4… up to 60 seconds |
| ERP refuses the data (`PermanentError`) | `mark_failed`: skipped, so the next event can go |

`ErpSync._timers` also brings data **from** the ERP: cameras, faces and shifts every 5 minutes, and time-off requests every 30 seconds. A shift added in the ERP can therefore take up to 5 minutes to reach the scanner.

## G. Enrolling a face

The photo is uploaded in the **ERP**; this app does the calculation.

| # | Method | Takes | Gives |
|---|---|---|---|
| 1 | `ErpSync.process_enrolments` | `conn` | Finds photos marked `PENDING` |
| 2 | `ErpSync._load_photo` | photo path | The picture |
| 3 | `FaceService.embed_photo` | `img, user_id` | `(512 numbers, None)` or `(None, reason)` |
| 4 | `ErpSync.process_enrolments` | the result | Marks it `READY` or `FAILED` in the ERP |
| 5 | `ErpSync.refresh_reference` | `conn` | Downloads all faces again |
| 6 | `AppState._gallery_from_erp` | rows | Puts them in `ErpGallery`, and on disk for offline use |

YOLO isn't used here: the photo goes straight to InsightFace.

## H. Updating the screen

| # | Method | Takes | Does |
|---|---|---|---|
| 1 | `EventBus.push` | `kind, payload` | Adds an event with the next number, `seq` |
| 2 | `ws` in `web/routes/live.py` | the connection | Twice a second, sends new events and statistics |
| 3 | `EventBus.since` | `last_seq` | Gives only the events after that number |
| 4 | `onGateEvent` / `onRescan` in `web/static/gate.html` | the event | Shows the message on the gate screen |

Video is separate: `stream` in `live.py` keeps asking `Engine.frame` for the newest picture.

| `kind` | Meaning |
|---|---|
| `violation` | New violation |
| `gate` | Someone checked in or out |
| `gate_rescan` | Scanned, but has to wait |
| `system`, `alert` | Message for the operator |

## 3. Settings that change the rules

Defaults are in `core/config.py`. A value in `data/settings.json` **replaces** the default.

| Setting | Default | Used in |
|---|---|---|
| `CONFIDENCE_THRESHOLD` | 0.35 | B: how sure YOLO must be |
| `FACE_MATCH_THRESHOLD` | 0.45 | C |
| `FACE_CONFIRM_HITS` | 2 | C |
| `SCANNER_TOGGLE_SECONDS` | 300 | D: scan cooldown |
| `SHIFT_CHECKIN_EARLY_MINUTES` / `SHIFT_CHECKIN_LATE_MINUTES` | 60 / 5 | D |
| `EARLY_WARNING_SECONDS` | 1.5 | E |
| `HELMET_MISSING_SECONDS` | 10 | E |
| `VEST_MISSING_SECONDS` | 3 | E |
| `VIOLATION_COOLDOWN_SECONDS` | 60 | E |

If the app doesn't behave like this table, check `data/settings.json` first.

## 4. How to trace it yourself

1. Run `debug.bat`. Each message shows the file, line and method behind it.
2. Pick one workflow and do it for real, e.g. scan your face.
3. Open the methods in the order of the table above.
4. For each one, say in one sentence: what comes in, what goes out, what it saves.
5. To see a value, add `print(...)`, run again, then remove it.

The tests are small, readable examples: `tests/test_scanner.py` for D, `tests/test_safety.py` for E, `tests/test_outbox.py` and `tests/test_sync.py` for F.
