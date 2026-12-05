"""Máy quét khuôn mặt (kiosk): quét lần 1 = vào, lần sau (đủ SCANNER_TOGGLE_SECONDS) = ra."""
from datetime import datetime, timedelta

import numpy as np
import pytest

from steelsight.gate.scanner import ScannerMonitor
from steelsight.people.identity import LinkBook

FRAME = np.zeros((720, 1280, 3), np.uint8)
BOX = (500, 100, 800, 700)


class FakeOutbox:
    def __init__(self):
        self.items = []

    def put(self, kind, payload, lane="db", event_id=None):
        self.items.append((kind, payload))


@pytest.fixture
def kiosk(engine, cfg):
    cfg(SCANNER_IDENTIFY_SECONDS=3.0, SCANNER_TOGGLE_SECONDS=300.0, GATE_REPEAT_SECONDS=30.0,
        GATE_REQUIRE_PPE=False)
    log = []

    def last_event(uid):
        mine = [e for e in log if e["user_id"] == uid]
        return {"direction": mine[-1]["direction"], "ts": mine[-1]["ts"]} if mine else None
    out = FakeOutbox()
    k = ScannerMonitor(0, "Kiosk", "CAM-K", LinkBook(engine), last_event, outbox=out,
                       local_log=log.append)
    k.code_of = lambda wid: {"7": "W007"}.get(wid)
    return k, log, out


def stand(k, t0, secs, pid=1, face="7", dt=0.2):
    evs = []
    n = int(secs / dt)
    for j in range(n):
        ident = {pid: {"worker_id": face, "score": 0.6}} if face else {}
        evs += k.process([(BOX, pid)], ident, {}, FRAME, t0 + j * dt)
    return evs


def test_first_scan_checks_in_without_a_vest_number(kiosk):
    k, log, out = kiosk
    evs = stand(k, 0.0, 1.0)                      # CR-01: nothing to wait for without PPE check
    assert [e["direction"] for e in evs] == ["in"]
    assert evs[0]["employee_code"] == "W007" and evs[0]["vest_code"] is None
    assert out.items[0][0] == "gate_in"
    assert k.links.count == 0


def test_rescan_message_says_when_to_scan_again(kiosk):
    k, log, out = kiosk
    msgs = []
    k._system = msgs.append
    stand(k, 0.0, 1.0, pid=1)
    last = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=2)
    log[-1]["ts"] = last
    assert stand(k, 100.0, 1.0, pid=2) == []
    again = last + timedelta(minutes=5)
    assert msgs[-1].endswith(f"đã quét lúc {last:%H:%M} — có thể quét lại từ {again:%H:%M} để đổi vào/ra")


def test_standing_at_the_kiosk_does_not_toggle(kiosk):
    k, log, out = kiosk
    evs = stand(k, 0.0, 30.0)                     # đứng lì 30 giây
    assert [e["direction"] for e in evs] == ["in"]


def test_rescan_too_soon_is_ignored_then_later_checks_out(kiosk):
    k, log, out = kiosk
    stand(k, 0.0, 4.0, pid=1)
    log[-1]["ts"] = datetime.now() - timedelta(minutes=2)
    assert stand(k, 100.0, 4.0, pid=2) == []      # track mới, mới 2 phút -> bỏ qua
    log[-1]["ts"] = datetime.now() - timedelta(minutes=6)
    evs = stand(k, 200.0, 1.0, pid=3)
    assert [e["direction"] for e in evs] == ["out"]   # ra: chốt ngay
    assert out.items[-1][0] == "gate_out"


def test_after_checkout_next_scan_checks_in_again(kiosk):
    k, log, out = kiosk
    log.append({"user_id": 7, "direction": "out", "ts": datetime.now() - timedelta(minutes=40)})
    evs = stand(k, 0.0, 4.0)
    assert [e["direction"] for e in evs] == ["in"]


def test_unrecognised_face_records_nothing(kiosk):
    k, log, out = kiosk
    assert stand(k, 0.0, 10.0, face=None) == [] and out.items == []


def test_track_lost_while_waiting_for_ppe_still_checks_in(kiosk, cfg):
    cfg(GATE_REQUIRE_PPE=True, GATE_PPE_WAIT_SECONDS=5.0)
    k, log, out = kiosk
    assert stand(k, 0.0, 0.6) == []               # nhận ra mặt, chờ thấy đủ mũ + áo
    evs = k.process([], {}, {}, FRAME, 2.0)       # rồi bước đi: track mất > 1 giây
    assert [e["direction"] for e in evs] == ["in"]


def test_default_rescan_window_is_5_minutes():
    from steelsight.core import config
    assert config.SCANNER_TOGGLE_SECONDS == 300.0         # BR-29


