"""
Engine — vòng lặp realtime của SteelSight v3.

Một thread duy nhất:
  1. Lấy frame MỚI NHẤT của mỗi camera (CaptureWorker tự reconnect).
  2. Gộp thành 1 BATCH -> 1 forward pass model dùng chung (TensorRT/ONNX/PyTorch).
  3. Mỗi camera: tracker gán ID -> gắn vi phạm -> dedup/throttle -> vẽ -> mã hoá JPEG.

Đầu ra cho web layer (đều thread-safe, không đụng asyncio):
  - frame(i)        -> (version, jpeg_bytes)  : MJPEG endpoint đọc theo nhịp riêng.
  - stats           -> dict per-cam (fps, người, vi phạm, online).
  - EventBus        -> sự kiện vi phạm / export log, WebSocket poll theo seq.
"""
import threading
import time
from collections import deque
from typing import Dict, List, Optional, Tuple

import cv2

from steelsight.core import config
from steelsight.vision import render
from steelsight.safety.alarm import alert as sound_alert
from steelsight.vision.capture import CaptureWorker
from steelsight.vision.detector import Detector
from steelsight.core.domain import Severity, Violation
from steelsight.safety.rules import CameraViolationState, associate_ppe, associate_violations
from steelsight.safety.monitor import CooldownBook, SafetyMonitor
from steelsight.vision.tracker import SimpleTracker


class EventBus:
    """Hàng đợi sự kiện có số thứ tự — client (WS) tự nhớ seq đã đọc tới đâu."""

    def __init__(self, maxlen: int = 400):
        self._events: deque = deque(maxlen=maxlen)
        self._seq = 0
        self._lock = threading.Lock()

    def push(self, kind: str, payload: dict):
        with self._lock:
            self._seq += 1
            self._events.append((self._seq, {"kind": kind, **payload}))

    @property
    def seq(self) -> int:
        return self._seq

    def since(self, last_seq: int) -> Tuple[int, List[dict]]:
        with self._lock:
            out = [e for s, e in self._events if s > last_seq]
            return self._seq, out


