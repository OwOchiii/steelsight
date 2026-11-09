"""
Logic cảnh báo: gắn box vi phạm (NoHelmet/NoVest) vào người đang được track,
gộp 'thiếu cả hai', dedup + throttle, và sinh bản ghi Violation kèm ảnh bằng chứng.
"""
import uuid
from datetime import datetime
from typing import Callable, Dict, List, Optional, Set, Tuple

import numpy as np

from steelsight.core import config as settings
from steelsight.core.domain import Detection, Violation, ViolationType

BBox = Tuple[int, int, int, int]


def _overlap_score(a: BBox, b: BBox) -> float:
    """IoU + thưởng nếu tâm a nằm trong b (gắn box nhỏ vào người)."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    acx, acy = (ax1 + ax2) // 2, (ay1 + ay2) // 2
    inside = bx1 <= acx <= bx2 and by1 <= acy <= by2
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    aa = max(1, (ax2 - ax1) * (ay2 - ay1))
    ab = max(1, (bx2 - bx1) * (by2 - by1))
    iou = inter / (aa + ab - inter) if (aa + ab - inter) > 0 else 0.0
    return iou + (1.0 if inside else 0.0)


def associate_violations(
    detections: List[Detection],
    persons: List[Tuple[BBox, int]],
    vtype_func: Callable[[int], Optional[ViolationType]],
) -> Dict[int, Dict[ViolationType, float]]:
    """
    persons: [(bbox, track_id), ...]. Trả về {track_id: {ViolationType: confidence}}.
    Mỗi box vi phạm gắn vào NGƯỜI có overlap cao nhất; giữ confidence CAO NHẤT mỗi loại.
    """
    result: Dict[int, Dict[ViolationType, float]] = {}
    viol_dets = [(d, vtype_func(d.cls_id)) for d in detections]
    viol_dets = [(d, vt) for d, vt in viol_dets if vt is not None]

    for d, vt in viol_dets:
        best_pid, best = None, -1.0
        for bbox, pid in persons:
            s = _overlap_score(d.bbox, bbox)
            if s > best:
                best, best_pid = s, pid
        if best_pid is not None and best >= 0.02:
            cur = result.setdefault(best_pid, {})
            if d.conf > cur.get(vt, 0.0):
                cur[vt] = d.conf

    # Suy luận thiếu áo: người không có Vest che vùng thân nhưng gần box NoVest.
    if settings.TORSO_VEST_INFERENCE:
        vests = [d.bbox for d in detections if "vest" == d.name.lower().replace("-", "").replace("_", "")]
        novests = [(d.bbox, d.conf) for d in detections
                   if d.name.lower().replace("-", "").replace("_", "") == "novest"]
        for bbox, pid in persons:
            if ViolationType.MISSING_VEST in result.get(pid, {}):
                continue
            x1, y1, x2, y2 = bbox
            torso = (x1, int(y1 + 0.35 * (y2 - y1)), x2, y2)
            has_vest = any(_overlap_score(v, torso) >= 0.05 for v in vests)
            near = [c for nv, c in novests if _overlap_score(nv, bbox) >= 0.02]
            if not has_vest and near:
                result.setdefault(pid, {})[ViolationType.MISSING_VEST] = max(near)
    return result


def associate_ppe(
    detections: List[Detection],
    persons: List[Tuple[BBox, int]],
) -> Dict[int, Dict[str, float]]:
    """
    Gắn box PPE DƯƠNG TÍNH (Helmet / Vest) vào người -> {track_id: {"helmet": conf, "vest": conf}}.
    Dùng cho chấm công: KHÔNG có box NoHelmet chưa chắc là đang đội mũ, nên cần bằng chứng
    dương tính. Chỉ gắn khi TÂM box PPE nằm trong box người (overlap >= 1.0).
    Mũ còn phải nằm ở PHẦN ĐẦU (HELMET_HEAD_ZONE phía trên của box người): mũ cầm trên tay /
    kẹp nách cũng nằm trong box người nhưng KHÔNG được tính là đang đội.
    """
    head_zone = float(settings.HELMET_HEAD_ZONE)
    out: Dict[int, Dict[str, float]] = {}
    for d in detections:
        key = d.name.lower().replace("-", "").replace("_", "").replace(" ", "")
        if key not in ("helmet", "vest"):
            continue
        cy = (d.bbox[1] + d.bbox[3]) / 2.0
        best_pid, best = None, -1.0
        for bbox, pid in persons:
            if key == "helmet" and cy > bbox[1] + head_zone * (bbox[3] - bbox[1]):
                continue
            s = _overlap_score(d.bbox, bbox)
            if s > best:
                best, best_pid = s, pid
        if best_pid is not None and best >= 1.0:
            cur = out.setdefault(best_pid, {})
            if d.conf > cur.get(key, 0.0):
                cur[key] = d.conf
    return out


def resulting_types(vtypes) -> List[ViolationType]:
    """Gộp helmet+vest -> BOTH; còn lại giữ nguyên."""
    if ViolationType.MISSING_HELMET in vtypes and ViolationType.MISSING_VEST in vtypes:
        return [ViolationType.MISSING_BOTH]
    return [t for t in (ViolationType.MISSING_HELMET, ViolationType.MISSING_VEST) if t in vtypes]


class CameraViolationState:
    """Trạng thái dedup/throttle + sinh Violation cho MỘT camera."""

    def __init__(self, location: str):
        self.location = location
        self._notified: Dict[int, Set[ViolationType]] = {}
        self._last_emit: Dict[Tuple[int, ViolationType], float] = {}
        self._last_seen: Dict[int, int] = {}
        self._frame_idx = 0

    def process(
        self,
        person_violations: Dict[int, Dict[ViolationType, float]],
        active_pids: List[int],
        frame_bgr: Optional[np.ndarray],
        person_bbox_by_id: Dict[int, BBox],
        evidence_saver: Optional[Callable] = None,
        now_wall: float = 0.0,
    ) -> List[Violation]:
        self._frame_idx += 1
        throttle = float(settings.VIOLATION_THROTTLE_SECONDS)
        new: List[Violation] = []

        for pid in active_pids:
            self._last_seen[pid] = self._frame_idx
        for pid in person_violations:
            self._last_seen[pid] = self._frame_idx

        for pid, vtypes in person_violations.items():
            self._notified.setdefault(pid, set())
            for rtype in resulting_types(vtypes):
                if rtype in self._notified[pid]:
                    continue
                if rtype in (ViolationType.MISSING_HELMET, ViolationType.MISSING_VEST) \
                        and ViolationType.MISSING_BOTH in self._notified[pid]:
                    continue
                key = (pid, rtype)
                last = self._last_emit.get(key)
                if last is not None and (now_wall - last) < throttle:
                    continue

                # Confidence THẬT từ box vi phạm; 'thiếu cả hai' lấy min (thận trọng).
                if rtype == ViolationType.MISSING_BOTH:
                    conf = min(vtypes.get(ViolationType.MISSING_HELMET, 0.0),
                               vtypes.get(ViolationType.MISSING_VEST, 0.0))
                else:
                    conf = float(vtypes.get(rtype, 0.0))
                if conf <= 0.0:
                    conf = float(settings.CONFIDENCE_THRESHOLD)

                bbox = person_bbox_by_id.get(pid)
                ev_path = None
                if evidence_saver and frame_bgr is not None and bbox is not None:
                    ev_path = evidence_saver(frame_bgr, bbox, rtype, self.location, pid)

                self._notified[pid].add(rtype)
                if rtype == ViolationType.MISSING_BOTH:
                    self._notified[pid].update(
                        (ViolationType.MISSING_HELMET, ViolationType.MISSING_VEST))
                self._last_emit[key] = now_wall

                new.append(Violation(
                    id=str(uuid.uuid4()),
                    violation_type=rtype,
                    confidence=conf,
                    timestamp=datetime.now(),
                    bbox=bbox,
                    location=self.location,
                    person_id=pid,
                    evidence_path=ev_path,
                ))
        self._cleanup()
        return new

    def _cleanup(self):
        max_age = int(settings.PERSON_STALE_FRAMES)
        stale = [pid for pid, seen in self._last_seen.items()
                 if self._frame_idx - seen > max_age]
        for pid in stale:
            self._last_seen.pop(pid, None)
            self._notified.pop(pid, None)
        if stale or len(self._last_emit) > 4000:
            ss = set(stale)
            self._last_emit = {k: v for k, v in self._last_emit.items() if k[0] not in ss}
