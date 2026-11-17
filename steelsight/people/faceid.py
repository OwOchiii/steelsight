"""
Face ID — nhận diện khuôn mặt công nhân bằng InsightFace (SCRFD + ArcFace) ở CAMERA CỔNG.

Luồng xử lý (không chặn engine YOLO):
  Engine (mỗi frame, camera gate) ── FaceService.update() ──> với mỗi người đang track: cắt
      VÙNG ĐẦU, đẩy vào hàng đợi (tối đa 1 job chờ / track, thử lại theo FACE_RECHECK_SECONDS).
  Face worker thread ── SCRFD tìm mặt lớn nhất -> ArcFace embedding 512-d -> so cosine với
      gallery của ERP (identity.ErpGallery, face_embedding READY) -> bỏ phiếu theo track.
  Track có >= FACE_CONFIRM_HITS phiếu cho cùng 1 người -> XÁC NHẬN danh tính.
  Check-in / check-out do steelsight/gate/monitor.py quyết định khi người đó QUA VẠCH cổng.

Đăng ký khuôn mặt thuộc ERP: ERP tạo face_embedding PENDING, sync.ErpSync tải ảnh và gọi
FaceService.embed_photo() rồi ghi READY / FAILED.

Model buffalo_l tự tải về models/insightface/models/buffalo_l lần đầu (cần internet 1 lần).
"""
import os
import queue
import threading
import time
import unicodedata
from collections import Counter
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from steelsight.core import config

BBox = Tuple[int, int, int, int]


def ascii_fold(text) -> str:
    """Bỏ dấu tiếng Việt để vẽ bằng cv2.putText (font Hershey không có dấu)."""
    s = str(text or "").replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def _preload_cuda_libs() -> None:
    """
    CUDA provider của onnxruntime-gpu cần cuBLAS/cuDNN (vd cublasLt64_12.dll), mà bản duy nhất
    trên máy nằm trong torch\\lib. Nạp torch TRƯỚC khi tạo session để các DLL đó được tìm thấy.
    Không làm vậy thì face chỉ lên GPU khi thread detector/OCR tình cờ import torch trước —
    thua cuộc đua là lặng lẽ chạy CPU.
    """
    try:
        import torch  # noqa: F401 — import đã đủ, torch tự thêm torch\lib vào đường tìm DLL
    except Exception:
        pass


def _ort_providers() -> Tuple[List[str], int]:
    """Chọn execution provider cho onnxruntime: CUDA > DirectML > CPU (ctx_id -1 = CPU)."""
    try:
        import onnxruntime as ort
        available = ort.get_available_providers()
    except Exception:
        return ["CPUExecutionProvider"], -1
    if "CUDAExecutionProvider" in available:
        _preload_cuda_libs()
        return ["CUDAExecutionProvider", "CPUExecutionProvider"], 0
    if "DmlExecutionProvider" in available:
        return ["DmlExecutionProvider", "CPUExecutionProvider"], 0
    return ["CPUExecutionProvider"], -1


