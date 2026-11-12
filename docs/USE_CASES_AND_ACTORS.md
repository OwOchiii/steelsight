# SteelSight Detection: Use Cases and Actors

This document describes who uses the detection app and what they can do in the current build. Screen names are the dashboard tabs: *Giám sát* (Monitor), *Công nhân & Cổng* (Workers & Gate), *Lịch sử* (History) and *Cài đặt* (Settings). People and records are managed in the ERP; this app sees, decides and reports.

The app has no roles in this build. Login is bypassed, so anyone at the machine can do everything below. The ERP's roles (Worker, HSE officer, Manager, Admin) apply to what happens next in the ERP: reviewing violations, disputes and attendance.

## 1. Actors

### 1.1 People

| Actor | Who | What they do with the app |
| --- | --- | --- |
| HSE officer | Safety officer in the site office | Watches the live view, responds to alerts, reviews history and check-ins, reads the daily report |
| Site administrator | Whoever installs and runs the machine | Installs, connects the ERP, adds cameras with their ERP codes, draws the gate line, tunes settings |
| Worker | Site worker enrolled in the ERP, wearing a numbered vest | Walks in through the gate (checked in, vest linked), works in the zones (named by vest number in alerts), walks out for lunch or home (checked out, vest unlinked) |
| Unknown person | Visitor or intruder who isn't enrolled | Reported as `intruder` when not wearing a vest, or by vest number when wearing an unlinked vest |
| Manager | Site manager | Reads the emailed Excel report or Telegram messages; doesn't need to use the app |

### 1.2 Systems

| Actor | Interaction |
| --- | --- |
| IP camera or webcam | Supplies video by RTSP, by index or from a file |
| SQL Server | Stores violations and vest links; SQLite is used when it's unreachable |
| Microsoft edge-tts service | Synthesises each new alert sentence once, over the internet |
| Telegram Bot API | Receives violation and system messages when enabled |
| SMTP server | Sends the daily report when enabled |
| Central SteelSight server | Receives violation metadata from `reporter.py` when enabled |
| Steelsight ERP and Supabase | Receives check-ins, check-outs, vest links and violations in the database, snapshots in Storage, and burst alerts through its API. Supplies faces, cameras, vests and active links |

## 2. Use case diagram

```mermaid
flowchart LR
    HSE([HSE officer])
    ADM([Site administrator])
    WRK([Worker])
    UNK([Unknown person])
    MGR([Manager])

    subgraph App[SteelSight detection app]
        UC1[UC-1 Install and start]
        UC2[UC-2 Add or change cameras]
        UC3[UC-3 Enrolment from the ERP]
        UC4[UC-4 Enter: check in, link vest]
        UC5[UC-5 Leave: check out, unlink vest]
        UC6[UC-6 Watch and respond to a violation]
        UC7[UC-7 Handle an intruder]
        UC8[UC-8 Review violation history]
        UC9[UC-9 Review check-ins]
        UC10[UC-10 Get the daily report]
        UC11[UC-11 Change settings]
        UC12[UC-12 Switch or speed up the model]
        UC13[UC-13 Set up Telegram]
        UC14[UC-14 Automatic housekeeping]
    end

    ADM --> UC1 & UC2 & UC11 & UC12 & UC13
    HSE --> UC6 & UC7 & UC8 & UC9 & UC10
    WRK --> UC4 & UC5
    ERP([Steelsight ERP]) --> UC3
    UC4 & UC5 & UC6 --> ERP
    WRK -. named in .-> UC6
    UNK --> UC7
    MGR --> UC10
```

## 3. Use cases

### UC-1 Install and start

- **Actor:** site administrator.
- **Flow:**
  1. Copy the project folder to a Windows machine and run `setup.bat`. It installs Python 3.10, a virtual environment, CUDA or CPU PyTorch and the libraries, builds a TensorRT engine if there's an NVIDIA GPU, and creates a desktop shortcut.
  2. Start the app with `run.bat` or the shortcut. A native window opens, or the browser if WebView2 isn't available.
  3. The model loads in the background; the header chip shows "đang nạp model…" until it's ready. The engine then starts on every camera in `cameras.json`.
  4. On first run, InsightFace and EasyOCR download their models. Until they're ready, detection runs without names.
- **Result:** live video with detections on the Monitor tab.
- **Alternatives:** `python run.py` opens the dashboard in a browser. `build_exe.ps1` builds a `.exe` that needs no Python.

### UC-2 Connect the ERP and set up cameras

