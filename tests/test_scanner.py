"""Máy quét khuôn mặt (kiosk): quét lần 1 = vào, lần sau (đủ SCANNER_TOGGLE_MINUTES) = ra."""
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
    cfg(SCANNER_IDENTIFY_SECONDS=3.0, SCANNER_TOGGLE_MINUTES=5.0, GATE_REPEAT_SECONDS=30.0,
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


def stand(k, t0, secs, pid=1, face="7", vest=None, dt=0.2):
    evs = []
    n = int(secs / dt)
    for j in range(n):
        ident = {pid: {"worker_id": face, "score": 0.6}} if face else {}
        vi = {pid: {"vest_number": vest}} if vest else {}
        evs += k.process([(BOX, pid)], ident, vi, FRAME, t0 + j * dt)
    return evs


def test_first_scan_checks_in_after_waiting_for_vest(kiosk):
    k, log, out = kiosk
    evs = stand(k, 0.0, 4.0)
    assert [e["direction"] for e in evs] == ["in"]
    assert evs[0]["employee_code"] == "W007" and evs[0]["vest_code"] is None
    assert out.items[0][0] == "gate_in"


def test_vest_number_read_checks_in_at_once_and_links(kiosk):
    k, log, out = kiosk
    evs = stand(k, 0.0, 1.0, vest="12")
    assert len(evs) == 1 and evs[0]["vest_code"] == "12"
    assert k.links.worker_for("12")["user_id"] == 7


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
    assert [e["direction"] for e in evs] == ["out"]   # ra: chốt ngay, không chờ số áo
    assert out.items[-1][0] == "gate_out"


def test_after_checkout_next_scan_checks_in_again(kiosk):
    k, log, out = kiosk
    log.append({"user_id": 7, "direction": "out", "ts": datetime.now() - timedelta(minutes=40)})
    evs = stand(k, 0.0, 4.0)
    assert [e["direction"] for e in evs] == ["in"]


def test_unrecognised_face_records_nothing(kiosk):
    k, log, out = kiosk
    assert stand(k, 0.0, 10.0, face=None) == [] and out.items == []


def test_track_lost_before_vest_wait_still_checks_in(kiosk):
    k, log, out = kiosk
    stand(k, 0.0, 0.6)                            # nhận ra mặt rồi bước đi
    evs = k.process([], {}, {}, FRAME, 2.0)       # track mất > 1 giây
    assert [e["direction"] for e in evs] == ["in"]
