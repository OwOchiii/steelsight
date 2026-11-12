# Hướng dẫn sử dụng SteelSight AI — Từ A đến Z

Tài liệu này hướng dẫn **toàn bộ quy trình** từ lúc cài đặt đến lúc dùng hằng ngày:
cài đặt → kích hoạt → cấu hình camera IP → tăng tốc model (ONNX / TensorRT) → giám sát →
xem bằng chứng vi phạm. Dành cho người dùng cuối, không cần kiến thức kỹ thuật.

> Tài liệu cài đặt chi tiết & xử lý sự cố: xem thêm **`HUONG_DAN_CAI_DAT.md`**.

---

## Mục lục
1. [Yêu cầu máy](#1-yêu-cầu-máy)
2. [Cài đặt](#2-cài-đặt)
3. [Khởi động & kích hoạt lần đầu](#3-khởi-động--kích-hoạt-lần-đầu)
4. [Tổng quan màn hình](#4-tổng-quan-màn-hình)
5. [Cấu hình camera IP của bạn](#5-cấu-hình-camera-ip-của-bạn) ⭐
6. [Tăng tốc nhận diện: xuất ONNX / build TensorRT](#6-tăng-tốc-nhận-diện-xuất-onnx--build-tensorrt) ⭐
7. [Sử dụng hằng ngày](#7-sử-dụng-hằng-ngày)
8. [Bằng chứng vi phạm — lưu & xem](#8-bằng-chứng-vi-phạm--lưu--xem) ⭐
9. [Tinh chỉnh nhận diện & cảnh báo](#9-tinh-chỉnh-nhận-diện--cảnh-báo)
10. [Tự dọn ảnh cũ & cảnh báo ổ đĩa](#10-tự-dọn-ảnh-cũ--cảnh-báo-ổ-đĩa) 🆕
11. [Cảnh báo qua Telegram](#11-cảnh-báo-qua-telegram) 🆕
12. [Báo cáo Excel hằng ngày + gửi email](#12-báo-cáo-excel-hằng-ngày--gửi-email) 🆕
13. [Xử lý sự cố](#13-xử-lý-sự-cố)

---

## 1. Yêu cầu máy
- **Windows 10/11 64-bit**, có internet khi cài (tải thư viện ~3 GB).
- Khuyến nghị **card NVIDIA + driver mới nhất** (chạy GPU/TensorRT nhanh). Máy không có
  GPU vẫn chạy được nhưng chậm hơn (dùng CPU).
- Camera: **webcam** sẵn có, hoặc **camera IP** hỗ trợ RTSP/ONVIF trong cùng mạng LAN.

## 2. Cài đặt
Chỉ **2 bước**:
1. **Copy nguyên thư mục** phần mềm (hoặc giải nén file zip) vào máy.
2. **Double-click `setup.bat`**, chờ 10–20 phút. Bộ cài tự động: cài Python riêng (`.venv`),
   cài PyTorch CUDA + thư viện, kiểm tra GPU, build sẵn TensorRT engine cho GPU máy này,
   và tạo shortcut **SteelSight AI** ngoài Desktop.

> Cài lại từ đầu: xoá thư mục `.venv` rồi chạy lại `setup.bat`.

## 3. Khởi động & kích hoạt lần đầu
1. Double-click **`run.bat`** (hoặc shortcut **SteelSight AI** trên Desktop) → mở cửa sổ ứng dụng.
2. **Lần đầu** sẽ hiện màn hình **Kích hoạt**. Có 2 kiểu tuỳ bản nhà cung cấp giao:

   **a) Kích hoạt OFFLINE (khuyến nghị cho công trường không có internet):**
   - Màn hình hiện **Mã máy** của bạn → bấm 📋 sao chép, gửi cho nhà cung cấp (Zalo/điện thoại).
   - Nhà cung cấp gửi lại **chuỗi License** → **dán** vào ô license, nhập **Tên đăng nhập +
     Mật khẩu** → **Kích hoạt & đăng nhập**.
   - **Không cần internet** ở bước này hay về sau. License gắn với **đúng máy** này.
   - *(Áp dụng cho cả license tự cấp lẫn license phát hành qua **keygen.sh** — thao tác giống nhau.)*

   **b) Kích hoạt ONLINE:** nhập **Tên đăng nhập · Mật khẩu · License key** → **Kích hoạt &
   đăng nhập** (cần internet để liên hệ máy chủ nhà cung cấp).

   Các lần sau chỉ cần **đăng nhập** bằng tài khoản/mật khẩu đó.
3. Bấm nút **🔊** ở góc phải thanh tiêu đề **một lần** để bật âm thanh cảnh báo bằng giọng nói.

> **Hết hạn / đổi máy:** nếu license có hạn dùng, khi hết hạn app sẽ yêu cầu **license mới**
> (gửi lại mã máy cho nhà cung cấp để gia hạn). License offline **chỉ chạy đúng máy đã cấp** —
> chép app sang máy khác phải xin license mới.

## 4. Tổng quan màn hình
Thanh tiêu đề có 3 thẻ chính:

| Thẻ | Dùng để |
|---|---|
| **Giám sát** | Xem trực tiếp các camera + danh sách vi phạm theo thời gian thực. |
| **Lịch sử** | Tra cứu lại toàn bộ vi phạm đã ghi (kèm ảnh bằng chứng). |
| **Cài đặt** | Cấu hình camera, model, ngưỡng nhận diện, cảnh báo. |

Dải **KPI** phía trên hiển thị số liệu **hôm nay**: tổng vi phạm, thiếu mũ, thiếu áo, thiếu cả hai.

---

## 5. Cấu hình camera IP của bạn ⭐
Vào thẻ **Cài đặt → mục “🎥 Camera của bạn”**. Tại đây bạn thấy danh sách camera hiện có
(bấm **Xoá** để gỡ) và form thêm camera mới với **3 cách**:

### Cách A — Thêm camera IP bằng thông tin đăng nhập (khuyến nghị)
1. Chọn loại nguồn **“Camera IP”**.
2. Điền:
   - **Tên hiển thị**: ví dụ `Cổng chính`, `Kho A`…
   - **Địa chỉ IP**: ví dụ `192.168.1.10` (xem trong phần mềm/quản lý của camera).
   - **User / Mật khẩu**: tài khoản đăng nhập camera của bạn.
   - **Port**: mặc định `554` (chuẩn RTSP).
   - **Đường dẫn (RTSP path)**: tuỳ hãng camera. Một số mẫu phổ biến:
     | Hãng | Đường dẫn thường gặp |
     |---|---|
     | Hikvision | `/Streaming/Channels/102` (luồng phụ) hoặc `/Streaming/Channels/101` (chính) |
     | Dahua | `/cam/realmonitor?channel=1&subtype=1` |
     | Khác | Tra cứu “RTSP URL” theo model camera của bạn |
3. Bấm **“Kiểm tra kết nối”** → nếu hiện **✅ Kết nối được!** thì bấm **“＋ Thêm camera”**.

> Mẹo: dùng **luồng phụ (sub-stream)** độ phân giải thấp hơn để nhẹ máy khi chạy nhiều camera.

### Cách B — Dán địa chỉ RTSP có sẵn
Chọn **“Địa chỉ RTSP”** rồi dán nguyên URL, ví dụ:
```
rtsp://admin:MatKhau@192.168.1.10:554/Streaming/Channels/102
```
Bấm **Kiểm tra kết nối** → **Thêm camera**.

### Cách C — Webcam của máy
Chọn **“Webcam”**, nhập **chỉ số** (`0` = webcam mặc định, `1` = webcam thứ hai…) → **Thêm camera**.

### Cách D — Quét tự động toàn mạng LAN
Mục **“📡 Quét camera IP tự động (mạng LAN)”**: nhập **User / Mật khẩu / Port / Đường dẫn**
chung của camera rồi bấm **“Quét mạng LAN”**. Phần mềm dò ONVIF + cổng RTSP, liệt kê các
camera tìm thấy → tick chọn → **“Thêm camera đã chọn”**.

> Sau khi thêm/xoá camera, bộ máy nhận diện **tự khởi động lại** và lưới camera ở thẻ
> Giám sát cập nhật ngay. Cấu hình lưu trong `data/cameras.json`.

---

## 6. Tăng tốc nhận diện: xuất ONNX / build TensorRT ⭐
Vào **Cài đặt → mục “⚡ Tăng tốc GPU (ONNX / TensorRT)”**. Hai lựa chọn:

| Nút | Kết quả | Khi nào dùng |
|---|---|---|
| **Xuất ONNX (dynamic)** | Tạo file `best.onnx` | Máy không có GPU NVIDIA, hoặc muốn bản chạy đa nền tảng. |
| **⚡ Build TensorRT (.engine)** | Tạo file `best.engine` | **Có GPU NVIDIA** — nhanh nhất. Nên dùng. |

**Các bước:**
1. Bấm nút tương ứng. Quá trình build hiện log trực tiếp, mất **vài phút** (TensorRT 3–5 phút).
   Trong lúc build, bộ máy tạm dừng để nhường bộ nhớ GPU — điều này là bình thường.
2. Khi báo **✔ Hoàn tất**, phần mềm **tự chuyển sang model mới**.
3. Có thể kiểm tra/đổi thủ công ở **dropdown model** trên thanh tiêu đề: chọn tên file
   (`best.engine` / `best.onnx` / `best.pt`) rồi bấm **“Đổi model”**.

> ⚠️ File `best.engine` gắn chặt với **đúng GPU + phiên bản TensorRT** của máy build —
> **không copy sang máy khác được**. Đổi máy/đổi GPU thì build lại (1 nút, vài phút).
> Nếu build lỗi, phần mềm vẫn chạy tốt với `best.pt` (PyTorch GPU).

---

## 7. Sử dụng hằng ngày
1. Mở app (`run.bat` / shortcut) → **đăng nhập**.
2. Vào thẻ **Giám sát**:
   - Mỗi ô là một camera, có nhãn **● LIVE** (đang chạy) / **○ MẤT TÍN HIỆU**.
   - Góc dưới mỗi ô hiển thị: **số người · số vi phạm · FPS**.
   - Ô camera **viền đỏ nhấp nháy** khi đang có vi phạm.
   - **Bấm vào ô** để xem **toàn màn hình**; bấm **✕ Đóng** để thoát.
3. Cột **“🔔 Vi phạm trực tiếp”** bên phải liệt kê vi phạm mới nhất kèm ảnh + giọng nói cảnh báo.
4. Nút **🔊 / 🔇** trên thanh tiêu đề bật/tắt nhanh âm thanh cảnh báo.

## 8. Bằng chứng vi phạm — lưu & xem ⭐
Mỗi vi phạm được **chụp lại ảnh** người vi phạm (nhẹ máy, không quay video) và lưu tự động.

**Cách lưu trữ — sắp xếp theo Năm → Ngày:**
```
data/
  evidence/
    2026/                         ← thư mục NĂM
      2026-06-18/                 ← thư mục NGÀY (gom mọi ảnh trong ngày)
        CongChinh_id3_missing_helmet_091532_847.jpg
        KhoA_id7_missing_both_104210_120.jpg
      2026-06-19/
        ...
```
- Tên file gồm: **vị trí camera · ID người · loại vi phạm · giờ chụp** — dễ truy vết.
- Toàn bộ ảnh trong một ngày nằm trong **một thư mục ngày**; các ngày gom trong **thư mục năm**.

**Xem lại trên phần mềm:** vào thẻ **Lịch sử** → bấm **Làm mới**. Mỗi dòng hiển thị ảnh
bằng chứng, mức độ (Cảnh báo / Nghiêm trọng), loại vi phạm, vị trí, thời gian, ID người và
độ tin cậy. Bấm **Xóa tất cả** để dọn lịch sử (xoá bản ghi; ảnh vẫn còn trên đĩa).

> Vị trí thư mục dữ liệu: bản chạy từ source ở `./data`, bản `.exe` ở `C:\ProgramData\SteelSight\`.
> Nên **sao lưu định kỳ** thư mục này. Bật/tắt lưu ảnh tại **Cài đặt → Cảnh báo → “Lưu ảnh bằng chứng”**.

## 9. Tinh chỉnh nhận diện & cảnh báo
Vào **Cài đặt**:

| Mục | Ý nghĩa |
|---|---|
| **Ngưỡng tin cậy** | Cao → ít cảnh báo nhầm nhưng có thể bỏ sót; thấp → nhạy hơn. Mặc định 35%. |
| **Kích thước ảnh suy luận (imgsz)** | `256` nhanh · `320` cân bằng · `416/512` nét hơn nhưng nặng hơn. |
| **Giọng nói AI / Âm thanh bíp** | Bật/tắt cảnh báo bằng tiếng. Có nút **▶ Nghe thử**. |
| **Lưu ảnh bằng chứng** | Bật/tắt việc chụp ảnh vi phạm (mục 8). |
| **Khoảng lặp cảnh báo (giây)** | Cùng một người + một lỗi chỉ ghi lại sau ngần này giây (tránh trùng lặp). |

Bấm **“Lưu & áp dụng”** để áp dụng.

## 10. Tự dọn ảnh cũ & cảnh báo ổ đĩa 🆕
Vào **Cài đặt → “🗂️ Lưu trữ bằng chứng & ổ đĩa”**:
- **Tự xoá ảnh cũ hơn (ngày)**: ví dụ `30` → hệ thống tự xoá ảnh bằng chứng (và bản ghi
  tương ứng) cũ hơn 30 ngày, tránh đầy ổ đĩa. Đặt `0` = **giữ mãi** (tự quản lý).
- **Cảnh báo khi ổ đĩa còn dưới (GB)**: khi dung lượng trống xuống dưới mức này, hệ thống
  hiện cảnh báo đỏ trên màn hình (và gửi Telegram nếu đã bật).
- Dòng **“Dung lượng còn trống”** hiển thị tình trạng ổ đĩa theo thời gian thực.

> Việc dọn dẹp chạy nền tự động (khoảng 30 phút/lần) — không cần thao tác gì.
> Bấm **“Lưu & áp dụng”** sau khi đổi số ngày/ngưỡng.

## 11. Cảnh báo qua Telegram 🆕
Nhận cảnh báo vi phạm **ngay trên điện thoại** kể cả khi không ngồi trước màn hình.

**Chuẩn bị (làm 1 lần):**
1. Mở Telegram, tìm **@BotFather** → gõ `/newbot` → đặt tên → nhận **Bot token**.
2. Lấy **Chat ID**: nhắn cho bot của bạn vài chữ, hoặc thêm bot vào nhóm; dùng bot
   **@userinfobot** (hoặc @getidsbot) để biết Chat ID của bạn/nhóm.

**Cấu hình trên phần mềm** — vào **Cài đặt → “📨 Cảnh báo Telegram”**:
1. Bật công tắc **“Bật gửi cảnh báo qua Telegram”**.
2. Nhập **Bot token** và **Chat ID**.
3. **Giãn cách chống spam (giây)**: cùng một camera + một loại lỗi chỉ gửi lại sau ngần này
   giây (mặc định 30) — tránh dội tin nhắn.
4. Bấm **“Lưu & áp dụng”**, rồi bấm **“Gửi thử”** để kiểm tra (phải thấy tin nhắn trong Telegram).

> Khi bật, mỗi vi phạm sẽ gửi **tin nhắn kèm ảnh bằng chứng**; các sự cố hệ thống (ổ đĩa
> sắp đầy…) cũng được báo về đây. Tắt công tắc là ngừng gửi ngay. *(Ghi chú: bản này hỗ trợ
> Telegram — miễn phí, ổn định. Nếu cần Zalo OA có thể bổ sung sau.)*

## 12. Báo cáo Excel hằng ngày + gửi email 🆕
Vào **Cài đặt → “📊 Báo cáo Excel hằng ngày”**.

**Tự động:** bật **“Bật tự động xuất báo cáo hằng ngày”** và chọn **giờ xuất** (mặc định 1h
sáng). Mỗi ngày hệ thống tự tạo 1 file Excel tổng hợp vi phạm của **ngày hôm trước**, gồm:
thời gian, loại vi phạm, mức độ, camera/vị trí, mã người, độ tin cậy, và **ảnh bằng chứng
được nhúng thẳng vào file** (bật/tắt qua **“Nhúng ảnh bằng chứng”**).

**File lưu ở đâu:** trong `data/reports/` (bản .exe: `C:\ProgramData\SteelSight\reports\`),
tên dạng `BaoCao_ViPham_YYYY-MM-DD.xlsx`. Danh sách file hiện ngay trong mục này — bấm
**“Tải về”** để mở.

**Xuất ngay:** bấm **“Xuất báo cáo ngay (hôm qua)”** để tạo file tức thì (không phải chờ tới giờ).

**Gửi qua email (tuỳ chọn):** bật **“Gửi báo cáo qua email”** rồi điền:
| Trường | Ví dụ (Gmail) |
|---|---|
| Máy chủ SMTP | `smtp.gmail.com` |
| Port | `587` |
| Tài khoản email | `you@gmail.com` |
| Mật khẩu ứng dụng | **App Password** (không phải mật khẩu đăng nhập thường) |
| Người nhận (To) | `sep@cty.vn, antoan@cty.vn` (nhiều người, cách nhau dấu phẩy) |
| Dùng TLS | ✅ bật |

> Gmail: cần bật **2 bước xác minh** rồi tạo **App Password** (Mật khẩu ứng dụng) để điền
> vào ô mật khẩu. Nếu **không bật email**, báo cáo chỉ **lưu trong máy** — vẫn tải về bình thường.
> Đổi token/mật khẩu: chỉ cần nhập giá trị mới; để trống nghĩa là giữ nguyên giá trị đã lưu.

## 13. Xử lý sự cố
| Hiện tượng | Cách xử lý |
|---|---|
| Thêm camera IP báo ❌ không kết nối | Kiểm tra **IP, User, Mật khẩu, Port, Đường dẫn RTSP**. Đảm bảo máy và camera **cùng mạng LAN**. Thử mở camera bằng phần mềm của hãng để chắc chắn nó đang chạy. |
| Quét LAN không thấy camera | Camera có thể tắt ONVIF — dùng **Cách A** (nhập IP tay). Kiểm tra firewall/đúng dải mạng. |
| Ô camera “MẤT TÍN HIỆU” | Mạng tới camera chập chờn, sai đường dẫn RTSP, hoặc camera quá tải — thử **luồng phụ** (sub-stream). |
| Build TensorRT lỗi | Không sao — app tự chạy `best.pt`. Cập nhật driver NVIDIA rồi thử lại sau. |
| Cửa sổ app trắng | App tự mở bằng trình duyệt mặc định — vẫn dùng được. Hoặc cài “Microsoft Edge WebView2 Runtime”. |
| Quên mật khẩu / tài khoản | Tài khoản do **nhà cung cấp** cấp — liên hệ nhà cung cấp để cấp lại. |
| Máy chạy chậm, FPS thấp | Giảm **imgsz** xuống 256, dùng **luồng phụ** của camera, hoặc **build TensorRT**. |
| Telegram “Gửi thử” báo lỗi | Kiểm tra **Bot token** và **Chat ID**; phải **nhắn cho bot trước** (Telegram không cho bot nhắn người lạ). Nhớ bấm **Lưu** trước khi gửi thử. |
| Không nhận được báo cáo email | Dùng **Mật khẩu ứng dụng** (App Password), đúng **SMTP host/port**, bật **TLS**. Gmail phải bật 2 bước xác minh. Kiểm tra hộp thư rác. |
| Ổ đĩa báo sắp đầy | Giảm **“Tự xoá ảnh cũ hơn (ngày)”**, hoặc tắt **“Lưu ảnh bằng chứng”**, hoặc dọn thủ công thư mục `data/evidence`. |
| Báo cáo không có ảnh | Bật **“Nhúng ảnh bằng chứng”**; ảnh chỉ có nếu lúc xảy ra vi phạm bật **“Lưu ảnh bằng chứng”** và ảnh chưa bị tự dọn theo số ngày lưu. |

---
*SteelSight AI — Giám sát an toàn lao động (PPE) đa camera bằng AI.*
