"""
FastAPI server — phục vụ dashboard, MJPEG stream, WebSocket sự kiện và REST API.

Cầu nối thread <-> asyncio cố ý đơn giản: engine (thread) ghi frame/stats/event vào
cấu trúc thread-safe; phía async chỉ ĐỌC theo nhịp (poll) — không cần queue asyncio,
không deadlock, dừng/khởi động lại engine thoải mái.
"""
import asyncio
import os
import threading
import time
import base64
from datetime import datetime, timedelta
from typing import List, Optional

import cv2
import numpy as np

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               RedirectResponse, StreamingResponse)
from fastapi.staticfiles import StaticFiles

from steelsight import config, discovery, license_keygen, license_offline, optimizer
from steelsight.auth import COOKIE_NAME, SESSION_TTL, AuthStore
from steelsight.detector import Detector
from steelsight.engine import Engine, EventBus
from steelsight.erp_mapping import BurstCounter, violation_rows
from steelsight.faceid import FaceService, attendance_url
from steelsight.gate import GateLine, GateMonitor
from steelsight.identity import ErpGallery, LinkBook
from steelsight.license import LicenseClient
from steelsight.maintenance import Maintenance
from steelsight.notify import Notifier
from steelsight.report import DailyReport
from steelsight.reporter import Reporter
from steelsight.outbox import Outbox, SyncGate
from steelsight.storage import Storage
from steelsight.sync import ErpReference, ErpSync
from steelsight import db as dbmod
from steelsight.tts import Speaker
from steelsight.vest import VestService


