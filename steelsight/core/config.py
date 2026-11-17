"""
SteelSight-AI v3 — Cấu hình trung tâm.
Mọi tham số runtime đọc qua module này (config.X) để đổi lúc chạy là có hiệu lực ngay.
Ghi đè bằng data/settings.json (chỉ các khoá trong _OVERRIDABLE).
"""
import json
import os
import sys
from typing import Optional

# Tắt auto-install của ultralytics: tránh nó tự `pip install onnxruntime` (đè mất
# onnxruntime-directml trên máy AMD) và tránh gọi pip trong bản .exe đóng gói.
os.environ.setdefault("YOLO_AUTOINSTALL", "false")

import shutil

# Nhận biết bản đóng gói .exe (PyInstaller):
#   - DỮ LIỆU GHI ĐƯỢC (db, settings, evidence) phải nằm NGOÀI thư mục exe -> nếu để
#     cạnh exe sẽ MẤT khi build lại (--clean), giải nén đè, di chuyển hoặc cài lại app.
#     => %PROGRAMDATA%\SteelSight (vd C:\ProgramData\SteelSight), bền vững qua các lần cài.
#   - MODELS (lớn, chỉ-đọc) vẫn để cạnh exe; tài nguyên TĨNH (web/static) trong bundle.
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)                 # thư mục chứa .exe
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)            # tài nguyên đóng gói
    _root = os.environ.get("PROGRAMDATA") or os.environ.get("LOCALAPPDATA") or BASE_DIR
    DATA_DIR = os.path.join(_root, "SteelSight")
    _SEED_DIR = os.path.join(BASE_DIR, "data")                 # cấu hình mặc định kèm exe
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    BUNDLE_DIR = BASE_DIR
    DATA_DIR = os.path.join(BASE_DIR, "data")
    _SEED_DIR = None

PROJECT_ROOT = BASE_DIR
MODELS_DIR = os.path.join(BASE_DIR, "models")
EVIDENCE_DIR = os.path.join(DATA_DIR, "evidence")
REPORTS_DIR = os.path.join(DATA_DIR, "reports")
ATTENDANCE_DIR = os.path.join(DATA_DIR, "attendance")    # ảnh qua cổng (vào / ra) /<ngày>/
DB_PATH = os.path.join(DATA_DIR, "violations.db")
USER_SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
CAMERAS_JSON_PATH = os.path.join(DATA_DIR, "cameras.json")
STATIC_DIR = os.path.join(BUNDLE_DIR, "steelsight", "web", "static")

os.makedirs(DATA_DIR, exist_ok=True)
# Lần đầu chạy bản .exe: chép cấu hình mặc định (settings/cameras) vào DATA_DIR bền vững
# — CHỈ chép khi chưa có (không bao giờ đè dữ liệu người dùng).
if _SEED_DIR and os.path.isdir(_SEED_DIR):
    for _fn in ("settings.json", "cameras.json"):
        _src, _dst = os.path.join(_SEED_DIR, _fn), os.path.join(DATA_DIR, _fn)
        if os.path.isfile(_src) and not os.path.exists(_dst):
            try:
                shutil.copy2(_src, _dst)
            except Exception:
                pass

# ---- Server nội bộ (app desktop chỉ dùng loopback, không lộ ra mạng) ----
HOST = "127.0.0.1"
PORT = 8765

# ---- Model ----
FALLBACK_MODEL = os.path.join(MODELS_DIR, "yolo26n.pt")


def _resolve_model_path(p) -> str:
    """
    Chấp nhận đường dẫn tuyệt đối/tương đối/chỉ tên file — kể cả đường dẫn tuyệt đối
    của MÁY KHÁC còn sót trong settings.json (sau khi copy project). Ưu tiên:
    đúng path -> models/<tên file> -> best.engine -> best.pt -> fallback.
    """
    if p:
        p = str(p)
        if os.path.isabs(p) and os.path.isfile(p):
            return p
        cand = os.path.join(PROJECT_ROOT, p)
        if os.path.isfile(cand):
            return cand
        cand = os.path.join(MODELS_DIR, os.path.basename(p))
        if os.path.isfile(cand):
            return cand
    for name in ("best.engine", "best.pt"):
        cand = os.path.join(MODELS_DIR, name)
        if os.path.isfile(cand):
            return cand
    return FALLBACK_MODEL


MODEL_PATH = _resolve_model_path("models/best.engine")  # TensorRT mặc định nếu có
CONFIDENCE_THRESHOLD = 0.35
DETECT_IMGSZ = 320              # 256 nhanh / 320 cân bằng / 416 nét hơn
DEVICE = "auto"                 # auto -> cuda nếu có, ngược lại cpu
USE_HALF_PRECISION = True       # FP16 trên GPU (backend .pt)