def head_crop(frame: np.ndarray, bbox: BBox) -> Tuple[Optional[np.ndarray], int, int]:
    """Cắt NỬA TRÊN của box người (đầu + vai) có lề -> (crop, offset_x, offset_y)."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    bw, bh = x2 - x1, y2 - y1
    if bw < 8 or bh < 8:
        return None, 0, 0
    cx1 = max(0, int(x1 - 0.10 * bw))
    cx2 = min(w, int(x2 + 0.10 * bw))
    cy1 = max(0, int(y1 - 0.08 * bh))
    cy2 = min(h, int(y1 + 0.55 * bh))
    if cx2 - cx1 < 8 or cy2 - cy1 < 8:
        return None, 0, 0
    return frame[cy1:cy2, cx1:cx2].copy(), cx1, cy1


# ---------------------------------------------------------------------------
class FaceRecognizer:
    """Bao bọc model InsightFace (chỉ module detection + recognition)."""

    def __init__(self):
        self._det = None
        self._rec = None
        self._infer_lock = threading.Lock()   # tuần tự hoá suy luận (worker + đăng ký)
        self._load_lock = threading.Lock()
        self._done = threading.Event()        # đã thử nạp xong (thành công hoặc lỗi)
        self._loading = False
        self.status = "idle"                  # idle | loading | ready | error
        self.error = ""
        self.providers: List[str] = []

    @property
    def ready(self) -> bool:
        return self._det is not None and self._rec is not None

    def load_async(self):
        if self.ready or self._loading:
            return
        self._loading = True
        self._done.clear()
        threading.Thread(target=self._load, daemon=True, name="faceid-load").start()

    def ensure_ready(self, timeout: float = 180.0) -> bool:
        """Nạp model (nếu chưa) và chờ tối đa timeout giây — dùng cho API đăng ký."""
        if self.ready:
            return True
        self.load_async()
        self._done.wait(timeout)
        return self.ready

    def _load(self):
        with self._load_lock:
            try:
                if self.ready:
                    return
                self.status, self.error = "loading", ""
                try:
                    from insightface.app import FaceAnalysis
                except Exception as e:
                    self.status = "error"
                    self.error = f"Chưa cài insightface ({e}). Chạy: pip install insightface"
                    print(f"[FaceID] {self.error}")
                    return
                providers, ctx_id = _ort_providers()
                root = config.FACE_MODELS_ROOT
                os.makedirs(root, exist_ok=True)
                try:
                    app = FaceAnalysis(name=config.FACE_MODEL_PACK, root=root, providers=providers,
                                       allowed_modules=["detection", "recognition"])
                    size = int(config.FACE_DET_SIZE)
                    app.prepare(ctx_id=ctx_id, det_thresh=float(config.FACE_DET_THRESHOLD),
                                det_size=(size, size))
                    det = app.det_model
                    rec = app.models.get("recognition")
                    if det is None or rec is None:
                        raise RuntimeError("model pack thiếu detection/recognition")
                except Exception as e:
                    self.status = "error"
                    self.error = (f"Không nạp được InsightFace '{config.FACE_MODEL_PACK}': {e} "
                                  f"(lần đầu cần internet để tải model về {root})")
                    print(f"[FaceID] {self.error}")
                    return
                try:
                    self.providers = list(rec.session.get_providers())
                except Exception:
                    self.providers = providers
                if providers[0] != "CPUExecutionProvider" and self.providers[:1] == ["CPUExecutionProvider"]:
                    print(f"[FaceID] CẢNH BÁO: muốn chạy {providers[0]} nhưng onnxruntime rơi về CPU "
                          f"(thiếu DLL CUDA/cuDNN?) — nhận diện mặt sẽ chậm và tốn CPU.")
                self._det, self._rec = det, rec
                # Warmup: khởi tạo session/cấp phát GPU trước khi có người thật.
                try:
                    self.largest_face(np.zeros((size, size, 3), np.uint8), size, 1)
                except Exception:
                    pass
                self.status = "ready"
                print(f"[FaceID] InsightFace {config.FACE_MODEL_PACK} sẵn sàng · {self.providers}")
            finally:
                self._loading = False
                self._done.set()

    @property
    def device_label(self) -> str:
        if not self.providers:
            return ""
        p = self.providers[0]
        return {"CUDAExecutionProvider": "GPU (CUDA)", "DmlExecutionProvider": "GPU (DirectML)",
                "CPUExecutionProvider": "CPU"}.get(p, p)

    def largest_face(self, img: np.ndarray, det_size: int, min_px: int):
        """
        Tìm mặt LỚN NHẤT trong ảnh (>= min_px) và tính embedding cho riêng mặt đó.
        Trả insightface Face (bbox, kps, det_score, normed_embedding) hoặc None.
        """
        if not self.ready or img is None or img.size == 0:
            return None
        from insightface.app.common import Face
        with self._infer_lock:
            self._det.det_thresh = float(config.FACE_DET_THRESHOLD)
            bboxes, kpss = self._det.detect(img, input_size=(int(det_size), int(det_size)),
                                            max_num=0, metric="default")
            if bboxes is None or bboxes.shape[0] == 0 or kpss is None:
                return None
            sizes = np.minimum(bboxes[:, 2] - bboxes[:, 0], bboxes[:, 3] - bboxes[:, 1])
            k = int(np.argmax(sizes))
            if float(sizes[k]) < float(min_px):
                return None
            face = Face(bbox=bboxes[k, :4], kps=kpss[k], det_score=float(bboxes[k, 4]))
            self._rec.get(img, face)
            return face


# ---------------------------------------------------------------------------
def _new_track_state() -> dict:
    return {"last_try": 0.0, "pending": False, "last_seen": 0.0, "votes": Counter(),
            "worker_id": None, "name": None, "score": 0.0, "unknown": False,
            "face_bbox": None, "face_ts": 0.0}


class FaceService:
    """Danh tính theo track. Một instance dùng chung cho mọi camera cổng."""

    def __init__(self, store, bus):
        self.store = store
        self.bus = bus
        self.recognizer = FaceRecognizer()
        self._q: "queue.Queue" = queue.Queue(maxsize=16)
        self._tracks: Dict[Tuple[int, int], dict] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ vòng đời
    @property
    def enabled(self) -> bool:
        return bool(config.FACE_ID_ENABLED)

    def start(self):
        if self.enabled:
            self.recognizer.load_async()
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="faceid-worker")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def reset(self, cam: Optional[int] = None):
        """Engine khởi động lại / đổi nguồn cam -> ID track bắt đầu lại từ 1 -> xoá state cũ."""
        with self._lock:
            if cam is None:
                self._tracks.clear()
            else:
                for k in [k for k in self._tracks if k[0] == cam]:
                    self._tracks.pop(k, None)

    def status(self) -> dict:
        return {"enabled": self.enabled, "status": self.recognizer.status,
                "error": self.recognizer.error, "device": self.recognizer.device_label,
                "model": config.FACE_MODEL_PACK, "workers": self.store.worker_count}

    # ------------------------------------------------------------------ gọi từ engine
    def update(self, cam: int, frame: np.ndarray, tracked: List[Tuple[BBox, int]],
               now: float) -> Dict[int, dict]:
        """Gọi mỗi frame cho 1 camera. Trả {track_id: {worker_id, name, score, unknown, face_bbox}}."""
        if not self.enabled:
            return {}
        if not self.recognizer.ready:
            if self.recognizer.status == "idle":
                self.recognizer.load_async()
            return {}
        if self.store.worker_count == 0:
            return {}

        interval = max(0.1, float(config.FACE_RECHECK_SECONDS))
        out: Dict[int, dict] = {}
        with self._lock:
            for bbox, pid in tracked:
                key = (cam, pid)
                st = self._tracks.get(key)
                if st is None:
                    st = self._tracks[key] = _new_track_state()
                st["last_seen"] = now
                # Đã xác nhận -> chỉ kiểm tra lại thưa hơn (phòng tracker đổi người cùng ID).
                wait = interval * (5.0 if st["worker_id"] else 1.0)
                if not st["pending"] and now - st["last_try"] >= wait:
                    crop, ox, oy = head_crop(frame, bbox)
                    if crop is not None:
                        try:
                            self._q.put_nowait((key, crop, ox, oy))
                            st["pending"] = True
                            st["last_try"] = now
                        except queue.Full:
                            pass
                fresh_face = st["face_bbox"] if now - st["face_ts"] < 1.0 else None
                out[pid] = {"worker_id": st["worker_id"], "name": st["name"],
                            "score": st["score"], "unknown": st["unknown"],
                            "face_bbox": fresh_face}
            # Dọn track không còn thấy > 30s.
            for k in [k for k, s in self._tracks.items() if now - s["last_seen"] > 30.0]:
                self._tracks.pop(k, None)

        return out

    # ------------------------------------------------------------------ worker thread
    def _worker(self):
        while not self._stop.is_set():
            try:
                key, crop, ox, oy = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            face, match = None, None
            try:
                face = self.recognizer.largest_face(crop, int(config.FACE_DET_SIZE),
                                                    int(config.FACE_MIN_PX))
                if face is not None:
                    match = self.store.match(face.normed_embedding)
            except Exception as e:
                print(f"[FaceID] nhận diện lỗi: {e}")
            thr = float(config.FACE_MATCH_THRESHOLD)
            need = max(1, int(config.FACE_CONFIRM_HITS))
            with self._lock:
                st = self._tracks.get(key)
                if st is None:
                    continue
                st["pending"] = False
                if face is None:
                    continue           # không thấy mặt (quay lưng/xa) -> giữ nguyên trạng thái
                x1, y1, x2, y2 = face.bbox
                st["face_bbox"] = (int(x1 + ox), int(y1 + oy), int(x2 + ox), int(y2 + oy))
                st["face_ts"] = time.time()
                if match and match[2] >= thr:
                    st["votes"][match[0]] += 1
                    leader, hits = st["votes"].most_common(1)[0]
                    if hits >= need:
                        if st["worker_id"] != leader:
                            st["name"] = self.store.name_of(leader) or leader
                        st["worker_id"] = leader
                        st["unknown"] = False
                    if match[0] == st["worker_id"]:
                        st["score"] = match[2]
                elif st["worker_id"] is None:
                    st["unknown"] = True   # thấy mặt rõ nhưng không có trong CSDL

    # ------------------------------------------------------------------ đăng ký (từ ERP)
    def embed_photo(self, img, user_id=None) -> Tuple[Optional[list], Optional[str]]:
        """Ảnh đăng ký -> (embedding 512-d đã chuẩn hoá, None) hoặc (None, lý do lỗi)."""
        if img is None or getattr(img, "size", 0) == 0:
            return None, "Ảnh rỗng hoặc không đọc được"
        if not self.recognizer.ensure_ready():
            return None, self.recognizer.error or "Model khuôn mặt chưa sẵn sàng"
        face = self.recognizer.largest_face(img, int(config.FACE_ENROLL_DET_SIZE), 40)
        if face is None:
            return None, "Không tìm thấy khuôn mặt đủ rõ (>= 40 px)"
        # Chặn đăng ký nhầm: mặt này đã là của công nhân khác.
        m = self.store.match(face.normed_embedding)
        if m and m[0] != str(user_id) and m[2] >= float(config.FACE_MATCH_THRESHOLD):
            return None, f"Khuôn mặt trùng với {m[1]} (độ giống {m[2]:.2f})"
        return [float(x) for x in face.normed_embedding], None


def attendance_url(path: Optional[str]) -> Optional[str]:
    """URL ảnh qua cổng (dưới ATTENDANCE_DIR) cho dashboard."""
    if not path or not os.path.isfile(path):
        return None
    try:
        rel = os.path.relpath(path, config.ATTENDANCE_DIR).replace(os.sep, "/")
    except ValueError:
        return None
    if rel.startswith(".."):
        return None
    return f"/attendance-img/{rel}"
