# SteelSight Detection: Use Cases and Actors

This document describes who uses the detection app and what they can do in the current build. Screen names are the dashboard tabs: *Giám sát* (Monitor), *Công nhân & Cổng* (Workers & Gate), *Lịch sử* (History) and *Cài đặt* (Settings). People and records are managed in the ERP; this app sees, decides and reports.

The app has no roles in this build. Login is bypassed, so anyone at the machine can do everything below. The ERP's roles (Worker, HSE officer, Manager, Admin) apply to what happens next in the ERP: reviewing violations, disputes and attendance.

## 1. Actors

### 1.1 People

| Actor | Who | What they do with the app |
| --- | --- | --- |
| HSE officer | Safety officer in the site office | Watches the live view, responds to alerts, reviews history and check-ins, reads the daily report |
| Site administrator | Whoever installs and runs the machine | Installs, connects the ERP, adds cameras with their ERP codes, draws the gate line, tunes settings |
| Worker | Site worker enrolled in the ERP with a face photo and consent | Walks in through the gate (checked in by face), works in the zones (PPE checked, possibly suggested by face), walks out for a break or home (checked out by face) |
| Unknown person | Visitor or stranger who isn't enrolled | Not checked in; a PPE violation has no suggestion, and HSE can confirm it as Stranger in the ERP |
| Manager | Site manager | Reads the emailed Excel report, and gets ERP notices on Zalo; doesn't need to use the app |

### 1.2 Systems

| Actor | Interaction |
| --- | --- |
| IP camera or webcam | Supplies video by RTSP, by index or from a file |
| SQLite (local) | Stores violations, the gate log and the ERP outbox |
| Microsoft edge-tts service | Synthesises each new alert sentence once, over the internet |
| SMTP server | Sends the daily report when enabled |
| Central SteelSight server | Receives violation metadata from `reporter.py` when enabled |
| Steelsight ERP and Supabase | Receives check-ins, check-outs and violations (with a suggested person) in the database, and photos in `evidence-photos`. Supplies faces and cameras. Alerts HSE and sends every notice itself (web, then Zalo) |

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
        UC4[UC-4 Enter: check in by face]
        UC5[UC-5 Leave: check out by face]
        UC6[UC-6 Watch and respond to a violation]
        UC7[UC-7 A person nobody recognises]
        UC8[UC-8 Review violation history]
        UC9[UC-9 Review check-ins]
        UC10[UC-10 Get the daily report]
        UC11[UC-11 Change settings]
        UC12[UC-12 Switch or speed up the model]
        UC14[UC-14 Automatic housekeeping]
    end

    ADM --> UC1 & UC2 & UC11 & UC12
    HSE --> UC6 & UC7 & UC8 & UC9 & UC10
    WRK --> UC4 & UC5
    ERP([Steelsight ERP]) --> UC3
    UC4 & UC5 & UC6 --> ERP
    WRK -. suggested in .-> UC6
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
  4. On first run, InsightFace downloads its model. Until it's ready, detection runs without check-ins or suggestions.
- **Result:** live video with detections on the Monitor tab.
- **Alternatives:** `python run.py` opens the dashboard in a browser. `build_exe.ps1` builds a `.exe` that needs no Python.

### UC-2 Connect the ERP and set up cameras

- **Actor:** site administrator.
- **Flow:**
  1. Put the ERP secrets in `.env` (`QUICK_REFERENCE.md`, *Connect to the ERP*) and restart.
  2. In Settings → *Camera của bạn*, add each camera by IP, RTSP URL or webcam. Optionally test it first, or use *Quét camera IP tự động*.
  3. For each camera, enter its **ERP code** (for example `CAM-B2`), choose **Khu vực** (PPE zone), **Cổng** (gate line) or **Máy quét khuôn mặt** (face kiosk), and press *Lưu*. The row shows whether the code exists in the ERP.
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
- **Notes:** the list shows full names (ERP V13). Deleting a worker in the ERP removes their face.