# ---- Pipeline realtime (batched single-model engine) ----
BATCH_MAX = 4                   # số cam tối đa gộp 1 batch (engine TensorRT build với batch này)
ENGINE_TARGET_FPS = 20          # nhịp tối đa của vòng inference (toàn hệ thống)
STREAM_FPS_CAP = 15             # FPS tối đa mã hoá JPEG đẩy ra browser mỗi cam
STREAM_WIDTH = 800              # bề rộng tối đa của frame stream
PROCESS_MAX_WIDTH = 1280        # frame cho nhận diện / vẽ / bằng chứng được thu nhỏ về bề rộng này
                                # ngay trong thread camera (0 = giữ nguyên). Cắt mặt + số áo vẫn
                                # lấy từ frame gốc nên không mất chi tiết.
STREAM_JPEG_QUALITY = 80
OPENCV_NUM_THREADS = 2

# ---- Tracking (SimpleTracker IoU per-camera) ----
TRACK_IOU_THRESHOLD = 0.3
TRACK_MAX_AGE = 30              # frame không thấy thì xoá track
PERSON_STALE_FRAMES = 90        # xoá khỏi bộ nhớ cảnh báo

# ---- Cảnh báo ----
VIOLATION_THROTTLE_SECONDS = 3.0   # cùng (người, loại) chỉ ghi lại sau ngần này giây
SAVE_EVIDENCE = True               # lưu ảnh bằng chứng vi phạm
ALARM_SOUND = True                 # bíp trên MÁY CHỦ (browser tự có âm thanh riêng)
TORSO_VEST_INFERENCE = True        # suy luận thiếu áo khi model bỏ sót NoVest

# ---- Nhận diện khuôn mặt (InsightFace) + chấm công kèm kiểm tra PPE ----
# Mỗi người được track sẽ được cắt vùng đầu -> SCRFD tìm mặt -> ArcFace embedding -> so với
# CSDL nhân sự (data/faces.db). Nhận ra -> ghi CHẤM CÔNG (1 dòng/người/ngày) kèm trạng thái
# PPE (mũ + áo) lúc vào ca; vi phạm PPE cũng được gắn tên nhân viên.
FACE_ID_ENABLED = True
FACE_MODEL_PACK = "buffalo_l"      # buffalo_l = SCRFD-10G + ArcFace R50 (chính xác nhất)
FACE_MODELS_ROOT = os.path.join(MODELS_DIR, "insightface")  # tự tải về models/insightface/models/<pack>
FACE_MATCH_THRESHOLD = 0.45        # cosine tối thiểu để coi là cùng người (0.35 dễ / 0.55 chặt)
FACE_DET_THRESHOLD = 0.5           # độ tin cậy tối thiểu của SCRFD khi tìm mặt
FACE_DET_SIZE = 320                # input SCRFD khi quét vùng đầu của người (nhỏ = nhanh)
FACE_ENROLL_DET_SIZE = 640         # input SCRFD khi đăng ký từ ảnh chụp (ảnh lớn)
FACE_MIN_PX = 36                   # bỏ qua mặt nhỏ hơn ngần này pixel (quá xa -> embedding kém)
FACE_RECHECK_SECONDS = 1.0         # mỗi track chưa nhận ra: thử lại sau ngần này giây
FACE_CONFIRM_HITS = 2              # số lần khớp CÙNG một người trước khi xác nhận danh tính
CHECKIN_WINDOW_SECONDS = 3.0       # gom PPE trong ngần này giây trước khi chốt chấm công

# ---- CSDL cục bộ (SQLite, data/violations.db) ----
# Lịch sử vi phạm + nhật ký cổng + liên kết áo đang hoạt động + OUTBOX đồng bộ ERP.
# Nguồn sự thật là CSDL Supabase của ERP; bản cục bộ phục vụ dashboard và chạy khi mất mạng.

# ---- Nhận diện SỐ ÁO PHẢN QUANG (EasyOCR) — định danh ở TẦM XA ----
# Mặt chỉ nhận ra ở gần (cổng chấm công). Lúc chấm công, số in trên áo của CHÍNH người đó
# được đọc và GẮN với mã nhân viên cho HẾT NGÀY -> ngoài công trường chỉ cần đọc số áo.
VEST_ID_ENABLED = True
OCR_MODELS_DIR = os.path.join(MODELS_DIR, "easyocr")   # model EasyOCR (tải lần đầu, sau offline)
VEST_OCR_MIN_CONF = 0.45           # độ tin cậy tối thiểu của 1 lần đọc số
VEST_NUMBER_MIN_DIGITS = 1
VEST_NUMBER_MAX_DIGITS = 4
VEST_OCR_MIN_PX = 48               # vùng áo nhỏ hơn ngần này (cạnh ngắn) -> bỏ qua, số quá nhỏ
VEST_OCR_RECHECK_SECONDS = 0.6     # mỗi track: đọc lại số áo sau ngần này giây
VEST_OCR_CONFIRM_HITS = 2          # số lần đọc CÙNG một số trước khi xác nhận