def test_a_shorter_rescan_window_can_be_set(kiosk, cfg):
    cfg(SCANNER_TOGGLE_SECONDS=15.0)
    k, log, out = kiosk
    stand(k, 0.0, 4.0, pid=1)
    log[-1]["ts"] = datetime.now() - timedelta(seconds=10)
    assert stand(k, 100.0, 4.0, pid=2) == []      # quét lại sau 10 giây -> bỏ qua
    log[-1]["ts"] = datetime.now() - timedelta(seconds=20)
    assert [e["direction"] for e in stand(k, 200.0, 1.0, pid=3)] == ["out"]


def test_kiosk_speaks_name_on_check_in_and_check_out(kiosk, cfg):
    k, log, out = kiosk
    cfg(SCANNER_TOGGLE_SECONDS=15.0)
    said = []
    k.speaker = type("S", (), {"say": lambda self, t: said.append(t)})()
    k.name_of = lambda wid: {"7": "Trần Thị Bảy"}.get(wid)
    stand(k, 0.0, 4.0)
    log[-1]["ts"] = log[-1]["ts"] - timedelta(seconds=60)
    stand(k, 100.0, 1.0, pid=2)
    # Không có ca hôm nay: chỉ là lượt vào / ra, không nói "chấm công".
    assert said == ["Xin chào Trần Thị Bảy.", "Tạm biệt Trần Thị Bảy."]


class FakeBus:
    def __init__(self):
        self.events = []

    def push(self, kind, payload):
        self.events.append((kind, payload))


def test_a_too_soon_rescan_tells_the_gate_screen_what_was_recorded_and_when_to_scan_again(kiosk):
    k, log, out = kiosk
    k.bus = bus = FakeBus()
    k.name_of = lambda wid: {"7": "Trần Thị Bảy"}.get(wid)
    stand(k, 0.0, 1.0, pid=1)                                 # vào
    last = datetime.now().replace(second=30, microsecond=0) - timedelta(minutes=2)
    log[-1]["ts"] = last
    assert stand(k, 100.0, 1.0, pid=2) == []                  # quét lại sau 2 phút -> bỏ qua
    rescans = [p for kind, p in bus.events if kind == "gate_rescan"]
    assert len(rescans) == 1                                  # một lần cho mỗi lượt đứng, không lặp từng frame
    again = (last + timedelta(minutes=5, seconds=30)).replace(second=0)   # 5 phút sau, làm tròn lên phút
    assert rescans[0] == {"camera": "Kiosk", "user_id": 7, "name": "Trần Thị Bảy", "reason": "cooldown",
                          "last_direction": "in", "last_time": f"{last:%H:%M}",
                          "next_direction": "out", "again_time": f"{again:%H:%M}",
                          "shift_start": None, "shift_end": None}

    log.append({"user_id": 7, "direction": "out", "ts": datetime.now() - timedelta(minutes=1)})
    stand(k, 200.0, 1.0, pid=3)                               # vừa ra -> quét lại để vào
    last_rescan = [p for kind, p in bus.events if kind == "gate_rescan"][-1]
    assert (last_rescan["last_direction"], last_rescan["next_direction"]) == ("out", "in")


# ---------------------------------------------------------------- ca làm việc
def with_shift(k, start, end):
    k.shifts_of = lambda uid: [(start, end)] if uid == 7 else []


def test_in_the_check_in_window_it_is_chấm_công_vào_with_the_shift(kiosk, cfg):
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0)
    k, log, out = kiosk
    said = []
    k.speaker = type("S", (), {"say": lambda self, t: said.append(t)})()
    k.name_of = lambda wid: {"7": "Bảy"}.get(wid)
    now = datetime.now()
    with_shift(k, now + timedelta(minutes=50), now + timedelta(hours=5))      # vào sớm 50 phút
    evs = stand(k, 0.0, 1.0)
    assert [e["direction"] for e in evs] == ["in"] and evs[0]["attendance"] is True
    assert evs[0]["shift_start"] == f"{now + timedelta(minutes=50):%H:%M}"
    assert said == ["Xin chào Bảy, đã chấm công vào."]


def test_outside_the_window_it_is_a_plain_in(kiosk, cfg):
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0)
    k, log, out = kiosk
    now = datetime.now()
    with_shift(k, now - timedelta(minutes=10), now + timedelta(hours=4))      # trễ 10 phút
    evs = stand(k, 0.0, 1.0)
    assert [e["direction"] for e in evs] == ["in"] and evs[0]["attendance"] is False
    assert out.items[0][0] == "gate_in"                                          # vẫn gửi ERP
    with_shift(k, now + timedelta(minutes=70), now + timedelta(hours=6))      # sớm hơn 60 phút
    log.clear()
    evs = stand(k, 100.0, 1.0, pid=2)
    assert evs[0]["attendance"] is False


