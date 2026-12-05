"""The dashboard shows how old a frame is when its JPEG is ready (trễ) next to FPS."""
import time

import numpy as np

from steelsight.engine import StreamEncoder


def test_the_encoder_measures_how_old_the_frame_is(monkeypatch):
    from steelsight import engine as eng
    monkeypatch.setattr(eng.render, "draw_frame", lambda frame, *a, **k: frame)
    got = []
    enc = StreamEncoder(0, detector=None, sink=lambda i, buf: got.append(buf))
    try:
        frame = np.zeros((40, 40, 3), np.uint8)
        enc.submit(frame, [], [], {}, {}, {}, time.monotonic() - 0.25)   # read 250 ms ago
        deadline = time.time() + 3
        while enc.age_ms is None and time.time() < deadline:
            time.sleep(0.01)
        assert got and 250 <= enc.age_ms < 1500
    finally:
        enc.stop()
