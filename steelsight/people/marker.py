"""
Vest marker — đọc SỐ ÁO từ marker ArUco in trên áo (thay cho OCR chữ số, ADR-122).

Vì sao: OCR chữ số đọc tốt khi nhìn thẳng nhưng trượt khi áo nghiêng / nhăn / chuyển động, và khi
không chắc nó vẫn ĐOÁN (số 3 bị cắt -> "7" 99%). Marker ArUco được làm để camera đọc: chịu được góc
nghiêng ~60–70°, đọc xa hơn với cùng kích thước, và có mã kiểm lỗi — trả đúng ID hoặc không gì cả.

ID của marker CHÍNH LÀ số áo (marker 3 = áo số 3, khớp ppe_vest "V-003" theo chữ số). ID 0 không dùng.
Có sẵn trong opencv-python >= 4.7 (cv2.aruco) — không cần cài thêm gói. Tạo trang in bằng
scripts/make_vest_markers.py.
"""
import threading
from typing import List, Optional, Tuple

import cv2
import numpy as np

from steelsight.core import config

# Tên trong config -> từ điển của OpenCV. 4X4 có ô to nhất -> đọc xa nhất (đủ cho 99 áo).
DICTIONARIES = {
    "4X4_50": cv2.aruco.DICT_4X4_50,
    "4X4_100": cv2.aruco.DICT_4X4_100,
    "4X4_250": cv2.aruco.DICT_4X4_250,
    "5X5_100": cv2.aruco.DICT_5X5_100,
    "5X5_250": cv2.aruco.DICT_5X5_250,
    "6X6_250": cv2.aruco.DICT_6X6_250,
}


def dictionary(name: Optional[str] = None):
    key = str(name or config.VEST_MARKER_DICT).upper()
    if key not in DICTIONARIES:
        raise ValueError(f"Từ điển marker không hỗ trợ: {key} (chọn một trong {', '.join(DICTIONARIES)})")
    return cv2.aruco.getPredefinedDictionary(DICTIONARIES[key])


def marker_crop(frame: np.ndarray, person: Tuple[int, int, int, int]) -> Optional[np.ndarray]:
    """Cả box người nới 10% mỗi phía: marker có thể ở ngực hoặc lưng, cao hoặc thấp."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = person
    mx, my = int(0.10 * (x2 - x1)), int(0.10 * (y2 - y1))
    x1, y1, x2, y2 = max(0, x1 - mx), max(0, y1 - my), min(w, x2 + mx), min(h, y2 + my)
    if x2 - x1 < 24 or y2 - y1 < 24:
        return None
    return frame[y1:y2, x1:x2].copy()


class MarkerReader:
    """Cùng giao diện với VestOCR (ready / status / load_async / read_detail) để VestService dùng chung."""

    device = "CPU"
    error = ""

    def __init__(self):
        self._lock = threading.Lock()
        self._detector = None
        self._dict_name = None

    @property
    def ready(self) -> bool:
        return True

    @property
    def status(self) -> str:
        return "ready"

    def load_async(self):
        pass                          # không có model để nạp

    def _get_detector(self):
        name = str(config.VEST_MARKER_DICT).upper()
        if self._detector is None or name != self._dict_name:
            self._detector = cv2.aruco.ArucoDetector(dictionary(name), cv2.aruco.DetectorParameters())
            self._dict_name = name
        return self._detector

    def read_number(self, crop: np.ndarray) -> Optional[Tuple[str, float]]:
        return self.read_detail(crop)[0]

    def read_detail(self, crop: np.ndarray):
        """
        -> (số áo của marker LỚN nhất hợp lệ hoặc None, [("M<id>", 1.0)] mọi marker thấy, ảnh đã đọc).
        Độ tin cậy luôn 1.0: marker có mã kiểm lỗi nên không có "đọc gần đúng".
        """
        if crop is None or crop.size == 0:
            return None, [], None
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        with self._lock:
            corners, ids, _ = self._get_detector().detectMarkers(gray)
        if ids is None or len(ids) == 0:
            return None, [], gray
        max_id = int(config.VEST_MARKER_MAX_ID)
        raw: List[Tuple[str, float]] = []
        best, best_size = None, 0.0
        for c, i in zip(corners, ids.ravel()):
            i = int(i)
            raw.append((f"M{i}", 1.0))
            if not (1 <= i <= max_id):
                continue              # ID 0 / ngoài khoảng: không phải áo của công trường
            size = float(cv2.arcLength(c.reshape(-1, 2).astype(np.float32), True))
            if size > best_size:
                best, best_size = (str(i), 1.0), size
        return best, raw, gray
