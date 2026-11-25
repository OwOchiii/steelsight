# Setting up and running SteelSight detection

How to get the detection app running on a Windows PC from scratch: prepare the models, install, connect to the ERP's Supabase, set up the cameras, and run it with the dashboard and the worker gate screen.

This repository is the demo build. Sign-in is switched off (see `DEMO_README.md`), so there is no account setup step.

## 1. What you need

| Item | Notes |
| --- | --- |
| Windows 10 or 11, 64-bit | The desktop window uses Microsoft Edge WebView2, which Windows 10/11 normally has |
| NVIDIA GPU and driver | Needed for TensorRT. Tested on an RTX 4060 laptop (6 GB). Without a GPU the app runs on the CPU, slowly |
| Internet on the first install and first run | About 3 GB of Python packages, plus the face and OCR models on first run |
| The ERP already deployed | Its Supabase project, with cameras, vests and workers entered. See `docs/erp_docs/deployment.md` |
| A network that allows port 5432 out | Supabase's database pooler uses it. Some school and office networks block it while HTTPS still works |
| Cameras on the same LAN | Hikvision IP cameras or an NVR, wired through the PoE switch. Connect the PC by cable, not Wi-Fi |

## 2. Models

The `models/` folder isn't in git. Copy it from the team's shared drive, or create the files as below.

| File | What it is | Where it comes from |
| --- | --- | --- |
| `models/yolo26m_best.pt` | The PPE detector (YOLO26m) | Trained by the team (2.1) |
| `models/yolo26m_best.engine` | The same model as a TensorRT engine, the fastest option | Built on each PC (2.2). It only works on the GPU it was built on |
| `models/yolo26m_best.onnx` | Portable copy, optional | Settings → Tăng tốc GPU → Xuất ONNX |
| `models/yolo26n.pt` | Fallback if no model is found | Downloaded by Ultralytics |
| `models/insightface/models/buffalo_l/` | Face detection and recognition (SCRFD + ArcFace) | Downloaded automatically on first run |
| `models/easyocr/` | Vest-number OCR | Downloaded automatically on first run |

### 2.1 Training the PPE model (only if you don't have `yolo26m_best.pt`)

The app expects exactly these 5 classes, in this order:

| Id | Class |
| --- | --- |
| 0 | `Helmet` |
| 1 | `NoHelmet` |
| 2 | `Vest` |
| 3 | `NoVest` |
| 4 | `Person` |

1. Put the labelled dataset in YOLO format, with `images/` and `labels/` split into `train` and `val`, and a `ppe.yaml` beside it:

   ```yaml
   path: D:/datasets/ppe
   train: images/train
   val: images/val
   names: [Helmet, NoHelmet, Vest, NoVest, Person]
   ```

2. After the install in section 3, train from the project folder:

   ```bat
   .venv\Scripts\yolo.exe detect train model=yolo26m.pt data=D:\datasets\ppe\ppe.yaml imgsz=640 epochs=100 batch=-1 device=0
   ```

   `batch=-1` picks the largest batch that fits in GPU memory. The result is `runs\detect\train\weights\best.pt`.

3. Copy it to `models\yolo26m_best.pt`.

To check the class names of any model:

```bat
.venv\Scripts\python.exe -c "from ultralytics import YOLO; print(YOLO('models/yolo26m_best.pt').names)"
```

### 2.2 Building the TensorRT engine

`setup.bat` builds it for you (section 3). To build it again, for example after changing `detect_imgsz` or the model:

```bat
.venv\Scripts\python.exe scripts\build_engine.py
```

It takes 3 to 5 minutes. It builds from the `.pt` with the same name as `model_path` in `data/settings.json`, at the current `detect_imgsz` (640) and `batch_max` (4), in FP16. You can also do it from the app: Settings → Tăng tốc GPU → Build TensorRT.

If the build fails, the app still runs on the `.pt` file on the GPU, just slower.

