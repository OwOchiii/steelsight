"""Ô xem nhỏ: /stream/N/still trả 1 ảnh rồi đóng (không giữ chỗ kết nối như MJPEG)."""
import asyncio
from types import SimpleNamespace

from steelsight.web.routes import live
from steelsight.web.state import state


def test_still_returns_latest_annotated_jpeg_and_is_not_cached(monkeypatch):
    jpeg = b"\xff\xd8fake\xff\xd9"
    monkeypatch.setattr(state, "engine", SimpleNamespace(frame=lambda i: (7, jpeg) if i == 1 else (-1, None)))
    r = still(1)
    assert r.status_code == 200 and r.body == jpeg and r.media_type == "image/jpeg"
    assert r.headers["cache-control"] == "no-store"


def test_still_without_a_frame_yet_is_204(monkeypatch):
    monkeypatch.setattr(state, "engine", SimpleNamespace(frame=lambda i: (-1, None)))
    assert still(3).status_code == 204
    monkeypatch.setattr(state, "engine", None)
    assert still(0).status_code == 204


def still(i):
    return asyncio.run(live.stream_still(i))