class AppState:
    """Toàn bộ trạng thái runtime + thao tác đổi model/camera (khoá bằng lock)."""

    def __init__(self):
        self.bus = EventBus()
        self.storage = Storage()
        # Danh tính + đồng bộ ERP (Supabase): gallery khuôn mặt, liên kết áo, outbox.
        self.gallery = ErpGallery()
        self.links = LinkBook()
        self.outbox = Outbox()
        self.erp_out = SyncGate(self.outbox)     # chỉ ghi khi bật đồng bộ ERP
        self.reference = ErpReference()
        self.face = FaceService(self.gallery, self.bus)
        self.speaker = Speaker()                 # TTS tiếng Việt trên loa máy chủ
        self.vest = VestService(self.links, self.bus)   # OCR số áo + tra liên kết áo
        self.erp = ErpSync(self.outbox, self.reference, on_gallery=self.gallery.set_rows,
                           on_links=self.links.seed, embedder=self.face.embed_photo,
                           bus=self.bus)
        self.burst = BurstCounter(config.BURST_WINDOW_SECONDS, config.BURST_VIOLATION_LIMIT)
        self.auth = AuthStore()
        self.reporter = Reporter(self.bus)
        self.maintenance = Maintenance(self.bus, self.storage)
        self.notifier = Notifier(self.bus)
        self.daily_report = DailyReport(self.storage, self.bus)
        self.cameras = config.load_cameras()
        self.license = LicenseClient(get_camera_count=lambda: len(self.cameras),
                                     on_provision=self._provision_user)
        self.detector: Optional[Detector] = None
        self.engine: Optional[Engine] = None
        self.exporting = False
        self._lock = threading.Lock()
        # License offline (Ed25519) — xác minh trên máy, không cần internet.
        self._license_str = license_offline.load_license()
        self._offline_cache = None
        self._offline_cache_at = 0.0

    # -- vòng đời -------------------------------------------------------
    def startup(self):
        try:
            self.auth.backup()   # sao lưu users.db (tài khoản đã kích hoạt) mỗi lần mở
        except Exception:
            pass
        self.detector = Detector(async_load=True, on_ready=lambda d: self._start_engine())
        self.face.start()       # nhận diện khuôn mặt + chấm công
        self.speaker.start()    # đọc cảnh báo bằng giọng nói
        self.vest.start()       # EasyOCR số áo (nạp nền)
        self.erp.start()        # đồng bộ Supabase (chỉ hoạt động khi bật + có .env)
        # Sinh sẵn mp3 câu "người lạ" cho từng camera -> lúc cảnh báo thật phát ngay.
        try:
            from steelsight.safety import reminder_texts, speech_text
            from steelsight.domain import ViolationType
            # Câu nhắc nhanh TRƯỚC (phát ngay khi cần), rồi câu "người lạ" theo camera.
            self.speaker.prewarm(reminder_texts() +
                                 [speech_text(ViolationType.INTRUDER, "intruder", None, None,
                                              c.get("name", f"Camera {i + 1}"))
                                  for i, c in enumerate(self.cameras)])
        except Exception:
            pass
        self.reporter.start()   # chỉ chạy nếu REPORT_ENABLED + đủ cấu hình
        self.license.start()    # chỉ chạy nếu LICENSE_ENABLED + đủ cấu hình
        self.maintenance.start()  # tự dọn ảnh cũ + giám sát ổ đĩa
        self.notifier.start()     # chỉ chạy nếu bật Telegram + đủ token/chat_id
        self.daily_report.start() # xuất báo cáo Excel hằng ngày
        # License offline còn hiệu lực + đã có tài khoản nhúng -> tạo lại tài khoản local
        # (phòng khi users.db bị xoá nhưng license.key vẫn còn).
        try:
            st = self.offline_state(force=True)
            if st.get("ok") and self.auth.needs_setup():
                self._provision_from_license(st.get("payload") or {})
        except Exception:
            pass

    def shutdown(self):
        self._stop_engine()
        self.face.stop()
        self.vest.stop()
        self.erp.stop()
        self.speaker.stop()
        for c in (self.reporter, self.license, self.maintenance, self.notifier, self.daily_report):
            try:
                c.stop()
            except Exception:
                pass
        self.storage.close()
        self.auth.close()
        dbmod.dispose()

    def restart_notifier(self):
        try:
            self.notifier.stop()
        except Exception:
            pass
        self.notifier = Notifier(self.bus)
        self.notifier.start()

    def restart_reporter(self):
        try:
            self.reporter.stop()
        except Exception:
            pass
        self.reporter = Reporter(self.bus)
        self.reporter.start()

    def _start_engine(self):
        with self._lock:
            self._stop_engine_locked()
            self.engine = Engine(self.cameras, self.detector, self.storage, self.bus, face=self.face,
                                 vest=self.vest, speaker=self.speaker,
                                 gate_factory=self._make_gate, on_violation=self._to_erp)
            self.engine.start()
        self.bus.push("system", {"message": f"Engine chạy: {self.detector.backend_label}"})

    # -- ERP: cổng + vi phạm ------------------------------------------------
    def _make_gate(self, i: int, cam: dict):
        """Camera vai trò "gate" có vạch cổng hợp lệ -> GateMonitor; còn lại None."""
        if str(cam.get("role") or "zone").lower() != "gate":
            return None
        line = GateLine.from_config(cam.get("gate_line"))
        if line is None:
            self.bus.push("alert", {"level": "warning", "category": "gate",
                                    "message": f"Camera cổng '{cam.get('name')}' chưa vẽ vạch cổng "
                                               f"— chưa ghi vào/ra."})
            return None
        g = GateMonitor(i, cam.get("name", f"Camera {i + 1}"), cam.get("code") or "", line,
                        self.links, outbox=self.erp_out, bus=self.bus,
                        local_log=self.storage.log_gate)
        g.name_of = self.gallery.name_of
        return g

    def _to_erp(self, v):
        """Vi phạm cục bộ -> dòng ERP trong outbox (+ đếm cảnh báo dồn dập cho HSE)."""
        if not config.ERP_SYNC_ENABLED:
            return
        link = v.link or {}
        user_id = None
        if v.identity_source == "face" and v.worker_id and not link:
            user_id = int(v.worker_id)
        rows = violation_rows(
            local_id=v.id, local_type=v.violation_type.value, ts=v.timestamp,
            confidence=v.confidence, bbox=v.bbox, frame_size=v.frame_size,
            camera_code=v.camera_code or "", local_snapshot=v.evidence_path, user_id=user_id,
            link_id=link.get("link_id"), link_event_id=link.get("link_event_id"))
        for eid, payload in rows:
            self.erp_out.put("violation", payload, lane="db", event_id=eid)
        self.burst.window = float(config.BURST_WINDOW_SECONDS)
        self.burst.limit = int(config.BURST_VIOLATION_LIMIT)
        alert = self.burst.add(v.camera_code or "", time.time(), count=len(rows))
        if alert:
            from steelsight.erp_mapping import aware
            self.erp_out.put("alert", {**alert, "detectedAt": aware(v.timestamp).isoformat()},
                             lane="api")

    def _stop_engine(self):
        with self._lock:
            self._stop_engine_locked()

    def _stop_engine_locked(self):
        if self.engine:
            try:
                self.engine.stop()
            except Exception:
                pass
            self.engine = None

    # -- thao tác từ API (chạy trong thread riêng, không block event loop)
    def switch_model(self, path: str):
        config.save_user_settings({"model_path": path})
        self._stop_engine()
        self.detector = Detector(path, async_load=True,
                                 on_ready=lambda d: self._start_engine())

    def apply_settings(self, updates: dict):
        config.save_user_settings(updates)
        # Đổi cấu hình báo cáo trung tâm -> khởi động lại reporter.
        if any(k.startswith(("report_", "central_", "site_")) for k in updates):
            self.restart_reporter()
        # Đổi cấu hình Telegram -> khởi động lại notifier (bật/tắt theo công tắc).
        if any(k.startswith("telegram_") for k in updates):
            self.restart_notifier()
        # Đổi cấu hình bản quyền -> khởi động lại license heartbeat.
        if any(k.startswith(("license_", "vendor_", "account_")) for k in updates):
            try:
                self.license.stop()
            except Exception:
                pass
            self.license = LicenseClient(get_camera_count=lambda: len(self.cameras),
                                         on_provision=self._provision_user)
            self.license.start()
        # imgsz đổi -> backend có thể khoá shape -> nạp lại model cho chắc.
        if "detect_imgsz" in updates:
            self.switch_model(config.MODEL_PATH)

    def set_cameras(self, cameras: list):
        self.cameras = cameras or [config.webcam_camera()]
        config.save_cameras(self.cameras)
        if self.detector and self.detector.ready:
            self._start_engine()

    def export_model(self, fmt: str) -> bool:
        if self.exporting:
            return False
        pt = optimizer.source_pt_for(config.MODEL_PATH)
        if not pt:
            self.bus.push("export", {"message": "Không tìm thấy file .pt nguồn trong models/.",
                                     "done": True, "ok": False})
            return False
        self.exporting = True
        self._stop_engine()  # giải phóng VRAM (GPU 4GB) trong lúc build

        def log(msg):
            self.bus.push("export", {"message": msg, "done": False, "ok": True})

        def work():
            try:
                if fmt == "onnx":
                    out = optimizer.export_onnx(pt, on_log=log)
                else:
                    out = optimizer.export_engine(pt, on_log=log)
                if out and os.path.isfile(out):
                    self.bus.push("export", {"message": f"✔ Hoàn tất: {os.path.basename(out)} — "
                                                        f"đang chuyển sang model mới...",
                                             "done": True, "ok": True})
                    self.switch_model(out)
                else:
                    self.bus.push("export", {"message": "Xuất thất bại — xem log server.",
                                             "done": True, "ok": False})
                    self._start_engine()
            finally:
                self.exporting = False

        threading.Thread(target=work, daemon=True).start()
        return True

    # -- payload trạng thái cho UI ---------------------------------------
    def snapshot(self) -> dict:
        det = self.detector
        return {
            "cameras": [{"index": i, "name": c.get("name", f"Camera {i+1}"),
                         "id": c.get("id", "")} for i, c in enumerate(self.cameras)],
            "model": {
                "current": os.path.basename(config.MODEL_PATH),
                "backend": det.backend_label if det and det.ready else "đang nạp...",
                "ready": bool(det and det.ready),
                "imgsz": det.imgsz if det and det.ready else config.DETECT_IMGSZ,
                "available": [m["name"] for m in config.list_models()],
            },
            "settings": config.public_settings(),
            "exporting": self.exporting,
            "kpi": self.storage.counts_today(),
            "report": {**config.report_status(),
                       "sent": self.reporter.sent_count,
                       "error": self.reporter.last_error},
            "license": self.license_info(),
            "disk": config.disk_status(),
            "telegram": {"active": Notifier.configured(),
                         "sent": self.notifier.sent_count,
                         "error": self.notifier.last_error},
            "daily_report": {"enabled": bool(config.DAILY_REPORT_ENABLED),
                             "email": bool(config.REPORT_EMAIL_ENABLED),
                             "last_file": os.path.basename(self.daily_report.last_file)
                             if self.daily_report.last_file else "",
                             "error": self.daily_report.last_error},
            "face_id": self.face.status(),
            "vest_id": self.vest.status(),
            "erp": self.erp.status(),
            "tts": self.speaker.status(),
            "database": dbmod.status(),
        }

    def user_role(self, username) -> str:
        return self.auth.role_of(username) if username else ""

    def _provision_user(self, login: dict) -> bool:
        """Tạo tài khoản đăng nhập local từ thông tin vendor cấp (vai trò admin của deployment)."""
        return self.auth.upsert_provisioned(
            login.get("username", ""), login.get("salt_hex", ""), login.get("hash_hex", ""),
            int(login.get("iters", 200000)), role="admin")

    def activate(self, vendor_url: str, account_id: str, license_key: str) -> dict:
        """Kích hoạt bản quyền + nạp tài khoản đăng nhập do vendor cấp (chạy đồng bộ)."""
        config.save_user_settings({"license_enabled": True, "vendor_url": vendor_url,
                                   "account_id": account_id, "license_key": license_key})
        try:
            self.license.stop()
        except Exception:
            pass
        self.license = LicenseClient(get_camera_count=lambda: len(self.cameras),
                                     on_provision=self._provision_user)
        body = self.license._beat() or {}          # 1 nhịp đồng bộ -> provision ngay
        self.license.start()
        login = body.get("login") or {}
        return {"ok": bool(body.get("ok")), "status": self.license.status,
                "username": login.get("username")}

    # -- License OFFLINE (Ed25519 tự xây / keygen.sh — đều xác minh trên máy) ----
    def _license_module(self):
        """Chọn module verify theo LICENSE_MODE: keygen.sh hay Ed25519 tự xây."""
        return license_keygen if str(config.LICENSE_MODE or "").lower() == "keygen" else license_offline

    def offline_state(self, force: bool = False) -> dict:
        """Xác minh license đang lưu (cache 60s để không verify mỗi request)."""
        now = time.time()
        if force or self._offline_cache is None or (now - self._offline_cache_at) > 60:
            self._offline_cache = self._license_module().verify(self._license_str)
            self._offline_cache_at = now
        return self._offline_cache

    def license_ok(self) -> bool:
        """App có được phép chạy không (theo LICENSE_MODE)."""
        mode = str(config.LICENSE_MODE or "off").lower()
        if mode == "off":
            return True
        if mode == "online":
            return not self.license.blocked
        return bool(self.offline_state().get("ok"))   # offline / keygen

    def license_status(self) -> str:
        mode = str(config.LICENSE_MODE or "off").lower()
        if mode == "online":
            return self.license.status
        if mode in ("offline", "keygen"):
            return self.offline_state().get("status", "")
        return "off"

    def license_message(self) -> str:
        return self._license_module().STATUS_MESSAGE.get(self.license_status(), "")

    def license_info(self) -> dict:
        """Tóm tắt license cho UI (mọi chế độ)."""
        mode = str(config.LICENSE_MODE or "off").lower()
        info = {"mode": mode, "ok": self.license_ok(), "status": self.license_status()}
        if mode in ("offline", "keygen"):
            p = self.offline_state().get("payload") or {}
            info.update({"customer": p.get("customer", ""), "expiry": p.get("expiry", ""),
                         "max_cameras": p.get("max_cameras"),
                         "entitlements": p.get("entitlements", []),
                         "message": self.license_message()})
        return info

    def _provision_from_license(self, payload: dict) -> bool:
        """Tạo tài khoản đăng nhập local từ khối 'login' nhúng trong license (offline)."""
        login = payload.get("login") or {}
        if not login.get("username"):
            return False
        return self.auth.upsert_provisioned(
            login.get("username", ""), login.get("salt_hex", ""), login.get("hash_hex", ""),
            int(login.get("iters", 200000)), role=login.get("role", "admin"))

    def activate_offline(self, license_str: str, username: str = "", password: str = "") -> dict:
        """
        Kích hoạt bằng license offline (Ed25519 tự xây HOẶC keygen.sh) — verify trên máy,
        lưu license, rồi tạo tài khoản đăng nhập:
          - mode 'offline': dùng tài khoản NHÚNG trong license (vendor đặt sẵn).
          - mode 'keygen' : tạo tài khoản admin từ username/password khách nhập (license keygen
            không nhúng tài khoản). Chỉ tạo khi máy chưa có tài khoản nào.
        """
        mod = self._license_module()
        res = mod.verify((license_str or "").strip())
        if not res.get("ok"):
            return {"ok": False, "status": res.get("status"),
                    "error": mod.STATUS_MESSAGE.get(res.get("status"), "License không hợp lệ.")}
        self._license_str = (license_str or "").strip()
        license_offline.save_license(self._license_str)   # cùng nơi lưu (data/license.key)
        self._offline_cache = res
        self._offline_cache_at = time.time()
        payload = res.get("payload") or {}
        login_user = None
        if str(config.LICENSE_MODE or "").lower() == "keygen":
            if username and password and self.auth.needs_setup():
                self.auth.create_user(username, password, role="admin")
                login_user = username
        else:
            # CHỈ tạo tài khoản nhúng khi máy CHƯA có tài khoản nào -> tránh license string
            # (không bí mật) ghi đè/reset mật khẩu admin đang dùng.
            if self.auth.needs_setup():
                self._provision_from_license(payload)
            login_user = (payload.get("login") or {}).get("username")
        return {"ok": True, "status": "valid", "payload_login": login_user}


