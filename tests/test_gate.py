import pytest

from steelsight.gate.monitor import GateLine, GateMonitor, foot_point
from steelsight.people.identity import LinkBook

SIZE = (1000, 1000)


class FakeOutbox:
    def __init__(self):
        self.items = []

    def put(self, kind, payload, lane="db", event_id=None):
        self.items.append((kind, payload, lane, event_id))
        return event_id


def box(x):
    """Person box whose foot point is at x pixels (frame 1000 wide)."""
    return (x - 50, 300, x + 50, 900)


@pytest.fixture
def gate(engine, cfg):
    cfg(GATE_LINE_MARGIN=0.02, GATE_IDENTIFY_SECONDS=8.0, GATE_REPEAT_SECONDS=30.0)
    # Vertical line at x = 0.5; the site is on the right.
    line = GateLine((0.5, 0.0), (0.5, 1.0), inside=(0.8, 0.5))
    links = LinkBook(engine)
    out = FakeOutbox()
    log = []
    g = GateMonitor(0, "Cổng chính", "CAM-GATE", line, links, outbox=out, local_log=log.append)
    g.code_of = lambda wid: {"7": "W007", "9": "W009"}.get(wid)
    return g, links, out, log


def walk(g, xs, t0=0.0, pid=1, face=None, vest=None, vest_worker=None, dt=0.1):
    events = []
    for k, x in enumerate(xs):
        ident = {pid: {"worker_id": face, "score": 0.62}} if face else {}
        vi = {pid: {"vest_number": vest, "worker_id": vest_worker}} if (vest or vest_worker) else {}
        events += g.process([(box(x), pid)], ident, vi, None, t0 + k * dt, frame_size=SIZE)
    return events


def test_line_sides_and_dead_band():
    line = GateLine((0.5, 0.0), (0.5, 1.0), inside=(0.8, 0.5))
    assert line.side((0.8, 0.5), 0.02) == line.inside_sign
    assert line.side((0.2, 0.5), 0.02) == -line.inside_sign
    assert line.side((0.51, 0.5), 0.02) == 0
    assert foot_point((100, 200, 300, 800), 1000, 1000) == (0.2, 0.8)
    with pytest.raises(ValueError):
        GateLine((0.5, 0.5), (0.5, 0.5), (0.1, 0.1))
    assert GateLine.from_config({"a": [0, 0]}) is None


def test_entering_with_face_and_vest_checks_in_and_links(gate):
    g, links, out, log = gate
    events = walk(g, [200, 300, 450, 600, 700], face="7", vest="012")
    assert [e["direction"] for e in events] == ["in"]
    ev = events[0]
    assert ev["user_id"] == 7 and ev["vest_code"] == "12" and ev["employee_code"] == "W007"
    kind, payload, lane, eid = out.items[0]
    assert kind == "gate_in" and lane == "db" and eid == ev["event_id"]
    assert payload["user_id"] == 7 and payload["vest_code"] == "12"
    assert payload["camera_code"] == "CAM-GATE" and payload["face_similarity"] == 62.0
    assert payload["link_event_id"]
    assert links.worker_for("12")["user_id"] == 7
    assert log == events


def test_entering_waits_for_the_vest_number_then_checks_in_without_it(gate):
    g, links, out, _ = gate
    assert walk(g, [200, 450, 700], face="7") == []          # waiting for OCR
    events = walk(g, [700], t0=9.0, face="7")                 # timed out
    assert events[0]["direction"] == "in" and events[0]["vest_code"] is None
    assert out.items[0][1]["vest_code"] is None and out.items[0][1]["link_event_id"] is None
    assert links.link_of_user(7) is None


def test_entering_without_a_face_records_nothing(gate):
    g, links, out, _ = gate
    walk(g, [200, 450, 700], vest="12")
    assert walk(g, [700], t0=9.0, vest="12") == []
    assert out.items == [] and links.count == 0


def test_leaving_by_vest_number_on_the_back_checks_out_and_unlinks(gate):
    g, links, out, _ = gate
    walk(g, [200, 450, 700], face="7", vest="12")
    events = walk(g, [700, 450, 200], t0=40.0, pid=2, vest="12", vest_worker="7")
    assert [e["direction"] for e in events] == ["out"]
    assert events[0]["user_id"] == 7 and events[0]["vest_code"] == "12"
    assert out.items[-1][0] == "gate_out" and out.items[-1][1]["user_id"] == 7
    assert "local_snapshot" in out.items[-1][1]
    assert links.worker_for("12") is None


def test_stepping_back_over_the_line_cancels(gate):
    g, _, out, _ = gate
    walk(g, [200, 450, 700, 450, 200], face="7")
    assert walk(g, [200], t0=20.0, face="7") == []
    assert out.items == []


def test_jitter_on_the_line_is_ignored(gate):
    g, _, out, _ = gate
    walk(g, [200, 495, 505, 495, 505, 490], face="7", vest="12")
    assert out.items == []


def test_repeat_crossing_in_the_same_direction_is_suppressed(gate):
    g, _, out, _ = gate
    walk(g, [200, 450, 700], face="7", vest="12")
    walk(g, [200, 450, 700], t0=5.0, pid=3, face="7", vest="12")
    assert [k for k, *_ in out.items] == ["gate_in"]


def test_vest_handover_moves_the_link(gate):
    g, links, _, _ = gate
    walk(g, [200, 450, 700], face="7", vest="12")
    walk(g, [200, 450, 700], t0=50.0, pid=4, face="9", vest="12")
    assert links.worker_for("12")["user_id"] == 9
    assert links.link_of_user(7) is None


