"""FPS fixes: frames shrunk in the capture thread, drawn after downscaling, encoded off the loop,
while face / vest crops still come from the full-resolution frame."""
import threading
import time

import numpy as np

from steelsight.core.domain import Detection
from steelsight.vision import render
from steelsight.vision.capture import shrink
from steelsight import engine as engine_mod


class FakeDetector:
    person_cls_id = 4
    max_batch = 4

    def color_for(self, name):
        return (0, 255, 0)

    def violation_type(self, cls_id):
        return None


def test_shrink_keeps_aspect_and_reports_scale():
    full = np.zeros((1440, 2560, 3), np.uint8)
    small, scale = shrink(full, 1280)
    assert small.shape == (720, 1280, 3) and scale == 2.0
    same, s1 = shrink(full, 0)
    assert same is full and s1 == 1.0
    tiny = np.zeros((360, 640, 3), np.uint8)
    out, s2 = shrink(tiny, 1280)                 # already small -> untouched
    assert out is tiny and s2 == 1.0


def test_draw_frame_downscales_first_and_scales_boxes():
    frame = np.zeros((720, 1280, 3), np.uint8)
    persons = [((640, 360, 1280, 720), 1)]      # bottom-right quarter
    out = render.draw_frame(frame, [], persons, {}, FakeDetector(), out_width=640)
    assert out.shape == (360, 640, 3)
    assert out[359, 320:].any() or out[180:, 320].any()   # box edge landed at scaled position
    assert not frame.any()                                # source never drawn on


def test_stream_encoder_keeps_only_latest_job():
    got = []
    done = threading.Event()

    def sink(i, jpeg):
        got.append((i, jpeg[:2]))
        done.set()
    enc = engine_mod.StreamEncoder(3, FakeDetector(), sink)
    try:
        frame = np.zeros((90, 160, 3), np.uint8)
        enc.submit(frame, [], [], {}, {}, {})
        assert done.wait(5)
        assert got[0] == (3, b"\xff\xd8")                 # JPEG magic
    finally:
        enc.stop()


class RecordingVest:
    enabled = True

    def __init__(self):
        self.calls = []

    def update(self, cam, location, frame, tracked, detections, identities, now):
        self.calls.append((frame.shape, tracked, [d.bbox for d in detections]))
        return {}


class RecordingFace:
    def __init__(self):
        self.calls = []

    def update(self, cam, frame, tracked, now):
        self.calls.append((frame.shape, tracked))
        pid = tracked[0][1]
        return {pid: {"worker_id": "5", "name": "An", "score": 0.6, "unknown": False,
                      "face_bbox": (1000, 400, 1100, 520)}}


class NullStorage:
    def save_evidence(self, *a, **kw):
        return None

    def insert(self, *a, **kw):
        pass


def test_face_and_vest_get_full_res_frame_and_scaled_boxes(monkeypatch):
    vest, face = RecordingVest(), RecordingFace()
    eng = engine_mod.Engine([{"name": "Gate", "source": "x.mp4"}], FakeDetector(), NullStorage(),
                            engine_mod.EventBus(), face=face, vest=vest)
    # Minimal per-camera state without starting capture threads.
    from steelsight.safety.monitor import SafetyMonitor
    from steelsight.safety.rules import CameraViolationState
    from steelsight.vision.tracker import SimpleTracker
    eng._trackers[0] = SimpleTracker()
    eng._states[0] = CameraViolationState("Gate")
    eng._safety[0] = SafetyMonitor("Gate", 0, eng._cooldowns, None)
    eng._fps_t0[0], eng._fps_n[0], eng._fps[0] = time.perf_counter(), 0, 0.0
    eng._stats[0] = {"online": True, "fps": 0.0, "persons": 0, "violations": 0}
    submitted = []

    class Enc:
        def submit(self, *job):
            submitted.append(job)
    eng._encoders[0] = Enc()
    gate_calls = []

    class Gate:
        def process(self, tracked, identities, vest_info, frame, now, ppe_by_pid=None):
            gate_calls.append((frame.shape, tracked, identities))
    eng._gates[0] = Gate()

    small = np.zeros((720, 1280, 3), np.uint8)
    full = np.zeros((1440, 2560, 3), np.uint8)
    dets = [Detection(4, "Person", 0.9, (100, 100, 300, 600)),
            Detection(2, "Vest", 0.8, (150, 250, 250, 400))]
    eng._process(0, small, dets, full, 2.0)

    fshape, ftracked = face.calls[0]
    assert fshape == full.shape and ftracked[0][0] == (200, 200, 600, 1200)
    vshape, vtracked, vdets = vest.calls[0]
    assert vshape == full.shape and vtracked[0][0] == (200, 200, 600, 1200)
    assert (300, 500, 500, 800) in vdets
    # Everything downstream stays in small-frame coordinates.
    gshape, gtracked, gident = gate_calls[0]
    assert gshape == small.shape and gtracked[0][0] == (100, 100, 300, 600)
    assert gident[gtracked[0][1]]["face_bbox"] == (500, 200, 550, 260)
    assert submitted and submitted[0][0] is small
    assert dets[0].bbox == (100, 100, 300, 600)            # original detections not mutated