state = AppState()
app = FastAPI(title="SteelSight AI v3")
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.mount("/evidence", StaticFiles(directory=config.EVIDENCE_DIR), name="evidence")
app.mount("/attendance-img", StaticFiles(directory=config.ATTENDANCE_DIR), name="attendance_img")


# ---------------------------------------------------------------------- auth gate
# Đường công khai (không cần phiên đăng nhập): trang login, API auth, kích hoạt.
_PUBLIC = {"/login", "/logout", "/api/login", "/api/auth-status",
           "/api/activate", "/api/activate-offline", "/api/machine-id", "/favicon.ico"}


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _current_user(request: Request) -> Optional[str]:
    return state.auth.session_user(request.cookies.get(COOKIE_NAME))


_BLOCKED_HTML = """<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>License</title><link rel="stylesheet" href="/static/app.css"></head>
<body style="display:grid;place-items:center;min-height:100vh;text-align:center">
<div style="max-width:460px">
<img src="/static/logo-mark.png" style="width:72px;background:#fff;border-radius:16px;padding:6px">
<h2 style="margin:16px 0 8px">Giấy phép không còn hiệu lực</h2>
<p class="muted" id="m">License đã hết hạn hoặc bị tạm ngưng. Vui lòng liên hệ nhà cung cấp.</p>
<p><a href="/logout" style="color:#3b82f6">Đăng xuất / Nhập license mới</a></p></div>
<script>fetch('/api/auth-status').then(r=>r.json()).then(s=>{const t={expired:'License đã HẾT HẠN.',suspended:'License bị TẠM NGƯNG.'}[s.license_status];if(t)document.getElementById('m').textContent=t+' Vui lòng liên hệ nhà cung cấp.'});</script>
</body></html>"""


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    # === BẢN DEMO: BỎ QUA TOÀN BỘ ĐĂNG NHẬP & LICENSE ===
    # Không dùng cho bản giao khách. Cho mọi request đi thẳng để test model nhanh.
    return await call_next(request)
    # ---- (logic gốc giữ lại bên dưới, không còn chạy) ----
    path = request.url.path
    if path in _PUBLIC or path.startswith("/static/"):
        return await call_next(request)
    # KHOÁ LICENSE theo LICENSE_MODE (off: bỏ qua; offline: cần key hợp lệ; online: heartbeat).
    if not state.license_ok():
        status = state.license_status()
        if path.startswith(("/api/", "/stream/", "/evidence/")):
            return JSONResponse({"error": "license_blocked", "status": status}, status_code=403)
        # Offline/keygen -> về trang kích hoạt (dán license mới); online hết hạn -> trang khoá.
        if str(config.LICENSE_MODE or "off").lower() in ("offline", "keygen"):
            return RedirectResponse("/login", status_code=302)
        return HTMLResponse(_BLOCKED_HTML, status_code=403)
    if _current_user(request) is not None:
        return await call_next(request)
    # Chưa đăng nhập: API/stream trả 401, còn lại chuyển về trang login.
    if path.startswith(("/api/", "/stream/", "/evidence/")):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return RedirectResponse("/login", status_code=302)


