"""
Detector — MỘT model dùng chung cho mọi camera, suy luận theo BATCH.

Hỗ trợ 3 backend (đều nạp qua ultralytics YOLO/AutoBackend):
  .pt      PyTorch  — CUDA nếu có, FP16 trên GPU.
  .onnx    ONNX Runtime — CUDAExecutionProvider nếu cài onnxruntime-gpu, ngược lại CPU.
  .engine  TensorRT — BẮT BUỘC GPU NVIDIA; FP16/INT8 đã cố định lúc build engine.

File export (.onnx/.engine) có thể bị KHOÁ shape (batch/imgsz tĩnh) — detector tự đọc
metadata trong file để chạy đúng imgsz và giới hạn batch, tránh lỗi shape lúc runtime.
"""
import json
import os
import threading
from typing import Dict, List, Optional, Tuple

import numpy as np

from steelsight.core import config as settings
from steelsight.core.domain import Detection, ViolationType

# Tên class fallback nếu chưa đọc được metadata (đúng thứ tự DATASETVERSION4)
DEFAULT_NAMES = ["Helmet", "NoHelmet", "Vest", "NoVest", "Person"]

BOX_COLORS = {
    "helmet": (0, 200, 0),
    "vest": (0, 255, 200),
    "person": (255, 180, 0),
    "violation": (0, 0, 255),
    "other": (200, 200, 200),
}


def _norm(name: str) -> str:
    return name.lower().replace("-", "").replace("_", "").replace(" ", "")


def violation_for_name(name: str) -> Optional[ViolationType]:
    n = _norm(name)
    if "nohelmet" in n or "nonhelmet" in n:
        return ViolationType.MISSING_HELMET
    if "novest" in n:
        return ViolationType.MISSING_VEST
    return None


def backend_of(path: str) -> str:
    ext = os.path.splitext(str(path))[1].lower()
    return {".pt": "pt", ".onnx": "onnx", ".engine": "engine"}.get(ext, "pt")


_DEVICE_CACHE: Optional[str] = None
_DEVICE_LOCK = threading.Lock()


def cuda_available() -> bool:
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


def resolve_device() -> str:
    """Thiết bị torch theo settings.DEVICE (auto -> cuda:0 nếu có)."""
    global _DEVICE_CACHE
    if _DEVICE_CACHE is not None:
        return _DEVICE_CACHE
    with _DEVICE_LOCK:
        if _DEVICE_CACHE is not None:
            return _DEVICE_CACHE
        want = str(settings.DEVICE or "auto").lower()
        has_cuda = cuda_available()
        if want in ("auto", "") and has_cuda:
            device = "cuda:0"
        elif want.startswith("cuda"):
            device = want if has_cuda else "cpu"
        else:
            device = "cpu"
        _DEVICE_CACHE = device
        return device


# ---------------------------------------------------------------------------
# Đọc metadata từ file export (không cần nạp model)
# ---------------------------------------------------------------------------
def _engine_metadata(path: str) -> dict:
    """File .engine của ultralytics: 4 byte LE = độ dài JSON metadata, rồi JSON."""
    try:
        with open(path, "rb") as f:
            n = int.from_bytes(f.read(4), byteorder="little", signed=True)
            if 0 < n < 100_000:
                return json.loads(f.read(n).decode("utf-8"))
    except Exception:
        pass
    return {}


def _onnx_metadata(path: str) -> dict:
    """Đọc metadata_props + shape input từ file .onnx."""
    meta: dict = {}
    try:
        import onnx
        m = onnx.load(path, load_external_data=False)
        props = {p.key: p.value for p in m.metadata_props}
        for key in ("imgsz", "names", "batch", "args"):
            if key in props:
                try:
                    import ast
                    meta[key] = ast.literal_eval(props[key])
                except Exception:
                    meta[key] = props[key]
        if m.graph.input:
            dims = m.graph.input[0].type.tensor_type.shape.dim
            shape = [(d.dim_value if d.dim_value > 0 else -1) for d in dims]
            meta["input_shape"] = shape  # -1 = dynamic
    except Exception:
        pass
    return meta


_DML_PATCHED = False