# ---- Luật an toàn theo thời gian (khi VEST_ID_ENABLED) ----
EARLY_WARNING_ENABLED = True       # nhắc nhanh qua loa ("Vui lòng đội mũ bảo hộ.") — không ghi CSDL
EARLY_WARNING_SECONDS = 1.5        # thiếu mũ / áo liên tục ngần này giây -> nhắc 1 lần
HELMET_MISSING_SECONDS = 10.0      # không thấy mũ liên tục ngần này giây -> VI PHẠM (ghi CSDL + đọc tên)
VEST_MISSING_SECONDS = 3.0         # không thấy áo liên tục ngần này giây -> vi phạm / người lạ
VEST_DISPLAY_SECONDS = 1.0         # không thấy box Vest ngần này giây -> tô ĐỎ người + "Thieu ao" trên video
                                   # (chỉ hiển thị; ghi vi phạm vẫn theo VEST_MISSING_SECONDS)
VIOLATION_COOLDOWN_SECONDS = 60.0  # cùng người + cùng lỗi: chỉ ghi/đọc lại sau ngần này giây
VEST_ID_WAIT_SECONDS = 2.0         # có áo nhưng chưa đọc được số: chờ OCR thêm tối đa ngần này
SAFETY_MIN_PERSON_PX = 40          # người thấp hơn ngần này pixel -> quá xa, không phán xét
HELMET_HEAD_ZONE = 0.35            # mũ chỉ tính là ĐANG ĐỘI khi tâm nằm trong 35% phía trên box người

# ---- Đồng bộ với ERP Steelsight qua Supabase (PostgreSQL + Storage) ----
# App desktop ghi sự kiện vào OUTBOX cục bộ (SQLite) trước; 1 thread đồng bộ đẩy lên Supabase
# theo thứ tự, thử lại tới khi thành công (event_id UUID -> gửi lặp không tạo bản ghi trùng).
# BÍ MẬT (chuỗi kết nối, khoá Storage, API key) chỉ đọc từ biến môi trường / file .env —
# không bao giờ ghi vào settings.json.
ERP_SYNC_ENABLED = False
ERP_DB_URL = ""                    # .env STEELSIGHT_DB_URL: postgresql://steelsight_detection.<ref>:<pw>@<pooler>:5432/postgres?sslmode=require
SUPABASE_URL = ""                  # .env SUPABASE_URL: https://<ref>.supabase.co
SUPABASE_SERVICE_KEY = ""          # .env SUPABASE_SERVICE_KEY
ERP_API_URL = "https://steelsight-erp.onrender.com"   # .env STEELSIGHT_ERP_URL để đổi
DETECTION_API_KEY = ""             # .env STEELSIGHT_DETECTION_API_KEY (giống phía ERP)
SNAPSHOT_BUCKET = "detection-snapshots"   # bucket private cho ảnh vi phạm + ảnh check-in
FACE_PHOTO_BUCKET = "face-photos"         # bucket ERP lưu ảnh đăng ký khuôn mặt
SITE_TIME_ZONE = "Asia/Ho_Chi_Minh"       # khớp APP_TIME_ZONE của ERP
SYNC_RETRY_MAX_SECONDS = 60.0      # lỗi tạm thời: thử lại với backoff tối đa ngần này
REFERENCE_REFRESH_SECONDS = 300.0  # nạp lại camera / áo / gallery khuôn mặt / liên kết áo
CLOSE_STALE_INTERVAL_SECONDS = 600.0   # gọi close_stale_check_ins() theo chu kỳ
ENROLL_POLL_SECONDS = 30.0         # quét face_embedding PENDING
# CSDL ERP cho đồng bộ (ghi check-in / vi phạm) VÀ màn hình cổng (/gate), LUÔN bằng vai trò hạn chế
# steelsight_detection (ADR-004). Dùng STEELSIGHT_DB_URL nếu có; không thì ghép từ 3 biến dưới
# (giống .env.example của ERP) -> mật khẩu có ký tự đặc biệt không phải mã hoá vào URL.
# Cố ý KHÔNG đọc DB_URL / DB_USERNAME / DB_PASSWORD: đó là login chủ (owner) của ERP.
DETECTION_DB_HOST = ""             # .env DETECTION_DB_HOST: <pooler host>
DETECTION_DB_USER = ""             # .env DETECTION_DB_USER: steelsight_detection.<project ref>
DETECTION_DB_PASSWORD = ""         # .env DETECTION_DB_PASSWORD
DETECTION_DB_PORT = 5432           # session pooler
GATE_BOARD_REFRESH_SECONDS = 2.0   # đọc lại Supabase tối đa 1 lần / ngần này giây
GATE_WINDOW_ON_START = True        # app desktop: tự mở cửa sổ màn hình cổng khi có camera cổng
ALERT_TIMEOUT_SECONDS = 90.0       # ERP trên Render có thể đang ngủ -> cho thời gian thức dậy

# ---- Cổng ra vào (camera vai trò "gate") ----
GATE_LINE_MARGIN = 0.02            # vùng chết quanh vạch (tỉ lệ khung hình) chống rung
GATE_IDENTIFY_SECONDS = 8.0        # sau khi qua vạch: chờ mặt / số áo tối đa ngần này
GATE_REPEAT_SECONDS = 30.0         # cùng người + cùng chiều: bỏ qua lần qua vạch lặp lại
GATE_REQUIRE_PPE = False           # vào cổng: chờ thấy ĐỦ mũ + áo trước khi chốt check-in
# Máy quét khuôn mặt (camera vai trò "scanner", không cần vạch): quét lần 1 = vào, lần sau = ra.
SCANNER_IDENTIFY_SECONDS = 3.0     # sau khi nhận ra mặt: chờ OCR số áo tối đa ngần này rồi check-in
SCANNER_TOGGLE_MINUTES = 5.0       # quét lại trong ngần này phút (sau vào hoặc ra) -> bỏ qua
GATE_PPE_WAIT_SECONDS = 5.0        # chờ tối đa ngần này (từ lúc qua vạch); hết giờ vẫn check-in,
                                   # ghi chú món thiếu vào check_in.note (giờ vào = lúc qua vạch)

