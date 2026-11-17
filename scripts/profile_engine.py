"""
Đo thời gian TỪNG BƯỚC của vòng Engine thật (cùng model, cùng camera trong data/cameras.json)
để biết FPS thấp do đâu. KHÔNG ghi bằng chứng, KHÔNG phát còi, KHÔNG gửi ERP.

  python scripts/profile_engine.py --seconds 20
  python scripts/profile_engine.py --seconds 20 --no-vest      (tắt OCR số áo để so sánh)

Lưu ý: nếu app SteelSight đang chạy cùng lúc, hai bên tranh GPU/CPU -> số tuyệt đối xấu hơn
thực tế, nhưng vẫn so sánh được trước / sau khi sửa.
"""
import argparse
import os
import sys
import threading
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from steelsight.core import config  # noqa: E402
from steelsight import engine as engine_mod  # noqa: E402
from steelsight.vision import render  # noqa: E402
from steelsight.vision.detector import Detector  # noqa: E402
from steelsight.safety import monitor as safety_mod  # noqa: E402
from steelsight.vision import tracker as tracker_mod  # noqa: E402


class Timer:
    def __init__(self):
        self.tot = defaultdict(float)
        self.n = defaultdict(int)
        self.lock = threading.Lock()

    def wrap(self, name, fn):
        def inner(*a, **kw):
            t = time.perf_counter()
            try:
                return fn(*a, **kw)
            finally:
                dt = time.perf_counter() - t
                with self.lock:
                    self.tot[name] += dt
                    self.n[name] += 1
        return inner

    def reset(self):
        with self.lock:
            self.tot.clear()
            self.n.clear()


class NullStorage:
    def save_evidence(self, *a, **kw):
        return None

    def insert(self, *a, **kw):
        pass

    def log_gate(self, *a, **kw):
        pass


class NullLinks:
    count = 0

    def worker_for(self, *_):
        return None

    def link_of_user(self, *_):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--warmup", type=float, default=8)
    ap.add_argument("--no-vest", action="store_true")
    args = ap.parse_args()

    T = Timer()
    # Không phát còi / TTS khi đo.
    engine_mod.sound_alert = lambda *a, **kw: None

    det = Detector(config.MODEL_PATH)
    print(f"Đang nạp model {config.MODEL_PATH} ...", flush=True)
    if not det.wait_ready(180):
        print("Model không sẵn sàng"); return
    print(f"Model: {det.backend_label} | imgsz {det.imgsz} | batch {det.max_batch}", flush=True)

    vest = None
    if not args.no_vest and config.VEST_ID_ENABLED:
        from steelsight.people.vest import VestService
        vest = VestService(NullLinks())
        vest.start()
        vest.ocr.load_async()
        t0 = time.time()
        while not vest.ocr.ready and time.time() - t0 < 120:
            time.sleep(0.5)
        print(f"Vest OCR: {vest.ocr.status} {vest.ocr.device}", flush=True)
        vest.update = T.wrap("vest.update", vest.update)

    det.predict_batch = T.wrap("detector.predict_batch", det.predict_batch)
    tracker_mod.SimpleTracker.update = T.wrap("tracker.update", tracker_mod.SimpleTracker.update)
    safety_mod.SafetyMonitor.process = T.wrap("safety.process", safety_mod.SafetyMonitor.process)
    engine_mod.associate_violations = T.wrap("associate", engine_mod.associate_violations)
    engine_mod.associate_ppe = T.wrap("associate", engine_mod.associate_ppe)
    render.draw_frame = T.wrap("render.draw_frame", render.draw_frame)
    if hasattr(render, "draw_scaled"):
        render.draw_scaled = T.wrap("render.draw_scaled", render.draw_scaled)
    cv2 = engine_mod.cv2
    cv2.imencode = T.wrap("cv2.imencode", cv2.imencode)
    cv2.resize = T.wrap("cv2.resize (all threads)", cv2.resize)

    cams = config.load_cameras() if hasattr(config, "load_cameras") else None
    if not cams:
        import json
        with open(config.CAMERAS_JSON_PATH, encoding="utf-8-sig") as f:
            data = json.load(f)
        cams = data if isinstance(data, list) else data.get("cameras", [])
    print(f"{len(cams)} camera", flush=True)

    eng = engine_mod.Engine(cams, det, NullStorage(), engine_mod.EventBus(), face=None, vest=vest)
    per_cam = defaultdict(int)
    timed_process = T.wrap("engine._process (tổng/cam)", eng._process)

    def counted_process(i, *a, **kw):
        per_cam[i] += 1
        return timed_process(i, *a, **kw)
    eng._process = counted_process
    loop_n = [0]
    orig_predict = det.predict_batch

    def counted(frames):
        loop_n[0] += 1
        return orig_predict(frames)
    det.predict_batch = counted
    eng.start()

    print(f"Khởi động {args.warmup:.0f}s ...", flush=True)
    time.sleep(args.warmup)
    T.reset()
    loop_n[0] = 0
    per_cam.clear()
    import psutil  # noqa: E402
    proc = psutil.Process()
    proc.cpu_percent(None)
    t0 = time.perf_counter()
    time.sleep(args.seconds)
    wall = time.perf_counter() - t0
    cpu = proc.cpu_percent(None) / psutil.cpu_count()
    stats = {i: dict(s) for i, s in eng.stats.items()}
    eng.stop()
    if vest:
        vest.stop()

    print(f"\n=== {wall:.1f}s | {loop_n[0]} vòng batch ({loop_n[0] / wall:.1f}/s) | "
          f"CPU tiến trình {cpu:.0f}% toàn máy ===")
    for i, s in stats.items():
        print(f"  cam{i}: {per_cam[i] / wall:5.1f} fps trung bình  online={s.get('online')}  "
              f"người={s.get('persons')}")
    print(f"\n{'bước':34s} {'lần':>6s} {'ms/lần':>8s} {'ms/giây':>9s}")
    for k in sorted(T.tot, key=lambda k: -T.tot[k]):
        n = T.n[k]
        print(f"{k:34s} {n:6d} {1000 * T.tot[k] / max(1, n):8.2f} {1000 * T.tot[k] / wall:9.1f}")
    print("\nms/giây = tổng thời gian bước đó chiếm trong mỗi giây (1000 = chiếm trọn 1 luồng).")


if __name__ == "__main__":
    main()
