#!/usr/bin/env python3
"""
SteelSight-AI v3 — chạy: py -3.10 run.py
Khởi động server FastAPI rồi tự mở dashboard trong trình duyệt (kèm khoá của lần chạy này).
"""
import os
import sys
import threading
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    # Giới hạn thread OpenCV trước khi pipeline chạy (tránh oversubscription).
    import cv2
    from steelsight.core import config
    cv2.setNumThreads(max(1, int(config.OPENCV_NUM_THREADS)))

    from steelsight.web import access
    url = f"http://127.0.0.1:{config.PORT}"
    threading.Timer(1.5, lambda: webbrowser.open(access.launch_url(url))).start()
    print(f"SteelSight AI v3 — dashboard: {url}")

    import uvicorn
    uvicorn.run("steelsight.web.app:app", host=config.HOST, port=int(config.PORT),
                log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
