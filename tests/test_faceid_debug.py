"""Chẩn đoán nhận diện mặt: dưới khung mặt hiện người giống nhất + điểm + góc, hoặc lý do bỏ qua."""
import time

import numpy as np
from insightface.app.common import Face

from steelsight.people.faceid import FaceService


class _Store:
    worker_count = 1

    def __init__(self, score):
        self.score = score

    def match(self, emb):
        return ("5", "Nguyen Vu An", self.score)

    def name_of(self, wid):
        return "Nguyen Vu An"

    def code_of(self, wid):
        return "An02"


class _Rec:
    ready = True
    status = "ready"

    def __init__(self, yaw, with_embedding):
        self.yaw, self.with_embedding = yaw, with_embedding

    def load_async(self):
        pass

    def largest_face(self, img, det_size, min_px, max_yaw=None):
        f = Face(bbox=np.array([10, 10, 60, 70], np.float32), kps=np.zeros((5, 2)), det_score=0.9)
        f.yaw = self.yaw
        if self.with_embedding:
            f.embedding = np.ones(512, np.float32)
        return f


def _run(cfg, rec, score, **extra):
    cfg(**{"FACE_ID_ENABLED": True, "FACE_MATCH_THRESHOLD": 0.45, "FACE_CONFIRM_HITS": 2,
           "FACE_UNKNOWN_HITS": 3, "FACE_MAX_YAW": 45.0, **extra})
    s = FaceService(_Store(score), None)
    s.recognizer = rec
    s.start()
    try:
        frame = np.zeros((480, 640, 3), np.uint8)
        person = [((200, 50, 400, 450), 1)]
        s.update(0, frame, person, time.time())
        deadline = time.time() + 3
        while time.time() < deadline:
            out = s.update(0, frame, person, time.time())
            if out[1]["debug"]:
                return out[1]
            time.sleep(0.02)
        raise AssertionError("worker produced no result")
    finally:
        s.stop()


def test_low_score_shows_closest_worker_and_score(cfg):
    out = _run(cfg, _Rec(yaw=12.0, with_embedding=True), score=0.41)
    assert out["debug"] == "An02 0.41 yaw 12"
    assert out["worker_id"] is None and out["unknown"] is False   # 1 lần dưới ngưỡng chưa phải "lạ"


def test_turned_face_is_still_matched_and_can_confirm(cfg):
    out = _run(cfg, _Rec(yaw=58.0, with_embedding=True), score=0.62)
    assert out["debug"] == "An02 0.62 yaw 58"


def test_turned_face_that_fails_does_not_count_as_unknown(cfg):
    # Một lần trượt đã đủ thành "lạ" (FACE_UNKNOWN_HITS=1) — nhưng mặt nghiêng thì không tính.
    out = _run(cfg, _Rec(yaw=58.0, with_embedding=True), score=0.30, FACE_UNKNOWN_HITS=1)
    assert out["debug"] == "An02 0.30 yaw 58" and out["unknown"] is False


def test_frontal_face_that_fails_does_count_as_unknown(cfg):
    out = _run(cfg, _Rec(yaw=10.0, with_embedding=True), score=0.30, FACE_UNKNOWN_HITS=1)
    assert out["debug"] == "An02 0.30 yaw 10" and out["unknown"] is True