def test_rescans_before_the_shift_ends_are_ignored_then_it_checks_out(kiosk, cfg):
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0, SCANNER_TOGGLE_SECONDS=60.0)
    k, log, out = kiosk
    k.bus = bus = FakeBus()
    now = datetime.now()
    start, end = now - timedelta(hours=3), now + timedelta(hours=1)
    with_shift(k, start, end)
    log.append({"user_id": 7, "direction": "in", "ts": start - timedelta(minutes=10)})   # đã chấm công vào

    assert stand(k, 0.0, 1.0, pid=1) == []                    # 3 giờ sau, quá cooldown, nhưng chưa hết ca
    wait = [p for kind, p in bus.events if kind == "gate_rescan"][-1]
    assert wait["reason"] == "shift" and wait["again_time"] == f"{_up(end):%H:%M}"
    assert (wait["shift_start"], wait["shift_end"]) == (f"{start:%H:%M}", f"{end:%H:%M}")

    with_shift(k, start - timedelta(hours=1), now - timedelta(minutes=1))   # ca đã hết
    log[-1]["ts"] = start - timedelta(hours=1, minutes=10)
    evs = stand(k, 100.0, 1.0, pid=2)
    assert [e["direction"] for e in evs] == ["out"] and evs[0]["attendance"] is True
    assert out.items[-1][0] == "gate_out"


def test_with_a_time_off_request_it_checks_out_before_the_shift_ends(kiosk, cfg):
    """Đã gửi Xin nghỉ phép cho ca (chờ duyệt hoặc đã duyệt): chấm công ra sớm, Admin quyết sau trên ERP."""
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0, SCANNER_TOGGLE_SECONDS=60.0)
    k, log, out = kiosk
    now = datetime.now()
    start, end = now - timedelta(hours=3), now + timedelta(hours=1)
    with_shift(k, start, end)
    k.has_time_off = lambda uid, shift: uid == 7 and shift == (start, end)
    log.append({"user_id": 7, "direction": "in", "ts": start - timedelta(minutes=10)})

    evs = stand(k, 0.0, 1.0)
    assert [e["direction"] for e in evs] == ["out"]
    assert evs[0]["attendance"] is True and evs[0]["early"] is True
    assert out.items[-1][0] == "gate_out"


def test_without_a_time_off_request_it_still_waits_and_asks_the_erp_again(kiosk, cfg):
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0, SCANNER_TOGGLE_SECONDS=60.0)
    k, log, out = kiosk
    k.bus = bus = FakeBus()
    rechecks = []
    k.recheck_time_off = lambda: rechecks.append(1)
    now = datetime.now()
    start, end = now - timedelta(hours=3), now + timedelta(hours=1)
    with_shift(k, start, end)
    k.has_time_off = lambda uid, shift: False
    log.append({"user_id": 7, "direction": "in", "ts": start - timedelta(minutes=10)})

    assert stand(k, 0.0, 1.0) == []
    assert [p["reason"] for kind, p in bus.events if kind == "gate_rescan"] == ["shift"]
    assert rechecks == [1] and out.items == []


def test_an_ordinary_check_out_after_the_shift_is_not_early(kiosk, cfg):
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0)
    k, log, out = kiosk
    now = datetime.now()
    start, end = now - timedelta(hours=4), now - timedelta(minutes=1)
    with_shift(k, start, end)
    k.has_time_off = lambda uid, shift: True
    log.append({"user_id": 7, "direction": "in", "ts": start - timedelta(minutes=10)})
    evs = stand(k, 0.0, 1.0)
    assert [e["direction"] for e in evs] == ["out"] and evs[0]["early"] is False


def test_a_new_shift_window_checks_in_again_even_without_a_check_out(kiosk, cfg):
    cfg(SHIFT_CHECKIN_EARLY_MINUTES=60.0, SHIFT_CHECKIN_LATE_MINUTES=5.0)
    k, log, out = kiosk
    now = datetime.now()
    morning = (now - timedelta(hours=5), now - timedelta(minutes=50))
    afternoon = (now + timedelta(minutes=20), now + timedelta(hours=4))
    k.shifts_of = lambda uid: [morning, afternoon]
    log.append({"user_id": 7, "direction": "in", "ts": morning[0] - timedelta(minutes=5)})   # quên chấm công ra
    evs = stand(k, 0.0, 1.0)
    assert [e["direction"] for e in evs] == ["in"] and evs[0]["shift_start"] == f"{afternoon[0]:%H:%M}"


def _up(t):
    whole = t.replace(second=0, microsecond=0)
    return whole if whole == t else whole + timedelta(minutes=1)
