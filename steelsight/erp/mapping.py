"""
Chuyển dữ liệu của app sang ĐỊNH DẠNG ERP Steelsight (docs/erp_docs/database-design.md).

Hàm thuần (không I/O) để test được không cần GPU / CSDL:
  - loại vi phạm (SRS BR-45, CR-06): missing_helmet -> NO_HARD_HAT, missing_vest / intruder -> NO_VEST,
    missing_both (chỉ còn ở bản ghi cũ; nay ghi hai vi phạm riêng) -> MỘT dòng NO_HARD_HAT_AND_VEST. "Người lạ" do HSE xác nhận trên ERP (BR-52).
  - người vi phạm chỉ là GỢI Ý (suggested_user_id + suggestion_similarity 0..1, BR-47/BR-48):
    vi phạm luôn bắt đầu PENDING_REVIEW, HSE xác nhận người trên ERP.
  - độ tin cậy 0..1 -> 0..100 (numeric(5,2)); box pixel -> % khung hình.
  - thời gian luôn có múi giờ (timestamptz).
  - số áo: chỉ dùng trên máy (ERP bỏ ppe_vest / ppe_linking, CR-01).
"""
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple

ERP_TYPES = {
    "missing_helmet": ("NO_HARD_HAT",),
    "missing_vest": ("NO_VEST",),
    "missing_both": ("NO_HARD_HAT_AND_VEST",),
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


def similarity(score: Optional[float]) -> Optional[float]:
    """Độ giống khuôn mặt -> numeric(4,3) trong 0..1 (ERP violation.suggestion_similarity)."""
    if score is None:
        return None
    return round(min(1.0, max(0.0, float(score))), 3)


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


def snapshot_object(kind: str, ts: datetime, event_id: str) -> str:
    """Đường dẫn object trong bucket: <kind>/<YYYY-MM-DD>/<event_id>.jpg."""
    return f"{kind}/{ts.strftime('%Y-%m-%d')}/{event_id}.jpg"


def violation_rows(*, local_id: str, local_type: str, ts: datetime, confidence: float,
                   bbox, frame_size: Tuple[int, int], camera_code: str,
                   local_snapshot: Optional[str], suggested_user_id: Optional[int] = None,
                   suggestion_similarity: Optional[float] = None) -> List[Tuple[str, dict]]:
    """Một vi phạm cục bộ -> [(event_id, payload)] cho sự kiện outbox "violation" (luôn đúng 1 dòng).
    Gợi ý người chỉ gửi khi có cả mã người lẫn độ giống (0..1).

    local_id       : Violation.id
    local_type     : "missing_helmet" | "missing_vest" | ...
    confidence     : 0..1 (gửi đi thành 0..100)
    bbox           : pixel (gửi đi thành % khung hình); frame_size : (rộng, cao)
    local_snapshot : đường dẫn ảnh trên máy, để tải lên sau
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
            "suggested_user_id": int(suggested_user_id) if suggested_user_id is not None else None,
            "suggestion_similarity": similarity(suggestion_similarity) if suggested_user_id is not None else None,
            "local_id": local_id,
        }
        out.append((eid, payload))
    return out

