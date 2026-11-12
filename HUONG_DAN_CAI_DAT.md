# Hướng dẫn cài đặt SteelSight AI v3 trên máy Windows mới

## Yêu cầu máy
- Windows 10/11 64-bit, có mạng internet khi cài (tải thư viện ~3GB).
- **Card NVIDIA + driver** (bắt buộc để chạy GPU/TensorRT — driver tải tại nvidia.com/drivers).
  Máy không có GPU vẫn cài và chạy được, nhưng chậm (CPU).

## Cài đặt — chỉ 2 bước
1. **Copy nguyên thư mục** `SteelSight-AI-v3` (hoặc giải nén file zip) vào máy mới.
2. **Double-click `setup.bat`** và chờ (10–20 phút tuỳ mạng). Bộ cài TỰ ĐỘNG:
   - Tìm Python 3.10; chưa có thì tự cài (winget hoặc python.org, silent).
   - Tạo môi trường ảo `.venv` riêng — không đụng Python sẵn có của máy.
   - Cài **PyTorch CUDA** (bản GPU, đúng thứ tự để không dính bản CPU).
   - Cài toàn bộ thư viện (ultralytics, FastAPI, ONNX Runtime GPU, TensorRT 10...).
   - Kiểm tra GPU: in tên card + xác nhận `torch.cuda=True`.
   - **Build TensorRT engine cho đúng GPU của máy** (3–5 phút, làm 1 lần) —
     file `best.engine` gắn chặt với từng GPU nên luôn build tại chỗ, không copy được.
   - Tạo shortcut **SteelSight AI** ngoài Desktop.

## Chạy (app desktop — KHÔNG qua trình duyệt)
- Double-click **`run.bat`** (hoặc shortcut Desktop) → mở **cửa sổ ứng dụng native**
  (dùng WebView2 của Windows, không phải trình duyệt, không thanh địa chỉ).
- **Lần đầu chạy: KÍCH HOẠT** bằng tài khoản nhà cung cấp cấp (xem mục dưới). Các lần
  sau đăng nhập bằng chính tài khoản đó mới vào được app.
- Bấm nút **🔊** trên thanh tiêu đề một lần để bật âm thanh cảnh báo AI.

## Kích hoạt phần mềm (lần đầu)
Lần đầu mở app sẽ hiện màn hình **Kích hoạt**. Nhập đúng **3 thông tin** nhà cung cấp gửi:
**Tên đăng nhập, Mật khẩu, License key** → *Kích hoạt & đăng nhập*. **KHÔNG cần nhập/cấu hình
gì khác** — địa chỉ máy chủ đã nằm sẵn trong license key. Sau đó đăng nhập bằng chính tài
khoản/mật khẩu đó. **Không tự tạo tài khoản admin** — phải dùng tài khoản nhà cung cấp cấp.

## Phạm vi app khách
App này **chỉ để GIÁM SÁT** (xem camera, vi phạm, lịch sử, cài đặt nhận diện cơ bản,
thêm camera IP). **Không có** chức năng quản trị tài khoản hay thêm máy con — những việc
đó do **nhà cung cấp** quản lý trên app Vendor. Tài khoản đăng nhập do nhà cung cấp cấp;
muốn đổi/khoá tài khoản, liên hệ nhà cung cấp.

## Đóng gói thành 1 file .exe để phát hành (tuỳ chọn)
Sau khi `setup.bat` xong, chạy **`build_exe.ps1`** (chuột phải → Run with PowerShell,
hoặc `powershell -ExecutionPolicy Bypass -File build_exe.ps1`). Kết quả là thư mục
**`dist\SteelSightAI\`** chứa **`SteelSightAI.exe`** + DLL kèm theo — máy đích chạy
thẳng `SteelSightAI.exe`, **không cần cài Python hay thư viện gì**.
- Nén nguyên thư mục `dist\SteelSightAI` rồi gửi cho máy khác (Windows + driver NVIDIA + WebView2).
- Lần chạy đầu trên máy mới: app dùng `best.pt` (PyTorch GPU); muốn nhanh nhất thì vào
  **Cài đặt → Build TensorRT** để tạo `best.engine` cho đúng GPU máy đó.
- WebView2 Runtime: Windows 10/11 thường có sẵn; nếu thiếu, tải miễn phí
  "Microsoft Edge WebView2 Runtime".

## Sự cố thường gặp
| Hiện tượng | Cách xử lý |
|---|---|
| `setup.bat` báo không cài được Python | Cài tay Python 3.10 từ python.org (tick "Add to PATH" + "py launcher") rồi chạy lại `setup.bat`. |
| Có card NVIDIA nhưng báo chạy CPU | Cài/cập nhật driver NVIDIA, chạy lại `setup.bat`. |
| Build engine lỗi | Không sao — app tự chạy `best.pt` (PyTorch GPU, vẫn nhanh). Build lại sau trong app → Cài đặt → **Build TensorRT**. |
| App không có hình camera | Kiểm tra `data/cameras.json` (nguồn RTSP/webcam) hoặc dùng nút **Quét camera IP** trong Cài đặt. |
| Cửa sổ app trắng/không hiện | App tự chuyển sang mở bằng trình duyệt mặc định — vẫn dùng được. Hoặc cài "Microsoft Edge WebView2 Runtime" (miễn phí) để có cửa sổ riêng. |
| `setup.bat` báo lỗi `no module webview` | Đã thêm pywebview vào requirements; nếu vẫn lỗi (máy thiếu Visual C++/.NET) app tự chạy bằng trình duyệt. **Khuyến nghị: dùng bản .exe** (không cần cài Python/thư viện gì). |
| Quên mật khẩu admin | Xoá file `data\users.db` rồi mở lại app → tạo tài khoản mới. |
| Cài lại từ đầu | Xoá thư mục `.venv` rồi chạy `setup.bat`. |

## Dữ liệu lưu ở đâu (an toàn khi cập nhật app)
Bản `.exe` lưu dữ liệu (lịch sử vi phạm, tài khoản, ảnh bằng chứng) ở
**`C:\ProgramData\SteelSight\`** — NẰM NGOÀI thư mục app nên **không mất** khi cập nhật/
chạy lại/di chuyển app. SQLite bật **WAL** (an toàn khi tắt máy đột ngột). Nên sao lưu
định kỳ thư mục này. (Bản chạy từ source lưu ở `./data`.)

## Cấu trúc sau khi cài
```
SteelSight-AI-v3\
  setup.bat / setup.ps1   <- bộ cài tự động (chạy lại được, không hại)
  run.bat                 <- chạy app desktop (cửa sổ native)
  desktop.py              <- entry point app desktop (pywebview)
  build_exe.ps1 / *.spec  <- đóng gói thành dist\SteelSightAI\SteelSightAI.exe
  .venv\                  <- môi trường Python riêng (tự tạo)
  models\best.engine      <- TensorRT engine build cho GPU máy này (tự tạo)
  steelsight\ , data\ , assets\
```

> 📘 Xem **`HUONG_DAN_SU_DUNG.md`** để có hướng dẫn đầy đủ A–Z: kích hoạt, cấu hình
> camera IP, xuất ONNX / build TensorRT, cách dùng hằng ngày và xem bằng chứng vi phạm.
