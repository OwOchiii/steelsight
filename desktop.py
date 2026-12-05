#!/usr/bin/env python3
"""
SteelSight-AI v3 — ỨNG DỤNG DESKTOP (.exe), KHÔNG qua trình duyệt.

Kiến trúc: engine + UI v3 được giữ nguyên; server FastAPI chạy trong 1 thread chỉ ở
loopback (127.0.0.1, cổng tự do ngẫu nhiên — không lộ ra mạng), còn giao diện hiển thị
trong CỬA SỔ NATIVE bằng pywebview (WebView2 của Windows). Người dùng chỉ thấy một app.

Đóng cửa sổ -> server tự tắt -> engine giải phóng camera/GPU.
"""
import os
import socket
import sys
import threading
import time

# Bản .exe windowed (console=False) có sys.stdout/stderr = None -> mọi print()/logging
# (kể cả uvicorn gọi stdout.isatty()) sẽ crash. Gắn sink an toàn ngay từ đầu.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _free_loopback_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


TASKBAR_PX = 48          # chừa thanh taskbar Windows khi xếp 2 cửa sổ trên 1 màn hình
MAIN_SHARE = 0.58        # 1 màn hình: bảng điều khiển bên trái 58%, màn hình cổng bên phải


def gate_layout(screens):
    """Vị trí 2 cửa sổ. Trả về (kwargs cho cửa sổ cổng, (x, y, w, h) cho cửa sổ chính hoặc None).

    - Có màn hình phụ: cổng toàn màn hình ở màn hình 2 (quay về phía công nhân), cửa sổ chính
      giữ nguyên.
    - Chỉ 1 màn hình: vẫn là 2 cửa sổ riêng, xếp cạnh nhau — chính bên trái, cổng bên phải.
    """
    screens = list(screens or [])
    if len(screens) > 1:
        return {"screen": screens[1], "fullscreen": True}, None
    if not screens:
        return {"width": 1280, "height": 800, "min_size": (640, 480)}, None
    s = screens[0]
    h = max(480, int(s.height) - TASKBAR_PX)
    split = int(int(s.width) * MAIN_SHARE)
    gate = {"x": int(s.x) + split, "y": int(s.y), "width": int(s.width) - split, "height": h,
            "min_size": (480, 480)}
    return gate, (int(s.x), int(s.y), split, h)


class _GateWindow:
    """Cửa sổ màn hình cổng cho công nhân — luôn là cửa sổ RIÊNG, chỉ mở 1 cái."""

    def __init__(self, webview, url: str, main_win=None):
        self.webview = webview
        self.url = url
        self.main = main_win
        self.win = None
        self._lock = threading.Lock()

    def open(self):
        with self._lock:
            if self.win is not None:
                try:
                    self.win.restore()
                    self.win.show()
                    return
                except Exception:
                    self.win = None
            gate_kw, main_rect = gate_layout(getattr(self.webview, "screens", None))
            self.win = self.webview.create_window("SteelSight — Màn hình cổng", self.url, **gate_kw)
            self.win.events.closed += self._closed
            if main_rect is not None and self.main is not None:
                x, y, w, h = main_rect
                try:
                    self.main.restore()
                    self.main.move(x, y)
                    self.main.resize(w, h)
                except Exception as e:
                    print(f"[Desktop] không xếp được cửa sổ chính: {e}")

    def open_on_start(self):
        """Gọi khi giao diện đã chạy: tự mở màn hình cổng nếu bật và có camera cổng."""
        try:
            from steelsight.core import config
            from steelsight.web.routes.gate_board import gate_cameras
            if config.GATE_WINDOW_ON_START and gate_cameras():
                time.sleep(1.0)          # để cửa sổ chính hiện ra trước
                self.open()
        except Exception as e:
            print(f"[Desktop] không mở được màn hình cổng: {e}")

    def _closed(self):
        with self._lock:
            self.win = None

    def close(self):
        w = self.win
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass


def main():
    debug = "--debug" in sys.argv[1:]          # debug.bat: console kèm file:dòng của từng việc
    if debug:
        from steelsight.core import debug_console
        debug_console.install()

    import cv2
    from steelsight.core import config
    cv2.setNumThreads(max(1, int(config.OPENCV_NUM_THREADS)))

    import uvicorn
    from steelsight.web import access, windows
    from steelsight.web.app import app

    port = _free_loopback_port()
    url = access.launch_url(f"http://127.0.0.1:{port}")
    # log_config=None: KHÔNG để uvicorn cấu hình logging (formatter của nó gọi
    # stdout.isatty() -> lỗi trên bản .exe windowed). App vẫn chạy bình thường.
    server = uvicorn.Server(uvicorn.Config(
        debug_console.trace_requests(app) if debug else app, host="127.0.0.1", port=port, log_level="warning", log_config=None))

    # Thử mở CỬA SỔ NATIVE (pywebview). Nếu thiếu webview / thiếu WebView2 / thiếu
    # Visual C++/.NET -> KHÔNG lỗi cả app, mà tự MỞ TRÌNH DUYỆT mặc định (vẫn chạy đủ).
    try:
        import webview
    except Exception as e:
        webview = None
        print(f"[Desktop] Không có pywebview ({e}) -> mở bằng trình duyệt.")

    if webview is not None:
        # uvicorn tự bỏ qua signal handler khi không ở main thread -> chạy thread an toàn.
        threading.Thread(target=server.run, daemon=True).start()
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        try:
            base = f"http://127.0.0.1:{port}"
            main_win = webview.create_window(
                "SteelSight AI — Giám sát an toàn lao động",
                url, width=1480, height=900, min_size=(800, 600))
            gate = _GateWindow(webview, access.launch_url(base, windows.GATE_PATH), main_win)
            windows.register(gate.open)
            # Đóng cửa sổ chính = thoát app, kể cả khi màn hình cổng còn mở.
            main_win.events.closed += gate.close
            webview.start(gate.open_on_start)   # chặn tới khi đóng hết cửa sổ
            server.should_exit = True
            time.sleep(0.5)
            return 0
        except Exception as e:
            print(f"[Desktop] WebView2 lỗi ({e}) -> chuyển sang trình duyệt.")
            # rơi xuống nhánh trình duyệt bên dưới (server vẫn đang chạy)

    # Fallback: mở trình duyệt mặc định, chạy server ở main thread (chặn).
    import webbrowser
    if not getattr(server, "started", False):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        print(f"SteelSight AI đang chạy: http://127.0.0.1:{port}/")
        server.run()                  # chặn tới khi Ctrl+C / đóng cửa sổ console
    else:
        webbrowser.open(url)
        try:
            while not server.should_exit:
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
    return 0


if __name__ == "__main__":
    # Bắt buộc cho bản đóng gói .exe: tránh các thư viện dùng multiprocessing
    # spawn lại chính file exe thành vòng lặp vô hạn.
    import multiprocessing
    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        # Bản .exe windowed không có console -> ghi traceback ra file cạnh exe để chẩn đoán.
        import traceback
        base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
            else os.path.dirname(os.path.abspath(__file__))
        try:
            with open(os.path.join(base, "startup_error.log"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