@app.on_event("startup")
def _startup():
    state.startup()


@app.on_event("shutdown")
def _shutdown():
    state.shutdown()


@app.get("/")
def index():
    return FileResponse(os.path.join(config.STATIC_DIR, "index.html"))


@app.get("/login")
def login_page():
    return FileResponse(os.path.join(config.STATIC_DIR, "login.html"))


# ---------------------------------------------------------------------- auth API
def _set_session_cookie(resp, token: str):
    resp.set_cookie(COOKIE_NAME, token, max_age=SESSION_TTL, httponly=True,
                    samesite="lax", path="/")


@app.get("/api/auth-status")
def api_auth_status(request: Request):
    user = _current_user(request)
    return {"needs_setup": state.auth.needs_setup(),
            "user": user,
            "role": state.user_role(user),
            "license_blocked": not state.license_ok(),
            "license_status": state.license_status(),
            "license_mode": str(config.LICENSE_MODE or "off").lower(),
            "machine_id": license_offline.machine_fingerprint(),
            "license_message": state.license_message()}


@app.post("/api/activate")
async def api_activate(body: dict):
    """
    Kích hoạt lần đầu bằng tài khoản nhà cung cấp cấp: khách chỉ nhập
    USERNAME + PASSWORD + LICENSE_KEY (URL máy chủ đã nhúng sẵn trong bản build;
    account_id tách từ tiền tố license_key). App nạp tài khoản do vendor cấp rồi
    đăng nhập luôn. KHÔNG cho tự tạo admin.
    """
    raw = str(body.get("license_key") or "").strip()
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    if not (raw and username and password):
        return JSONResponse({"ok": False, "error": "Nhập đủ Tài khoản, Mật khẩu và License key."},
                            status_code=400)
    # License key dạng mới = base64(server_url||inner_key) -> tự lấy được ĐỊA CHỈ MÁY CHỦ,
    # không cần cấu hình gì. Dạng cũ (account_id.secret) -> dùng VENDOR_URL nhúng (nếu có).
    vendor_url, inner_key = "", raw
    try:
        import base64
        dec = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
        if "||" in dec:
            vendor_url, inner_key = dec.split("||", 1)
    except Exception:
        pass
    if not vendor_url:
        vendor_url = (config.VENDOR_URL or "").strip()
    if not vendor_url:
        return JSONResponse({"ok": False, "error": "License key không hợp lệ "
                             "(thiếu địa chỉ máy chủ) — kiểm tra lại key nhà cung cấp gửi."},
                            status_code=400)
    account_id = inner_key.split(".", 1)[0]
    res = await asyncio.to_thread(state.activate, vendor_url, account_id, inner_key)
    if not res.get("ok"):
        msg = {"bad_key": "Sai license key.",
               "not_found": "License key không hợp lệ.",
               "offline": "Không kết nối được máy chủ nhà cung cấp — kiểm tra mạng.",
               "expired": "License đã hết hạn — liên hệ nhà cung cấp.",
               "suspended": "License bị tạm ngưng — liên hệ nhà cung cấp."}.get(
                   res.get("status"), "Kích hoạt thất bại.")
        return JSONResponse({"ok": False, "error": msg, "status": res.get("status")},
                            status_code=400)
    # Đã nạp tài khoản vendor cấp -> xác thực đúng username/password khách nhập.
    ok, _ = state.auth.verify(username, password)
    if not ok:
        return JSONResponse({"ok": False, "error": "Sai tài khoản hoặc mật khẩu "
                             "(theo nhà cung cấp cấp)."}, status_code=401)
    token = state.auth.open_session(username)
    resp = JSONResponse({"ok": True, "user": username})
    _set_session_cookie(resp, token)
    return resp