# ---- Cảnh báo dồn dập cho HSE (POST /api/v1/detection/alerts) ----
BURST_WINDOW_SECONDS = 600         # cửa sổ đếm vi phạm (10 phút)
BURST_VIOLATION_LIMIT = 5          # >= ngần này vi phạm / cửa sổ / camera -> gửi cảnh báo

# ---- Đọc cảnh báo bằng giọng nói tiếng Việt trên LOA MÁY CHỦ ----
TTS_ENABLED = True
TTS_VOICE = "vi-VN-HoaiMyNeural"   # edge-tts (cần internet lần đầu mỗi câu; sau đó dùng cache)
TTS_CACHE_DIR = os.path.join(DATA_DIR, "tts_cache")
TTS_REPEAT_GAP_SECONDS = 8.0       # cùng một câu: không đọc lặp trong ngần này giây

# ---- Camera IP ----
# Mặc định để TRỐNG mật khẩu — KHÁCH tự nhập tài khoản camera của mình ở màn hình
# "Cài đặt > Camera". Không nhúng sẵn mật khẩu của nhà cung cấp vào bản giao khách.
IP_CAMERA_USER = "admin"
IP_CAMERA_PASSWORD = ""
# 101 = luồng CHÍNH (2560x1440 trên DS-2CD1x41G2). Khuôn mặt + số áo được cắt từ frame
# gốc, nên luồng phụ 102 (~640x360) làm tầm nhận diện giảm ~4 lần.
IP_CAMERA_RTSP_PATH = "/Streaming/Channels/101"
IP_CAMERA_RTSP_PORT = 554
WEBCAM_INDEX = 0

# ---- Giám sát tập trung (MINH BẠCH — máy con báo cáo về máy chủ trung tâm) ----
# Mọi máy đều có thể vừa là máy chủ trung tâm, vừa là máy con báo cáo, hoặc cả hai.
CENTRAL_ENABLED = True          # bật endpoint nhận báo cáo + dashboard admin (máy chủ)
CENTRAL_DB_PATH = os.path.join(DATA_DIR, "central.db")

# Máy con (agent): báo cáo vi phạm về máy chủ trung tâm. MẶC ĐỊNH TẮT — phải bật
# có chủ đích; khi bật, dashboard máy con HIỂN THỊ RÕ banner đang báo cáo về đâu.
REPORT_ENABLED = False          # bật gửi báo cáo lên máy chủ trung tâm
CENTRAL_URL = ""                # ví dụ http://192.168.1.10:8765 (máy chủ trung tâm)
SITE_ID = ""                    # định danh site/máy con (admin cấp)
SITE_KEY = ""                   # khoá xác thực site (admin cấp)
SITE_NAME = ""                  # tên hiển thị của site (tuỳ chọn)
REPORT_SEND_EVIDENCE = False    # có gửi kèm ảnh bằng chứng không (mặc định KHÔNG — chỉ metadata)

# ---- Bản quyền (license) ----
# LICENSE_MODE quyết định cách kiểm tra giấy phép:
#   "off"     -> không kiểm tra (nội bộ/thử nghiệm).
#   "offline" -> key ký Ed25519 TỰ XÂY, xác minh NGAY TRÊN MÁY (không cần internet/server).
#   "keygen"  -> license do keygen.sh cấp, xác minh OFFLINE bằng Ed25519 public key của tài
#                khoản keygen (khớp app Vendor SteelSight-Vendor). KHUYẾN NGHỊ nếu dùng keygen.sh.
#   "online"  -> heartbeat về máy chủ vendor (mô hình cũ, cần internet).
LICENSE_MODE = "off"

# ---- keygen.sh (chỉ dùng khi LICENSE_MODE="keygen") ----
KEYGEN_API_BASE = "https://api.keygen.sh/v1"
KEYGEN_ACCOUNT_ID = ""          # account id/slug keygen (vendor cấp khi build)
KEYGEN_PUBLIC_KEY = ""          # Ed25519 public key (hex) của tài khoản keygen -> verify offline
KEYGEN_VALIDATE_ONLINE = False  # khi có mạng: gọi keygen kiểm trạng thái thời gian thực (best-effort)

# Heartbeat (chỉ dùng khi LICENSE_MODE="online"): gửi THÔNG TIN LICENSE/MÁY lên máy chủ
# vendor. KHÔNG gửi hình ảnh/dữ liệu cá nhân.
LICENSE_ENABLED = False
VENDOR_URL = ""                 # ví dụ http://<IP-máy-vendor>:8770
ACCOUNT_ID = ""                 # account_id vendor cấp cho doanh nghiệp
LICENSE_KEY = ""                # license_key vendor cấp (cấp 1 lần)

