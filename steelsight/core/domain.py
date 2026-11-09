"""Model dữ liệu: vi phạm + box nhận diện (SteelSight v3)."""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple


class ViolationType(str, Enum):
    MISSING_HELMET = "missing_helmet"
    MISSING_VEST = "missing_vest"
    MISSING_BOTH = "missing_both"
    INTRUDER = "intruder"          # không áo phản quang + không định danh được -> người lạ


class Severity(str, Enum):
    WARNING = "warning"     # thiếu 1 loại
    CRITICAL = "critical"   # thiếu cả hai / người lạ xâm nhập


_LABEL_VI = {
    ViolationType.MISSING_HELMET: "Thiếu mũ bảo hộ",
    ViolationType.MISSING_VEST: "Thiếu áo phản quang",
    ViolationType.MISSING_BOTH: "Thiếu cả mũ và áo",
    ViolationType.INTRUDER: "Người lạ xâm nhập",
}


@dataclass
class Violation:
    id: str
    violation_type: ViolationType
    confidence: float
    timestamp: datetime
    bbox: Optional[Tuple[int, int, int, int]] = None
    location: Optional[str] = None
    person_id: Optional[int] = None
    evidence_path: Optional[str] = None
    worker_id: Optional[str] = None      # mã nhân viên (nhận diện khuôn mặt), None = chưa rõ
    worker_name: Optional[str] = None
    vest_number: Optional[str] = None    # số in trên áo phản quang (EasyOCR), None = không đọc được
    subject_type: Optional[str] = None   # worker | vest | intruder | unknown
    identity_source: Optional[str] = None  # face | vest | none
    spoken: bool = False                 # đã đọc TTS trên loa máy chủ (browser không đọc lại)
    camera_code: Optional[str] = None    # mã camera ERP (camera.camera_code)
    frame_size: Optional[Tuple[int, int]] = None   # (rộng, cao) khung hình -> box theo %
    link: Optional[dict] = None          # liên kết áo đang hoạt động (LinkBook) nếu nhận ra bằng số áo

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
            "vest_number": self.vest_number,
            "subject_type": self.subject_type,
            "identity_source": self.identity_source,
            "spoken": bool(self.spoken),
        }


@dataclass
class Detection:
    """Một box nhận diện thô từ model."""
    cls_id: int
    name: str
    conf: float
    bbox: Tuple[int, int, int, int]