@app.get("/api/machine-id")
def api_machine_id():
    """Mã máy (fingerprint) để khách gửi cho nhà cung cấp khi xin license offline."""
    return {"machine_id": license_offline.machine_fingerprint()}


@app.post("/api/activate-offline")
async def api_activate_offline(body: dict, request: Request):
    """
    Kích hoạt OFFLINE bằng license ký Ed25519 (không cần internet). Verify ngay trên máy;
    hợp lệ thì lưu license + tạo tài khoản đăng nhập nhúng trong license, rồi đăng nhập luôn.
    """
    license_str = str(body.get("license") or "").strip()
    if not license_str:
        return JSONResponse({"ok": False, "error": "Dán chuỗi license do nhà cung cấp cấp."},
                            status_code=400)
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    res = await asyncio.to_thread(state.activate_offline, license_str, username, password)
    if not res.get("ok"):
        return JSONResponse({"ok": False, "error": res.get("error"), "status": res.get("status")},
                            status_code=400)
    # Đăng nhập luôn nếu có tài khoản/mật khẩu (khách nhập hoặc nhúng trong license) và khớp.
    username = username or str(res.get("payload_login") or "").strip()
    resp = JSONResponse({"ok": True, "user": username or None})
    if username and password:
        ok, _ = state.auth.verify(username, password, _client_ip(request))
        if ok:
            _set_session_cookie(resp, state.auth.open_session(username))
    return resp


@app.post("/api/login")
def api_login(body: dict, request: Request):
    user = (body.get("username") or "").strip()
    ok, msg = state.auth.verify(user, body.get("password", ""), _client_ip(request))
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    token = state.auth.open_session(user)
    resp = JSONResponse({"ok": True, "user": user})
    _set_session_cookie(resp, token)
    return resp


@app.post("/api/logout")
def api_logout(request: Request):
    state.auth.close_session(request.cookies.get(COOKIE_NAME))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.get("/logout")
def logout_redirect(request: Request):
    """Đăng xuất bằng GET -> xoá phiên rồi VỀ trang login. Nằm trong _PUBLIC nên
    bấm được cả khi license hết hạn/tạm ngưng (màn hình khoá dùng link này)."""
    state.auth.close_session(request.cookies.get(COOKIE_NAME))
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


# App KHÁCH = CHỈ GIÁM SÁT. Mọi quyền quản trị (tạo tài khoản, thêm máy con/site,
# xem dữ liệu tổng hợp) nằm ở app VENDOR — đã loại bỏ hoàn toàn khỏi app khách.


# ---------------------------------------------------------------------- stream
_BOUNDARY = b"--steelsight-frame"


@app.get("/stream/{cam_index}")
async def stream(cam_index: int):
    async def gen():
        last_ver = -1
        # nhịp đọc nhanh hơn nhịp encode một chút để không bỏ lỡ frame
        interval = 1.0 / (max(1, int(config.STREAM_FPS_CAP)) + 5)
        while True:
            eng = state.engine
            if eng is not None:
                ver, buf = eng.frame(cam_index)
                if buf is not None and ver != last_ver:
                    last_ver = ver
                    yield (_BOUNDARY + b"\r\nContent-Type: image/jpeg\r\n"
                           + f"Content-Length: {len(buf)}\r\n\r\n".encode() + buf + b"\r\n")
            await asyncio.sleep(interval)

    return StreamingResponse(gen(),
                             media_type="multipart/x-mixed-replace; boundary=steelsight-frame")


