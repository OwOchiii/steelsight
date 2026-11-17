"""Toàn bộ trạng thái runtime của app và các thao tác đổi model / camera / bản quyền."""
import os
import threading
import time
from typing import Optional

from steelsight.core import config
from steelsight.core import db as dbmod
from steelsight.licensing import keygen as license_keygen
from steelsight.licensing import offline as license_offline
from steelsight.vision import optimizer
from steelsight.vision.detector import Detector
from steelsight.engine import Engine, EventBus
from steelsight.erp.mapping import BurstCounter, violation_rows
from steelsight.people.faceid import FaceService
from steelsight.gate.board import GateBoard
from steelsight.gate.monitor import GateLine, GateMonitor, RepeatBook
from steelsight.gate.scanner import ScannerMonitor
from steelsight.people.identity import ErpGallery, LinkBook
from steelsight.licensing.online import LicenseClient
from steelsight.records.maintenance import Maintenance
from steelsight.records.notify import Notifier
from steelsight.erp.outbox import Outbox, SyncGate
from steelsight.records.report import DailyReport
from steelsight.records.reporter import Reporter
from steelsight.records.storage import Storage
from steelsight.erp.sync import ErpReference, ErpSync
from steelsight.safety.tts import Speaker
from steelsight.people.vest import VestService
from steelsight.web.auth import AuthStore


class AppState:
    """Toàn bộ trạng thái runtime + thao tác đổi model/camera (khoá bằng lock)."""

    def __init__(self):
        self.bus = EventBus()
        self.storage = Storage()
        # Danh tính + đồng bộ ERP (Supabase): gallery khuôn mặt, liên kết áo, outbox.
        self.gallery = ErpGallery()
        self.links = LinkBook()
        self._gate_repeats = RepeatBook()   # sổ qua cổng dùng chung mọi camera cổng
        self.outbox = Outbox()
        self.erp_out = SyncGate(self.outbox)     # chỉ ghi khi bật đồng bộ ERP
        self.reference = ErpReference()
        self.gate_board = GateBoard()            # màn hình cổng: đọc check_in hôm nay
        self.face = FaceService(self.gallery, self.bus)
        self.speaker = Speaker()                 # TTS tiếng Việt trên loa máy chủ
        self.vest = VestService(self.links, self.bus)   # OCR số áo + tra liên kết áo
        self.vest.name_of = self.gallery.name_of        # nhãn theo áo cũng hiện họ tên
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
            from steelsight.safety.monitor import reminder_texts, speech_text
            from steelsight.core.domain import ViolationType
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
        self.gate_board.close()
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
            self._gate_repeats = RepeatBook()   # mọi camera cổng dùng chung -> không check-in trùng
            self.engine = Engine(self.cameras, self.detector, self.storage, self.bus, face=self.face,
                                 vest=self.vest, speaker=self.speaker,
                                 gate_factory=self._make_gate, on_violation=self._to_erp)
            self.engine.start()
        self.bus.push("system", {"message": f"Engine chạy: {self.detector.backend_label}"})

    # -- ERP: cổng + vi phạm ------------------------------------------------
    def _make_gate(self, i: int, cam: dict):
        """"gate" có vạch cổng hợp lệ -> GateMonitor; "scanner" -> ScannerMonitor; còn lại None."""
        role = str(cam.get("role") or "zone").lower()
        if role == "scanner":
            s = ScannerMonitor(i, cam.get("name", f"Camera {i + 1}"), cam.get("code") or "",
                               self.links, self.storage.last_gate_event, outbox=self.erp_out,
                               bus=self.bus, local_log=self.storage.log_gate,
                               repeats=self._gate_repeats)
            s.code_of = self.gallery.code_of
            s.name_of = self.gallery.name_of
            return s
        if role != "gate":
            return None
        line = GateLine.from_config(cam.get("gate_line"))
        if line is None:
            self.bus.push("alert", {"level": "warning", "category": "gate",
                                    "message": f"Camera cổng '{cam.get('name')}' chưa vẽ vạch cổng "
                                               f"— chưa ghi vào/ra."})
            return None
        g = GateMonitor(i, cam.get("name", f"Camera {i + 1}"), cam.get("code") or "", line,
                        self.links, outbox=self.erp_out, bus=self.bus,
                        local_log=self.storage.log_gate, repeats=self._gate_repeats)
        g.code_of = self.gallery.code_of
        return g

    def _to_erp(self, v):
        """Vi phạm cục bộ -> dòng ERP trong outbox + đếm cảnh báo dồn dập (popup, báo HSE)."""
        link = v.link or {}
        user_id = None
        if v.identity_source == "face" and v.worker_id and not link:
            user_id = int(v.worker_id)
        rows = violation_rows(
            local_id=v.id, local_type=v.violation_type.value, ts=v.timestamp,
            confidence=v.confidence, bbox=v.bbox, frame_size=v.frame_size,
            camera_code=v.camera_code or "", local_snapshot=v.evidence_path, user_id=user_id,
            link_id=link.get("link_id"), link_event_id=link.get("link_event_id"))
        for eid, payload in rows:                  # SyncGate bỏ qua khi tắt đồng bộ ERP
            self.erp_out.put("violation", payload, lane="db", event_id=eid)
        self.burst.window = float(config.BURST_WINDOW_SECONDS)
        self.burst.limit = int(config.BURST_VIOLATION_LIMIT)
        alert = self.burst.add(v.camera_code or "", time.time(), count=len(rows))
        if alert:
            from steelsight.erp.mapping import aware
            self.erp_out.put("alert", {**alert, "detectedAt": aware(v.timestamp).isoformat()},
                             lane="api")
            self._push_burst_popup(alert, v.location or v.camera_code or "?")

    def _push_burst_popup(self, alert: dict, camera: str):
        """Popup trên dashboard (Notifier cũng gửi Telegram nếu bật) — chạy cả khi ERP chưa bật."""
        count, minutes = alert["violationCount"], max(1, round(alert["windowSeconds"] / 60))
        if config.ERP_SYNC_ENABLED and config.erp_api_ready():
            hse = "Đang báo cho nhân viên HSE qua ERP."
        else:
            hse = "CHƯA báo được cho HSE: ERP chưa bật hoặc thiếu API key."
        self.bus.push("alert", {"level": "critical", "category": "burst", "camera": camera,
                                "message": f"Camera {camera}: {count} vi phạm trong {minutes} phút. {hse}"})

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