def _patch_onnxruntime_dml():
    """
    Ép onnxruntime dùng DirectML (GPU AMD/Intel/NVIDIA). ultralytics chỉ tự chọn CUDA/
    CoreML/CPU -> không có CUDA nó rơi về CPU. Patch InferenceSession để chèn
    DmlExecutionProvider lên đầu -> model .onnx chạy thẳng trên GPU AMD.
    """
    global _DML_PATCHED
    if _DML_PATCHED:
        return
    try:
        import onnxruntime as ort
        if "DmlExecutionProvider" not in ort.get_available_providers():
            return
        _orig = ort.InferenceSession

        def _patched(path_or_bytes, *args, **kwargs):
            kwargs["providers"] = ["DmlExecutionProvider", "CPUExecutionProvider"]
            kwargs.pop("provider_options", None)
            return _orig(path_or_bytes, *args, **kwargs)

        ort.InferenceSession = _patched
        _DML_PATCHED = True
        print("[Detector] Đã bật DirectML cho ONNX Runtime (GPU AMD/Intel).")
    except Exception as e:
        print(f"[Detector] Không bật được DirectML: {e}")


# ---------------------------------------------------------------------------
class Detector:
    """Bao bọc 1 model YOLO (pt/onnx/engine) + thông tin class/violation."""

    def __init__(self, model_path: Optional[str] = None,
                 async_load: bool = False, on_ready: Optional[callable] = None):
        """model_path : file .pt / .onnx / .engine; None = config.MODEL_PATH
        async_load : True = nạp model ở thread nền, app không bị đứng
        on_ready   : hàm (detector) gọi khi nạp xong; AppState dùng để khởi động Engine
        """
        self.model_path = model_path or settings.MODEL_PATH
        self.backend = backend_of(self.model_path)  # "pt" | "onnx" | "engine" (TensorRT)
        self._model = None  # đối tượng YOLO của ultralytics; None = chưa nạp
        self._names: List[str] = list(DEFAULT_NAMES)  # tên class theo cls_id, vd names[4] = "Person"
        self._device = "cpu"  # "cpu" | "cuda:0"
        self._use_half = False  # True = tính FP16 trên GPU cho nhanh
        self._dml = False                          # ONNX chạy GPU qua DirectML (AMD/Intel/NVIDIA)
        self._imgsz = int(settings.DETECT_IMGSZ)  # cạnh ảnh đưa vào YOLO, vd 640
        self._max_batch = max(1, int(settings.BATCH_MAX))  # số frame tối đa mỗi lần chạy
        self._static_batch: Optional[int] = None  # engine/onnx batch tĩnh -> phải pad đủ
        self._person_cls_id = 4  # cls_id của "Person"; đọc lại từ model ở _index_classes()
        # cls_id -> vi phạm, vd {1: MISSING_HELMET, 3: MISSING_VEST}
        self._violation_by_cls: Dict[int, ViolationType] = {}
        self._ready_evt = threading.Event()  # set khi nạp xong (kể cả nạp lỗi)
        self._on_ready = on_ready
        # async_load=True: nạp + warmup ở thread nền -> không đơ UI khi mở app/đổi model.
        if async_load:
            threading.Thread(target=self._load_and_notify, daemon=True).start()
        else:
            self._load_and_notify()

    def _load_and_notify(self):
        try:
            self._load()
        finally:
            self._ready_evt.set()
        if self._on_ready:
            try:
                self._on_ready(self)
            except Exception:
                pass

    def wait_ready(self, timeout: Optional[float] = None) -> bool:
        return self._ready_evt.wait(timeout)

    # ------------------------------------------------------------------
    @property
    def ready(self) -> bool:
        return self._model is not None and self._ready_evt.is_set()

    @property
    def names(self) -> List[str]:
        return self._names

    @property
    def device(self) -> str:
        return self._device

    @property
    def imgsz(self) -> int:
        return self._imgsz

    @property
    def max_batch(self) -> int:
        return self._max_batch

    @property
    def person_cls_id(self) -> int:
        return self._person_cls_id

    @property
    def backend_label(self) -> str:
        """Nhãn hiển thị trên UI, ví dụ 'TensorRT · GPU · FP16'."""
        gpu = self._device.startswith("cuda")
        if self.backend == "engine":
            return "TensorRT · GPU · FP16"
        if self.backend == "onnx":
            if self._dml:
                return "ONNX Runtime · GPU (DirectML)"
            return f"ONNX Runtime · {'GPU' if gpu else 'CPU'}"
        return f"PyTorch · {'GPU' + (' · FP16' if self._use_half else '') if gpu else 'CPU'}"

    def violation_type(self, cls_id: int) -> Optional[ViolationType]:
        """cls_id của NoHelmet / NoVest -> loại vi phạm; class khác -> None."""
        return self._violation_by_cls.get(cls_id)

    # ------------------------------------------------------------------
    def _load(self):
        try:
            from ultralytics import YOLO
        except ImportError:
            print("[Detector] Chưa cài ultralytics.")
            return

        # Máy AMD/Intel: bật DirectML cho ONNX trước khi nạp (để session chạy GPU).
        if self.backend == "onnx" and not cuda_available() and self._ort_has_dml():
            _patch_onnxruntime_dml()

        path = self.model_path
        # TensorRT engine bắt buộc GPU — không có CUDA thì rơi về .pt cùng tên/fallback.
        if self.backend == "engine" and not cuda_available():
            alt = os.path.splitext(path)[0] + ".pt"
            path = alt if os.path.isfile(alt) else settings.FALLBACK_MODEL
            self.backend = backend_of(path)
            print(f"[Detector] Không có CUDA cho .engine -> dùng {os.path.basename(path)}")

        # Chuỗi fallback: file yêu cầu -> .pt cùng tên (engine build từ GPU/TRT khác
        # sẽ không nạp được sau khi copy máy) -> model fallback. App luôn lên được.
        sibling_pt = os.path.splitext(path)[0] + ".pt"
        chain = [path]
        if sibling_pt != path and os.path.isfile(sibling_pt):
            chain.append(sibling_pt)
        chain.append(settings.FALLBACK_MODEL)

        self._model = None
        for cand in chain:
            try:
                self._model = YOLO(cand)
                self.model_path = cand
                self.backend = backend_of(cand)
                print(f"[Detector] Loaded ({self.backend}): {cand}")
                break
            except Exception as e:
                print(f"[Detector] Lỗi load {cand}: {e}")
        if self._model is None:
            return

        self._configure_backend()
        self._read_names()
        self._warmup()
        # File export: tên class chỉ chắc chắn có sau lần predict đầu -> đọc lại.
        if self.backend != "pt":
            self._read_names()
        self._index_classes()
        print(f"[Detector] backend={self.backend} device={self._device} imgsz={self._imgsz} "
              f"max_batch={self._max_batch} classes={self._names}")

    def _configure_backend(self):
        """Chọn device/half/imgsz/batch đúng theo backend + metadata file export."""
        want_imgsz = int(settings.DETECT_IMGSZ)
        cfg_batch = max(1, int(settings.BATCH_MAX))

        if self.backend == "engine":
            self._device = "cuda:0"
            self._use_half = True  # đã cố định trong engine
            meta = _engine_metadata(self.model_path)
            mi = meta.get("imgsz") or [want_imgsz]
            meta_imgsz = int(mi[0] if isinstance(mi, (list, tuple)) else mi)
            dynamic = bool((meta.get("args") or {}).get("dynamic", False))
            meta_batch = int(meta.get("batch", 1))
            if dynamic:
                # Profile của ultralytics: min 32px, opt=imgsz, max=2*imgsz; batch 1..meta_batch.
                self._imgsz = min(max(64, want_imgsz), meta_imgsz * 2)
                self._max_batch = min(cfg_batch, max(1, meta_batch))
            else:
                self._imgsz = meta_imgsz          # shape tĩnh -> bắt buộc đúng
                self._max_batch = max(1, meta_batch)
                self._static_batch = self._max_batch
            if meta.get("names"):
                self._set_names(meta["names"])

        elif self.backend == "onnx":
            if self._ort_has_cuda():
                self._device = resolve_device()
            else:
                # Không CUDA: nếu có DirectML (máy AMD/Intel) -> chạy GPU qua DML.
                # torch device vẫn là cpu (chỉ lo NMS), forward ONNX chạy trên GPU.
                self._device = "cpu"
                self._dml = self._ort_has_dml()
            self._use_half = False
            meta = _onnx_metadata(self.model_path)
            shape = meta.get("input_shape") or [-1, 3, -1, -1]
            b, _, h, _ = (shape + [-1] * 4)[:4]
            if h > 0:
                self._imgsz = int(h)              # spatial tĩnh
            else:
                self._imgsz = want_imgsz
            if b > 0:
                self._max_batch = int(b)
                self._static_batch = int(b)
            else:
                self._max_batch = cfg_batch
            if meta.get("names"):
                self._set_names(meta["names"])

        else:  # pt
            self._device = resolve_device()
            on_cuda = self._device.startswith("cuda")
            try:
                self._model.to(self._device)
            except Exception:
                self._device = "cpu"
                on_cuda = False
            self._use_half = bool(settings.USE_HALF_PRECISION and on_cuda)
            self._imgsz = want_imgsz
            self._max_batch = cfg_batch

    @staticmethod
    def _ort_has_cuda() -> bool:
        try:
            import onnxruntime as ort
            return "CUDAExecutionProvider" in ort.get_available_providers() and cuda_available()
        except Exception:
            return False

    @staticmethod
    def _ort_has_dml() -> bool:
        """Có DirectML EP không (gói onnxruntime-directml — chạy GPU AMD/Intel/NVIDIA)."""
        try:
            import onnxruntime as ort
            return "DmlExecutionProvider" in ort.get_available_providers()
        except Exception:
            return False

    def _set_names(self, names):
        if isinstance(names, dict):
            mx = max(int(k) for k in names.keys()) if names else 0
            self._names = [names.get(i) or names.get(str(i)) or str(i) for i in range(mx + 1)]
        elif names:
            self._names = list(names)

    def _read_names(self):
        names = getattr(self._model, "names", None)
        if names:
            self._set_names(names)

    def _index_classes(self):
        self._violation_by_cls = {}
        for i, nm in enumerate(self._names):
            if _norm(str(nm)) == "person":
                self._person_cls_id = i
            vt = violation_for_name(str(nm))
            if vt is not None:
                self._violation_by_cls[i] = vt

    def _warmup(self):
        """Chạy thử để AutoBackend khởi tạo + TensorRT cấp phát đủ shape lớn nhất."""
        try:
            dummy = np.zeros((self._imgsz, self._imgsz, 3), dtype=np.uint8)
            if self._static_batch:
                self._predict_raw([dummy] * self._static_batch)
            else:
                self._predict_raw([dummy])
                if self._max_batch > 1:
                    self._predict_raw([dummy] * self._max_batch)
        except Exception as e:
            print(f"[Detector] warmup lỗi: {e}")

    # ------------------------------------------------------------------
    def _predict_raw(self, frames: List[np.ndarray]):
        kwargs = dict(
            conf=float(settings.CONFIDENCE_THRESHOLD),
            imgsz=self._imgsz,
            device=self._device,
            verbose=False,
        )
        if self.backend == "pt":
            kwargs["half"] = self._use_half
        return self._model.predict(frames, **kwargs)

    def predict_batch(self, frames: List[np.ndarray]) -> List[List[Detection]]:
        """Suy luận 1 batch frame -> list detections cho từng frame.

        frames : [ảnh BGR], mỗi camera một ảnh
        Trả    : danh sách CÙNG thứ tự với frames; mỗi phần tử là [Detection] của ảnh đó.
                 Model chưa sẵn sàng hoặc lỗi -> các danh sách rỗng.
        Mỗi row YOLO trả về có 6 số: x1, y1, x2, y2, conf, cls_id.
        """
        if self._model is None or not self._ready_evt.is_set() or not frames:
            return [[] for _ in frames]

        n = len(frames)
        run = frames
        # Backend batch tĩnh: pad cho đủ kích thước batch cố định.
        if self._static_batch and n < self._static_batch:
            run = list(frames) + [frames[-1]] * (self._static_batch - n)

        try:
            results = self._predict_raw(run)
        except Exception as e:
            print(f"[Detector] predict lỗi: {e}")
            return [[] for _ in frames]

        out: List[List[Detection]] = []
        for r in results[:n]:
            dets: List[Detection] = []
            boxes = getattr(r, "boxes", None)
            if boxes is not None and len(boxes):
                data = boxes.data
                arr = data.cpu().numpy() if hasattr(data, "cpu") else np.asarray(data)
                for row in arr:
                    x1, y1, x2, y2, conf, cls_id = row[:6]
                    cls_id = int(cls_id)
                    name = self._names[cls_id] if cls_id < len(self._names) else str(cls_id)
                    dets.append(Detection(cls_id=cls_id, name=name, conf=float(conf),
                                          bbox=(int(x1), int(y1), int(x2), int(y2))))
            out.append(dets)
        while len(out) < n:
            out.append([])
        return out

    def color_for(self, name: str) -> Tuple[int, int, int]:
        n = _norm(name)
        if "nohelmet" in n or "novest" in n or "nonhelmet" in n:
            return BOX_COLORS["violation"]
        if "helmet" in n:
            return BOX_COLORS["helmet"]
        if "vest" in n:
            return BOX_COLORS["vest"]
        if "person" in n:
            return BOX_COLORS["person"]
        return BOX_COLORS["other"]
