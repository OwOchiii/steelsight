# SteelSight-AI v3 — Giám sát an toàn lao động (PPE), app desktop

Ứng dụng **desktop độc lập** (cửa sổ native qua WebView2, **không qua trình duyệt**),
đóng gói được thành **`.exe`**. Lõi suy luận theo kiến trúc batched, chạy
**TensorRT / ONNX Runtime / PyTorch** tuỳ file model. Tối ưu cho RTX 3050 Ti 4GB + Python 3.10.

## Kiến trúc hiển thị
- **Cửa sổ app native** (pywebview/WebView2) — không thanh địa chỉ, không trình duyệt.
  Giao diện HTML/CSS/JS render bằng engine ảnh native nên mượt khi nhiều camera; bên
  trong, server FastAPI chỉ chạy ở **loopback 127.0.0.1** (không lộ ra mạng).
- **Đăng nhập bắt buộc**: tài khoản lưu **băm PBKDF2 + salt** trong `data/users.db` trên
  chính máy chủ, có khoá chống dò mật khẩu; lần đầu chạy sẽ tạo tài khoản admin.
- Engine (thread) ‖ web (asyncio) giao tiếp qua hộp thư frame + event bus thread-safe —
  dừng/đổi model/khởi động lại engine không ảnh hưởng UI.

## Cài đặt trên máy mới (tự động 100%)
```
1. Copy thư mục này sang máy đích (Windows + card NVIDIA)
2. Double-click setup.bat   <- tự cài Python 3.10, venv, PyTorch CUDA, TensorRT,
                               build engine cho đúng GPU, tạo shortcut Desktop
3. Double-click run.bat     <- mở CỬA SỔ APP DESKTOP (đăng nhập rồi dùng)
```
Đóng gói thành 1 file `.exe` để gửi máy khác (không cần Python): chạy **`build_exe.ps1`**
→ thư mục `dist\SteelSightAI\SteelSightAI.exe`. Chi tiết + xử lý sự cố: `HUONG_DAN_CAI_DAT.md`.

## Kích hoạt bản quyền
Phần mềm hoạt động theo license do nhà cung cấp cấp. Vào **Cài đặt → Bản quyền**, nhập
`Máy chủ vendor` (URL nhà cung cấp đưa), `account_id`, `license_key` → Lưu & kích hoạt.
App gửi heartbeat license (tên máy/IP/phiên bản/số camera — **không gửi hình ảnh**) để
xác thực giấy phép. Liên hệ nhà cung cấp nếu license hết hạn / bị tạm ngưng.

> **App này CHỈ GIÁM SÁT.** Không có chức năng quản trị (tạo tài khoản, thêm máy con,
> xem dữ liệu tổng hợp) — các quyền đó thuộc về **app Vendor** của nhà cung cấp.

## Tính năng
- **Giám sát**: lưới camera realtime (LIVE/mất tín hiệu, FPS, số người, viền đỏ + nhấp nháy
  khi có vi phạm), click phóng to, feed vi phạm trực tiếp kèm ảnh bằng chứng, KPI hôm nay.
- **Cảnh báo giọng nói AI** (neural TTS vi-VN, phát trong browser): "Cảnh báo! Có người
  không đội mũ bảo hộ!" / "...không mặc áo bảo hộ!" / bản nghiêm trọng khi thiếu cả hai.
  Nút **🔊/🔇 trên thanh tiêu đề** tắt/bật nhanh (nhớ trạng thái); chống spam 5s/loại;
  vi phạm nghiêm trọng được chen ngang. File mp3 sinh sẵn bằng `tools/generate_voice.py`
  (edge-tts, giọng vi-VN-HoaiMyNeural) — runtime không cần internet; thiếu file thì
  fallback Web Speech API. Lưu ý: trình duyệt chặn autoplay — bấm 🔊 một lần sau khi mở trang.
