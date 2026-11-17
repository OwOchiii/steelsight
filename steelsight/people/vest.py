"""
Vest ID — định danh công nhân ở TẦM XA bằng SỐ IN TRÊN ÁO PHẢN QUANG (EasyOCR).

Vì sao: InsightFace chỉ nhận mặt tốt ở gần (cổng chấm công); ngoài công trường người đứng xa,
quay lưng, đội mũ -> mặt không dùng được. Số áo (in cả TRƯỚC và SAU) thì đọc được từ xa hơn.

Luồng:
  1. Engine mỗi frame gọi VestService.update(): với mỗi người đang track có áo (box "Vest" của
     YOLO gắn vào người) -> cắt vùng ÁO -> đẩy vào hàng đợi OCR (tối đa 1 job chờ / track).
  2. Thread OCR: EasyOCR chỉ cho phép chữ số -> lọc độ dài/độ tin cậy -> bỏ phiếu theo track;
     cùng một số >= VEST_OCR_CONFIRM_HITS lần (trong 6 lần đọc gần nhất) -> XÁC NHẬN số áo.
  3. GẮN / HUỶ liên kết số áo <-> công nhân do CỔNG làm (steelsight/gate/monitor.py) lúc vào / ra.
  4. Ngoài công trường: chỉ cần đọc được số áo -> tra LinkBook (liên kết đang hoạt động)
     -> biết công nhân + ppe_linking để ghi vi phạm lên ERP.
"""
import os
import queue
import re
import threading
from collections import Counter, deque
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from steelsight.core import config
from steelsight.core.domain import Detection

BBox = Tuple[int, int, int, int]


def _norm(name: str) -> str:
    return name.lower().replace("-", "").replace("_", "").replace(" ", "")


def vest_boxes_by_pid(detections: List[Detection], tracked: List[Tuple[BBox, int]]) -> Dict[int, BBox]:
    """Box 'Vest' có TÂM nằm trong box người -> {track_id: vest_bbox} (lấy box lớn nhất)."""
    out: Dict[int, BBox] = {}
    for d in detections:
        if _norm(d.name) != "vest":
            continue
        x1, y1, x2, y2 = d.bbox
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        best, best_area = None, -1
        for (px1, py1, px2, py2), pid in tracked:
            if px1 <= cx <= px2 and py1 <= cy <= py2:
                area = (px2 - px1) * (py2 - py1)
                # nhiều người chồng nhau -> chọn người NHỎ nhất chứa tâm (sát áo nhất)
                if best is None or area < best_area:
                    best, best_area = pid, area
        if best is not None:
            cur = out.get(best)
            if cur is None or (x2 - x1) * (y2 - y1) > (cur[2] - cur[0]) * (cur[3] - cur[1]):
                out[best] = d.bbox
    return out


def torso_crop(frame: np.ndarray, person: BBox, vest: Optional[BBox]) -> Optional[np.ndarray]:
    """Vùng chứa số áo: box Vest (nếu có) nới 8%, ngược lại phần thân của box người."""
    h, w = frame.shape[:2]
    if vest is not None:
        x1, y1, x2, y2 = vest
        mx, my = int(0.08 * (x2 - x1)), int(0.08 * (y2 - y1))
        x1, y1, x2, y2 = x1 - mx, y1 - my, x2 + mx, y2 + my
    else:
        px1, py1, px2, py2 = person
        ph = py2 - py1
        x1, x2 = px1, px2
        y1, y2 = int(py1 + 0.18 * ph), int(py1 + 0.70 * ph)
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    if min(x2 - x1, y2 - y1) < int(config.VEST_OCR_MIN_PX):
        return None
    return frame[y1:y2, x1:x2].copy()


# ---------------------------------------------------------------------------
class VestOCR:
    """Bao bọc EasyOCR (nạp nền, lần đầu tự tải model về models/easyocr)."""

    def __init__(self):
        self._reader = None
        self._lock = threading.Lock()
        self._loading = False
        self.status = "idle"            # idle | loading | ready | error
        self.error = ""
        self.device = ""

    @property
    def ready(self) -> bool:
        return self._reader is not None

    def load_async(self):
        if self.ready or self._loading:
            return
        self._loading = True
        threading.Thread(target=self._load, daemon=True, name="vest-ocr-load").start()

    def _load(self):
        try:
            self.status, self.error = "loading", ""
            try:
                import easyocr
            except Exception as e:
                self.status, self.error = "error", f"Chưa cài easyocr ({e}). Chạy: pip install easyocr"
                print(f"[VestOCR] {self.error}")
                return
            gpu = False
            if str(config.DEVICE or "auto").lower() != "cpu":
                try:
                    import torch
                    gpu = torch.cuda.is_available()
                except Exception:
                    gpu = False
            os.makedirs(config.OCR_MODELS_DIR, exist_ok=True)
            try:
                reader = easyocr.Reader(["en"], gpu=gpu, model_storage_directory=config.OCR_MODELS_DIR,
                                        user_network_directory=config.OCR_MODELS_DIR, verbose=False)
            except Exception as e:
                self.status = "error"
                self.error = (f"Không nạp được EasyOCR: {e} "
                              f"(lần đầu cần internet để tải model về {config.OCR_MODELS_DIR})")
                print(f"[VestOCR] {self.error}")
                return
            self.device = "GPU (CUDA)" if gpu else "CPU"
            self._reader = reader
            self.status = "ready"
            print(f"[VestOCR] EasyOCR sẵn sàng · {self.device}")
        finally:
            self._loading = False

    @staticmethod
    def _prep(crop: np.ndarray) -> np.ndarray:
        """Phóng to vùng nhỏ + xám + CLAHE: số trên áo phản quang hay bị loá/tương phản thấp."""
        h, w = crop.shape[:2]
        s = min(4.0, 192.0 / max(1, min(h, w)))
        if s > 1.05:
            crop = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        return cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)

    def read_number(self, crop: np.ndarray) -> Optional[Tuple[str, float]]:
        """Đọc SỐ nổi bật nhất trong vùng áo -> (số, độ tin cậy) hoặc None."""
        if not self.ready or crop is None or crop.size == 0:
            return None
        img = self._prep(crop)
        with self._lock:
            results = self._reader.readtext(img, allowlist="0123456789", detail=1, paragraph=False,
                                            min_size=10, text_threshold=0.6, low_text=0.35,
                                            batch_size=1)
        lo, hi = int(config.VEST_NUMBER_MIN_DIGITS), int(config.VEST_NUMBER_MAX_DIGITS)
        min_conf = float(config.VEST_OCR_MIN_CONF)
        best, best_score = None, 0.0
        for box, txt, conf in results:
            digits = re.sub(r"\D", "", str(txt))
            if not (lo <= len(digits) <= hi) or float(conf) < min_conf:
                continue
            ys = [p[1] for p in box]
            score = float(conf) * max(1.0, max(ys) - min(ys))   # ưu tiên chữ số TO + chắc
            if score > best_score:
                best, best_score = (digits.lstrip("0") or "0", float(conf)), score
        return best