class Engine:
    def __init__(self, cameras: List[dict], detector: Detector, storage, bus: EventBus,
                 face=None, vest=None, speaker=None, gate_factory=None, on_violation=None):
        self.cameras = cameras
        self.detector = detector
        self.storage = storage
        self.bus = bus
        self.face = face          # FaceService (nhận diện khuôn mặt + chấm công) hoặc None
        self.vest = vest          # VestService (OCR số áo + gắn số áo theo ngày) hoặc None
        self.speaker = speaker    # tts.Speaker (đọc cảnh báo tiếng Việt) hoặc None
        # gate_factory(i, cam) -> gate.GateMonitor | None (camera vai trò "gate" có vạch cổng)
        self.gate_factory = gate_factory
        self.on_violation = on_violation   # callback(Violation) -> đẩy vào outbox ERP
        self._gates: Dict[int, object] = {}
        self._cooldowns = CooldownBook()   # cooldown 60s dùng chung mọi camera

        self._caps: Dict[int, CaptureWorker] = {}
        self._trackers: Dict[int, SimpleTracker] = {}
        self._states: Dict[int, CameraViolationState] = {}
        self._safety: Dict[int, SafetyMonitor] = {}
        self._last_version: Dict[int, int] = {}
        self._last_encode: Dict[int, float] = {}
        self._frames: Dict[int, Tuple[int, bytes]] = {}     # version, jpeg
        self._stats: Dict[int, dict] = {}
        self._fps_t0: Dict[int, float] = {}
        self._fps_n: Dict[int, int] = {}
        self._fps: Dict[int, float] = {}

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    def start(self):
        self._stop.clear()
        if self.face:
            self.face.reset()     # tracker mới -> ID bắt đầu lại từ 1
        if self.vest:
            self.vest.reset()
        for i, cam in enumerate(self.cameras):
            cap = CaptureWorker(cam.get("source", 0))
            cap.start()
            self._caps[i] = cap
            self._trackers[i] = SimpleTracker()
            self._states[i] = CameraViolationState(cam.get("name", f"Camera {i + 1}"))
            self._safety[i] = SafetyMonitor(cam.get("name", f"Camera {i + 1}"), i,
                                            self._cooldowns, self.speaker)
            self._last_version[i] = -1
            self._last_encode[i] = 0.0
            self._fps_t0[i] = time.perf_counter()
            self._fps_n[i] = 0
            self._fps[i] = 0.0
            self._stats[i] = {"online": False, "fps": 0.0, "persons": 0, "violations": 0}
            if self.gate_factory is not None:
                try:
                    g = self.gate_factory(i, cam)
                except Exception as e:
                    print(f"[Engine] cổng cam {i} lỗi cấu hình: {e}")
                    g = None
                if g is not None:
                    self._gates[i] = g
        self._thread = threading.Thread(target=self._loop, daemon=True, name="steelsight-engine")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
        for cap in self._caps.values():
            try:
                cap.stop()
            except Exception:
                pass
        self._caps.clear()

    # ------------------------------------------------------------------ web API
    def frame(self, cam_index: int) -> Tuple[int, Optional[bytes]]:
        ver_buf = self._frames.get(cam_index)
        return ver_buf if ver_buf else (-1, None)

    @property
    def stats(self) -> Dict[int, dict]:
        for i, cap in self._caps.items():
            st = self._stats.get(i)
            if st is not None:
                st["online"] = bool(cap.online)
        return self._stats

    def open_video(self, cam_index: int, path: str):
        """Thay nguồn 1 ô bằng file video (test nhận diện)."""
        if cam_index in self._caps:
            self._caps[cam_index].stop()
        cap = CaptureWorker(path)
        cap.start()
        self._caps[cam_index] = cap
        self._trackers[cam_index] = SimpleTracker()
        self._last_version[cam_index] = -1
        if self.face:
            self.face.reset(cam_index)
        if self.vest:
            self.vest.reset(cam_index)
        if cam_index in self._safety:
            self._safety[cam_index].reset()
        if cam_index in self._gates:
            self._gates[cam_index].reset()

    def latest_raw(self, cam_index: int):
        """Frame THÔ mới nhất của 1 camera (đăng ký khuôn mặt từ camera)."""
        cap = self._caps.get(cam_index)
        if cap is None:
            return None
        _, frame = cap.read_latest()
        return None if frame is None else frame.copy()

    # ------------------------------------------------------------------
    def _loop(self):
        target_dt = 1.0 / max(1, int(config.ENGINE_TARGET_FPS))
        while not self._stop.is_set():
            t0 = time.perf_counter()

            pending_idx: List[int] = []
            pending_frames = []
            for i, cap in list(self._caps.items()):
                ver, frame = cap.read_latest()
                if frame is None:
                    continue
                if cap.is_live and ver == self._last_version.get(i, -1):
                    continue  # chưa có frame mới
                self._last_version[i] = ver
                pending_idx.append(i)
                pending_frames.append(frame)

            if not pending_frames:
                time.sleep(0.01)
                continue

            bmax = max(1, min(int(config.BATCH_MAX), self.detector.max_batch))
            for s in range(0, len(pending_frames), bmax):
                idx_chunk = pending_idx[s:s + bmax]
                frame_chunk = pending_frames[s:s + bmax]
                # Nhận diện lỗi/treo (vd model nặng trên laptop yếu) KHÔNG được làm
                # treo cả engine: rơi về detections rỗng -> video THÔ vẫn hiển thị.
                try:
                    dets_list = self.detector.predict_batch(frame_chunk)
                except Exception as e:
                    print(f"[Engine] predict_batch lỗi -> stream frame thô: {e}")
                    dets_list = [[] for _ in frame_chunk]
                for k, i in enumerate(idx_chunk):
                    try:
                        self._process(i, frame_chunk[k], dets_list[k])
                    except Exception as e:
                        print(f"[Engine] process cam {i} lỗi: {e}")

            elapsed = time.perf_counter() - t0
            if elapsed < target_dt:
                time.sleep(target_dt - elapsed)

    def _process(self, i: int, frame, detections):
        person_cls = self.detector.person_cls_id
        person_bboxes = [d.bbox for d in detections if d.cls_id == person_cls]
        tracked = self._trackers[i].update(person_bboxes)  # [(bbox, id)]
        person_bbox_by_id = {pid: bbox for bbox, pid in tracked}

        person_violations = associate_violations(detections, tracked, self.detector.violation_type)
        ppe_by_pid = associate_ppe(detections, tracked)
        now = time.time()

        # Nhận diện khuôn mặt — CHỈ camera cổng (worker thread riêng, không chặn vòng YOLO).
        gate = self._gates.get(i)
        identities = {}
        if self.face is not None and tracked and gate is not None:
            try:
                identities = self.face.update(i, frame, tracked, now)
            except Exception as e:
                print(f"[Engine] face update cam {i} lỗi: {e}")
                identities = {}

        # Số áo (EasyOCR, thread riêng) + gắn số áo <-> nhân viên khi mặt đã xác nhận.
        vest_info = {}
        use_safety = self.vest is not None and self.vest.enabled
        if use_safety and tracked:
            try:
                vest_info = self.vest.update(i, self._states[i].location, frame, tracked,
                                             detections, identities, now)
            except Exception as e:
                print(f"[Engine] vest update cam {i} lỗi: {e}")
                vest_info = {}

        if use_safety:
            # Luật mới: 3s không mũ / 3s không áo, định danh mặt -> số áo, TTS, cooldown 60s.
            new_viols: List[Violation] = self._safety[i].process(
                tracked=tracked, ppe_by_pid=ppe_by_pid, person_violations=person_violations,
                identities=identities, vest_info=vest_info, frame_bgr=frame,
                evidence_saver=self.storage.save_evidence, now=now)
        else:
            new_viols = self._states[i].process(
                person_violations=person_violations,
                active_pids=[pid for _, pid in tracked],
                frame_bgr=frame,
                person_bbox_by_id=person_bbox_by_id,
                evidence_saver=self.storage.save_evidence,
                now_wall=now,
            )
            for v in new_viols:
                ident = identities.get(v.person_id) or {}
                if ident.get("worker_id"):
                    v.worker_id = ident["worker_id"]
                    v.worker_name = ident.get("name")

        # Cổng: qua vạch -> check-in + liên kết áo / check-out + huỷ liên kết.
        if gate is not None:
            try:
                gate.process(tracked, identities, vest_info, frame, now, ppe_by_pid=ppe_by_pid)
            except Exception as e:
                print(f"[Engine] cổng cam {i} lỗi: {e}")

        # FPS đo theo nhịp xử lý thực
        self._fps_n[i] += 1
        if self._fps_n[i] >= 10:
            dt = time.perf_counter() - self._fps_t0[i]
            self._fps[i] = self._fps_n[i] / dt if dt > 0 else 0.0
            self._fps_n[i] = 0
            self._fps_t0[i] = time.perf_counter()

        fh, fw = frame.shape[:2]
        cam_code = self.cameras[i].get("code") or self.cameras[i].get("id") or ""
        for v in new_viols:
            v.camera_code, v.frame_size = cam_code, (fw, fh)
            self.storage.insert(v)
            if self.on_violation is not None:
                try:
                    self.on_violation(v)
                except Exception as e:
                    print(f"[Engine] đẩy vi phạm sang ERP lỗi: {e}")
            sound_alert(critical=(v.severity == Severity.CRITICAL))
            self.bus.push("violation", v.to_event())

        st = self._stats[i]
        st["fps"] = round(self._fps.get(i, 0.0), 1)
        st["persons"] = len(tracked)
        st["violations"] = len(person_violations)

        # Mã hoá JPEG cho stream (cap FPS; vi phạm mới thì đẩy ngay)
        min_interval = 1.0 / max(1, int(config.STREAM_FPS_CAP))
        now = time.perf_counter()
        if now - self._last_encode.get(i, 0.0) >= min_interval or new_viols:
            self._last_encode[i] = now
            drawn = render.draw_frame(frame, detections, tracked, person_violations, self.detector,
                                      identities, vest_info)
            h, w = drawn.shape[:2]
            tw = int(config.STREAM_WIDTH)
            if w > tw:
                drawn = cv2.resize(drawn, (tw, max(1, int(h * tw / w))),
                                   interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", drawn,
                                   [cv2.IMWRITE_JPEG_QUALITY, int(config.STREAM_JPEG_QUALITY)])
            if ok:
                ver = self._frames.get(i, (0, None))[0] + 1
                self._frames[i] = (ver, buf.tobytes())
