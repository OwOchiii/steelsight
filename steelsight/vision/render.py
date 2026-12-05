"""Vẽ box/tên/nhãn vi phạm lên frame (BGR)."""
from typing import Dict, List, Optional, Set, Tuple

import cv2
import numpy as np

from steelsight.core import config
from steelsight.core.domain import Detection, ViolationType
from steelsight.people.faceid import ascii_fold

BBox = Tuple[int, int, int, int]
_GREEN = (0, 200, 0)
_RED = (0, 0, 255)
_ORANGE = (255, 180, 0)
_CYAN = (230, 200, 40)
_FONT = cv2.FONT_HERSHEY_SIMPLEX


def _label(out, text, x, y, color, scale=0.5, thick=1):
    (tw, th), _ = cv2.getTextSize(text, _FONT, scale, thick)
    cv2.rectangle(out, (x, y - th - 6), (x + tw + 6, y), color, -1)
    cv2.putText(out, text, (x + 3, y - 4), _FONT, scale, (255, 255, 255), thick)


def draw_frame(
    frame_bgr: np.ndarray,
    detections: List[Detection],
    persons: List[Tuple[BBox, int]],
    person_violations: Dict[int, Dict[ViolationType, float]],
    detector,
    identities: Optional[Dict[int, dict]] = None,
    vest_info: Optional[Dict[int, dict]] = None,
    out_width: int = 0,
) -> np.ndarray:
    """Vẽ lên BẢN SAO của frame. out_width > 0: thu nhỏ TRƯỚC rồi vẽ (toạ độ được nhân theo),
    rẻ hơn nhiều so với vẽ trên frame lớn rồi mới thu nhỏ, và chữ/nét giữ đúng cỡ trên stream."""
    h, w = frame_bgr.shape[:2]
    if out_width and w > out_width:
        f = out_width / float(w)
        out = cv2.resize(frame_bgr, (int(out_width), max(1, int(h * f))), interpolation=cv2.INTER_AREA)
    else:
        f = 1.0
        out = frame_bgr.copy()

    def sc(b):
        if f == 1.0:
            return tuple(int(v) for v in b[:4])
        return tuple(int(v * f) for v in b[:4])

    person_cls = detector.person_cls_id
    identities = identities or {}
    vest_info = vest_info or {}

    # PPE boxes (không phải person)
    for d in detections:
        if d.cls_id == person_cls:
            continue
        color = detector.color_for(d.name)
        is_viol = detector.violation_type(d.cls_id) is not None
        thick = 3 if is_viol else 1
        x1, y1, x2, y2 = sc(d.bbox)
        cv2.rectangle(out, (x1, y1), (x2, y2), color, thick)
        _label(out, f"{d.name} {int(d.conf*100)}%", x1, y1, color,
               scale=0.5 if is_viol else 0.45)

    # Person boxes + tên / số áo + trạng thái (không hiện ID theo dõi)
    for bbox, pid in persons:
        x1, y1, x2, y2 = sc(bbox)
        vtypes = person_violations.get(pid, {})
        bad = bool(vtypes)
        color = _RED if bad else _GREEN
        cv2.rectangle(out, (x1, y1), (x2, y2), color, 3 if bad else 2)
        lbl = ""
        ident = identities.get(pid) or {}
        vi = vest_info.get(pid) or {}
        if vi.get("vest_number"):
            lbl += f" #{vi['vest_number']}"
        if ident.get("worker_id"):
            lbl += " " + ascii_fold(ident.get("name") or ident["worker_id"])
        elif vi.get("worker_id"):
            lbl += " " + ascii_fold(vi.get("name") or vi["worker_id"])
        elif ident.get("unknown"):
            lbl += " Unknown"
        fb = ident.get("face_bbox")
        if fb:
            fx1, fy1, fx2, fy2 = sc(fb)
            cv2.rectangle(out, (fx1, fy1), (fx2, fy2), _CYAN, 1)
            dbg = ident.get("debug")
            if dbg and config.FACE_DEBUG_OVERLAY:
                # Chẩn đoán: "An02 0.41 yaw 12" (giống nhất, điểm, góc) hoặc "yaw 58 skip".
                _label(out, ascii_fold(dbg), fx1, fy2 + 18, _CYAN, scale=0.45, thick=1)
        if config.VEST_OCR_DEBUG and vi.get("ocr_debug"):
            # Chẩn đoán OCR: mọi số đọc được + độ tin cậy, vd "OCR 4:0.62 3:0.41" (- = không thấy gì).
            _label(out, f"OCR {vi['ocr_debug']}"[:48], x1, y2 - 4, _ORANGE, scale=0.45, thick=1)
        if bad:
            parts = []
            if ViolationType.MISSING_HELMET in vtypes:
                parts.append("Thieu mu")
            if ViolationType.MISSING_VEST in vtypes:
                parts.append("Thieu ao")
            if parts:
                lbl += " " + "+".join(parts)
        if lbl:
            _label(out, lbl.strip(), x1, y1, color, scale=0.6, thick=2)
    return out


def to_display_rgb(bgr: np.ndarray, target_w: int) -> np.ndarray:
    """Downscale + BGR->RGB cho UI (chạy ở worker, không block main thread)."""
    h, w = bgr.shape[:2]
    if w > target_w:
        s = target_w / float(w)
        bgr = cv2.resize(bgr, (target_w, max(1, int(h * s))), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
