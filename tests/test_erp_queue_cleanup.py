"""Hàng đợi ERP: xoá sự kiện bị từ chối / vi phạm đang chờ; camera chưa khai mã ERP không gửi."""
from types import SimpleNamespace

from steelsight.erp.outbox import Outbox
from steelsight.web.state import AppState


def _fill(ob):
    ob.put("violation", {"camera_code": "CAM-537"})
    ob.put("violation", {"camera_code": "CAM-537"})
    ob.put("gate_in", {"user_id": 5})
    ob.put("violation", {"camera_code": "CAM-537"})
    seq = ob.head("db")["seq"]
    ob.mark_failed(seq, "mã camera 'CAM-537' không có trong bảng camera")


def test_clear_failed_removes_only_rejected_events(engine):
    ob = Outbox(engine)
    _fill(ob)
    assert ob.clear("failed") == 1
    assert ob.counts()["failed"] == 0 and ob.counts()["pending"] == 3


def test_clear_pending_violations_keeps_attendance(engine):
    ob = Outbox(engine)
    _fill(ob)
    assert ob.clear("pending", kind="violation") == 2
    head = ob.head("db")
    assert head["kind"] == "gate_in"           # chấm công đang chờ vẫn được gửi
    assert ob.counts() == {"pending": 1, "done": 0, "failed": 1}


class _Bus:
    def __init__(self):
        self.msgs = []

    def push(self, kind, payload):
        self.msgs.append(payload["message"])


def _state(cameras, erp_cameras=None):
    ref = SimpleNamespace(loaded_at=1.0 if erp_cameras is not None else 0.0,
                          has_camera=lambda c: c in (erp_cameras or ()))
    return SimpleNamespace(cameras=cameras, reference=ref, bus=_Bus(), _erp_skipped=set())


def test_camera_without_erp_code_is_not_sent():
    st = _state([{"id": "CAM-537", "name": "Test2"}])
    assert AppState._erp_camera_code(st, "CAM-537") is None
    assert AppState._erp_camera_code(st, "CAM-537") is None
    assert len(st.bus.msgs) == 1 and "chưa khai Mã ERP" in st.bus.msgs[0]   # báo một lần


def test_code_unknown_to_erp_is_not_sent_once_the_list_is_loaded():
    st = _state([{"id": "CAM-537", "code": "CAM-X"}], erp_cameras={"CAM-B2"})
    assert AppState._erp_camera_code(st, "CAM-X") is None
    assert "ERP không có camera 'CAM-X'" in st.bus.msgs[0]


def test_known_code_is_sent_and_offline_still_queues():
    online = _state([{"code": "CAM-B2"}], erp_cameras={"CAM-B2"})
    assert AppState._erp_camera_code(online, "CAM-B2") == "CAM-B2"
    offline = _state([{"code": "CAM-B2"}])                 # chưa nạp được danh sách camera ERP
    assert AppState._erp_camera_code(offline, "CAM-B2") == "CAM-B2"
