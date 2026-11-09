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


def main():
    import cv2
    from steelsight.core import config
    cv2.setNumThreads(max(1, int(config.OPENCV_NUM_THREADS)))

    import uvicorn
    from steelsight.web import access
    from steelsight.web.app import app

    port = _free_loopback_port()
    url = access.launch_url(f"http://127.0.0.1:{port}")
    # log_config=None: KHÔNG để uvicorn cấu hình logging (formatter của nó gọi
    # stdout.isatty() -> lỗi trên bản .exe windowed). App vẫn chạy bình thường.
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", log_config=None))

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
            webview.create_window(
                "SteelSight AI — Giám sát an toàn lao động",
                url, width=1480, height=900, min_size=(1100, 700))
            webview.start()           # chặn tới khi đóng cửa sổ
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
