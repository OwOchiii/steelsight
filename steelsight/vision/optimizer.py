"""
Optimizer — xuất model PPE sang ONNX / TensorRT engine để suy luận nhanh hơn.

Quy tắc shape (khớp pipeline batched của app):
  - ONNX  : dynamic batch + dynamic spatial, FP32 -> chạy được mọi imgsz/batch,
            portable (ONNX Runtime GPU hoặc CPU).
  - ENGINE: dynamic=True, batch=BATCH_MAX, imgsz=DETECT_IMGSZ, FP16
            -> profile TensorRT phủ batch 1..BATCH_MAX và imgsz tới 2x.
            Engine GẮN CHẶT với GPU + version TensorRT của máy build —
            luôn build NGAY TRÊN máy triển khai, không copy từ máy khác.
"""
import os
from typing import Callable, Optional

from steelsight.core import config as settings
from steelsight.vision.detector import cuda_available

LogFn = Optional[Callable[[str], None]]


def _log(fn: LogFn, msg: str):
    print(f"[Optimizer] {msg}")
    if fn:
        try:
            fn(msg)
        except Exception:
            pass


def source_pt_for(model_path: str) -> Optional[str]:
    """Tìm file .pt nguồn để export (cùng tên trước, rồi models/best.pt)."""
    base = os.path.splitext(model_path)[0] + ".pt"
    if os.path.isfile(base):
        return base
    default = os.path.join(settings.MODELS_DIR, "best.pt")
    return default if os.path.isfile(default) else None


def export_onnx(pt_path: str, imgsz: Optional[int] = None, on_log: LogFn = None) -> Optional[str]:
    """Xuất ONNX dynamic (batch + spatial). Trả về đường dẫn file hoặc None."""
    from ultralytics import YOLO
    imgsz = int(imgsz or settings.DETECT_IMGSZ)
    _log(on_log, f"Đang xuất ONNX (dynamic, imgsz={imgsz})...")
    try:
        out = YOLO(pt_path).export(
            format="onnx", imgsz=imgsz, dynamic=True, half=False,
            simplify=True, device=0 if cuda_available() else "cpu",
        )
        _log(on_log, f"Xong: {os.path.basename(str(out))}")
        return str(out)
    except Exception as e:
        _log(on_log, f"Xuất ONNX thất bại: {e}")
        return None


def export_engine(pt_path: str, imgsz: Optional[int] = None,
                  batch: Optional[int] = None, workspace: int = 2,
                  on_log: LogFn = None) -> Optional[str]:
    """Build TensorRT engine FP16 dynamic-batch. Lần đầu mất vài phút."""
    if not cuda_available():
        _log(on_log, "Cần GPU NVIDIA (CUDA) để build TensorRT engine.")
        return None
    try:
        import tensorrt  # noqa: F401
    except ImportError:
        _log(on_log, "Chưa cài TensorRT: py -3.10 -m pip install tensorrt")
        return None

    from ultralytics import YOLO
    imgsz = int(imgsz or settings.DETECT_IMGSZ)
    batch = max(1, int(batch or settings.BATCH_MAX))
    _log(on_log, f"Đang build TensorRT engine (FP16, batch≤{batch}, imgsz={imgsz}) — vài phút...")
    try:
        out = YOLO(pt_path).export(
            format="engine", imgsz=imgsz, dynamic=True, batch=batch,
            half=True, workspace=workspace, device=0,
        )
        _log(on_log, f"Xong: {os.path.basename(str(out))}")
        return str(out)
    except Exception as e:
        _log(on_log, f"Build engine thất bại: {e}")
        return None