# ---- Tự dọn bằng chứng + giám sát ổ đĩa ----
EVIDENCE_RETENTION_DAYS = 30    # tự xoá ảnh bằng chứng cũ hơn ngần này ngày (0 = giữ mãi)
DISK_MIN_FREE_GB = 5.0          # cảnh báo khi dung lượng trống dưới mức này (GB)

# ---- Cảnh báo Telegram (công tắc on/off) ----
# Khi bật: gửi tin nhắn (kèm ảnh) cho mỗi vi phạm + cảnh báo hệ thống (ổ đĩa, mất camera).
TELEGRAM_ENABLED = False
TELEGRAM_BOT_TOKEN = ""         # token bot lấy từ @BotFather
TELEGRAM_CHAT_ID = ""           # chat_id / group_id nhận cảnh báo
TELEGRAM_MIN_GAP_SECONDS = 30   # cùng (camera, loại) chỉ gửi lại sau ngần này giây (chống spam)

# ---- Báo cáo Excel hằng ngày ----
DAILY_REPORT_ENABLED = True     # mỗi ngày tự xuất file .xlsx tổng hợp vi phạm ngày hôm trước
DAILY_REPORT_HOUR = 1           # giờ trong ngày (0-23) chạy xuất báo cáo cho NGÀY HÔM TRƯỚC
REPORT_EMBED_EVIDENCE = True    # nhúng ảnh bằng chứng vào file Excel
# Gửi báo cáo qua email (tuỳ chọn) — nếu tắt thì chỉ lưu file trong máy (REPORTS_DIR).
REPORT_EMAIL_ENABLED = False
SMTP_HOST = ""                  # ví dụ smtp.gmail.com
SMTP_PORT = 587
SMTP_USER = ""                  # tài khoản email gửi
SMTP_PASSWORD = ""              # mật khẩu ứng dụng (app password)
SMTP_USE_TLS = True
REPORT_EMAIL_FROM = ""          # để trống -> dùng SMTP_USER
REPORT_EMAIL_TO = ""            # danh sách người nhận, phân tách bằng dấu phẩy


def _coerce(name, value):
    """Ép kiểu giá trị JSON theo kiểu hiện tại của hằng số."""
    cur = globals().get(name)
    if isinstance(cur, bool):
        return bool(value)
    if isinstance(cur, int) and not isinstance(cur, bool):
        return int(value)
    if isinstance(cur, float):
        return float(value)
    return value


