"""
SimpleTracker — tracker IoU nhẹ, mỗi camera một bộ.
Mục tiêu: gán ID ổn định cho từng người để dedup cảnh báo (mỗi người báo 1 lần/loại).
Không phụ thuộc ByteTrack/ultralytics version -> ổn định, chạy CPU rất nhanh.

Thuật toán: greedy IoU matching + tuổi track (age). Đủ tốt cho giám sát PPE
(người di chuyển chậm, camera cố định).
"""
from typing import Dict, List, Tuple

from steelsight.core import config as settings

BBox = Tuple[int, int, int, int]


def iou(a: BBox, b: BBox) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter == 0:
        return 0.0
    area_a = max(1, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1, (bx2 - bx1) * (by2 - by1))
    return inter / (area_a + area_b - inter)


class _Track:
    __slots__ = ("id", "bbox", "age", "hits")

    def __init__(self, tid: int, bbox: BBox):
        self.id = tid
        self.bbox = bbox
        self.age = 0      # số frame chưa thấy lại
        self.hits = 1


class SimpleTracker:
    """Tracker cho 1 camera. Gọi update(person_bboxes) mỗi frame detect."""

    def __init__(self):
        self._tracks: List[_Track] = []
        self._next_id = 1

    def update(self, person_bboxes: List[BBox]) -> List[Tuple[BBox, int]]:
        """
        Nhận danh sách bbox người trong frame, trả về [(bbox, track_id), ...]
        theo đúng thứ tự person_bboxes.
        """
        iou_thr = float(settings.TRACK_IOU_THRESHOLD)
        max_age = int(settings.TRACK_MAX_AGE)

        assigned = [-1] * len(person_bboxes)
        used_tracks = set()

        # Ma trận điểm IoU (det, track) -> sắp theo điểm giảm dần, ghép greedy.
        candidates = []
        for di, det in enumerate(person_bboxes):
            for ti, tr in enumerate(self._tracks):
                s = iou(det, tr.bbox)
                if s >= iou_thr:
                    candidates.append((s, di, ti))
        candidates.sort(reverse=True)

        used_dets = set()
        for s, di, ti in candidates:
            if di in used_dets or ti in used_tracks:
                continue
            used_dets.add(di)
            used_tracks.add(ti)
            tr = self._tracks[ti]
            tr.bbox = person_bboxes[di]
            tr.age = 0
            tr.hits += 1
            assigned[di] = tr.id

        # Detection chưa ghép -> track mới
        for di, det in enumerate(person_bboxes):
            if assigned[di] == -1:
                tr = _Track(self._next_id, det)
                self._next_id += 1
                self._tracks.append(tr)
                used_tracks.add(len(self._tracks) - 1)
                assigned[di] = tr.id

        # Track không được ghép -> tăng tuổi, xoá nếu quá già
        survivors = []
        matched_ids = {assigned[di] for di in range(len(person_bboxes))}
        for tr in self._tracks:
            if tr.id in matched_ids:
                survivors.append(tr)
            else:
                tr.age += 1
                if tr.age <= max_age:
                    survivors.append(tr)
        self._tracks = survivors

        return [(person_bboxes[i], assigned[i]) for i in range(len(person_bboxes))]

    def reset(self):
        self._tracks.clear()
        self._next_id = 1