### UC-4 Enter the site: check in

- **Actor:** worker.
- **Trigger:** the worker walks across the gate line towards the inside, or stands at the face kiosk.
- **Flow:**
  1. Within 8 s, the face is matched twice to the same worker, at least 1 s apart (SRS BR-28).
  2. The app records the entry: snapshot, local gate log, the speaker greets the worker by name, and a toast "*W007* vào công trường".
  3. In the ERP, in one transaction: any open visit is closed, and the check-in is written with face similarity, the worker's shift if it starts within 60 minutes (BR-30), and the gate camera and zone.
- **Alternatives:**
  - The face isn't recognised: nothing is recorded, and the dashboard shows "có người vào nhưng không nhận ra khuôn mặt".
  - The worker steps back over the line before being recorded: the crossing is cancelled.
  - At the kiosk, a scan within 5 minutes of the last one is ignored, and the screen says when to scan again (BR-29).
- **Not wearing a hard hat yet** (for example, it's in his hand):
  - With *chờ thấy ĐỦ mũ + áo* on, the gate waits up to 5 s for him to put it on. He is checked in either way, with the time he crossed the line.
  - If it's still not on his head after 5 s, the check-in note says "Vào thiếu mũ bảo hộ".
  - After 1.5 s without it, the speaker says "Vui lòng đội mũ bảo hộ." After 10 s, a `NO_HARD_HAT` violation goes to the ERP for HSE review.
- **Breaks:** the return after a break is a new visit on the same shift.

### UC-5 Leave the site: check out

- **Actor:** worker.
- **Trigger:** the worker walks across the gate line towards the outside, or scans at the kiosk at least 5 minutes after checking in.
- **Flow:**
  1. The worker is identified by face.
  2. The app records the exit locally. In the ERP it sets `check_out_at` on the open visit.
- **Alternatives:**
  - The face isn't seen, for example facing away: nothing is recorded and a notice is shown. The ERP flags the visit Incomplete 20 minutes after the shift ends and closes it 4 hours after (BR-35); the worker can explain it with a *Missing check-out* ticket.
- **Notes:** crossing the same way again within 30 s is ignored.

### UC-6 Watch and respond to a violation

- **Actors:** HSE officer; the worker may be suggested in it.
- **Trigger:** a tracked person has had no hard hat for 10 s, or no vest for 3 s (SRS BR-43). At 1.5 s they've already heard a reminder, for example "Vui lòng đội mũ bảo hộ.", which isn't recorded (BR-42).
- **Flow:**
  1. If the person's face was confirmed on that camera, it becomes the **suggestion**, with its similarity (BR-47).
  2. The app records the violation with a cropped photo, beeps, and speaks a Vietnamese alert naming the zone, never a person: "Cảnh báo! Có người không đội mũ bảo hộ tại *Khu B*." It writes one row to the ERP (`NO_HARD_HAT`, `NO_VEST`, or `NO_HARD_HAT_AND_VEST` when both are missing, BR-45), which starts as `PENDING_REVIEW` with no person.
  3. The ERP alerts the HSE Officer on duty, in the web app and on Zalo (BR-54).
  4. The violation appears in the live feed with the photo and "Gợi ý: <name> (62%)" when there's a suggestion. Clicking a camera opens it full-size.
  5. The HSE officer confirms the person (the suggestion, someone on site, or the zone's team), marks a stranger, or dismisses it, in the ERP (BR-48).
- **Repeats:** the same tracked person and missing item isn't recorded again on that camera for 60 s (BR-44).
- **Browser sound:** if the server didn't speak (for example, because TTS is off), the browser plays a generic mp3 for the type. Press 🔊 once to allow browser audio.
- **Notes:** people under 40 px tall aren't judged (BR-41). Most work-zone violations have no suggestion, because a face is identifiable only within about 7 m.

### UC-7 A person nobody recognises

- **Actors:** unknown person; HSE officer.
- **Trigger:** a person missing PPE whose face doesn't match anyone, or can't be seen.
- **Flow:** recorded like any violation, with no suggestion. In the ERP the HSE officer can confirm it as **Stranger**, with a note such as the visitor's company (BR-52). A stranger has no score.

### UC-8 Review violation history

- **Actor:** HSE officer.
- **Flow:** the History tab lists the 200 newest violations, with photo, severity, type, camera, time, track number and confidence.
- **Alternative:** *Xóa tất cả* deletes every **local** violation row after a confirmation. Rows already sent to the ERP stay there. Evidence photos stay on disk until the retention period removes them.
- **Notes:**
  - There's no filter or search; the API returns at most 1,000 rows.

### UC-9 Review the gate log

- **Actor:** HSE officer.
- **Flow:** on Workers & Gate, pick a date. The log shows each crossing with its photo, worker code, time, direction (VÀO or RA), camera and a note, such as "Vào thiếu mũ bảo hộ".
- **Notes:** attendance tags (late, early) and corrections live in the ERP's Attendance page.

### UC-10 Get the daily report

- **Actors:** HSE officer, manager.
- **Flow:** shortly after 01:00 every day, the app builds an Excel file for the day before, with totals and one row per violation including an embedded photo. It saves the file in `data/reports/`, and emails it if email is set up.
- **Alternatives:** Settings → *Báo cáo Excel hằng ngày* can build a report now, and list and download past reports.
- **Notes:** the report doesn't include the suggested person yet. The monthly report with confirmed people is in the ERP.

### UC-11 Change settings

- **Actor:** site administrator.
- **Flow:** in Settings, change the confidence threshold, input size, stream FPS, evidence saving, beep, retention days, disk warning level, and the daily report and email. Save applies them right away. Changing the input size reloads the model.
- **Notes:**
  - The screen saves the face settings, the reminder, hard hat and vest seconds, the cooldown, ERP sync and the site time zone.
  - TTS, face-on-PPE-camera and gate timings can only be changed in `data/settings.json`. `QUICK_REFERENCE.md` lists them all.

### UC-12 Switch or speed up the model

- **Actor:** site administrator.
- **Flow:**
  1. Pick a model from the header list and press *Đổi model*. The engine stops, the new model loads, and the engine restarts.
  2. To go faster, use Settings → *Tăng tốc GPU* to export the current model to ONNX or TensorRT. Progress shows on screen. The engine is paused during the export and restarts on the new file.
- **Notes:** a TensorRT engine only works on the GPU and TensorRT version that built it. If it can't load, the app quietly uses the `.pt`.

### UC-14 Automatic housekeeping

- **Actor:** the system.
- **Flow:** at startup and every 30 minutes, the app deletes evidence day folders and violation rows older than 30 days, and checks free disk space. When free space first falls below 5 GB, it shows a warning (BR-76).
- **Notes:** gate photos (`data/attendance/`) and sent outbox rows aren't cleaned up yet.

## 4. Not supported in this build

| Need | Status |
| --- | --- |
| Sign-in and roles | Code exists, but it's bypassed |
| Appeals and HSE review of violations | In the ERP |
| Enrolling or deleting workers | In the ERP |
| Vest numbers | Removed (SRS CR-01, ADR-123) |
| PPE state recorded with the check-in | Optional (`gate_require_ppe`): a note on the check-in lists what was missing |
| Lunch-aware late and early tags | Done in the ERP (pays the overlap of all visits) |
| Gloves and harness | Out of scope (SRS OR-04) |
| Camera-offline alerts | Shown Offline on the dashboard only |

## Document control

- Version 4.0, 23 November 2026: matched to the SRS of 23/11/2026 (no vest numbers, suggestions, no Telegram or burst alerts).
- Version 3.0, 6 November 2026: gate check-in and check-out, ERP enrolment, ERP sync. Version 2.0: rewritten from the code.