def walk_ppe(g, xs, t0=0.0, pid=1, helmet_from=None, dt=0.1):
    """Face + vest number + vest box throughout; hard hat seen from time `helmet_from` on."""
    events = []
    for k, x in enumerate(xs):
        t = t0 + k * dt
        ppe = {pid: {"vest": 0.9, **({"helmet": 0.9} if helmet_from is not None and t >= helmet_from else {})}}
        events += g.process([(box(x), pid)], {pid: {"worker_id": "7", "score": 0.6}},
                            {pid: {"vest_number": "12", "has_vest_box": True}}, None, t,
                            frame_size=SIZE, ppe_by_pid=ppe)
    return events


def test_require_ppe_off_checks_in_at_once_without_a_ppe_note(gate, cfg):
    g, _, out, _ = gate
    cfg(GATE_REQUIRE_PPE=False)
    events = walk_ppe(g, [200, 450, 700])                    # hard hat in his hands
    assert events[0]["direction"] == "in" and events[0]["note"] is None


def test_require_ppe_waits_until_the_hat_goes_on_and_keeps_the_crossing_time(gate, cfg):
    g, _, out, _ = gate
    cfg(GATE_REQUIRE_PPE=True, GATE_PPE_WAIT_SECONDS=5.0)
    assert walk_ppe(g, [200, 450, 700]) == []                # crossed at t=0.2, no hat yet
    crossed_at = g._pending[1]["ts"]
    events = walk_ppe(g, [700] * 5, t0=2.0, helmet_from=2.3)  # puts it on at t=2.3
    assert len(events) == 1
    ev = events[0]
    assert ev["note"] is None and ev["helmet"] and ev["vest"]
    assert ev["ts"] == crossed_at                            # check-in time frozen at the line
    assert out.items[0][1]["at"].startswith(crossed_at.isoformat()[:19])


def test_require_ppe_times_out_and_still_checks_in_with_a_note(gate, cfg):
    g, links, out, _ = gate
    cfg(GATE_REQUIRE_PPE=True, GATE_PPE_WAIT_SECONDS=5.0)
    walk_ppe(g, [200, 450, 700])
    assert walk_ppe(g, [700], t0=4.0) == []                  # still waiting
    events = walk_ppe(g, [700], t0=5.3)                      # 5 s after crossing: give up waiting
    assert events[0]["direction"] == "in"
    assert events[0]["note"] == "Vào thiếu mũ bảo hộ"
    assert out.items[0][1]["note"] == "Vào thiếu mũ bảo hộ"
    assert links.worker_for("12")["user_id"] == 7            # vest still linked


def test_helmet_in_hand_does_not_count_as_worn(cfg):
    from steelsight.core.domain import Detection
    from steelsight.safety.rules import associate_ppe
    cfg(HELMET_HEAD_ZONE=0.35)
    person = ((100, 100, 300, 700), 1)                       # head at the top, 600 px tall
    on_head = Detection(0, "Helmet", 0.9, (170, 100, 230, 150))
    in_hand = Detection(0, "Helmet", 0.9, (240, 420, 300, 480))   # at waist height
    vest = Detection(2, "Vest", 0.9, (120, 250, 280, 450))
    assert associate_ppe([in_hand, vest], [person]) == {1: {"vest": 0.9}}
    assert associate_ppe([on_head, vest], [person]) == {1: {"helmet": 0.9, "vest": 0.9}}


def test_two_gate_cameras_on_one_door_check_in_once(engine, cfg):
    """Both gate cameras see the same worker cross: only the first one to commit records it."""
    from steelsight.gate.monitor import RepeatBook
    cfg(GATE_LINE_MARGIN=0.02, GATE_IDENTIFY_SECONDS=8.0, GATE_REPEAT_SECONDS=30.0, GATE_REQUIRE_PPE=False)
    line = GateLine((0.5, 0.0), (0.5, 1.0), inside=(0.8, 0.5))
    links, out, log, book = LinkBook(engine), FakeOutbox(), [], RepeatBook()
    cams = [GateMonitor(i, f"Cổng {i}", f"CAM-G{i}", line, links, outbox=out,
                        local_log=log.append, repeats=book) for i in (1, 2)]
    for g in cams:
        g.code_of = lambda wid: {"7": "W007", "9": "W009"}.get(wid)
    first = walk(cams[0], [200, 300, 450, 600, 700], face="7", vest="012")
    second = walk(cams[1], [200, 300, 450, 600, 700], face="7", vest="012", t0=0.5)
    assert [e["direction"] for e in first] == ["in"]
    assert second == []
    # A different worker in the other lane still checks in.
    other = walk(cams[1], [200, 300, 450, 600, 700], pid=2, face="9", vest="015", t0=1.0)
    assert [e["direction"] for e in other] == ["in"]


def test_separate_books_do_not_share(engine, cfg):
    """Without a shared book each camera keeps its own memory (old behaviour)."""
    cfg(GATE_LINE_MARGIN=0.02, GATE_IDENTIFY_SECONDS=8.0, GATE_REPEAT_SECONDS=30.0, GATE_REQUIRE_PPE=False)
    line = GateLine((0.5, 0.0), (0.5, 1.0), inside=(0.8, 0.5))
    links, out = LinkBook(engine), FakeOutbox()
    cams = [GateMonitor(i, f"Cổng {i}", f"CAM-G{i}", line, links, outbox=out) for i in (1, 2)]
    for g in cams:
        g.code_of = lambda wid: {"7": "W007", "9": "W009"}.get(wid)
    assert walk(cams[0], [200, 300, 450, 600, 700], face="7", vest="012")
    assert walk(cams[1], [200, 300, 450, 600, 700], face="7", vest="012", t0=0.5)
