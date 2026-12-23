"""Toàn bộ trạng thái runtime của app và các thao tác đổi model / camera."""
import os
import threading
import time
from typing import Optional

from steelsight.core import config
from steelsight.core import db as dbmod
from steelsight.vision import optimizer
from steelsight.vision.detector import Detector
from steelsight.engine import Engine, EventBus
from steelsight.erp.mapping import violation_rows
from steelsight.people.faceid import FaceService
from steelsight.gate.board import GateBoard
from steelsight.gate.monitor import GateLine, GateMonitor, RepeatBook, checkin_speech, checkout_speech, visit_in_speech, visit_out_speech
from steelsight.gate.scanner import ScannerMonitor
from steelsight.people.identity import ErpGallery, GalleryCache
from steelsight.records.maintenance import Maintenance
from steelsight.erp.outbox import Outbox, SyncGate
from steelsight.records.report import DailyReport
from steelsight.records.reporter import Reporter
from steelsight.records.storage import Storage
from steelsight.erp.sync import ErpReference, ErpSync
from steelsight.safety.tts import Speaker
from steelsight.web.auth import AuthStore


class AppState:
    """Toàn bộ trạng thái runtime + thao tác đổi model/camera (khoá bằng lock)."""

    def __init__(self):
        """Tạo mọi bộ phận MỘT lần và nối chúng với nhau; startup() mới cho chạy."""
        self.bus = EventBus()  # sự kiện gửi ra màn hình
        self.storage = Storage()  # SQLite + ảnh bằng chứng
        # Danh tính + đồng bộ ERP (Supabase): gallery khuôn mặt, outbox.
        self.gallery = ErpGallery()  # khuôn mặt đã đăng ký (RAM)
        self.gallery_cache = GalleryCache()  # bản sao khuôn mặt trên đĩa
        self._load_cached_gallery()          # mất mạng lúc mở app vẫn nhận diện được
        self._gate_repeats = RepeatBook()   # sổ qua cổng dùng chung mọi camera cổng
        self.outbox = Outbox()  # hàng đợi chờ gửi ERP
        self.erp_out = SyncGate(self.outbox)     # chỉ ghi khi bật đồng bộ ERP
        self.reference = ErpReference()  # camera, ca làm, nghỉ phép lấy từ ERP
        self.gate_board = GateBoard()            # màn hình cổng: đọc check_in hôm nay
        self.face = FaceService(self.gallery, self.bus)  # nhận diện khuôn mặt
        self.speaker = Speaker()                 # TTS tiếng Việt trên loa máy chủ
        self.erp = ErpSync(self.outbox, self.reference, on_gallery=self._gallery_from_erp,
                           embedder=self.face.embed_photo, bus=self.bus)
        self.auth = AuthStore()  # tài khoản đăng nhập của app
        self.reporter = Reporter(self.bus)
        self.maintenance = Maintenance(self.bus, self.storage)
        self.daily_report = DailyReport(self.storage, self.bus)
        self.cameras = config.load_cameras()  # [dict] từ data/cameras.json
        self._erp_skipped: set = set()      # mã camera đã báo "không gửi ERP" (báo 1 lần / mã)
        self.detector: Optional[Detector] = None  # YOLO, tạo ở startup()
        self.engine: Optional[Engine] = None  # tạo khi YOLO nạp xong (_start_engine)
        self.exporting = False  # True khi đang xuất model
        self._lock = threading.Lock()

    # -- vòng đời -------------------------------------------------------
    def startup(self):
        """Chạy khi mở app: nạp YOLO (xong thì _start_engine), bật các thread nền."""
        try:
            self.auth.backup()   # sao lưu users.db mỗi lần mở
        except Exception:
            pass
        self.detector = Detector(async_load=True, on_ready=lambda d: self._start_engine())
        self.face.start()       # nhận diện khuôn mặt + chấm công
        self.speaker.start()    # đọc cảnh báo bằng giọng nói
        self.erp.start()        # đồng bộ Supabase (chỉ hoạt động khi bật + có .env)
        # Sinh sẵn mp3 câu nhắc + câu cảnh báo của từng camera -> lúc cảnh báo thật phát ngay.
        try:
            from steelsight.safety.monitor import reminder_texts, speech_text
            from steelsight.core.domain import ViolationType
            kinds = (ViolationType.MISSING_HELMET, ViolationType.MISSING_VEST, ViolationType.MISSING_BOTH)
            self.speaker.prewarm(reminder_texts() +
                                 [speech_text(k, self.place_of(c) or c.get("name", f"Camera {i + 1}"))
                                  for i, c in enumerate(self.cameras) for k in kinds])
        except Exception:
            pass
        self._prewarm_gate_speech()          # gallery từ bản sao offline đã nạp ở trên
        self.reporter.start()   # chỉ chạy nếu REPORT_ENABLED + đủ cấu hình
        self.maintenance.start()  # tự dọn ảnh cũ + giám sát ổ đĩa
        self.daily_report.start() # xuất báo cáo Excel hằng ngày

    def shutdown(self):
        self._stop_engine()
        self.face.stop()
        self.erp.stop()
        self.gate_board.close()
        self.speaker.stop()
        for c in (self.reporter, self.maintenance, self.daily_report):
            try:
                c.stop()
            except Exception:
                pass
        self.storage.close()
        self.auth.close()
        dbmod.dispose()

    def restart_reporter(self):
        try:
            self.reporter.stop()
        except Exception:
            pass
        self.reporter = Reporter(self.bus)
        self.reporter.start()

    def _start_engine(self):
        """Tạo Engine mới và chạy. Gọi khi YOLO nạp xong hoặc khi đổi camera."""
        with self._lock:
            self._stop_engine_locked()
            self._gate_repeats = RepeatBook()   # mọi camera cổng dùng chung -> không check-in trùng
            self.engine = Engine(self.cameras, self.detector, self.storage, self.bus, face=self.face,
                                 speaker=self.speaker,
                                 gate_factory=self._make_gate, on_violation=self._to_erp,
                                 place_of=self.place_of)
            self.engine.start()
        self.bus.push("system", {"message": f"Engine chạy: {self.detector.backend_label}"})

    # -- ERP: cổng + vi phạm ------------------------------------------------
    # -- Gallery khuôn mặt: ERP khi có mạng, bản sao trên đĩa khi mất mạng --------
    def _load_cached_gallery(self):
        try:
            rows, at = self.gallery_cache.load(config.FACE_MODEL_PACK)
        except Exception as e:
            print(f"[FaceID] không đọc được bản sao gallery: {e}")
            return
        if rows:
            self.gallery.set_rows(rows, source="cache", loaded_at=at)
            print(f"[FaceID] gallery từ bản sao offline: {self.gallery.worker_count} người, "
                  f"{len(rows)} vector (đồng bộ lúc {time.strftime('%Y-%m-%d %H:%M', time.localtime(at))})")

    def _gallery_from_erp(self, rows):
        """Đồng bộ ERP thành công -> nạp RAM rồi ghi đè bản sao (ERP trả 0 dòng thì bản sao cũng rỗng)."""
        self.gallery.set_rows(rows, source="erp")
        self._prewarm_gate_speech()
        try:
            self.gallery_cache.save(rows, config.FACE_MODEL_PACK)
        except Exception as e:
            print(f"[FaceID] không ghi được bản sao gallery: {e}")

    def _prewarm_gate_speech(self):
        """Sinh sẵn câu chào / tạm biệt của từng công nhân -> cổng đọc ngay, cả khi mất mạng sau đó."""
        if not config.TTS_ENABLED:
            return
        from steelsight.core.domain import ViolationType
        from steelsight.safety.monitor import speech_text
        kinds = (ViolationType.MISSING_HELMET, ViolationType.MISSING_VEST, ViolationType.MISSING_BOTH)
        zones = {self.place_of(c) or c.get("name", f"Camera {i + 1}") for i, c in enumerate(self.cameras)
                 if str(c.get("role") or "zone").lower() not in ("gate", "scanner")}
        texts = []
        for w in self.gallery.list_workers():
            name = w["name"]
            # Lời chào kèm mọi kiểu nhắc PPE còn thiếu (vào thiếu mũ/áo vẫn đọc ngay, kể cả mất mạng).
            texts += [checkin_speech(name, m) for m in ((), ("helmet",), ("vest",), ("helmet", "vest"))]
            texts += [checkout_speech(name), visit_in_speech(name), visit_out_speech(name)]
            # Cảnh báo vi phạm có tên người được gợi ý, cho từng camera PPE.
            texts += [speech_text(k, z, name) for z in zones for k in kinds]
        if texts:
            self.speaker.prewarm(texts)

    def place_of(self, cam: dict) -> str:
        """Tên hiện trên thông báo: khu vực ERP của camera (theo Mã ERP), chưa có thì tên camera."""
        return self.reference.zone_of(cam.get("code")) or cam.get("name") or ""

    def _make_gate(self, i: int, cam: dict):
        """"gate" có vạch cổng hợp lệ -> GateMonitor; "scanner" -> ScannerMonitor; còn lại None.

        i = số thứ tự camera; cam = một mục trong cameras. Engine.start() gọi cho từng camera.

        None = camera khu vực (xét mũ / áo), hoặc camera "gate" chưa vẽ vạch.
        """
        role = str(cam.get("role") or "zone").lower()
        if role == "scanner":
            s = ScannerMonitor(i, cam.get("name", f"Camera {i + 1}"), cam.get("code") or "",
                               self.storage.last_gate_event, outbox=self.erp_out,
                               bus=self.bus, local_log=self.storage.log_gate,
                               repeats=self._gate_repeats)
            s.code_of = self.gallery.code_of
            s.name_of = self.gallery.name_of
            s.shifts_of = self.reference.shifts_of
            s.has_time_off = self.reference.has_time_off
            s.recheck_time_off = self.erp.refresh_time_off_now
            s.place = lambda cam=cam: self.place_of(cam)
            s.speaker = self.speaker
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
                        outbox=self.erp_out, bus=self.bus,
                        local_log=self.storage.log_gate, repeats=self._gate_repeats)
        g.code_of = self.gallery.code_of
        g.name_of = self.gallery.name_of
        g.place = lambda cam=cam: self.place_of(cam)
        g.speaker = self.speaker
        return g

    def _to_erp(self, v):
        """Vi phạm cục bộ -> MỘT dòng ERP trong outbox (BR-45). Người do khuôn mặt nhận ra chỉ là GỢI Ý
        kèm độ giống (BR-47); ERP báo HSE trực ca cho từng vi phạm (BR-54), không cảnh báo dồn dập.

        v = Violation vừa lưu. Engine gọi qua on_violation.
        """
        sync_code = self._erp_camera_code(v.camera_code or "")
        if sync_code is None:
            return
        suggested = None
        if v.identity_source == "face" and v.worker_id:
            try:
                suggested = int(v.worker_id)
            except (TypeError, ValueError):
                suggested = None
        rows = violation_rows(
            local_id=v.id, local_type=v.violation_type.value, ts=v.timestamp,
            confidence=v.confidence, bbox=v.bbox, frame_size=v.frame_size,
            camera_code=sync_code, local_snapshot=v.evidence_path, suggested_user_id=suggested,
            suggestion_similarity=v.suggestion_similarity if suggested is not None else None)
        for eid, payload in rows:                  # SyncGate bỏ qua khi tắt đồng bộ ERP
            self.erp_out.put("violation", payload, lane="db", event_id=eid)

    def _erp_camera_code(self, code: str) -> Optional[str]:
        """
        Mã camera dùng để gửi vi phạm lên ERP, hoặc None = chỉ lưu cục bộ, không gửi.
        Không gửi khi camera chưa khai "Mã ERP" (mã tự sinh như CAM-537 ERP không có) hoặc khi đã
        nạp danh sách camera của ERP mà mã không có trong đó — ERP sẽ từ chối, chỉ làm đầy hàng lỗi.
        Mất mạng (chưa nạp được danh sách) thì vẫn gửi theo mã đã khai.
        """
        explicit = any(str(c.get("code") or "").strip() == code for c in self.cameras) if code else False
        reason = None
        if not explicit:
            reason = "chưa khai Mã ERP"
        elif self.reference.loaded_at and not self.reference.has_camera(code):
            reason = f"ERP không có camera '{code}'"
        if reason is None:
            return code
        if code not in self._erp_skipped:
            self._erp_skipped.add(code)
            self.bus.push("system", {"message": f"Camera {code or '?'}: {reason} — vi phạm chỉ lưu trên máy, "
                                                f"không gửi ERP. Khai Mã ERP trong phần Camera để gửi."})
        return None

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
    def zone_summary(self, stats: dict) -> list:
        """
        Số người / số người vi phạm đang thấy, gộp theo khu vực ERP của camera (camera.zone_id,
        ghép theo Mã ERP). Camera chưa gán khu vực vào nhóm "Chưa gán khu vực".
        Cộng dồn các camera: 2 camera nhìn chồng lên nhau thì 1 người bị đếm 2 lần.
        """
        eng = self.engine
        cams = eng.cameras if eng is not None else self.cameras
        ref = self.reference.cameras
        zones: dict = {}
        for i, cam in enumerate(cams):
            st = stats.get(i) or {}
            hit = ref.get(str(cam.get("code") or "").strip())
            name = (hit or {}).get("zone_name") or "Chưa gán khu vực"
            z = zones.setdefault(name, {"zone": name, "linked": hit is not None, "cameras": 0,
                                        "online": 0, "persons": 0, "violators": 0})
            z["cameras"] += 1
            if st.get("online"):
                z["online"] += 1
                z["persons"] += int(st.get("persons") or 0)
                z["violators"] += int(st.get("violations") or 0)
        return sorted(zones.values(), key=lambda z: (not z["linked"], z["zone"]))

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
            "on_site": self._on_site(),
            "report": {**config.report_status(),
                       "sent": self.reporter.sent_count,
                       "error": self.reporter.last_error},
            "disk": config.disk_status(),
            "daily_report": {"enabled": bool(config.DAILY_REPORT_ENABLED),
                             "save_to_custom": bool(config.REPORT_SAVE_TO_CUSTOM_DIR),
                             "custom_dir": config.REPORT_CUSTOM_DIR or "",
                             "last_file": os.path.basename(self.daily_report.last_file)
                             if self.daily_report.last_file else "",
                             "error": self.daily_report.last_error},
            "face_id": self.face.status(),
            "erp": self.erp.status(),
            "tts": self.speaker.status(),
            "database": dbmod.status(),
        }

    def _on_site(self) -> int:
        try:
            return self.storage.on_site_now()
        except Exception:
            return 0

    def user_role(self, username) -> str:
        return self.auth.role_of(username) if username else ""


state = AppState()
