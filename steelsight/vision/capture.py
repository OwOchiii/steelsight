"""
CaptureWorker — mỗi camera một thread đọc frame, luôn giữ frame MỚI NHẤT.
Engine inference lấy frame mới nhất bất kỳ lúc nào -> không tích luỹ độ trễ buffer.
Hỗ trợ webcam (index), RTSP (tự reconnect) và file video (phát đúng tốc độ).
"""
import os
import threading
import time
from typing import Optional, Tuple, Union

import cv2
import numpy as np

from steelsight.core import config as settings


def is_live(source) -> bool:
    if isinstance(source, int):
        return True
    if isinstance(source, str):
        low = source.lower()
        if low.isdigit():
            return True
        return low.startswith(("rtsp://", "rtmp://", "http://", "https://"))
    return False


def is_rtsp(source) -> bool:
    return isinstance(source, str) and source.lower().startswith(("rtsp://", "rtmp://"))


class CaptureWorker:
    def __init__(self, source: Union[int, str], on_video_end=None):
        self.source = int(source) if isinstance(source, str) and source.isdigit() else source
        self.on_video_end = on_video_end
        self.is_live = is_live(self.source)
        self.online = False

        self._cap: Optional[cv2.VideoCapture] = None
        self._frame: Optional[np.ndarray] = None
        self._version = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
        if self._cap:
            self._cap.release()
            self._cap = None

    def read_latest(self) -> Tuple[int, Optional[np.ndarray]]:
        """Trả (version, frame). version tăng mỗi frame mới -> engine biết frame có mới không."""
        with self._lock:
            if self._frame is None:
                return self._version, None
            return self._version, self._frame

    # ------------------------------------------------------------------
    def _open(self) -> Optional[cv2.VideoCapture]:
        if is_rtsp(self.source):
            # GÁN TRỰC TIẾP (không setdefault): live engine cần low_delay/nobuffer,
            # phải GHI ĐÈ chuỗi mà bước probe camera lúc khởi động đã set trước đó.
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
                "rtsp_transport;tcp|analyzeduration;1000000|fflags;nobuffer|flags;low_delay|stimeout;5000000"
            )
            cap = cv2.VideoCapture(self.source, cv2.CAP_FFMPEG)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return cap
        if isinstance(self.source, int):
            cap = cv2.VideoCapture(self.source)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return cap
        return cv2.VideoCapture(self.source)  # file video

    def _run(self):
        self._cap = self._open()
        video_fps = 30.0
        if not self.is_live and self._cap:
            f = self._cap.get(cv2.CAP_PROP_FPS)
            video_fps = f if f and f > 0 else 30.0
        frame_delay = 0.0 if self.is_live else 1.0 / video_fps

        while not self._stop.is_set():
            if not self._cap or not self._cap.isOpened():
                if not self._reconnect():
                    break
                continue

            ret, frame = self._cap.read()
            if not ret or frame is None:
                self.online = False
                if not self.is_live:
                    if callable(self.on_video_end):
                        try:
                            self.on_video_end()
                        except Exception:
                            pass
                    break
                if not self._reconnect():
                    break
                continue

            with self._lock:
                self._frame = frame
                self._version += 1
            self.online = True

            if frame_delay > 0:
                time.sleep(frame_delay)
            elif self.is_live:
                time.sleep(0.001)  # nhường CPU

        if self._cap:
            self._cap.release()
            self._cap = None

    def _reconnect(self) -> bool:
        """Đóng & mở lại nguồn live. Trả False nếu được yêu cầu dừng."""
        if self._cap:
            self._cap.release()
            self._cap = None
        if not self.is_live:
            return False
        for _ in range(20):
            if self._stop.is_set():
                return False
            time.sleep(0.1)
        self._cap = self._open()
        return self._cap is not None