## 3. Install

1. Copy the project folder to the PC, including `models/`.
2. Double-click **`setup.bat`** and wait 10 to 20 minutes. It:
   1. finds or installs Python 3.10,
   2. creates `.venv` in the project folder,
   3. installs PyTorch with CUDA (or the CPU build if there's no NVIDIA GPU),
   4. installs the rest of `requirements.txt`, EasyOCR, and `requirements-gpu.txt` (ONNX Runtime GPU and TensorRT 10),
   5. checks that PyTorch sees the GPU,
   6. builds the TensorRT engine (section 2.2),
   7. puts a **SteelSight AI** shortcut on the desktop.

   To skip the engine build: `powershell -ExecutionPolicy Bypass -File setup.ps1 -SkipEngine`.

To start the install again from scratch, delete `.venv` and run `setup.bat`.

## 4. Connect to the ERP's Supabase

The detection app logs in as **`steelsight_detection`**, a limited database role the ERP's migrations create (ADR-004). It can write check-ins, check-outs, violations (with a suggested person, never a confirmed one) and face results, and read worker names and codes. It can't read password hashes, contact details or tickets, and can't change dispute decisions. The app never uses the ERP's own owner login (`DB_URL`, `DB_USERNAME`, `DB_PASSWORD`), even if it's in `.env`.

### 4.1 Give the role a password (once per Supabase project)

The role already exists, but it can't log in until it has a password. The ERP must be deployed first, so its migrations (including V13, which lets the role read worker names) have run.

1. Make a strong password. Letters and digits only are easiest, for example from PowerShell:

   ```powershell
   -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object {[char]$_})
   ```

2. In the Supabase dashboard, open **SQL Editor → New query**, paste this with your password, and click **Run**:

   ```sql
   ALTER ROLE steelsight_detection LOGIN PASSWORD 'paste-the-password-here';
   ```

   This works from the school network, since the dashboard uses HTTPS. Don't save the password in a saved query or in git.

3. Check it, in the same editor:

   ```sql
   SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname = 'steelsight_detection';
   SELECT column_name FROM information_schema.column_privileges
   WHERE grantee = 'steelsight_detection' AND table_name = 'app_user' ORDER BY 1;
   ```

   The first should show `rolcanlogin = true`. The second should list `deleted_at`, `employee_code`, `face_file_path`, `full_name`, `id` and `is_active`. If `full_name` is missing, the ERP hasn't been redeployed with V13 yet; the gate screen then shows employee codes until it is.

### 4.2 Fill in `.env`

1. Copy `.env.example` to `.env` in the project folder (or in `data\`). `.env` is git-ignored, so never commit it.
2. Fill in:

   ```dotenv
   # Database, as the limited detection role. Host: Project Settings → Database → Connection pooling
   # (session pooler). The username is the role name, a dot, and the project ref.
   DETECTION_DB_HOST=aws-0-ap-southeast-1.pooler.supabase.com
   DETECTION_DB_USER=steelsight_detection.<project ref>
   DETECTION_DB_PASSWORD=<the password from 4.1>

   # Storage: Project Settings → API
   SUPABASE_URL=https://<project ref>.supabase.co
   SUPABASE_SERVICE_KEY=<the service_role key>
   SUPABASE_FACE_BUCKET=face-photos

   # Evidence photos: the same private bucket as the ERP's SUPABASE_EVIDENCE_BUCKET
   SUPABASE_EVIDENCE_BUCKET=evidence-photos
   ```

   There is no API key any more: the ERP alerts the HSE Officer on duty for each violation by itself
   (SRS CR-02), and it sends every notice to workers (web first, then Zalo). Telegram is gone.

   - The app connects to port 5432 with `sslmode=require`. The network must allow port 5432 out (see section 7).
   - Instead of the three `DETECTION_DB_*` lines you can set one `STEELSIGHT_DB_URL=postgresql://steelsight_detection.<ref>:<password>@<host>:5432/postgres?sslmode=require`. It takes priority, but a password with `@`, `:` or `/` must then be URL-encoded.
   - The other values in `.env.example` (`DB_*`, `ADMIN_*`, `LATE_AFTER_MINUTES` and so on) belong to the ERP. The detection app ignores them.

3. Check the login, from the project folder (on a network that allows 5432):

   ```bat
   .venv\Scripts\python.exe -c "from steelsight.core import config; config.load_secrets(); from steelsight.gate.board import GateBoard; o=GateBoard().today(); print(ascii({k:o.get(k) for k in ('ok','day','names','error')}), len(o['rows']), 'rows')"
   ```

   `'ok': True, 'names': True` means the login works and names are readable.

### 4.3 In the ERP, before the demo

- Add every camera with a **camera code** (for example `CAM-GATE-1`). The detection app's camera codes must match.
- Add the vests with their numbers.
- Enrol each worker's face photo. The detection app picks up new photos within 30 seconds, turns them into face embeddings and marks them ready.

Photos go to Supabase Storage:

| Bucket | What | Created by |
| --- | --- | --- |
| `face-photos` | Enrolment photos, read by detection | The ERP setup |
| `evidence-photos` | `check-ins/<date>/<event id>.jpg`, `check-outs/<date>/<check_in id>.jpg`, and violation photos | The detection app, automatically, as a private bucket, on the first upload. The ERP reads it under the same name |

### 4.4 Vest numbers are no longer used

Since the SRS of 23/11/2026 (CR-01) the app doesn't read vest numbers or link vests to workers. A
violation in a work zone carries the face the camera matched, if any, as a **suggestion**; the HSE
Officer confirms the person in the ERP and picks from the zone's team when there is no suggestion.
The old marker script (`scripts/make_vest_markers.py`) and `steelsight/people/vest.py` are no longer
wired into the app.

## 5. Run

Double-click **`run.bat`** or the desktop shortcut. If `.venv` is missing, `run.bat` runs `setup.bat` first.

On the first run the app downloads the InsightFace and EasyOCR models, which takes a minute or two. The header shows the model backend (it should say TensorRT) and the ERP status.

For development you can run it in a browser instead: `.venv\Scripts\python.exe run.py`, then open the address it prints.

### 5.1 Set up the cameras (Settings → Camera của bạn)

1. Add each camera:
   - **Camera IP**: the camera's address, path `/Streaming/Channels/101` (the main stream; `102` is the low-resolution sub stream).
   - **Đầu ghi NVR**: the NVR's address and login. The app finds the channels that have video and adds each one.
2. For each camera, set:
   - the **ERP camera code**, matching the ERP,
   - the role: **Cổng** (gate) for the gate cameras, **Khu vực** (zone) for the others.
3. For each gate camera, click **Vạch cổng** and draw the line across the doorway. Put the "inside" point on the site side. Crossing towards inside is a check-in; crossing the other way is a check-out.

On each Hikvision camera's own web page, use H.264 (with H.264+ off), 2560×1440 at 15 fps, and a maximum shutter of 1/250 s, so walking workers and their faces aren't blurred.

### 5.2 Turn on the ERP sync (Settings → Đồng bộ ERP)

Switch on **Bật đồng bộ ERP** and save. The header chip should change to **ERP ✓**. Until it's on, check-ins wait in the local queue, and the gate screen says *chưa lưu được* (not saved yet).

### 5.3 The two windows

The app has two windows:

| Window | For | Contents |
| --- | --- | --- |
| Dashboard | Guard, HSE, admin | All cameras, violations, history, settings |
| Màn hình cổng (gate screen) | Workers at the gate | The gate camera's live view, the date and time, a banner saying whether the check-in or check-out was saved, and today's list (No., name, check-in and check-out times with photos) |

The gate screen opens by itself when the app starts, as long as at least one camera has the Cổng role. You can also open it with the dashboard's **Màn hình cổng ↗** button. Pressing it again brings the window to the front.

- **Two monitors:** the gate screen opens full screen on the second monitor. Turn that monitor towards the workers.
- **One monitor:** both windows stay separate and are placed side by side. The dashboard takes the left 58% and the gate screen the right 42%. You can still move and resize either one.
- Closing the dashboard closes the whole app, including the gate screen.
- To stop the gate screen opening at startup, add `"gate_window_on_start": false` to `data/settings.json`.

If there's more than one gate camera, the gate screen has a drop-down to pick which camera to show.

## 6. Check that it works

1. Enrol a test worker's face in the ERP, wait 30 seconds, and check that the dashboard's Công nhân & Cổng tab lists them.
2. Walk in across the gate line, facing the camera, wearing a numbered vest. Pause about a second.
3. The gate screen's banner shows ⏳ with the photo, then ✅ *thành công* when the row reaches Supabase, and the new row appears at the top of the table.
4. Walk out across the line. The row gets a check-out time and photo.
5. In the ERP, the attendance page shows the visit.

If the banner shows ⚠️ *CHƯA lưu được* after 30 seconds, see section 7.

## 7. Troubleshooting

| What you see | What to do |
| --- | --- |
| Gate screen header: *Không đọc được Supabase: connection timeout* | The network blocks port 5432. Use another network (a phone hotspot works) |
| Gate screen header: *Chưa cấu hình CSDL* | `DETECTION_DB_HOST` or `DETECTION_DB_USER` is missing from `.env` (4.2). Fix it and restart the app |
| *password authentication failed* | The `DETECTION_DB_PASSWORD` doesn't match what you set in 4.1. Run the `ALTER ROLE` again with a new password and update `.env` |
| *Tenant or user not found* | `DETECTION_DB_USER` is missing the `.<project ref>` part, or the host is another project's pooler |
| Gate screen shows employee codes and *cần migration V13* | The ERP hasn't been redeployed with V13. Redeploy it, or run `GRANT SELECT (full_name) ON app_user TO steelsight_detection;` in the SQL editor |
| Banner stays at ⏳, then ⚠️ | ERP sync is off (5.2), or the network blocks 5432. Check the ERP chip in the dashboard header |
| ERP status shows rejected events | Usually a camera code that doesn't exist in the ERP. Fix the code, then press **Gửi lại sự kiện bị từ chối** in Settings → Đồng bộ ERP |
| Nobody is recognised at the gate | Face not enrolled or not ready yet in the ERP, the camera is too high, or it's on the sub stream (`102`) |
| Gate screen says there's no gate camera | Set a camera's role to Cổng and draw its gate line (5.1) |
| Header says the model runs on PyTorch, not TensorRT | Rebuild the engine (2.2) and choose `yolo26m_best.engine` in the model list |
| `setup.bat` can't install Python | Install Python 3.10 from python.org (tick *Add to PATH* and *py launcher*), then run `setup.bat` again |
| NVIDIA GPU present but the app uses the CPU | Update the NVIDIA driver and run `setup.bat` again. On a laptop, set `python.exe` to the NVIDIA GPU in the NVIDIA Control Panel |
| The window is blank or doesn't appear | The app falls back to the default browser. Installing *Microsoft Edge WebView2 Runtime* brings the window back |
| The face or OCR model fails to load on first run | The PC had no internet. Connect and restart, or copy `models/insightface` and `models/easyocr` from another PC |

## 8. Packaging as an .exe (optional)

After `setup.bat`, run `build_exe.ps1` (right-click → Run with PowerShell). It produces `dist\SteelSightAI\SteelSightAI.exe`, which runs without Python. Copy the whole `dist\SteelSightAI` folder, put `.env` beside the `.exe`, and build the TensorRT engine on the new PC from Settings. The packaged app keeps its data in `%PROGRAMDATA%\SteelSight\`.