- **Lịch sử**: toàn bộ vi phạm từ SQLite kèm ảnh, xoá nhanh.
- **Cài đặt**: ngưỡng tin cậy, imgsz, throttle, bật/tắt lưu bằng chứng; **Tăng tốc GPU** —
  xuất ONNX / build TensorRT engine 1 nút bấm (tự dừng engine khi build, tự chuyển model khi xong);
  **quét camera IP** (ONVIF + RTSP) và thêm vào hệ thống ngay.
- Đổi model `.pt/.onnx/.engine` từ dropdown — backend hiển thị trên thanh tiêu đề.

## Kiến trúc
```
Browser (HTML/CSS/JS thuần — không build step)
   │  MJPEG /stream/{cam}     ← JPEG mới nhất mỗi cam (cap STREAM_FPS_CAP)
   │  WebSocket /ws           ← stats + KPI + sự kiện vi phạm (poll 0.5s, EventBus seq)
   │  REST /api/*             ← model/settings/export/scan/history
FastAPI (steelsight/web/app.py + web/state.py — AppState quản lý vòng đời)
   │
Engine thread (steelsight/engine.py)
   gom frame mới nhất các cam → 1 batch → predict → tracker IoU → luật vi phạm
   → vẽ + JPEG encode → hộp thư frame; vi phạm → SQLite + evidence + EventBus
   │
CaptureWorker × N (steelsight/vision/capture.py — RTSP/webcam/video, tự reconnect)
Detector (steelsight/vision/detector.py — .pt PyTorch | .onnx ONNX Runtime | .engine TensorRT,
          tự đọc metadata imgsz/batch/names từ file export)
```

```
steelsight/
  config.py      # cấu hình động (settings.json ghi đè lúc chạy)
  domain.py      # Violation, Detection, Severity
  detector.py    # 1 model dùng chung, 3 backend, predict_batch
  capture.py     # thread đọc camera, giữ frame mới nhất
  tracker.py     # SimpleTracker IoU per-camera
  rules.py       # gắn vi phạm vào người, dedup/throttle, severity
  render.py      # vẽ box/ID/nhãn
  engine.py      # vòng lặp batch + EventBus + JPEG cho stream
  storage.py     # SQLite + ảnh bằng chứng (evidence/<năm>/<ngày>/)
  discovery.py   # ONVIF + quét RTSP + probe
  optimizer.py   # xuất ONNX / build TensorRT engine
  alarm.py       # bíp trên máy chủ (browser có âm thanh riêng)
  web/app.py     # FastAPI: MJPEG, WebSocket, REST
  web/static/    # index.html + app.css + app.js
models/          # best.pt / best.onnx / best.engine / yolo26n.pt
data/            # cameras.json, settings.json, evidence/<năm>/<ngày>/, violations.db
```

## Backend suy luận (đo trên RTX 3050 Ti, batch 4 cam @320)
| Backend | File | Thời gian/batch | Ghi chú |
|---|---|---|---|
| TensorRT | `best.engine` | **6.0ms** (1.5ms/cam) | FP16, build local (`tensorrt<11`!) |
| PyTorch | `best.pt` | 8.9ms | FP16 trên GPU, linh hoạt nhất |
| ONNX Runtime | `best.onnx` | 15.0ms | portable, cần `onnxruntime-gpu` |

> Engine TensorRT gắn với GPU + version TRT của máy build — đổi máy/đổi version thì
> build lại (1 nút trong Cài đặt, ~3-4 phút). Engine build dynamic (batch 1-4,
> imgsz 256-512) nên đổi imgsz trong khoảng đó không cần build lại.

## Tinh chỉnh (`data/settings.json`)
- `detect_imgsz` 256/320/416/512 · `batch_max` (= batch khi build engine)
- `engine_target_fps` nhịp vòng inference · `stream_fps_cap`, `stream_width`,
  `stream_jpeg_quality` chất lượng stream
- `confidence_threshold`, `violation_throttle_seconds`, `save_evidence`, `alarm_sound`
- `host`/`port` server (mặc định 0.0.0.0:8765)