_OVERRIDABLE = {
    "host": "HOST",
    "port": "PORT",
    "model_path": "MODEL_PATH",
    "confidence_threshold": "CONFIDENCE_THRESHOLD",
    "detect_imgsz": "DETECT_IMGSZ",
    "device": "DEVICE",
    "use_half_precision": "USE_HALF_PRECISION",
    "batch_max": "BATCH_MAX",
    "engine_target_fps": "ENGINE_TARGET_FPS",
    "stream_fps_cap": "STREAM_FPS_CAP",
    "process_max_width": "PROCESS_MAX_WIDTH",
    "stream_width": "STREAM_WIDTH",
    "stream_jpeg_quality": "STREAM_JPEG_QUALITY",
    "track_iou_threshold": "TRACK_IOU_THRESHOLD",
    "track_max_age": "TRACK_MAX_AGE",
    "violation_throttle_seconds": "VIOLATION_THROTTLE_SECONDS",
    "save_evidence": "SAVE_EVIDENCE",
    "alarm_sound": "ALARM_SOUND",
    "torso_vest_inference": "TORSO_VEST_INFERENCE",
    "face_id_enabled": "FACE_ID_ENABLED",
    "face_model_pack": "FACE_MODEL_PACK",
    "face_match_threshold": "FACE_MATCH_THRESHOLD",
    "face_det_threshold": "FACE_DET_THRESHOLD",
    "face_det_size": "FACE_DET_SIZE",
    "face_min_px": "FACE_MIN_PX",
    "face_recheck_seconds": "FACE_RECHECK_SECONDS",
    "face_confirm_hits": "FACE_CONFIRM_HITS",
    "checkin_window_seconds": "CHECKIN_WINDOW_SECONDS",
    "erp_sync_enabled": "ERP_SYNC_ENABLED",
    "snapshot_bucket": "SNAPSHOT_BUCKET",
    "face_photo_bucket": "FACE_PHOTO_BUCKET",
    "site_time_zone": "SITE_TIME_ZONE",
    "gate_window_on_start": "GATE_WINDOW_ON_START",
    "sync_retry_max_seconds": "SYNC_RETRY_MAX_SECONDS",
    "reference_refresh_seconds": "REFERENCE_REFRESH_SECONDS",
    "close_stale_interval_seconds": "CLOSE_STALE_INTERVAL_SECONDS",
    "enroll_poll_seconds": "ENROLL_POLL_SECONDS",
    "alert_timeout_seconds": "ALERT_TIMEOUT_SECONDS",
    "gate_line_margin": "GATE_LINE_MARGIN",
    "gate_identify_seconds": "GATE_IDENTIFY_SECONDS",
    "gate_repeat_seconds": "GATE_REPEAT_SECONDS",
    "gate_require_ppe": "GATE_REQUIRE_PPE",
    "gate_ppe_wait_seconds": "GATE_PPE_WAIT_SECONDS",
    "vest_display_seconds": "VEST_DISPLAY_SECONDS",
    "scanner_identify_seconds": "SCANNER_IDENTIFY_SECONDS",
    "scanner_toggle_minutes": "SCANNER_TOGGLE_MINUTES",
    "burst_window_seconds": "BURST_WINDOW_SECONDS",
    "burst_violation_limit": "BURST_VIOLATION_LIMIT",
    "vest_id_enabled": "VEST_ID_ENABLED",
    "vest_ocr_min_conf": "VEST_OCR_MIN_CONF",
    "vest_number_min_digits": "VEST_NUMBER_MIN_DIGITS",
    "vest_number_max_digits": "VEST_NUMBER_MAX_DIGITS",
    "vest_ocr_min_px": "VEST_OCR_MIN_PX",
    "vest_ocr_recheck_seconds": "VEST_OCR_RECHECK_SECONDS",
    "vest_ocr_confirm_hits": "VEST_OCR_CONFIRM_HITS",
    "early_warning_enabled": "EARLY_WARNING_ENABLED",
    "early_warning_seconds": "EARLY_WARNING_SECONDS",
    "helmet_missing_seconds": "HELMET_MISSING_SECONDS",
    "vest_missing_seconds": "VEST_MISSING_SECONDS",
    "violation_cooldown_seconds": "VIOLATION_COOLDOWN_SECONDS",
    "vest_id_wait_seconds": "VEST_ID_WAIT_SECONDS",
    "safety_min_person_px": "SAFETY_MIN_PERSON_PX",
    "helmet_head_zone": "HELMET_HEAD_ZONE",
    "tts_enabled": "TTS_ENABLED",
    "tts_voice": "TTS_VOICE",
    "tts_repeat_gap_seconds": "TTS_REPEAT_GAP_SECONDS",
    "ip_camera_user": "IP_CAMERA_USER",
    "ip_camera_password": "IP_CAMERA_PASSWORD",
    "ip_camera_rtsp_path": "IP_CAMERA_RTSP_PATH",
    "ip_camera_rtsp_port": "IP_CAMERA_RTSP_PORT",
    "webcam_index": "WEBCAM_INDEX",
    "central_enabled": "CENTRAL_ENABLED",
    "report_enabled": "REPORT_ENABLED",
    "central_url": "CENTRAL_URL",
    "site_id": "SITE_ID",
    "site_key": "SITE_KEY",
    "site_name": "SITE_NAME",
    "report_send_evidence": "REPORT_SEND_EVIDENCE",
    "license_mode": "LICENSE_MODE",
    "keygen_api_base": "KEYGEN_API_BASE",
    "keygen_account_id": "KEYGEN_ACCOUNT_ID",
    "keygen_public_key": "KEYGEN_PUBLIC_KEY",
    "keygen_validate_online": "KEYGEN_VALIDATE_ONLINE",
    "license_enabled": "LICENSE_ENABLED",
    "vendor_url": "VENDOR_URL",
    "account_id": "ACCOUNT_ID",
    "license_key": "LICENSE_KEY",
    "evidence_retention_days": "EVIDENCE_RETENTION_DAYS",
    "disk_min_free_gb": "DISK_MIN_FREE_GB",
    "telegram_enabled": "TELEGRAM_ENABLED",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "telegram_chat_id": "TELEGRAM_CHAT_ID",
    "telegram_min_gap_seconds": "TELEGRAM_MIN_GAP_SECONDS",
    "daily_report_enabled": "DAILY_REPORT_ENABLED",
    "daily_report_hour": "DAILY_REPORT_HOUR",
    "report_embed_evidence": "REPORT_EMBED_EVIDENCE",
    "report_email_enabled": "REPORT_EMAIL_ENABLED",
    "smtp_host": "SMTP_HOST",
    "smtp_port": "SMTP_PORT",
    "smtp_user": "SMTP_USER",
    "smtp_password": "SMTP_PASSWORD",
    "smtp_use_tls": "SMTP_USE_TLS",
    "report_email_from": "REPORT_EMAIL_FROM",
    "report_email_to": "REPORT_EMAIL_TO",
}