# ---------------------------------------------------------------------- websocket
@app.websocket("/ws")
async def ws(sock: WebSocket):
    # === BẢN DEMO: BỎ QUA kiểm tra phiên + license cho WebSocket ===
    await sock.accept()
    last_seq = state.bus.seq  # chỉ nhận sự kiện mới kể từ lúc kết nối
    try:
        while True:
            last_seq, events = state.bus.since(last_seq)
            eng = state.engine
            await sock.send_json({
                "stats": eng.stats if eng else {},
                "events": events,
                "snapshot": state.snapshot(),
            })
            await asyncio.sleep(0.5)
    except (WebSocketDisconnect, RuntimeError):
        pass


# ---------------------------------------------------------------------- REST
@app.get("/api/state")
def api_state():
    return state.snapshot()


@app.post("/api/model")
async def api_model(body: dict):
    name = str(body.get("name", ""))
    path = next((m["path"] for m in config.list_models() if m["name"] == name), None)
    if not path:
        return JSONResponse({"ok": False, "error": "model không tồn tại"}, status_code=404)
    await asyncio.to_thread(state.switch_model, path)
    return {"ok": True}


@app.post("/api/settings")
async def api_settings(body: dict):
    allowed = {"confidence_threshold", "detect_imgsz", "violation_throttle_seconds",
               "save_evidence", "alarm_sound", "stream_fps_cap",
               # nhận diện khuôn mặt + luật an toàn
               "face_id_enabled", "face_match_threshold", "helmet_missing_seconds",
               "early_warning_enabled", "early_warning_seconds",
               "vest_missing_seconds", "violation_cooldown_seconds",
               # đồng bộ ERP (bí mật KHÔNG nhận ở đây — chỉ từ .env)
               "erp_sync_enabled", "site_time_zone", "burst_window_seconds",
               "burst_violation_limit", "gate_require_ppe", "gate_ppe_wait_seconds",
               # dọn bằng chứng + ổ đĩa
               "evidence_retention_days", "disk_min_free_gb",
               # cảnh báo Telegram
               "telegram_enabled", "telegram_bot_token", "telegram_chat_id",
               "telegram_min_gap_seconds",
               # báo cáo Excel hằng ngày + email
               "daily_report_enabled", "daily_report_hour", "report_embed_evidence",
               "report_email_enabled", "smtp_host", "smtp_port", "smtp_user",
               "smtp_password", "smtp_use_tls", "report_email_from", "report_email_to"}
    # Bí mật (token/mật khẩu): chỉ cập nhật khi gửi giá trị KHÁC RỖNG -> tránh xoá mất
    # khoá đã lưu khi UI gửi ô trống (UI không bao giờ hiển thị lại giá trị bí mật).
    secret_keys = {"telegram_bot_token", "smtp_password"}
    updates = {}
    for k, v in body.items():
        if k not in allowed:
            continue
        if k in secret_keys and not str(v or "").strip():
            continue
        updates[k] = v
    await asyncio.to_thread(state.apply_settings, updates)
    return {"ok": True, "settings": config.public_settings()}


@app.post("/api/export")
def api_export(body: dict):
    fmt = str(body.get("format", "engine")).lower()
    if fmt not in ("onnx", "engine"):
        return JSONResponse({"ok": False, "error": "format phải là onnx|engine"}, status_code=400)
    started = state.export_model(fmt)
    return {"ok": started, "busy": not started}


@app.get("/api/violations")
def api_violations(limit: int = 200):
    rows = state.storage.recent(min(int(limit), 1000))
    for r in rows:
        p = r.get("evidence_path")
        if p and os.path.isfile(p):
            # Đường dẫn lưu dạng <năm>/<ngày>/<ảnh>.jpg dưới EVIDENCE_DIR -> dựng URL
            # tương đối để khớp mọi mức thư mục (năm/ngày), dùng "/" cho web.
            rel = os.path.relpath(p, config.EVIDENCE_DIR).replace(os.sep, "/")
            r["evidence"] = f"/evidence/{rel}"
        else:
            r["evidence"] = None
        r.pop("evidence_path", None)
    return {"violations": rows}


@app.delete("/api/violations")
def api_clear_violations():
    state.storage.clear_all()
    return {"ok": True}


# ---------------------------------------------------------------------- số áo (Vest ID)
@app.get("/api/vest")
def api_vest_list():
    """Liên kết áo <-> công nhân ĐANG hoạt động (do cổng tạo khi vào, xoá khi ra)."""
    return {"ok": True, "links": state.links.list(), "status": state.vest.status()}


# ---------------------------------------------------------------------- đồng bộ ERP
@app.get("/api/erp/status")
def api_erp_status():
    return {**state.erp.status(), "failures": state.outbox.failures()}


@app.post("/api/erp/retry")
def api_erp_retry():
    """Đưa các sự kiện bị ERP từ chối về hàng đợi (sau khi sửa camera / áo / quyền bên ERP)."""
    n = state.outbox.requeue_failed()
    state.erp.refresh_now()
    return {"ok": True, "requeued": n}


@app.post("/api/erp/refresh")
def api_erp_refresh():
    """Nạp lại ngay camera, áo, gallery khuôn mặt và liên kết áo từ ERP."""
    state.erp.refresh_now()
    return {"ok": True}


