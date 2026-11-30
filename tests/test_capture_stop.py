"""Dừng một camera bị treo (webcam kẹt trong cap.read()) không được treo cả việc xoá / đổi camera."""
import threading
import time

from steelsight.vision.capture import CaptureWorker


class StuckCapture:
    """Như MSMF khi webcam treo: read() không trả về, release() chờ read() xong."""

    def __init__(self):
        self.unblock = threading.Event()
        self.reading = threading.Event()
        self.released = False

    def isOpened(self):
        return True

    def set(self, *args):
        return True

    def read(self):
        self.reading.set()
        self.unblock.wait()
        return False, None

    def release(self):
        self.unblock.wait()
        self.released = True


def test_stopping_a_stuck_webcam_returns_and_the_camera_is_released_later(monkeypatch, cfg):
    cfg(CAMERA_RECONNECT_SECONDS=0.1)
    cap = StuckCapture()
    monkeypatch.setattr(CaptureWorker, "_open", lambda self: cap)
    worker = CaptureWorker(0)
    worker.start()
    assert cap.reading.wait(2.0)

    started = time.monotonic()
    worker.stop()
    assert time.monotonic() - started < 5.0       # trước đây: treo mãi ở cap.release()
    assert not cap.released

    cap.unblock.set()                             # lần đọc kẹt cuối cùng trả về
    worker._thread.join(3.0)
    assert cap.released and not worker._thread.is_alive()


def test_stopping_a_healthy_source_still_releases_it(monkeypatch):
    class Healthy:
        released = False

        def isOpened(self):
            return True

        def set(self, *args):
            return True

        def get(self, prop):
            return 30.0

        def read(self):
            time.sleep(0.01)
            return False, None

        def release(self):
            Healthy.released = True

    monkeypatch.setattr(CaptureWorker, "_open", lambda self: Healthy())
    worker = CaptureWorker("video.mp4")           # file: hết hình -> thread tự kết thúc
    worker.start()
    worker.stop()
    assert Healthy.released
