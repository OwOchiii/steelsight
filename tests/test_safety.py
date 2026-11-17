"""SafetyMonitor: quick spoken reminder first, named violation (stored) only after the long timer."""
import pytest

from steelsight.core.domain import ViolationType
from steelsight.safety.monitor import CooldownBook, SafetyMonitor, reminder_text, speech_text

PERSON = (100, 100, 300, 700)


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)
        return True


@pytest.fixture
def mon(cfg):
    cfg(EARLY_WARNING_ENABLED=True, EARLY_WARNING_SECONDS=1.5, HELMET_MISSING_SECONDS=10.0,
        VEST_MISSING_SECONDS=10.0, VIOLATION_COOLDOWN_SECONDS=60.0, SAFETY_MIN_PERSON_PX=40)
    sp = FakeSpeaker()
    return SafetyMonitor("Khu B", 1, CooldownBook(), sp), sp


def step(m, t, helmet=False, vest=True, worker="7", name="W007"):
    ppe = {1: {**({"helmet": 0.9} if helmet else {}), **({"vest": 0.9} if vest else {})}}
    vi = {1: {"vest_number": "12", "has_vest_box": vest, "worker_id": worker, "name": name,
              "link": {"worker_id": worker, "user_id": int(worker)} if worker else None}}
    return m.process([(PERSON, 1)], ppe, {}, {}, vi, None, None, t)


def run(m, t0, t1, dt=0.5, **kw):
    out, t = [], t0
    while t <= t1 + 1e-9:
        out += step(m, t, **kw)
        t += dt
    return out


def test_reminder_comes_fast_and_only_once_then_named_violation_at_10s(mon):
    m, sp = mon
    assert run(m, 0.0, 1.0) == [] and sp.said == []
    assert run(m, 1.5, 9.5) == []                      # nothing stored before 10 s
    assert sp.said == [reminder_text({"helmet"})] == ["Vui lòng đội mũ bảo hộ."]
    viols = run(m, 10.0, 10.0)
    assert [v.violation_type for v in viols] == [ViolationType.MISSING_HELMET]
    assert sp.said[-1] == "Cảnh báo! Công nhân W007 không đội mũ bảo hộ."
    assert viols[0].worker_name == "W007" and viols[0].spoken


def test_putting_the_hat_on_after_the_reminder_means_no_violation(mon):
    m, sp = mon
    run(m, 0.0, 3.0)                                    # reminded at 1.5 s
    assert run(m, 3.5, 30.0, helmet=True) == []
    assert sp.said == ["Vui lòng đội mũ bảo hộ."]


def test_taking_it_off_again_gets_a_new_reminder(mon):
    m, sp = mon
    run(m, 0.0, 2.0)
    run(m, 2.5, 3.0, helmet=True)
    run(m, 3.5, 5.5)
    assert sp.said == ["Vui lòng đội mũ bảo hộ.", "Vui lòng đội mũ bảo hộ."]


def test_missing_both_gets_the_combined_reminder(mon):
    m, sp = mon
    run(m, 0.0, 2.0, vest=False)
    assert sp.said == ["Vui lòng đội mũ bảo hộ và mặc áo phản quang."]


def test_reminder_can_be_switched_off(mon, cfg):
    m, sp = mon
    cfg(EARLY_WARNING_ENABLED=False)
    run(m, 0.0, 5.0)
    assert sp.said == []


def test_violation_sentences_name_the_person():
    assert speech_text(ViolationType.MISSING_VEST, "worker", "W007", None, "Khu B") == \
        "Cảnh báo! Công nhân W007 không mặc áo phản quang."
    assert speech_text(ViolationType.MISSING_HELMET, "vest", None, "12", "Khu B") == \
        "Cảnh báo! Người mặc áo số 12 không đội mũ bảo hộ."


def test_video_paints_missing_vest_after_one_second_without_a_vest_box(mon, cfg):
    cfg(VEST_DISPLAY_SECONDS=1.0)
    m, _ = mon
    step(m, 0.0, helmet=True, vest=True)
    assert m.display == {}
    step(m, 0.5, helmet=True, vest=False)          # 1 frame sót -> chưa tô đỏ
    assert m.display == {}
    step(m, 1.1, helmet=True, vest=False)
    assert m.display == {1: {ViolationType.MISSING_VEST}}
    step(m, 1.5, helmet=True, vest=True)           # mặc lại -> hết đỏ ngay
    assert m.display == {}


def test_far_away_person_is_never_painted(mon, cfg):
    cfg(VEST_DISPLAY_SECONDS=1.0)
    m, _ = mon
    tiny = (100, 100, 120, 130)                    # cao 30 px < SAFETY_MIN_PERSON_PX
    for t in (0.0, 1.0, 2.0, 3.0):
        m.process([(tiny, 1)], {}, {}, {}, {}, None, None, t)
    assert m.display == {}