@app.post("/api/scan")
async def api_scan(body: dict):
    user = str(body.get("user") or config.IP_CAMERA_USER)
    pwd = str(body.get("password") or config.IP_CAMERA_PASSWORD)
    port = int(body.get("port") or config.IP_CAMERA_RTSP_PORT)
    path = str(body.get("path") or config.IP_CAMERA_RTSP_PATH)
    cams = await asyncio.to_thread(discovery.discover_ip_cameras, user, pwd, path, port, 3.0)
    return {"cameras": cams}


def _normalize_camera(spec: dict) -> Optional[dict]:
    """
    Chuẩn hoá 1 khai báo camera của khách thành {name, id, source}:
      - Webcam:  {"kind":"webcam", "index":0}                  -> source = số nguyên
      - URL sẵn: {"source":"rtsp://..."} hoặc {"kind":"url", "url":"rtsp://..."}
      - Camera IP: {"kind":"ip", "ip","user","password","path","port"} -> tự dựng URL RTSP
    Trả về None nếu không đủ thông tin để có nguồn hợp lệ.
    """
    name = str(spec.get("name") or "").strip()
    kind = str(spec.get("kind") or "").strip().lower()
    cam_id = str(spec.get("id") or "").strip()

    if kind == "webcam" or spec.get("source") in (0, "0"):
        idx = int(spec.get("index", spec.get("source", 0)) or 0)
        return {"name": name or f"Webcam {idx}", "id": cam_id or f"CAM-WEBCAM-{idx}", "source": idx}

    if kind == "ip":
        ip = str(spec.get("ip") or "").strip()
        if not ip:
            return None
        url = discovery.build_rtsp_url(
            ip, str(spec.get("user") or config.IP_CAMERA_USER),
            str(spec.get("password") or ""),
            str(spec.get("path") or config.IP_CAMERA_RTSP_PATH),
            int(spec.get("port") or config.IP_CAMERA_RTSP_PORT))
        last = ip.split(".")[-1]
        return {"name": name or f"Camera IP {last}", "id": cam_id or f"CAM-IP-{last}", "source": url}

    # URL RTSP/RTMP/HTTP nhập tay hoặc từ kết quả quét.
    url = str(spec.get("url") or spec.get("source") or "").strip()
    if not url:
        return None
    return {"name": name or "Camera", "id": cam_id or f"CAM-{abs(hash(url)) % 10000}", "source": url}


def _camera_key(cam: dict) -> str:
    return cam.get("id") or str(cam.get("source"))


def _erp_fields(cam: dict, spec: dict) -> dict:
    """Giữ vai trò (gate|zone), mã camera ERP và vạch cổng từ khai báo của khách."""
    role = str(spec.get("role") or cam.get("role") or "zone").lower()
    cam["role"] = role if role in ("gate", "zone") else "zone"
    code = str(spec.get("code") or cam.get("code") or "").strip()[:100]
    if code:
        cam["code"] = code
    line = spec.get("gate_line", cam.get("gate_line"))
    if line is not None and GateLine.from_config(line) is not None:
        cam["gate_line"] = {k: [round(float(v), 4) for v in line[k]] for k in ("a", "b", "inside")}
    elif "gate_line" in spec and spec.get("gate_line") is None:
        cam.pop("gate_line", None)
    return cam


def _public_camera(c: dict) -> dict:
    return {"name": c.get("name", ""), "id": c.get("id", ""), "source": c.get("source"),
            "role": c.get("role", "zone"), "code": c.get("code", ""),
            "gate_line": c.get("gate_line"),
            "erp_known": state.reference.has_camera(c.get("code") or "")}


@app.get("/api/cameras")
def api_cameras_list():
    """Danh sách camera hiện tại (kèm source) để khách quản lý ở màn hình Cài đặt."""
    return {"cameras": [_public_camera(c) for c in state.cameras]}


@app.post("/api/cameras/config")
async def api_cameras_config(body: dict):
    """Sửa vai trò / mã ERP / vạch cổng của 1 camera có sẵn: {id, role?, code?, gate_line?}."""
    key = str(body.get("id") or "")
    cams = [dict(c) for c in state.cameras]
    hit = next((c for c in cams if _camera_key(c) == key), None)
    if hit is None:
        return JSONResponse({"ok": False, "error": "Không tìm thấy camera."}, status_code=404)
    if body.get("gate_line") is not None and GateLine.from_config(body["gate_line"]) is None:
        return JSONResponse({"ok": False, "error": "Vạch cổng không hợp lệ (cần a, b, inside "
                             "khác nhau, toạ độ 0..1)."}, status_code=400)
    _erp_fields(hit, body)
    await asyncio.to_thread(state.set_cameras, cams)
    return {"ok": True, "camera": _public_camera(hit)}


