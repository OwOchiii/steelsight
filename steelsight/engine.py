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
from steelsight.core.domain import Severity, Violation, ViolationType
from steelsight.safety.rules import associate_ppe, associate_violations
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


class StreamEncoder:
    """Vẽ + mã hoá JPEG cho MỘT camera trên thread riêng, chỉ giữ việc MỚI NHẤT.

    Vòng nhận diện chỉ việc submit() rồi đi tiếp; cv2.resize / vẽ / imencode nhả GIL nên
    4 camera mã hoá song song thay vì xếp hàng sau nhau trong vòng chính.
    """

    def __init__(self, cam_index: int, detector, sink):
        self.cam_index = cam_index
        self.detector = detector
        self.sink = sink                  # sink(cam_index, jpeg_bytes)
        self._job = None
        self.age_ms = None                # tuổi frame (từ lúc capture đọc được) khi JPEG xong
        self._cv = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"stream-encode-{cam_index}")
        self._thread.start()

    def submit(self, *job):
        with self._cv:
            self._job = job               # đè việc cũ chưa làm -> không bao giờ tồn đọng
            self._cv.notify()

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify()
        self._thread.join(timeout=2.0)

    def _run(self):
        while True:
            with self._cv:
                while self._job is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                job, self._job = self._job, None
            try:
                frame, detections, tracked, person_violations, identities, vest_info, *rest = job
                read_at = rest[0] if rest else 0.0
                drawn = render.draw_frame(frame, detections, tracked, person_violations,
                                          self.detector, identities, vest_info,
                                          out_width=int(config.STREAM_WIDTH))
                ok, buf = cv2.imencode(".jpg", drawn,
                                       [cv2.IMWRITE_JPEG_QUALITY, int(config.STREAM_JPEG_QUALITY)])
                if ok:
                    self.sink(self.cam_index, buf.tobytes())
                    if read_at:
                        self.age_ms = round((time.monotonic() - read_at) * 1000)
            except Exception as e:
                print(f"[Engine] mã hoá stream cam {self.cam_index} lỗi: {e}")


def _scale_box(b, s: float):
    return (int(b[0] * s), int(b[1] * s), int(b[2] * s), int(b[3] * s))


