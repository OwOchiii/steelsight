"""
Đo FPS giải mã THÔ của camera (không chạy nhận diện) để biết nghẽn ở đâu.

Mở tất cả camera CÙNG LÚC (giống app), đọc trong N giây, in ra:
  codec (h264/hevc), độ phân giải, FPS camera khai báo, FPS đọc được thực tế.

Chạy 2 lần để so sánh:
  python scripts/bench_cameras.py --ips 192.168.1.64 192.168.1.65 ... --password XXX
  python scripts/bench_cameras.py --ips ... --password XXX --hw     (giải mã bằng GPU nếu OpenCV hỗ trợ)

Hoặc truyền URL đầy đủ:
  python scripts/bench_cameras.py --urls rtsp://admin:pw@192.168.1.64:554/Streaming/Channels/101 ...
"""
import argparse
import os
import threading
import time

import cv2


def fourcc_str(v: float) -> str:
    v = int(v)
    s = "".join(chr((v >> 8 * i) & 0xFF) for i in range(4))
    return s.strip("\x00") or "?"


def open_cap(url: str, hw: bool):
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
        "rtsp_transport;tcp|analyzeduration;1000000|fflags;nobuffer|flags;low_delay|stimeout;5000000"
    )
    if hw:
        if not hasattr(cv2, "CAP_PROP_HW_ACCELERATION"):
            print("  ! Bản OpenCV này không có CAP_PROP_HW_ACCELERATION -> dùng CPU")
            return cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        return cv2.VideoCapture(url, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_ANY,
        ])
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG)


def worker(name: str, url: str, hw: bool, seconds: float, out: dict, start_evt: threading.Event):
    cap = open_cap(url, hw)
    if not cap.isOpened():
        out[name] = {"error": "không mở được stream"}
        start_evt.wait()
        return
    info = {
        "codec": fourcc_str(cap.get(cv2.CAP_PROP_FOURCC)),
        "size": f"{int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}",
        "cam_fps": round(cap.get(cv2.CAP_PROP_FPS), 1),
        "hw": "-",
    }
    if hasattr(cv2, "CAP_PROP_HW_ACCELERATION"):
        mode = int(cap.get(cv2.CAP_PROP_HW_ACCELERATION))
        info["hw"] = {0: "CPU", 1: "ANY", 2: "D3D11", 3: "VAAPI", 4: "MFX"}.get(mode, str(mode))
    start_evt.wait()  # tất cả cùng bắt đầu đo
    n, fails = 0, 0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        ok = cap.grab() and cap.retrieve()[0]
        if ok:
            n += 1
        else:
            fails += 1
            if fails > 50:
                break
    dt = time.perf_counter() - t0
    cap.release()
    info["read_fps"] = round(n / dt, 1) if dt > 0 else 0
    info["fails"] = fails
    out[name] = info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", nargs="*", default=[])
    ap.add_argument("--ips", nargs="*", default=[])
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="")
    ap.add_argument("--path", default="/Streaming/Channels/101", help="101 = luồng chính, 102 = luồng phụ")
    ap.add_argument("--port", type=int, default=554)
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--hw", action="store_true", help="thử giải mã phần cứng (GPU)")
    a = ap.parse_args()

    urls = list(a.urls) + [
        f"rtsp://{a.user}:{a.password}@{ip}:{a.port}{a.path}" for ip in a.ips
    ]
    if not urls:
        ap.error("cần --urls hoặc --ips")

    print(f"OpenCV {cv2.__version__} | {len(urls)} camera | {a.seconds:.0f}s | "
          f"{'GPU (--hw)' if a.hw else 'CPU'}")
    out, start_evt = {}, threading.Event()
    threads = []
    for i, u in enumerate(urls):
        t = threading.Thread(target=worker, args=(f"cam{i}", u, a.hw, a.seconds, out, start_evt), daemon=True)
        t.start()
        threads.append(t)
    time.sleep(3)  # chờ các stream kết nối
    start_evt.set()
    for t in threads:
        t.join(a.seconds + 15)

    print(f"\n{'cam':5} {'codec':6} {'size':10} {'cam_fps':>7} {'read_fps':>8} {'decode':>6} fails")
    for i in range(len(urls)):
        r = out.get(f"cam{i}", {"error": "timeout"})
        if "error" in r:
            print(f"cam{i:<2} LỖI: {r['error']}")
            continue
        print(f"cam{i:<2} {r['codec']:6} {r['size']:10} {r['cam_fps']:>7} {r['read_fps']:>8} {r['hw']:>6} {r['fails']}")
    print("\nĐọc kết quả:")
    print("  read_fps ≈ cam_fps  -> giải mã KHÔNG nghẽn; 8 FPS là do pipeline nhận diện (gửi kết quả cho Claude).")
    print("  read_fps << cam_fps -> CPU giải mã không kịp: đổi camera sang H.264 / thử --hw.")
    print("  cam_fps thấp (≤10)  -> camera đang đặt FPS thấp: chỉnh trong web camera.")
    print("  codec 'hevc'        = H.265 (nặng); 'h264' = H.264.")


if __name__ == "__main__":
    main()
