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


def shrink(frame: np.ndarray, max_width: int) -> Tuple[np.ndarray, float]:
    """Thu nhỏ frame về bề rộng <= max_width. Trả (frame_nhỏ, scale) với scale = rộng gốc / rộng nhỏ."""
    h, w = frame.shape[:2]
    if not max_width or w <= max_width:
        return frame, 1.0
    factor = w / float(max_width)
    nw, nh = int(max_width), max(1, int(round(h / factor)))
    # Hệ số nguyên (2560 -> 1280) : INTER_AREA có đường tắt nhanh và nét; lẻ -> INTER_LINEAR.
    interp = cv2.INTER_AREA if abs(factor - round(factor)) < 1e-6 else cv2.INTER_LINEAR
    return cv2.resize(frame, (nw, nh), interpolation=interp), w / float(nw)


class CaptureWorker:
    def __init__(self, source: Union[int, str], on_video_end=None, max_width: int = 0):
        """source       : 0, 1... = webcam; "rtsp://..." = camera IP; đường dẫn file = video
        on_video_end : hàm gọi khi file video hết; None = không cần
        max_width    : thu nhỏ frame về bề rộng này; 0 = giữ nguyên
        """
        self.source = int(source) if isinstance(source, str) and source.isdigit() else source
        self.on_video_end = on_video_end
        # > 0: thread đọc camera thu nhỏ luôn frame cho nhận diện/vẽ (song song từng camera,
        # cv2 nhả GIL) — vòng Engine không phải đụng tới frame 1440p nữa. Frame gốc vẫn giữ
        # cho các bước cần chi tiết (cắt mặt, cắt số áo, chụp đăng ký).
        self.max_width = int(max_width or 0)
        self.is_live = is_live(self.source)  # True = camera thật (tự kết nối lại); False = file video
        self.online = False  # True khi lần đọc gần nhất thành công

        self._cap: Optional[cv2.VideoCapture] = None  # kết nối OpenCV tới camera
        self._frame: Optional[np.ndarray] = None  # frame GỐC mới nhất
        self._small: Optional[np.ndarray] = None  # cùng frame đó, đã thu nhỏ (cho YOLO)
        self._scale = 1.0  # rộng gốc / rộng nhỏ
        self._version = 0  # tăng 1 mỗi frame mới -> Engine biết có frame mới
        # Đo trễ: lúc đọc được frame mới nhất (monotonic) và số frame / giây thật sự đọc từ camera.
        self.read_at = 0.0
        self.read_fps = 0.0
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
            if self._thread.is_alive():
                # Thread còn kẹt trong cap.read() / mở camera (driver webcam treo, MSMF). Gọi release()
                # từ đây sẽ chờ chính lần đọc kẹt đó -> treo luôn việc xoá / đổi camera và khởi động lại
                # engine. Bỏ lại thread (daemon): nó tự release khi lần đọc trả về (cuối _run).
                print(f"[Capture] nguồn {self.source!r} không phản hồi, bỏ qua giải phóng camera")
                return
        if self._cap:
            self._cap.release()
            self._cap = None

    def read_latest(self) -> Tuple[int, Optional[np.ndarray]]:
        """Trả (version, frame GỐC). version tăng mỗi frame mới -> engine biết frame có mới không."""
        with self._lock:
            if self._frame is None:
                return self._version, None
            return self._version, self._frame

    def read_latest_pair(self) -> Tuple[int, Optional[np.ndarray], Optional[np.ndarray], float]:
        """Trả (version, frame_nhỏ, frame_gốc, scale) — scale = rộng gốc / rộng nhỏ."""
        with self._lock:
            return self._version, self._small, self._frame, self._scale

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
        """Thân thread: đọc frame liên tục, chỉ giữ cái mới nhất; mất hình thì gọi _reconnect()."""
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

            got = time.monotonic()
            small, scale = shrink(frame, self.max_width)
            with self._lock:
                self._frame = frame
                self._small, self._scale = small, scale
                self._version += 1
            if self.read_at:
                gap = got - self.read_at
                if gap > 0:
                    self.read_fps = 0.9 * self.read_fps + 0.1 * (1.0 / gap) if self.read_fps else 1.0 / gap
            self.read_at = got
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
        # BR-75: thử kết nối lại mỗi CAMERA_RECONNECT_SECONDS (5 giây).
        for _ in range(max(1, int(float(settings.CAMERA_RECONNECT_SECONDS) * 10))):
            if self._stop.is_set():
                return False
            time.sleep(0.1)
        self._cap = self._open()
        return self._cap is not None
