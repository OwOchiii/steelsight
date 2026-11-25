"""
Vest ID — định danh công nhân ở TẦM XA bằng SỐ IN TRÊN ÁO PHẢN QUANG (EasyOCR).

Vì sao: InsightFace chỉ nhận mặt tốt ở gần (cổng chấm công); ngoài công trường người đứng xa,
quay lưng, đội mũ -> mặt không dùng được. Số áo (in cả TRƯỚC và SAU) thì đọc được từ xa hơn.

Luồng:
  1. Engine mỗi frame gọi VestService.update(): với mỗi người đang track -> cắt vùng ÁO (box "Vest"
     của YOLO gắn vào người) hoặc, khi không thấy áo và VEST_OCR_REQUIRE_VEST_BOX = False, vùng
     THÂN TRÊN (đọc được cả số trên giấy / thẻ cầm trước ngực) -> đẩy vào hàng đợi OCR (tối đa 1
     job chờ / track).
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
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from steelsight.core import config
from steelsight.core.domain import Detection
from steelsight.people.marker import MarkerReader, marker_crop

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


def torso_crop(frame: np.ndarray, person: BBox, vest: Optional[BBox],
               face: Optional[BBox] = None) -> Optional[np.ndarray]:
    """
    Vùng chứa số: box Vest (nếu có) nới 8%; ngược lại box người tới TẬN ĐÁY, nới 10% hai bên. Không
    cắt ở hông: đứng gần camera (lúc chấm công) tờ giấy nằm thấp trong box, cắt ngang làm số 3 mất
    nửa dưới -> OCR đọc chắc nịch thành 7 / 2. KHÔNG lấy mặt: OCR chỉ-chữ-số hay đọc mặt / đầu
    tròn thành "0". Biết khung mặt (camera cổng / máy quét) -> bắt đầu ngay dưới cằm; không thì từ
    15% chiều cao người (bỏ phần đầu khi thấy cả người).
    """
    h, w = frame.shape[:2]
    if vest is not None:
        x1, y1, x2, y2 = vest
        mx, my = int(0.08 * (x2 - x1)), int(0.08 * (y2 - y1))
        x1, y1, x2, y2 = x1 - mx, y1 - my, x2 + mx, y2 + my
    else:
        px1, py1, px2, py2 = person
        pw, ph = px2 - px1, py2 - py1
        x1, x2 = int(px1 - 0.10 * pw), int(px2 + 0.10 * pw)
        y1, y2 = int(py1 + 0.15 * ph), py2
        if face is not None:
            fy1, fy2 = face[1], face[3]
            y1 = max(y1, int(fy2 + 0.10 * (fy2 - fy1)))
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    if min(x2 - x1, y2 - y1) < int(config.VEST_OCR_MIN_PX):
        return None
    crop = frame[y1:y2, x1:x2].copy()
    # Dải chữ của camera (giờ, ngày, tên) ở mép trên / dưới khung hình: tô xám để OCR không đọc.
    band = int(max(0.0, float(config.VEST_OCR_OSD_BAND)) * h)
    if band:
        top = min(max(0, band - y1), crop.shape[0])
        bottom = max(0, min(crop.shape[0], (h - band) - y1))
        crop[:top] = 128
        crop[bottom:] = 128
    return crop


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
        return self.read_detail(crop)[0]

    def read_detail(self, crop: np.ndarray):
        """-> (số tốt nhất hoặc None, [(chữ thô, độ tin cậy)] mọi thứ OCR thấy, ảnh đã xử lý)."""
        if not self.ready or crop is None or crop.size == 0:
            return None, [], None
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
            if not digits.strip("0"):
                continue        # "0" / "00": gần như luôn là mặt, mũ, vật tròn bị đọc nhầm
            ys = [p[1] for p in box]
            score = float(conf) * max(1.0, max(ys) - min(ys))   # ưu tiên chữ số TO + chắc
            if score > best_score:
                best, best_score = (digits.lstrip("0") or "0", float(conf)), score
        return best, [(str(txt), float(conf)) for _, txt, conf in results], img


# ---------------------------------------------------------------------------
def _new_track() -> dict:
    return {"last_try": 0.0, "pending": False, "last_seen": 0.0,
            "streak_num": None, "streak": 0, "streak_conf": 0.0, "number": None, "conf": 0.0, "debug": ""}


class VestService:
    """OCR số áo theo track + tra liên kết áo đang hoạt động. Một instance dùng chung mọi camera."""

    def __init__(self, links, bus=None):
        self.bus = bus
        self._ocr = VestOCR()
        self._marker = MarkerReader()
        self.links = links              # identity.LinkBook
        self._q: "queue.Queue" = queue.Queue(maxsize=8)
        self._tracks: Dict[Tuple[int, int], dict] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def method(self) -> str:
        return "ocr" if str(config.VEST_ID_METHOD).lower() == "ocr" else "marker"

    @property
    def ocr(self):
        """Bộ đọc số áo đang dùng: marker ArUco (mặc định) hoặc OCR chữ số — đổi theo cài đặt lúc chạy."""
        return self._ocr if self.method == "ocr" else self._marker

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
        return {"enabled": self.enabled, "method": self.method, "status": self.ocr.status,
                "error": self.ocr.error, "device": self.ocr.device, "linked_now": self.links.count}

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
        need_box = bool(config.VEST_OCR_REQUIRE_VEST_BOX)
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
                use_marker = self.method == "marker"
                can_read = use_marker or vbox is not None or not need_box
                if can_read and not st["pending"] and now - st["last_try"] >= wait:
                    if use_marker:
                        crop = marker_crop(frame, bbox)        # cả người: marker ở ngực hoặc lưng
                    else:
                        face = (identities.get(pid) or {}).get("face_bbox_full")
                        crop = torso_crop(frame, bbox, vbox, face)
                    if crop is not None:
                        try:
                            self._q.put_nowait((key, crop))
                            st["pending"] = True
                            st["last_try"] = now
                        except queue.Full:
                            pass
                out[pid] = {"vest_number": st["number"], "vest_conf": st["conf"],
                            "ocr_debug": st["debug"],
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

    # ------------------------------------------------------------------ chẩn đoán
    _DEBUG_KEEP = 40

    def _save_debug(self, key, img, debug: str, res):
        """Lưu ảnh đúng như OCR nhận (đã phóng to / xám / CLAHE), tên kèm kết quả; giữ 40 ảnh mới nhất."""
        import time as _t
        try:
            os.makedirs(config.OCR_DEBUG_DIR, exist_ok=True)
            chosen = res[0] if res else "none"
            safe = re.sub(r"[^0-9:._ -]", "", debug)[:60].replace(" ", "_").replace(":", "-")
            name = f"{_t.strftime('%Y%m%d-%H%M%S')}_{int(_t.time() * 1000) % 1000:03d}_cam{key[0]}_id{key[1]}_pick-{chosen}_{safe}.jpg"
            cv2.imwrite(os.path.join(config.OCR_DEBUG_DIR, name), img)
            files = sorted(f for f in os.listdir(config.OCR_DEBUG_DIR) if f.endswith(".jpg"))
            for f in files[:-self._DEBUG_KEEP]:
                os.remove(os.path.join(config.OCR_DEBUG_DIR, f))
        except Exception as e:
            print(f"[VestOCR] không lưu được ảnh chẩn đoán: {e}")

    # ------------------------------------------------------------------ OCR thread
    def _worker(self):
        while not self._stop.is_set():
            try:
                key, crop = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            res, raw, img = None, [], None
            try:
                res, raw, img = self.ocr.read_detail(crop)
            except Exception as e:
                print(f"[VestOCR] đọc số lỗi: {e}")
            debug = " ".join(f"{t}:{c:.2f}" for t, c in raw) or "-"
            if config.VEST_OCR_DEBUG and img is not None and raw:   # chỉ ảnh có đọc được gì đó
                self._save_debug(key, img, debug, res)
            need = max(1, int(config.VEST_MARKER_CONFIRM_HITS if self.method == "marker"
                              else config.VEST_OCR_CONFIRM_HITS))
            with self._lock:
                st = self._tracks.get(key)
                if st is None:
                    continue
                st["pending"] = False
                st["debug"] = debug
                if res is None:
                    continue                 # quay nghiêng / che khuất -> giữ nguyên
                num, conf = res
                # Chặt: chỉ lần đọc >= VEST_OCR_CONFIRM_CONF mới tính. Cùng số -> chuỗi dài thêm; số khác
                # (cũng chắc) -> chuỗi bắt đầu lại. Đọc kém chắc bị bỏ qua, không cắt chuỗi.
                if conf < float(config.VEST_OCR_CONFIRM_CONF):
                    continue
                if num == st["streak_num"]:
                    st["streak"] += 1
                    st["streak_conf"] = max(st["streak_conf"], conf)
                else:
                    st["streak_num"], st["streak"], st["streak_conf"] = num, 1, conf
                # Số đã xác nhận chỉ đổi khi số khác đủ cả một chuỗi -> không nhảy qua lại.
                if st["streak"] >= need:
                    st["number"] = num
                    st["conf"] = st["streak_conf"]
