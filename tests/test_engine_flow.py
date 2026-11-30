"""Engine._process wiring: gate events, SRS safety timers on every camera, face only as a suggestion."""
import numpy as np

from steelsight.core.domain import Detection, ViolationType
from steelsight.engine import Engine, EventBus
from steelsight.gate.monitor import GateLine, GateMonitor
from steelsight.people.identity import LinkBook
from steelsight.safety.monitor import CooldownBook, SafetyMonitor
from steelsight.vision.tracker import SimpleTracker


class FakeDetector:
    person_cls_id = 4
    names = ["Helmet", "NoHelmet", "Vest", "NoVest", "Person"]

    def violation_type(self, cls_id):
        return {1: ViolationType.MISSING_HELMET, 3: ViolationType.MISSING_VEST}.get(cls_id)

    def color_for(self, name):
        return (0, 255, 0)


class FakeFace:
    def __init__(self):
        self.calls = []

    def update(self, cam, frame, tracked, now):
        self.calls.append(cam)
        return {pid: {"worker_id": "7", "name": "W007", "score": 0.6} for _, pid in tracked}


class FakeStorage:
    def __init__(self):
        self.rows = []

    def insert(self, v):
        self.rows.append(v)

    def save_evidence(self, *a):
        return None


class FakeOutbox:
    def __init__(self):
        self.items = []

    def put(self, kind, payload, lane="db", event_id=None):
        self.items.append(kind)


def build(engine_db, cfg, cameras, face_on_ppe=True):
    cfg(HELMET_MISSING_SECONDS=0.0, VEST_MISSING_SECONDS=100.0, SAFETY_MIN_PERSON_PX=10,
        GATE_LINE_MARGIN=0.02, GATE_IDENTIFY_SECONDS=8.0, TTS_ENABLED=False, ALARM_SOUND=False,
        FACE_ON_PPE_CAMERAS=face_on_ppe)
    links = LinkBook(engine_db)
    out = FakeOutbox()
    sent = []
    face = FakeFace()

    def gate_factory(i, cam):
        if cam.get("role") != "gate":
            return None
        return GateMonitor(i, cam["name"], cam["code"], GateLine.from_config(cam["gate_line"]),
                           links, outbox=out)

    eng = Engine(cameras, FakeDetector(), FakeStorage(), EventBus(), face=face,
                 gate_factory=gate_factory, on_violation=sent.append)
    # What Engine.start() sets up, without opening cameras or threads.
    for i, cam in enumerate(cameras):
        eng._trackers[i] = SimpleTracker()
        eng._safety[i] = SafetyMonitor(cam["name"], i, CooldownBook(), None)
        eng._stats[i] = {"online": True, "fps": 0, "persons": 0, "violations": 0}
        eng._fps_t0[i], eng._fps_n[i], eng._fps[i] = 0.0, 0, 0.0
        g = gate_factory(i, cam)
        if g is not None:
            g.check_ppe = False                    # as Engine.start(): the gate doesn't look at PPE
            eng._gates[i] = g
    return eng, face, out, sent, links


CAMS = [
    {"name": "Cổng", "id": "G", "code": "CAM-GATE", "role": "gate",
     "gate_line": {"a": [0.5, 0.0], "b": [0.5, 1.0], "inside": [0.8, 0.5]}},
    {"name": "Khu B", "id": "B", "code": "CAM-B2", "role": "zone"},
]


def person(x):
    return Detection(cls_id=4, name="Person", conf=0.9, bbox=(x - 50, 200, x + 50, 700))


def walk_through_gate(eng):
    frame = np.zeros((1000, 1000, 3), np.uint8)
    steps = range(200, 721, 20)                    # walk across the gate line, a few px per frame
    for x in steps:
        eng._process(0, frame, [person(x), Detection(0, "Helmet", 0.9, (x - 20, 200, x + 20, 260)),
                                Detection(2, "Vest", 0.9, (x - 40, 320, x + 40, 520))])
    return frame, len(steps)


def test_gate_camera_checks_in_and_zone_camera_suggests_the_face(engine, cfg):
    eng, face, out, sent, links = build(engine, cfg, CAMS)
    frame, n = walk_through_gate(eng)
    assert face.calls == [0] * n
    assert "gate_in" in out.items
    assert links.list() == []                      # CR-01: no vest link is made at the gate

    eng._process(1, frame, [person(400), Detection(1, "NoHelmet", 0.77, (370, 200, 430, 260))])
    assert face.calls[-1] == 1                     # BR-47: face is compared on the PPE camera too
    v = sent[-1]
    assert v.violation_type == ViolationType.MISSING_HELMET
    assert v.camera_code == "CAM-B2" and v.frame_size == (1000, 1000)
    # Only a suggestion with its similarity; the ERP starts it PENDING_REVIEW with no person.
    assert v.identity_source == "face" and v.worker_id == "7" and v.suggestion_similarity == 0.6
    assert v.subject_type == "suggested"
    assert eng.storage.rows[-1] is v


def test_ppe_camera_without_face_matching_reports_no_suggestion(engine, cfg):
    eng, face, out, sent, links = build(engine, cfg, CAMS, face_on_ppe=False)
    frame, n = walk_through_gate(eng)
    eng._process(1, frame, [person(400), Detection(1, "NoHelmet", 0.77, (370, 200, 430, 260))])
    assert face.calls == [0] * n                   # face ran on the gate only
    v = sent[-1]
    assert v.worker_id is None and v.suggestion_similarity is None and v.identity_source == "none"


def test_a_gate_camera_reports_no_violation_and_keeps_only_person_boxes(engine, cfg):
    eng, face, out, sent, links = build(engine, cfg, CAMS)
    drawn = []
    eng._encoders[0] = type("Enc", (), {"submit": lambda self, frame, dets, *rest: drawn.append(dets)})()
    frame = np.zeros((1000, 1000, 3), np.uint8)
    for _ in range(5):
        eng._process(0, frame, [person(300), Detection(1, "NoHelmet", 0.9, (270, 200, 330, 260)),
                                Detection(3, "NoVest", 0.9, (260, 320, 340, 520))])
    assert sent == [] and eng.storage.rows == []   # no violation from the gate, whatever YOLO saw
    assert eng._stats[0]["violations"] == 0
    assert drawn and all(d.cls_id == 4 for dets in drawn for d in dets)   # only the person box is drawn


def test_the_gate_checks_in_without_waiting_for_a_helmet_or_vest(engine, cfg):
    eng, face, out, sent, links = build(engine, cfg, CAMS)
    cfg(GATE_REQUIRE_PPE=True, GATE_PPE_WAIT_SECONDS=30.0)
    frame = np.zeros((1000, 1000, 3), np.uint8)
    for x in range(200, 721, 20):                  # no helmet, no vest: still checked in at once
        eng._process(0, frame, [person(x)])
    assert out.items == ["gate_in"]