def load_user_settings():
    if not os.path.isfile(USER_SETTINGS_PATH):
        return
    try:
        # utf-8-sig: đọc được cả file có BOM (vd ai đó sửa bằng Notepad/PowerShell).
        with open(USER_SETTINGS_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:
        return
    for key, const in _OVERRIDABLE.items():
        if key in data and data[key] is not None:
            try:
                globals()[const] = _coerce(const, data[key])
            except Exception:
                pass
    # model_path trong settings.json có thể là path của máy khác -> luôn resolve lại.
    globals()["MODEL_PATH"] = _resolve_model_path(globals().get("MODEL_PATH"))
    load_secrets()


# Bí mật đồng bộ ERP: chỉ từ biến môi trường hoặc file .env (cạnh app hoặc trong DATA_DIR).
# Biến môi trường thật thắng file .env.
_SECRET_ENV = {
    "STEELSIGHT_DB_URL": "ERP_DB_URL",
    "SUPABASE_URL": "SUPABASE_URL",
    "SUPABASE_SERVICE_KEY": "SUPABASE_SERVICE_KEY",
    "STEELSIGHT_ERP_URL": "ERP_API_URL",
    "STEELSIGHT_DETECTION_API_KEY": "DETECTION_API_KEY",
    "SUPABASE_FACE_BUCKET": "FACE_PHOTO_BUCKET",
    "DETECTION_DB_HOST": "DETECTION_DB_HOST",
    "DETECTION_DB_USER": "DETECTION_DB_USER",
    "DETECTION_DB_PASSWORD": "DETECTION_DB_PASSWORD",
}


def _read_env_file(path: str) -> dict:
    out = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key.startswith("export "):
                    key = key[7:].strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
                    val = val[1:-1]
                out[key] = val
    except OSError:
        pass
    return out


def load_secrets():
    found = {}
    for d in (BASE_DIR, DATA_DIR):
        found.update(_read_env_file(os.path.join(d, ".env")))
    for env_key, const in _SECRET_ENV.items():
        val = os.environ.get(env_key) or found.get(env_key)
        if val:
            globals()[const] = val.strip()


def erp_configured() -> bool:
    """Đủ cấu hình để đồng bộ CSDL ERP (Storage + API là tuỳ chọn, xem erp_storage_ready...)."""
    return bool(ERP_SYNC_ENABLED and erp_db_params())


def erp_db_params() -> Optional[dict]:
    """Tham số psycopg.connect tới CSDL ERP (đồng bộ + màn hình cổng); None nếu chưa cấu hình."""
    if ERP_DB_URL:
        return {"conninfo": ERP_DB_URL}
    host = (DETECTION_DB_HOST or "").strip()
    if not (host and DETECTION_DB_USER):
        return None
    params = {"conninfo": f"postgresql://{host}:{int(DETECTION_DB_PORT)}/postgres?sslmode=require",
              "user": DETECTION_DB_USER}
    if DETECTION_DB_PASSWORD:
        params["password"] = DETECTION_DB_PASSWORD
    return params


def erp_storage_ready() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE_KEY)


def erp_api_ready() -> bool:
    return bool(ERP_API_URL and DETECTION_API_KEY)


def save_user_settings(updates: dict):
    """Cập nhật một phần settings.json + áp dụng vào bộ nhớ."""
    data = {}
    try:
        if os.path.isfile(USER_SETTINGS_PATH):
            with open(USER_SETTINGS_PATH, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
    except Exception:
        data = {}
    data.update(updates)
    os.makedirs(DATA_DIR, exist_ok=True)
    # Ghi ATOMIC: viết ra file tạm rồi os.replace -> nếu tắt máy giữa chừng, settings.json
    # cũ vẫn nguyên vẹn (không bao giờ còn file rỗng/hỏng).
    tmp = USER_SETTINGS_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, USER_SETTINGS_PATH)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
    load_user_settings()