class Engine:
    def __init__(self, cameras: List[dict], detector: Detector, storage, bus: EventBus,
                 face=None, speaker=None, gate_factory=None, on_violation=None, place_of=None):
        self.cameras = cameras
        self.detector = detector
        self.storage = storage
        self.bus = bus
        self.face = face          # FaceService (nhận diện khuôn mặt + chấm công) hoặc None
        self.speaker = speaker    # tts.Speaker (đọc cảnh báo tiếng Việt) hoặc None
        # gate_factory(i, cam) -> gate.GateMonitor | None (camera vai trò "gate" có vạch cổng)
        self.gate_factory = gate_factory
        self.on_violation = on_violation   # callback(Violation) -> đẩy vào outbox ERP
        # (cam, i) -> tên nơi hiện trên thông báo vi phạm / đọc ở loa; mặc định tên camera.
        self._place_of = place_of
        self._gates: Dict[int, object] = {}
        self._cooldowns = CooldownBook()   # cooldown 60s theo người được track trên từng camera (BR-44)

        self._caps: Dict[int, CaptureWorker] = {}
        self._trackers: Dict[int, SimpleTracker] = {}
        self._safety: Dict[int, SafetyMonitor] = {}
        self._last_version: Dict[int, int] = {}
        self._read_at: Dict[int, float] = {}     # lúc capture đọc được frame đang xử lý (đo trễ)
        self._last_encode: Dict[int, float] = {}
        self._frames: Dict[int, Tuple[int, bytes]] = {}     # version, jpeg
        self._encoders: Dict[int, StreamEncoder] = {}
        self._stats: Dict[int, dict] = {}
        self._fps_t0: Dict[int, float] = {}
        self._fps_n: Dict[int, int] = {}
        self._fps: Dict[int, float] = {}

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    def place_of(self, cam: dict, i: int) -> str:
        name = cam.get("name") or f"Camera {i + 1}"
        if self._place_of is None:
            return name
        try:
            return self._place_of(cam) or name
        except Exception:
            return name

    def start(self):
        self._stop.clear()
        if self.face:
            self.face.reset()     # tracker mới -> ID bắt đầu lại từ 1
        for i, cam in enumerate(self.cameras):
            cap = CaptureWorker(cam.get("source", 0), max_width=int(config.PROCESS_MAX_WIDTH))
            cap.start()
            self._caps[i] = cap
            self._encoders[i] = StreamEncoder(i, self.detector, self._store_jpeg)
            self._trackers[i] = SimpleTracker()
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
                    # Camera cổng / máy quét chỉ để chấm công: không xét mũ / áo (xem _process).
                    g.check_ppe = False
                    self._gates[i] = g
            # Camera cổng / máy quét không chạy SafetyMonitor (_process bỏ qua), nên im lặng ở đây.
            self._safety[i] = SafetyMonitor(lambda cam=cam, i=i: self.place_of(cam, i), i, self._cooldowns,
                                            self.speaker, quiet=i in self._gates)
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
        for enc in self._encoders.values():
            try:
                enc.stop()
            except Exception:
                pass
        self._encoders.clear()

    def _store_jpeg(self, cam_index: int, jpeg: bytes):
        ver = self._frames.get(cam_index, (0, None))[0] + 1
        self._frames[cam_index] = (ver, jpeg)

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
        cap = CaptureWorker(path, max_width=int(config.PROCESS_MAX_WIDTH))
        cap.start()
        self._caps[cam_index] = cap
        self._trackers[cam_index] = SimpleTracker()
        self._last_version[cam_index] = -1
        if self.face:
            self.face.reset(cam_index)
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
            pending_full = []
            for i, cap in list(self._caps.items()):
                ver, frame, full, scale = cap.read_latest_pair()
                if frame is None:
                    continue
                if cap.is_live and ver == self._last_version.get(i, -1):
                    continue  # chưa có frame mới
                self._last_version[i] = ver
                self._read_at[i] = getattr(cap, "read_at", 0.0)
                pending_idx.append(i)
                pending_frames.append(frame)
                pending_full.append((full, scale))

            if not pending_frames:
                time.sleep(0.01)
                continue

            bmax = max(1, min(int(config.BATCH_MAX), self.detector.max_batch))
            for s in range(0, len(pending_frames), bmax):
                idx_chunk = pending_idx[s:s + bmax]
                frame_chunk = pending_frames[s:s + bmax]
                full_chunk = pending_full[s:s + bmax]
                # Nhận diện lỗi/treo (vd model nặng trên laptop yếu) KHÔNG được làm
                # treo cả engine: rơi về detections rỗng -> video THÔ vẫn hiển thị.
                try:
                    dets_list = self.detector.predict_batch(frame_chunk)
                except Exception as e:
                    print(f"[Engine] predict_batch lỗi -> stream frame thô: {e}")
                    dets_list = [[] for _ in frame_chunk]
                for k, i in enumerate(idx_chunk):
                    try:
                        self._process(i, frame_chunk[k], dets_list[k], *full_chunk[k])
                    except Exception as e:
                        print(f"[Engine] process cam {i} lỗi: {e}")

            elapsed = time.perf_counter() - t0
            if elapsed < target_dt:
                time.sleep(target_dt - elapsed)

    def _process(self, i: int, frame, detections, full=None, scale: float = 1.0):
        """frame = frame đã thu nhỏ (toạ độ detections theo frame này). full/scale = frame gốc
        và tỉ lệ gốc/nhỏ — chỉ dùng để cắt mặt cho nét."""
        if full is None:
            full, scale = frame, 1.0
        person_cls = self.detector.person_cls_id
        gate = self._gates.get(i)
        if gate is not None:
            # Camera cổng / máy quét chỉ để chấm công bằng khuôn mặt: chỉ giữ box NGƯỜI của YOLO (để
            # theo dõi + cắt mặt). Không vẽ mũ / áo, không xét vi phạm, không báo vi phạm từ camera này.
            detections = [d for d in detections if d.cls_id == person_cls]
        person_bboxes = [d.bbox for d in detections if d.cls_id == person_cls]
        tracked = self._trackers[i].update(person_bboxes)  # [(bbox, id)]

        person_violations = associate_violations(detections, tracked, self.detector.violation_type)
        ppe_by_pid = associate_ppe(detections, tracked)
        now = time.time()

        # Nhận diện khuôn mặt (worker thread riêng, không chặn vòng YOLO): camera cổng để chấm công,
        # camera PPE để GỢI Ý người vi phạm cho HSE (BR-47) — không bao giờ là quyết định.
        identities = {}
        use_face = self.face is not None and tracked and (
            gate is not None or bool(config.FACE_ON_PPE_CAMERAS))
        if use_face:
            tracked_full = ([(_scale_box(b, scale), pid) for b, pid in tracked]
                            if scale != 1.0 else tracked)
            try:
                identities = self.face.update(i, full, tracked_full, now)
                if scale != 1.0:
                    inv = 1.0 / scale
                    for ident in identities.values():
                        if ident.get("face_bbox"):
                            ident["face_bbox"] = _scale_box(ident["face_bbox"], inv)
            except Exception as e:
                print(f"[Engine] face update cam {i} lỗi: {e}")
                identities = {}

        # Luật an toàn (BR-40 .. BR-45): nhắc 1,5s, 10s không mũ / 3s không áo, cooldown 60s.
        # Chỉ trên camera khu vực; camera cổng / máy quét không báo vi phạm.
        new_viols: List[Violation] = [] if gate is not None else self._safety[i].process(
            tracked=tracked, ppe_by_pid=ppe_by_pid, person_violations=person_violations,
            identities=identities, frame_bgr=frame,
            evidence_saver=self.storage.save_evidence, now=now)

        # Cổng: qua vạch -> check-in + liên kết áo / check-out + huỷ liên kết.
        if gate is not None:
            try:
                gate.process(tracked, identities, {}, frame, now, ppe_by_pid=ppe_by_pid)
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

        # Video: thêm "thiếu áo" theo luật có/không có box Vest (SafetyMonitor), không chỉ box NoVest.
        draw_viols = person_violations
        shown = self._safety[i].display if i in self._safety and gate is None else {}
        if shown:
            draw_viols = {pid: dict(v) for pid, v in person_violations.items()}
            for pid, types in shown.items():
                cur = draw_viols.setdefault(pid, {})
                for t in types:
                    cur.setdefault(t, 0.0)

        st = self._stats[i]
        st["fps"] = round(self._fps.get(i, 0.0), 1)
        cap = self._caps.get(i)
        st["read_fps"] = round(getattr(cap, "read_fps", 0.0) or 0.0, 1)
        enc = self._encoders.get(i)
        st["age_ms"] = getattr(enc, "age_ms", None)
        st["persons"] = len(tracked)
        st["violations"] = len(draw_viols)

        # Mã hoá JPEG cho stream (cap FPS; vi phạm mới thì đẩy ngay)
        min_interval = 1.0 / max(1, int(config.STREAM_FPS_CAP))
        now = time.perf_counter()
        if now - self._last_encode.get(i, 0.0) >= min_interval or new_viols:
            self._last_encode[i] = now
            enc = self._encoders.get(i)
            if enc is not None:
                enc.submit(frame, detections, tracked, draw_viols, identities, {},
                           self._read_at.get(i, 0.0))