- **Actor:** site administrator.
- **Flow:**
  1. Put the ERP secrets in `.env` (`QUICK_REFERENCE.md`, *Connect to the ERP*) and restart.
  2. In Settings → *Camera của bạn*, add each camera by IP, RTSP URL or webcam. Optionally test it first, or use *Quét camera IP tự động*.
  3. For each camera, enter its **ERP code** (for example `CAM-B2`), choose **Khu vực** (zone) or **Cổng** (gate), and press *Lưu*. The row shows whether the code exists in the ERP.
  4. For the gate camera, press *Vạch cổng*. On the live frame, click the two ends of the line, then one point **inside** the site, and save.
  5. Switch on *Đồng bộ ERP* and save. The header chip shows **ERP ✓**.
- **Result:** the engine restarts with the gate monitored and every camera reporting to the ERP.
- **Failures:**
  - A gate camera with no line shows a warning, and nothing is recorded there.
  - Violations from a camera whose code isn't in the ERP are listed as rejected until the code is fixed and they're re-sent.

### UC-3 Enrolment from the ERP

- **Actors:** the ERP (an admin uploads a worker's photo there), and the system.
- **Flow:**
  1. The ERP creates a `face_embedding` PENDING row.
  2. Within 30 s the app downloads the photo, finds the face, checks it isn't another worker, and writes READY with the vector. If it can't, it writes FAILED with the reason, such as no clear face.
  3. Within 5 minutes, or straight away with *Nạp lại dữ liệu ERP*, the worker appears in the Workers & Gate list.
- **Notes:** the list shows employee codes, because the detection role can't read names. Deleting a worker in the ERP removes their face.

### UC-4 Enter the site: check in and link the vest

- **Actor:** worker.
- **Trigger:** the worker walks across the gate line towards the inside.
- **Flow:**
  1. Within 8 s, the face is matched twice to the same worker, and the vest number is read the same way twice.
  2. The app records the entry: snapshot, local gate log, the vest linked to the worker, and a toast "*W007* vào công trường · áo số 12".
  3. In the ERP, in one transaction:
     - any open visit is closed;
     - the worker's old link, and the vest's old link, are ended;
     - the new vest link is written;
     - the check-in is written with face similarity, today's shift, the gate camera and zone, and the vest.
- **Alternatives:**
  - The vest number isn't read in time: the worker is checked in without a vest, and zone violations can't be named until the next entry.
  - The face isn't recognised: nothing is recorded, and the dashboard shows "có người vào nhưng không nhận ra khuôn mặt".
  - The worker steps back over the line before being recorded: the crossing is cancelled.
- **Not wearing a hard hat yet** (for example, it's in his hand):
  - With *chờ thấy ĐỦ mũ + áo* on, the gate waits up to 5 s for him to put it on. He is checked in either way, with the time he crossed the line.
  - If it's still not on his head after 5 s, the check-in note says "Vào thiếu mũ bảo hộ".
  - After 1.5 s without it, the speaker says "Vui lòng đội mũ bảo hộ." After 10 s, a `NO_HARD_HAT` violation is recorded and announced with his code.
- **Lunch:** the return after lunch is a new visit, possibly with a different vest.

### UC-5 Leave the site: check out and unlink the vest

- **Actor:** worker.
- **Trigger:** the worker walks across the gate line towards the outside.
- **Flow:**
  1. The worker is identified by face if it's visible, otherwise by the vest number on their back and its active link.
  2. The app records the exit locally and ends the vest link. In the ERP it sets `check_out_at` on the open visit and `unlinked_at` on the link.
- **Alternatives:**
  - The worker can't be identified, for example with the vest off and facing away: nothing is recorded and a notice is shown. The visit is closed as an estimate at the worker's next entry, or after the day ends (`close_stale_check_ins`).
- **Notes:** crossing the same way again within 30 s is ignored.

### UC-6 Watch and respond to a violation

- **Actors:** HSE officer; the worker is named in it.
- **Trigger:** a tracked person has had no hard hat, or no vest, in view for 10 s. At 1.5 s they've already heard a reminder, for example "Vui lòng đội mũ bảo hộ.", which isn't recorded.
- **Flow:**
  1. The app works out who it is: the face (gate camera only), then the vest number and its active link, then the vest number alone.
  2. It records the violation with a cropped photo, beeps, and speaks a Vietnamese alert on the server speaker. For example: "Cảnh báo! Công nhân *W007* không đội mũ bảo hộ." It writes the violation to the ERP (`NO_HARD_HAT` or `NO_VEST`; two rows when both are missing), where the trigger names the worker from the vest link and the safety score updates.
  3. The violation appears in the live feed beside the cameras, with the photo and the worker's name, or vest number, or track number. The KPI tiles update. Clicking a camera opens it full-size.
  4. The HSE officer goes to the worker, or calls them, using the name or vest number.
- **Repeats:** the same person and missing item isn't recorded again for 60 s, on any camera. If one camera produces 5 or more ERP violation rows within 60 s, the app also sends a burst alert, and the ERP notifies every HSE officer.
- **Browser sound:** if the server didn't speak (for example, because TTS is off), the browser plays a generic mp3 for the type. Press 🔊 once to allow browser audio.
- **Notes:** people under 40 px tall aren't judged. An unknown person wearing a vest is reported without a name after 2 s if their number can't be read.

### UC-7 Handle an intruder

- **Actors:** unknown person; HSE officer.
- **Trigger:** a person with no vest who can't be identified by face or vest number, for 10 s, after a reminder at 1.5 s.
- **Flow:** recorded locally as `intruder` (critical) and in the ERP as `NO_VEST` with no worker, for HSE to identify. The server says "Cảnh báo! Phát hiện người lạ xâm nhập công trường tại *<camera>*", and the feed shows it.
- **Notes:** this sentence is generated in advance for each camera, so it plays without delay. The browser has no intruder mp3, and the KPI tiles don't count intruders separately, although they're in the total.

### UC-8 Review violation history

- **Actor:** HSE officer.
- **Flow:** the History tab lists the 200 newest violations, with photo, severity, type, camera, time, track number and confidence.
- **Alternative:** *Xóa tất cả* deletes every **local** violation row after a confirmation. Rows already sent to the ERP stay there. Evidence photos stay on disk until the retention period removes them.
- **Notes:**
  - There's no filter or search; the API returns at most 1,000 rows.

### UC-9 Review the gate log

- **Actor:** HSE officer.
- **Flow:** on Workers & Gate, pick a date. The log shows each crossing with its photo, worker code, time, direction (VÀO or RA), vest number, camera and a note, such as "không đọc được số áo".
- **Notes:** attendance tags (late, early) and corrections live in the ERP's Attendance page.

### UC-10 Get the daily report

- **Actors:** HSE officer, manager.
- **Flow:** shortly after 01:00 every day, the app builds an Excel file for the day before, with totals and one row per violation including an embedded photo. It saves the file in `data/reports/`, and emails it if email is set up.
- **Alternatives:** Settings → *Báo cáo Excel hằng ngày* can build a report now, and list and download past reports.
- **Notes:** the report doesn't include worker names or vest numbers yet.

### UC-11 Change settings

- **Actor:** site administrator.
- **Flow:** in Settings, change the confidence threshold, input size, stream FPS, evidence saving, beep, retention days, disk warning level, Telegram, and the daily report and email. Save applies them right away. Changing the input size reloads the model.
- **Notes:**
  - The screen saves the face settings, the hard hat and vest seconds, the cooldown, ERP sync, the burst limit and the site time zone.
  - The violation throttle applies only to the older rule set.
  - OCR, TTS and gate timings can only be changed in `data/settings.json`. `QUICK_REFERENCE.md` lists them all.

### UC-12 Switch or speed up the model

- **Actor:** site administrator.
- **Flow:**
  1. Pick a model from the header list and press *Đổi model*. The engine stops, the new model loads, and the engine restarts.
  2. To go faster, use Settings → *Tăng tốc GPU* to export the current model to ONNX or TensorRT. Progress shows on screen. The engine is paused during the export and restarts on the new file.
- **Notes:** a TensorRT engine only works on the GPU and TensorRT version that built it. If it can't load, the app quietly uses the `.pt`.

### UC-13 Set up Telegram

- **Actor:** site administrator.
- **Flow:** in Settings → *Cảnh báo Telegram*, enter the bot token and chat ID, switch it on, save, then press test.
- **Result:** each violation is sent with its photo, at most once every 30 s per camera and type, plus low-disk warnings.

### UC-14 Automatic housekeeping

- **Actor:** the system.
- **Flow:** at startup and every 30 minutes, the app deletes evidence day folders and violation rows older than 30 days, and checks free disk space. When free space first falls below 5 GB, it shows a warning and sends it to Telegram if enabled.
- **Notes:** gate photos (`data/attendance/`) and sent outbox rows aren't cleaned up yet.

## 4. Not supported in this build

| Need | Status |
| --- | --- |
| Sign-in and roles | Code exists, but it's bypassed |
| Disputes and HSE review of violations | In the ERP |
| Enrolling or deleting workers | In the ERP |
| Manual vest link or unlink | Not available; belongs in the ERP |
| PPE state recorded with the check-in | Optional (`gate_require_ppe`): a note on the check-in lists what was missing |
| Lunch-aware late and early tags | ERP change pending |
| Gloves and harness | Not detected |
| Camera-offline alerts | Not sent |

## Document control

- Version 3.0, 6 November 2026: gate check-in and check-out, ERP enrolment, ERP sync. Version 2.0: rewritten from the code.
