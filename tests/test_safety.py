"""SafetyMonitor (SRS BR-41 .. BR-45, BR-47): reminder at 1.5 s, violation after 10 s / 3 s, 60 s cooldown,
one violation per missing item, and the face only as a suggestion."""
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
        VEST_MISSING_SECONDS=3.0, VIOLATION_COOLDOWN_SECONDS=60.0, SAFETY_MIN_PERSON_PX=40)
    sp = FakeSpeaker()
    return SafetyMonitor("Khu B", 1, CooldownBook(), sp), sp


def step(m, t, helmet=False, vest=True, worker="7", name="W007", score=0.62):
    ppe = {1: {**({"helmet": 0.9} if helmet else {}), **({"vest": 0.9} if vest else {})}}
    faces = {1: {"worker_id": worker, "name": name, "score": score}} if worker else {}
    return m.process([(PERSON, 1)], ppe, {}, faces, None, None, t)


def run(m, t0, t1, dt=0.5, **kw):
    out, t = [], t0
    while t <= t1 + 1e-9:
        out += step(m, t, **kw)
        t += dt
    return out


def test_reminder_comes_fast_and_only_once_then_violation_at_10s(mon):
    m, sp = mon
    assert run(m, 0.0, 1.0) == [] and sp.said == []
    assert run(m, 1.5, 9.5) == []                      # BR-42: reminder only, nothing stored
    assert sp.said == [reminder_text({"helmet"})] == ["Vui lòng đội mũ bảo hộ."]
    viols = run(m, 10.0, 10.0)                         # BR-43: 10 s without a hard hat
    assert [v.violation_type for v in viols] == [ViolationType.MISSING_HELMET]
    # The suggested person is named on the speaker; the record is still only a suggestion (BR-48).
    assert sp.said[-1] == "Cảnh báo! W007 không đội mũ bảo hộ tại Khu B."
    v = viols[0]
    assert v.spoken and v.worker_id == "7" and v.suggestion_similarity == 0.62
    assert v.subject_type == "suggested" and v.identity_source == "face"


def test_vest_violation_after_three_seconds(mon):
    m, _ = mon
    assert run(m, 0.0, 2.5, helmet=True, vest=False) == []
    viols = run(m, 3.0, 3.0, helmet=True, vest=False)
    assert [v.violation_type for v in viols] == [ViolationType.MISSING_VEST]


def test_seeing_the_item_once_resets_the_timer(mon):
    m, _ = mon
    run(m, 0.0, 2.5, helmet=True, vest=False)
    step(m, 2.8, helmet=True, vest=True)               # seen once -> timer back to 0
    assert run(m, 3.0, 5.5, helmet=True, vest=False) == []
    assert len(run(m, 6.0, 6.0, helmet=True, vest=False)) == 1


def test_both_missing_is_two_violations(mon):
    m, _ = mon
    viols = run(m, 0.0, 10.0, vest=False)              # default timers: vest at 3 s, hard hat at 10 s
    assert [v.violation_type for v in viols] == [ViolationType.MISSING_VEST, ViolationType.MISSING_HELMET]


def test_both_timers_ending_together_still_give_two_violations_and_one_sentence(mon, cfg):
    cfg(VEST_MISSING_SECONDS=10.0)                     # deliberately not SRS BR-45's single record
    m, sp = mon
    viols = run(m, 0.0, 10.0, vest=False)
    assert [v.violation_type for v in viols] == [ViolationType.MISSING_HELMET, ViolationType.MISSING_VEST]
    assert len({v.id for v in viols}) == 2 and all(v.spoken for v in viols)
    assert sp.said[1:] == [speech_text(ViolationType.MISSING_BOTH, "Khu B", "W007")]


def test_same_person_same_item_waits_for_the_cooldown(mon):
    m, _ = mon
    first = run(m, 0.0, 10.0)
    assert len(first) == 1
    assert run(m, 10.5, 69.5) == []                    # BR-44: 60 s on the same camera
    assert len(run(m, 70.0, 70.0)) == 1


def test_cooldown_is_per_camera(cfg):
    cfg(EARLY_WARNING_ENABLED=False, HELMET_MISSING_SECONDS=10.0, VEST_MISSING_SECONDS=3.0,
        VIOLATION_COOLDOWN_SECONDS=60.0, SAFETY_MIN_PERSON_PX=40)
    book = CooldownBook()
    a, b = SafetyMonitor("Khu A", 0, book, None), SafetyMonitor("Khu B", 1, book, None)
    assert len(run(a, 0.0, 10.0)) == 1
    assert len(run(b, 0.0, 10.0)) == 1                 # same worker, other camera: recorded


def test_unknown_face_gives_no_suggestion(mon):
    m, _ = mon
    v, = run(m, 0.0, 10.0, worker=None)
    assert v.worker_id is None and v.suggestion_similarity is None
    assert v.subject_type == "unknown" and v.identity_source == "none"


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
    run(m, 0.0, 2.0, vest=False, helmet=False)
    assert sp.said == ["Vui lòng đội mũ bảo hộ và mặc áo phản quang."]


def test_reminder_can_be_switched_off(mon, cfg):
    m, sp = mon
    cfg(EARLY_WARNING_ENABLED=False)
    run(m, 0.0, 5.0)
    assert sp.said == []


def test_violation_sentences_name_the_zone_not_the_person():
    assert speech_text(ViolationType.MISSING_VEST, "Khu B") == \
        "Cảnh báo! Có người không mặc áo phản quang tại Khu B."
    assert speech_text(ViolationType.MISSING_BOTH, "Cổng") == \
        "Cảnh báo! Có người không đội mũ bảo hộ và không mặc áo phản quang tại Cổng."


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
        m.process([(tiny, 1)], {}, {}, {}, None, None, t)
    assert m.display == {}


def test_unrecognised_face_is_spoken_as_someone(mon):
    m, sp = mon
    run(m, 0.0, 10.0, worker=None)
    assert sp.said[-1] == "Cảnh báo! Có người không đội mũ bảo hộ tại Khu B."


def test_gate_camera_is_quiet_and_tells_the_browser_not_to_speak(cfg):
    cfg(EARLY_WARNING_ENABLED=True, EARLY_WARNING_SECONDS=1.5, HELMET_MISSING_SECONDS=10.0,
        VEST_MISSING_SECONDS=3.0, VIOLATION_COOLDOWN_SECONDS=60.0, SAFETY_MIN_PERSON_PX=40)
    sp = FakeSpeaker()
    m = SafetyMonitor("Cổng", 0, CooldownBook(), sp, quiet=True)
    viols = run(m, 0.0, 10.0)
    assert sp.said == []
    assert len(viols) == 1 and viols[0].spoken
