"""
Gắn box nhận diện vào người đang được track:
  - associate_violations: box NoHelmet / NoVest -> {track_id: {loại: confidence}};
  - associate_ppe: box Helmet / Vest dương tính -> {track_id: {"helmet"/"vest": confidence}}.
Luật thời gian sinh vi phạm nằm ở safety/monitor.py (SRS BR-40 .. BR-45).
"""
from typing import Callable, Dict, List, Optional, Tuple


from steelsight.core import config as settings
from steelsight.core.domain import Detection, ViolationType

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
    """persons: [(bbox, track_id), ...]. Trả về {track_id: {ViolationType: confidence}}.
    Mỗi box vi phạm gắn vào NGƯỜI có overlap cao nhất; giữ confidence CAO NHẤT mỗi loại.

    detections : [Detection] của frame
    vtype_func : hàm cls_id -> ViolationType | None (Detector.violation_type)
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
    """Gắn box PPE DƯƠNG TÍNH (Helmet / Vest) vào người -> {track_id: {"helmet": conf, "vest": conf}}.
    Dùng cho chấm công: KHÔNG có box NoHelmet chưa chắc là đang đội mũ, nên cần bằng chứng
    dương tính. Chỉ gắn khi TÂM box PPE nằm trong box người (overlap >= 1.0).
    Mũ còn phải nằm ở PHẦN ĐẦU (HELMET_HEAD_ZONE phía trên của box người): mũ cầm trên tay /
    kẹp nách cũng nằm trong box người nhưng KHÔNG được tính là đang đội.

    detections : [Detection] của frame; persons : [(bbox, pid)]
    Vd trả {1: {"helmet": 0.88}} = người 1 đang đội mũ, không thấy áo.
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
