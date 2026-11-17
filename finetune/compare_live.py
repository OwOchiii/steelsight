"""
Bước 3 — So model CŨ và MỚI trên CÙNG camera thật, cùng lúc.

  .venv/Scripts/python.exe finetune/compare_live.py --new models/yolo26m_vest_ft.pt --cam 0 --seconds 60

Trong lúc chạy: đi qua camera CÓ áo ~20 giây, rồi CỞI áo (cầm trên tay) ~20 giây.
In ra mỗi 5 giây: % frame có người mà mỗi model thấy Vest / NoVest; lưu ảnh ghép
cũ | mới vào finetune/compare/<giờ>/ để xem tận mắt.

Nên ĐÓNG app SteelSight khi chạy (tranh GPU + camera vẫn chạy được nhưng chậm hơn).
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def norm(n):
    return str(n).lower().replace("-", "").replace("_", "").replace(" ", "")


def camera_source(idx: int):
    from steelsight.core import config
    with open(config.CAMERAS_JSON_PATH, encoding="utf-8-sig") as f:
        cams = json.load(f)
    cams = cams if isinstance(cams, list) else cams.get("cameras", [])
    if not 0 <= idx < len(cams):
        sys.exit(f"Không có camera số {idx} (có {len(cams)} camera).")
    return cams[idx].get("name", f"cam{idx}"), cams[idx]["source"]


def run(model, frame, imgsz, conf):
    r = model.predict(frame, imgsz=imgsz, conf=conf, verbose=False, device=0)[0]
    names = r.names
    boxes = r.boxes.data.cpu().numpy() if r.boxes is not None and len(r.boxes) else np.zeros((0, 6))
    return [(norm(names[int(b[5])]), float(b[4]), tuple(int(v) for v in b[:4])) for b in boxes]


def draw(frame, dets, title):
    out = frame.copy()
    color = {"vest": (0, 200, 255), "novest": (0, 0, 255), "helmet": (0, 200, 0),
             "nohelmet": (0, 0, 255), "person": (200, 200, 200)}
    for n, c, (x1, y1, x2, y2) in dets:
        col = color.get(n, (255, 255, 255))
        cv2.rectangle(out, (x1, y1), (x2, y2), col, 3 if n.startswith("no") else 2)
        cv2.putText(out, f"{n} {c:.2f}", (x1, max(15, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
    cv2.putText(out, title, (12, 32), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default=str(ROOT / "models" / "yolo26m_best.engine"))
    ap.add_argument("--new", required=True, help="model mới (.pt hoặc .engine)")
    ap.add_argument("--cam", type=int, default=0, help="số thứ tự camera trong data/cameras.json")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--save-every", type=float, default=3.0, help="giây giữa 2 ảnh ghép lưu lại")
    args = ap.parse_args()

    from ultralytics import YOLO
    old, new = YOLO(args.old, task="detect"), YOLO(args.new, task="detect")
    name, src = camera_source(args.cam)
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
    cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG) if str(src).startswith("rtsp") else cv2.VideoCapture(src)
    if not cap.isOpened():
        sys.exit(f"Không mở được camera {name}")
    out_dir = HERE / "compare" / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Camera: {name} | cũ: {Path(args.old).name} | mới: {Path(args.new).name}\nẢnh lưu: {out_dir}")

    win = {"old": Counter(), "new": Counter()}
    tot = {"old": Counter(), "new": Counter()}
    t0 = time.time()
    last_print = last_save = t0
    while time.time() - t0 < args.seconds:
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        if w > 1280:
            frame = cv2.resize(frame, (1280, int(h * 1280 / w)), interpolation=cv2.INTER_AREA)
        res = {"old": run(old, frame, args.imgsz, args.conf), "new": run(new, frame, args.imgsz, args.conf)}
        for k, dets in res.items():
            kinds = {n for n, _, _ in dets}
            if "person" not in kinds:
                continue
            for c in (win[k], tot[k]):
                c["frames"] += 1
                c["vest"] += "vest" in kinds
                c["novest"] += "novest" in kinds
        now = time.time()
        if now - last_save >= args.save_every:
            last_save = now
            side = np.hstack([draw(frame, res["old"], "CU"), draw(frame, res["new"], "MOI")])
            cv2.imwrite(str(out_dir / f"{now - t0:05.1f}s.jpg"), side)
        if now - last_print >= 5:
            last_print = now
            line = f"{now - t0:5.0f}s"
            for k in ("old", "new"):
                f = max(1, win[k]["frames"])
                line += (f" | {'cũ ' if k == 'old' else 'mới'}: Vest {100 * win[k]['vest'] / f:3.0f}%"
                         f"  NoVest {100 * win[k]['novest'] / f:3.0f}%  ({win[k]['frames']} frame có người)")
            print(line, flush=True)
            win = {"old": Counter(), "new": Counter()}
    cap.release()
    print("\nTổng:")
    for k in ("old", "new"):
        f = max(1, tot[k]["frames"])
        print(f"  {'cũ ' if k == 'old' else 'mới'}: Vest {100 * tot[k]['vest'] / f:.0f}%  "
              f"NoVest {100 * tot[k]['novest'] / f:.0f}%  trên {tot[k]['frames']} frame có người")
    print(f"Ảnh ghép: {out_dir}")


if __name__ == "__main__":
    main()
