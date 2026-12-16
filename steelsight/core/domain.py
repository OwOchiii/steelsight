"""Model dữ liệu: vi phạm + box nhận diện (SteelSight v3)."""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple


class ViolationType(str, Enum):
    MISSING_HELMET = "missing_helmet"
    MISSING_VEST = "missing_vest"
    MISSING_BOTH = "missing_both"
    INTRUDER = "intruder"          # bản cũ: chỉ còn trong lịch sử; ERP: NO_VEST, HSE xác nhận người lạ


class Severity(str, Enum):
    WARNING = "warning"     # thiếu 1 loại
    CRITICAL = "critical"   # thiếu cả hai


_LABEL_VI = {
    ViolationType.MISSING_HELMET: "Thiếu mũ bảo hộ",
    ViolationType.MISSING_VEST: "Thiếu áo phản quang",
    ViolationType.MISSING_BOTH: "Thiếu cả mũ và áo",
    ViolationType.INTRUDER: "Người lạ xâm nhập",
}


@dataclass
class Violation:
    """Một vi phạm đã được xác nhận (đủ thời gian thiếu mũ / áo). SafetyMonitor tạo ra, rồi đi tới SQLite, ERP và màn hình."""
    id: str  # UUID tạo trên máy này, vd "3f2a..."; cũng dùng để suy ra event_id gửi ERP
    violation_type: ViolationType  # thiếu gì: MISSING_HELMET | MISSING_VEST | ...
    confidence: float  # 0..1, điểm box NoHelmet / NoVest; không có box đó thì = CONFIDENCE_THRESHOLD
    timestamp: datetime  # giờ máy lúc ghi vi phạm
    bbox: Optional[Tuple[int, int, int, int]] = None  # box NGƯỜI (x1, y1, x2, y2), pixel trên frame nhỏ
    location: Optional[str] = None  # tên khu vực ERP, chưa có thì tên camera, vd "Khu B"
    person_id: Optional[int] = None  # track ID tạm (pid) của tracker — KHÔNG phải mã nhân viên
    evidence_path: Optional[str] = None  # đường dẫn ảnh bằng chứng trên đĩa; None = không lưu
    worker_id: Optional[str] = None      # GỢI Ý người (id nhân viên, khuôn mặt khớp), None = không có
    worker_name: Optional[str] = None    # tên người được gợi ý — HSE xác nhận trên ERP (BR-47, BR-48)
    subject_type: Optional[str] = None   # suggested | unknown (bản cũ: worker | vest | intruder)
    identity_source: Optional[str] = None  # face | none
    spoken: bool = False                 # đã đọc TTS trên loa máy chủ (browser không đọc lại)
    camera_code: Optional[str] = None    # mã camera ERP (camera.camera_code)
    frame_size: Optional[Tuple[int, int]] = None   # (rộng, cao) khung hình -> box theo %
    suggestion_similarity: Optional[float] = None  # độ giống khuôn mặt 0..1 của người được gợi ý

    @property
    def severity(self) -> Severity:
        if self.violation_type in (ViolationType.MISSING_BOTH, ViolationType.INTRUDER):
            return Severity.CRITICAL
        return Severity.WARNING

    @property
    def label_vi(self) -> str:
        return _LABEL_VI.get(self.violation_type, "Vi phạm")

    def to_event(self) -> dict:
        """Payload JSON đẩy ra WebSocket cho browser."""
        import os
        from steelsight.core import config
        # Ảnh lưu dạng evidence/<năm>/<ngày>/<ảnh>.jpg -> dựng URL theo đường dẫn
        # tương đối so với EVIDENCE_DIR (khớp mọi mức thư mục), dùng "/" cho web.
        ev_url = None
        if self.evidence_path:
            rel = os.path.relpath(self.evidence_path, config.EVIDENCE_DIR).replace(os.sep, "/")
            ev_url = f"/evidence/{rel}"
        return {
            "id": self.id,
            "type": self.violation_type.value,
            "label": self.label_vi,
            "severity": self.severity.value,
            "time": self.timestamp.strftime("%H:%M:%S"),
            "ts_iso": self.timestamp.isoformat(),
            "camera": self.location,
            "person_id": self.person_id,
            "confidence": round(float(self.confidence), 2),
            "evidence": ev_url,
            "worker_id": self.worker_id,
            "worker_name": self.worker_name,
            "subject_type": self.subject_type,
            "identity_source": self.identity_source,
            "suggestion_similarity": (round(float(self.suggestion_similarity), 3)
                                      if self.suggestion_similarity is not None else None),
            "spoken": bool(self.spoken),
        }


@dataclass
class Detection:
    """Một box nhận diện thô từ model.

    Tạo ở Detector.predict_batch(); chỉ nằm trong RAM, không ghi CSDL. Vd: Detection(4, "Person", 0.91, (350, 200, 450, 700)).
    """
    cls_id: int  # số thứ tự class trong model, vd 4 (xem Detector.names)
    name: str  # tên class: Helmet | NoHelmet | Vest | NoVest | Person
    conf: float  # YOLO chắc bao nhiêu, 0..1
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2) pixel: góc trên-trái, góc dưới-phải