# ---------------------------------------------------------------------------
def _new_track() -> dict:
    return {"last_try": 0.0, "pending": False, "last_seen": 0.0,
            "reads": deque(maxlen=6), "confs": {}, "number": None, "conf": 0.0}


class VestService:
    """OCR số áo theo track + tra liên kết áo đang hoạt động. Một instance dùng chung mọi camera."""

    def __init__(self, links, bus=None):
        self.bus = bus
        self.ocr = VestOCR()
        self.links = links              # identity.LinkBook
        self._q: "queue.Queue" = queue.Queue(maxsize=8)
        self._tracks: Dict[Tuple[int, int], dict] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def enabled(self) -> bool:
        return bool(config.VEST_ID_ENABLED)

    def start(self):
        if self.enabled:
            self.ocr.load_async()
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="vest-ocr")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def reset(self, cam: Optional[int] = None):
        with self._lock:
            if cam is None:
                self._tracks.clear()
            else:
                for k in [k for k in self._tracks if k[0] == cam]:
                    self._tracks.pop(k, None)

    def status(self) -> dict:
        return {"enabled": self.enabled, "status": self.ocr.status, "error": self.ocr.error,
                "device": self.ocr.device, "linked_now": self.links.count}

    # ------------------------------------------------------------------ gọi từ engine
    def update(self, cam: int, cam_name: str, frame: np.ndarray, tracked: List[Tuple[BBox, int]],
               detections: List[Detection], identities: Dict[int, dict],
               now: float) -> Dict[int, dict]:
        """
        Trả {track_id: {vest_number, vest_conf, has_vest_box, ocr_pending, worker_id, name,
        link}}. worker_id/name/link suy ra TỪ SỐ ÁO (liên kết đang hoạt động), không từ mặt.
        """
        if not self.enabled:
            return {}
        if not self.ocr.ready:
            if self.ocr.status == "idle":
                self.ocr.load_async()
            return {}

        vests = vest_boxes_by_pid(detections, tracked)
        interval = max(0.1, float(config.VEST_OCR_RECHECK_SECONDS))
        out: Dict[int, dict] = {}
        with self._lock:
            for bbox, pid in tracked:
                key = (cam, pid)
                st = self._tracks.get(key)
                if st is None:
                    st = self._tracks[key] = _new_track()
                st["last_seen"] = now
                vbox = vests.get(pid)
                # Đã xác nhận -> đọc lại thưa hơn (phòng tracker tráo người giữa 2 track).
                wait = interval * (4.0 if st["number"] else 1.0)
                if vbox is not None and not st["pending"] and now - st["last_try"] >= wait:
                    crop = torso_crop(frame, bbox, vbox)
                    if crop is not None:
                        try:
                            self._q.put_nowait((key, crop))
                            st["pending"] = True
                            st["last_try"] = now
                        except queue.Full:
                            pass
                out[pid] = {"vest_number": st["number"], "vest_conf": st["conf"],
                            "has_vest_box": vbox is not None, "ocr_pending": st["pending"],
                            "worker_id": None, "name": None, "link": None}
            for k in [k for k, s in self._tracks.items() if now - s["last_seen"] > 30.0]:
                self._tracks.pop(k, None)

        for pid, info in out.items():
            w = self.links.worker_for(info["vest_number"])
            if w:
                namer = getattr(self, "name_of", None)
                name = (namer(w["worker_id"]) if callable(namer) else None) or w["name"]
                info["worker_id"], info["name"], info["link"] = w["worker_id"], name, w
        return out

    # ------------------------------------------------------------------ OCR thread
    def _worker(self):
        while not self._stop.is_set():
            try:
                key, crop = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            res = None
            try:
                res = self.ocr.read_number(crop)
            except Exception as e:
                print(f"[VestOCR] đọc số lỗi: {e}")
            need = max(1, int(config.VEST_OCR_CONFIRM_HITS))
            with self._lock:
                st = self._tracks.get(key)
                if st is None:
                    continue
                st["pending"] = False
                if res is None:
                    continue                 # quay nghiêng / che khuất -> giữ nguyên
                num, conf = res
                st["reads"].append(num)
                st["confs"][num] = max(conf, st["confs"].get(num, 0.0))
                leader, hits = Counter(st["reads"]).most_common(1)[0]
                if hits >= need:
                    st["number"] = leader
                    st["conf"] = st["confs"].get(leader, conf)