@app.get("/api/cameras/{cam_index}/frame")
def api_camera_frame(cam_index: int):
    """1 frame THÔ (JPEG) của camera — để vẽ vạch cổng."""
    raw = state.engine.latest_raw(cam_index) if state.engine else None
    if raw is None:
        return JSONResponse({"ok": False, "error": "Chưa có hình từ camera này."}, status_code=404)
    ok, buf = cv2.imencode(".jpg", raw, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        return JSONResponse({"ok": False, "error": "Lỗi nén ảnh."}, status_code=500)
    from fastapi.responses import Response
    return Response(content=buf.tobytes(), media_type="image/jpeg")


@app.post("/api/cameras")
async def api_cameras(body: dict):
    """
    Quản lý camera của khách. Hỗ trợ các thao tác (ưu tiên theo thứ tự):
      - {"set":[...]}            -> thay toàn bộ danh sách
      - {"remove":"<id|source>"} -> xoá 1 camera theo id hoặc source
      - {"add":[{...}, ...]}     -> thêm (chuẩn hoá + bỏ trùng theo source)
    """
    cams = list(state.cameras)

    if isinstance(body.get("set"), list):
        cams = [_erp_fields(c, spec) for spec in body["set"]
                for c in [_normalize_camera(spec)] if c]
    elif body.get("remove") is not None:
        key = str(body["remove"])
        cams = [c for c in cams if c.get("id") != key and str(c.get("source")) != key]
    else:
        add = body.get("add") or []
        existing = {str(c.get("source")) for c in cams}
        for spec in add:
            cam = _normalize_camera(spec)
            if cam:
                _erp_fields(cam, spec)
            if cam and str(cam["source"]) not in existing:
                cams.append(cam)
                existing.add(str(cam["source"]))

    await asyncio.to_thread(state.set_cameras, cams)
    return {"ok": True, "count": len(state.cameras),
            "cameras": [_public_camera(c) for c in state.cameras]}


@app.post("/api/cameras/test")
async def api_cameras_test(body: dict):
    """Thử kết nối 1 nguồn camera trước khi thêm (mở thử + đọc 1 frame)."""
    cam = _normalize_camera(body)
    if not cam:
        return JSONResponse({"ok": False, "error": "Thiếu thông tin nguồn camera."},
                            status_code=400)
    ok = await asyncio.to_thread(discovery.probe_source, cam["source"], 6.0)
    return {"ok": bool(ok), "source": cam["source"], "name": cam["name"]}


# ---------------------------------------------------------------------- Telegram
@app.post("/api/notify/test")
async def api_notify_test():
    """Gửi 1 tin nhắn thử để khách kiểm tra cấu hình Telegram."""
    ok, err = await asyncio.to_thread(state.notifier.test)
    return {"ok": bool(ok), "error": err}


# ---------------------------------------------------------------------- báo cáo Excel
@app.post("/api/report/run")
async def api_report_run(body: dict):
    """Xuất báo cáo Excel ngay cho 1 ngày (mặc định hôm qua). Lưu máy + gửi email nếu bật."""
    day = str(body.get("day") or "").strip() or None
    ok, msg, path = await asyncio.to_thread(state.daily_report.run_for,
                                            day or (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"))
    return {"ok": bool(ok), "message": msg,
            "file": os.path.basename(path) if path else None}


@app.get("/api/reports")
def api_reports_list():
    """Danh sách file báo cáo đã lưu trong máy (mới nhất trước)."""
    items = []
    try:
        for name in os.listdir(config.REPORTS_DIR):
            if name.lower().endswith(".xlsx"):
                full = os.path.join(config.REPORTS_DIR, name)
                items.append({"name": name, "size_kb": round(os.path.getsize(full) / 1024),
                              "mtime": os.path.getmtime(full)})
    except Exception:
        pass
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"reports": items}


@app.get("/api/reports/download")
def api_reports_download(name: str):
    """Tải 1 file báo cáo. Chặn path traversal: chỉ nhận tên file .xlsx trong REPORTS_DIR."""
    safe = os.path.basename(name)
    if not safe.lower().endswith(".xlsx"):
        return JSONResponse({"error": "tên file không hợp lệ"}, status_code=400)
    full = os.path.join(config.REPORTS_DIR, safe)
    if not os.path.isfile(full):
        return JSONResponse({"error": "không tìm thấy file"}, status_code=404)
    return FileResponse(full, filename=safe,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------------- Face ID / Nhân sự / Chấm công
@app.get("/api/faceid/status")
def api_faceid_status():
    return state.face.status()


@app.get("/api/workers")
def api_workers_list():
    """Công nhân có khuôn mặt READY trên ERP (đăng ký / xoá làm ở ERP)."""
    rows = state.gallery.list_workers()
    for r in rows:
        link = state.links.link_of_user(r["user_id"])
        r["vest_code"] = link["vest_code"] if link else None
    return {"workers": rows, "count": len(rows), "source": "erp",
            "loaded_at": state.gallery.loaded_at}


@app.post("/api/workers/capture-camera")
def api_workers_capture_camera(body: dict):
    """Chụp nhanh 1 frame thô từ camera (base64) — dùng cho màn hình vạch cổng."""
    cam_idx = int(body.get("cam_index", 0))
    if not state.engine:
        return JSONResponse({"ok": False, "error": "Engine chưa chạy."}, status_code=400)
    raw = state.engine.latest_raw(cam_idx)
    if raw is None:
        return JSONResponse({"ok": False, "error": f"Không có frame từ camera {cam_idx}."},
                            status_code=400)
    ok, buf = cv2.imencode(".jpg", raw, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        return JSONResponse({"ok": False, "error": "Lỗi nén ảnh."}, status_code=500)
    b64 = base64.b64encode(buf.tobytes()).decode("utf-8")
    return {"ok": True, "image_b64": f"data:image/jpeg;base64,{b64}"}


@app.get("/api/attendance")
def api_attendance_list(day: Optional[str] = None):
    """Nhật ký qua cổng (vào / ra) của 1 ngày (mặc định hôm nay)."""
    target_day = day or datetime.now().strftime("%Y-%m-%d")
    try:
        datetime.strptime(target_day, "%Y-%m-%d")
    except ValueError:
        return JSONResponse({"ok": False, "error": "day phải dạng YYYY-MM-DD"}, status_code=400)
    rows = state.storage.gate_for_day(target_day)
    for r in rows:
        r["snapshot_url"] = attendance_url(r.get("snapshot_path"))
    ins = [r for r in rows if r["direction"] == "in"]
    return {"day": target_day, "events": rows, "entries": len(ins),
            "exits": len(rows) - len(ins), "active_links": state.links.count}
