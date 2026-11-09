# SteelSight — BẢN DEMO / TEST MODEL

⚠️ **KHÔNG dùng bản này để giao khách.** Đây là bản clone từ `SteelSight-Customer`
dùng để demo và test nhanh các model mới. Toàn bộ đăng nhập & license đã được TẮT.

## Đã thay đổi so với bản gốc
- `steelsight/web/app.py` → `auth_guard`: cho mọi request đi thẳng (bỏ qua đăng nhập + license).
- `steelsight/web/routes/live.py` → `ws`: WebSocket bỏ kiểm tra phiên + license.
- `steelsight/web/static/app.js` → bỏ cổng đăng nhập phía giao diện (không redirect `/login`).

## Chạy
```bash
python3 run.py        # mở dashboard tại http://127.0.0.1:8765
```
Vào thẳng dashboard, không cần tài khoản.

## Test model mới
Đặt file model vào thư mục `models/` rồi đổi model trong UI (hoặc `data/settings.json`).
Dữ liệu (`data/`) tách riêng khỏi bản giao khách.

## Chuyển demo sang máy khác (Windows)
Copy nguyên thư mục `SteelSight-Demo` sang máy mới rồi **double-click `run.bat`**:
- Chưa có `.venv` → `run.bat` tự gọi `setup.bat` để cài (Python 3.10 → venv → PyTorch
  → thư viện → build TensorRT engine), xong tự mở app. Cài lại thủ công: `setup.bat`.
- `setup.bat` tự phát hiện GPU:
  - **Có GPU NVIDIA** → PyTorch CUDA (cu128, hợp Blackwell RTX 50xx) + `requirements-gpu.txt`
    (onnxruntime-gpu CUDA-12 + TensorRT 10.x) + build `.engine` cho đúng GPU máy đó.
  - **Không GPU** → PyTorch CPU + `requirements-cpu.txt` (onnxruntime CPU), bỏ qua TensorRT.

## Fallback CPU
`data/settings.json` để `device: "auto"` → có CUDA thì chạy GPU, không thì tự chạy CPU
(detector `resolve_device()`). File `.engine` cần GPU; trên máy CPU nó tự rơi về `.pt`/`.onnx`.
Không cần đổi cấu hình gì khi mang sang máy không có GPU.
