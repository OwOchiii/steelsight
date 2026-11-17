"""POST /api/cameras {add}: báo số camera đã thêm và lý do bỏ qua (trùng / thiếu thông tin)."""
import asyncio

import pytest

from steelsight.web.routes import cameras as routes


@pytest.fixture
def fake_state(monkeypatch):
    saved = []

    def set_cameras(cams):
        routes.state.cameras = cams
        saved.append(list(cams))

    monkeypatch.setattr(routes.state, "cameras", [{"name": "Webcam 0", "id": "CAM-WEBCAM-0", "source": 0}])
    monkeypatch.setattr(routes.state, "set_cameras", set_cameras)
    monkeypatch.setattr(routes.state.reference, "has_camera", lambda code: False, raising=False)
    return saved


def add(*specs):
    return asyncio.run(routes.api_cameras({"add": list(specs)}))


URL = "rtsp://admin:pw%40@192.168.1.101:554/Streaming/Channels/101"


def test_new_rtsp_camera_is_added_and_saved(fake_state):
    r = add({"kind": "url", "name": "Cổng", "url": URL})
    assert r["added"] == 1 and r["skipped"] == []
    assert len(fake_state) == 1 and fake_state[0][-1]["source"] == URL


def test_duplicate_is_reported_and_nothing_is_saved(fake_state):
    add({"kind": "url", "url": URL})
    fake_state.clear()
    r = add({"kind": "url", "name": "Again", "url": URL})
    assert r["added"] == 0
    assert r["skipped"] == [{"name": "Again", "reason": "duplicate"}]
    assert fake_state == []          # không lưu, không khởi động lại engine


def test_missing_url_is_reported_as_invalid(fake_state):
    r = add({"kind": "url", "name": "Empty", "url": ""})
    assert r["added"] == 0
    assert r["skipped"] == [{"name": "Empty", "reason": "invalid"}]
    assert fake_state == []


def test_mixed_batch_adds_the_good_ones(fake_state):
    r = add({"kind": "url", "url": URL}, {"kind": "webcam", "index": 0}, {"kind": "ip", "ip": ""})
    assert r["added"] == 1
    assert [s["reason"] for s in r["skipped"]] == ["duplicate", "invalid"]
    assert len(fake_state) == 1


def remove(key):
    return asyncio.run(routes.api_cameras({"remove": key}))


def test_remove_reports_how_many_were_removed(fake_state):
    add({"kind": "url", "url": URL})
    fake_state.clear()
    r = remove(URL)
    assert r["removed"] == 1 and len(fake_state) == 1
    assert all(str(c["source"]) != URL for c in r["cameras"])


def test_removing_a_missing_camera_saves_nothing(fake_state):
    r = remove("CAM-NOPE")
    assert r["removed"] == 0 and fake_state == []