def public_settings() -> dict:
    """Các khoá cho UI chỉnh (không lộ mật khẩu camera/site ra API)."""
    return {
        "confidence_threshold": CONFIDENCE_THRESHOLD,
        "detect_imgsz": DETECT_IMGSZ,
        "violation_throttle_seconds": VIOLATION_THROTTLE_SECONDS,
        "save_evidence": SAVE_EVIDENCE,
        "alarm_sound": ALARM_SOUND,
        "stream_fps_cap": STREAM_FPS_CAP,
        # Nhận diện khuôn mặt / chấm công
        "face_id_enabled": FACE_ID_ENABLED,
        "face_match_threshold": FACE_MATCH_THRESHOLD,
        "face_min_px": FACE_MIN_PX,
        # Số áo (OCR) + luật an toàn + giọng nói (KHÔNG trả mật khẩu CSDL)
        "vest_id_enabled": VEST_ID_ENABLED,
        "early_warning_enabled": EARLY_WARNING_ENABLED,
        "early_warning_seconds": EARLY_WARNING_SECONDS,
        "helmet_missing_seconds": HELMET_MISSING_SECONDS,
        "vest_missing_seconds": VEST_MISSING_SECONDS,
        "vest_display_seconds": VEST_DISPLAY_SECONDS,
        "violation_cooldown_seconds": VIOLATION_COOLDOWN_SECONDS,
        "tts_enabled": TTS_ENABLED,
        # Đồng bộ ERP (KHÔNG trả chuỗi kết nối / khoá — chỉ báo đã đặt hay chưa)
        "erp_sync_enabled": ERP_SYNC_ENABLED,
        "erp_db_set": bool(erp_db_params()),
        "erp_storage_set": bool(SUPABASE_URL and SUPABASE_SERVICE_KEY),
        "erp_api_set": bool(ERP_API_URL and DETECTION_API_KEY),
        "site_time_zone": SITE_TIME_ZONE,
        "gate_require_ppe": GATE_REQUIRE_PPE,
        "gate_ppe_wait_seconds": GATE_PPE_WAIT_SECONDS,
        "scanner_identify_seconds": SCANNER_IDENTIFY_SECONDS,
        "scanner_toggle_minutes": SCANNER_TOGGLE_MINUTES,
        "burst_window_seconds": BURST_WINDOW_SECONDS,
        "burst_violation_limit": BURST_VIOLATION_LIMIT,
        "report_enabled": REPORT_ENABLED,
        "central_url": CENTRAL_URL,
        "site_name": SITE_NAME or SITE_ID,
        "report_send_evidence": REPORT_SEND_EVIDENCE,
        # Dọn bằng chứng + ổ đĩa
        "evidence_retention_days": EVIDENCE_RETENTION_DAYS,
        "disk_min_free_gb": DISK_MIN_FREE_GB,
        # Telegram (KHÔNG trả token ra ngoài — chỉ báo đã đặt hay chưa)
        "telegram_enabled": TELEGRAM_ENABLED,
        "telegram_chat_id": TELEGRAM_CHAT_ID,
        "telegram_token_set": bool(TELEGRAM_BOT_TOKEN),
        # Báo cáo hằng ngày + email (KHÔNG trả mật khẩu SMTP)
        "daily_report_enabled": DAILY_REPORT_ENABLED,
        "daily_report_hour": DAILY_REPORT_HOUR,
        "report_embed_evidence": REPORT_EMBED_EVIDENCE,
        "report_email_enabled": REPORT_EMAIL_ENABLED,
        "smtp_host": SMTP_HOST,
        "smtp_port": SMTP_PORT,
        "smtp_user": SMTP_USER,
        "smtp_use_tls": SMTP_USE_TLS,
        "smtp_password_set": bool(SMTP_PASSWORD),
        "report_email_from": REPORT_EMAIL_FROM,
        "report_email_to": REPORT_EMAIL_TO,
    }


def report_status() -> dict:
    """Trạng thái báo cáo trung tâm — hiển thị MINH BẠCH trên dashboard máy con."""
    active = bool(REPORT_ENABLED and CENTRAL_URL and SITE_ID and SITE_KEY)
    return {
        "active": active,
        "central_url": CENTRAL_URL,
        "site_id": SITE_ID,
        "site_name": SITE_NAME or SITE_ID,
        "send_evidence": bool(REPORT_SEND_EVIDENCE),
    }


def load_cameras():
    if not os.path.isfile(CAMERAS_JSON_PATH):
        return [webcam_camera()]
    try:
        with open(CAMERAS_JSON_PATH, "r", encoding="utf-8-sig") as f:
            cams = json.load(f)
        return cams if cams else [webcam_camera()]
    except Exception:
        return [webcam_camera()]


def save_cameras(cameras: list):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CAMERAS_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(cameras, f, ensure_ascii=False, indent=2)


def webcam_camera(index=None):
    idx = WEBCAM_INDEX if index is None else int(index)
    return {"name": "Camera Laptop", "id": "CAM-LAPTOP", "source": idx}


MODEL_EXTS = (".pt", ".onnx", ".engine")


def list_models():
    """Liệt kê model (.pt/.onnx/.engine) trong models/ và thư mục gốc (mới nhất trước)."""
    seen = {}
    for d in (MODELS_DIR, PROJECT_ROOT):
        try:
            for name in os.listdir(d):
                if name.lower().endswith(MODEL_EXTS):
                    full = os.path.join(d, name)
                    if os.path.isfile(full) and name not in seen:
                        seen[name] = (os.path.getmtime(full), full)
        except Exception:
            pass
    items = sorted(((m, n, p) for n, (m, p) in seen.items()), reverse=True)
    return [{"name": n, "path": p} for _, n, p in items]


# Bí danh giữ tương thích với code port từ v2 (optimizer/main cũ gọi list_pt_models).
list_pt_models = list_models

def disk_status() -> dict:
    """Dung lượng ổ chứa dữ liệu (GB) + cờ sắp đầy — hiển thị/cảnh báo trên dashboard."""
    try:
        usage = shutil.disk_usage(DATA_DIR)
        free_gb = usage.free / (1024 ** 3)
        total_gb = usage.total / (1024 ** 3)
        return {"free_gb": round(free_gb, 1), "total_gb": round(total_gb, 1),
                "low": free_gb < float(DISK_MIN_FREE_GB), "min_free_gb": float(DISK_MIN_FREE_GB)}
    except Exception:
        return {"free_gb": None, "total_gb": None, "low": False,
                "min_free_gb": float(DISK_MIN_FREE_GB)}


os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(EVIDENCE_DIR, exist_ok=True)
os.makedirs(REPORTS_DIR, exist_ok=True)
os.makedirs(ATTENDANCE_DIR, exist_ok=True)
os.makedirs(TTS_CACHE_DIR, exist_ok=True)
load_user_settings()
load_secrets()          # settings.json có thể không tồn tại -> vẫn nạp .env
