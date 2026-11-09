"""
Chuyển dữ liệu của app sang ĐỊNH DẠNG ERP Steelsight (docs/erp_docs/database-design.md).

Hàm thuần (không I/O) để test được không cần GPU / CSDL:
  - loại vi phạm: missing_helmet -> NO_HARD_HAT, missing_vest / intruder -> NO_VEST,
    missing_both -> HAI dòng (NO_HARD_HAT + NO_VEST). ERP không có loại "cả hai" / "người lạ".
  - độ tin cậy 0..1 -> 0..100 (numeric(5,2)); box pixel -> % khung hình.
  - thời gian luôn có múi giờ (timestamptz).
  - số áo: so khớp theo CHỮ SỐ (bỏ ký tự khác + số 0 đầu) với ppe_vest.vest_code.
"""
import re
import uuid
from collections import deque
from datetime import datetime
from typing import Deque, Dict, List, Optional, Tuple

ERP_TYPES = {
    "missing_helmet": ("NO_HARD_HAT",),
    "missing_vest": ("NO_VEST",),
    "missing_both": ("NO_HARD_HAT", "NO_VEST"),
    "intruder": ("NO_VEST",),
}

# Không gian tên cố định -> event_id của từng dòng ERP suy ra ỔN ĐỊNH từ id vi phạm cục bộ.
_NS = uuid.UUID("6f1d2c3a-5b7e-4c1f-9a2d-8e3b4c5d6e7f")


def erp_types(local_type: str) -> Tuple[str, ...]:
    try:
        return ERP_TYPES[local_type]
    except KeyError:
        raise ValueError(f"loại vi phạm không ánh xạ được sang ERP: {local_type}")


def row_event_id(local_id: str, erp_type: str) -> str:
    return str(uuid.uuid5(_NS, f"{local_id}:{erp_type}"))


def aware(ts: datetime) -> datetime:
    """Gắn múi giờ máy cho datetime 'naive' (app dùng datetime.now())."""
    return ts if ts.tzinfo is not None else ts.astimezone()


def confidence_pct(conf: Optional[float]) -> Optional[float]:
    if conf is None:
        return None
    return round(min(100.0, max(0.0, float(conf) * 100.0)), 2)


def box_pct(bbox, width: int, height: int) -> Dict[str, Optional[float]]:
    """(x1,y1,x2,y2) pixel -> box_x/y/w/h theo % khung hình, kẹp trong 0..100."""
    if not bbox or not width or not height:
        return {"box_x": None, "box_y": None, "box_w": None, "box_h": None}
    x1, y1, x2, y2 = [float(v) for v in bbox]
    x1, x2 = sorted((max(0.0, min(width, x1)), max(0.0, min(width, x2))))
    y1, y2 = sorted((max(0.0, min(height, y1)), max(0.0, min(height, y2))))

    def pct(v, total):
        return round(min(100.0, max(0.0, v / total * 100.0)), 2)

    return {"box_x": pct(x1, width), "box_y": pct(y1, height),
            "box_w": pct(x2 - x1, width), "box_h": pct(y2 - y1, height)}


def vest_key(code) -> str:
    """Khoá so khớp số áo: chỉ chữ số, bỏ số 0 đầu ('V-012' -> '12', '0' -> '0')."""
    digits = re.sub(r"\D", "", str(code or ""))
    return digits.lstrip("0") or ("0" if digits else "")


def snapshot_object(kind: str, ts: datetime, event_id: str) -> str:
    """Đường dẫn object trong bucket: <kind>/<YYYY-MM-DD>/<event_id>.jpg."""
    return f"{kind}/{ts.strftime('%Y-%m-%d')}/{event_id}.jpg"


def violation_rows(*, local_id: str, local_type: str, ts: datetime, confidence: float,
                   bbox, frame_size: Tuple[int, int], camera_code: str,
                   local_snapshot: Optional[str], user_id: Optional[int] = None,
                   link_id: Optional[int] = None, link_event_id: Optional[str] = None
                   ) -> List[Tuple[str, dict]]:
    """
    Một vi phạm cục bộ -> danh sách (event_id, payload) cho sự kiện outbox "violation".
    "Thiếu cả hai" thành 2 dòng dùng CHUNG một ảnh trong bucket (tải lên idempotent).
    """
    width, height = frame_size or (0, 0)
    obj = snapshot_object("violations", ts, local_id)
    out = []
    for t in erp_types(local_type):
        eid = row_event_id(local_id, t)
        payload = {
            "camera_code": camera_code,
            "violation_type": t,
            "detected_at": aware(ts).isoformat(),
            "confidence": confidence_pct(confidence),
            **box_pct(bbox, width, height),
            "snapshot_path": obj,
            "local_snapshot": local_snapshot,
            "user_id": int(user_id) if user_id is not None else None,
            "link_id": int(link_id) if link_id is not None else None,
            "link_event_id": link_event_id,
            "local_id": local_id,
        }
        out.append((eid, payload))
    return out


class BurstCounter:
    """
    Đếm vi phạm theo cửa sổ trượt cho MỖI camera. Vượt ngưỡng -> trả về cảnh báo; sau đó
    im lặng tới hết một cửa sổ (ERP còn chặn thêm: 1 thông báo HSE / 15 phút).
    """

    def __init__(self, window_seconds: float, limit: int):
        self.window = float(window_seconds)
        self.limit = int(limit)
        self._hits: Dict[str, Deque[float]] = {}
        self._last_alert: Dict[str, float] = {}

    def add(self, camera_code: str, now: float, count: int = 1) -> Optional[dict]:
        if self.limit <= 0 or self.window <= 0:
            return None
        q = self._hits.setdefault(camera_code, deque())
        for _ in range(max(1, int(count))):
            q.append(now)
        while q and now - q[0] > self.window:
            q.popleft()
        last = self._last_alert.get(camera_code)
        if len(q) >= self.limit and (last is None or now - last >= self.window):
            self._last_alert[camera_code] = now
            return {"violationCount": len(q), "windowSeconds": int(round(self.window)),
                    "cameraCode": camera_code or None}
        return None
