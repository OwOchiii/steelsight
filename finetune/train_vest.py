"""
Bước 2 — Fine-tune model hiện tại để nhận áo phản quang / không mặc áo tốt hơn.

  .venv/Scripts/python.exe finetune/train_vest.py                 (train + so sánh)
  .venv/Scripts/python.exe finetune/train_vest.py --export        (+ build TensorRT nếu model mới tốt hơn)
  .venv/Scripts/python.exe finetune/train_vest.py --compare-only finetune/runs/vest_ft/weights/best.pt

ĐÓNG app SteelSight trước khi chạy — train cần trọn GPU (vài giờ trên RTX 4060 Laptop).

Fine-tune = bắt đầu từ BẢN SAO của models/yolo26m_best.pt và tạo model MỚI:
  finetune/runs/<tên>/weights/best.pt   (model gốc KHÔNG bị sửa)
--export chép model mới vào models/<tên-mới>.pt + build .engine -> hiện trong dropdown model
của app; app vẫn dùng model cũ cho tới khi bạn tự chọn model mới.

Mặc định chọn để HẠN CHẾ "quên" kiến thức cũ (bộ dữ liệu chỉ ~1000 ảnh):
  - freeze 10 lớp đầu (backbone), lr0 nhỏ, 40 epoch, early stop sau 15 epoch không tiến bộ.
"""
import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
FOCUS = ["Helmet", "NoHelmet", "Vest", "NoVest", "Person"]


def gpu_busy_warning():
    try:
        import torch
        if not torch.cuda.is_available():
            print("⚠ Không thấy GPU CUDA — train trên CPU sẽ RẤT chậm.")
            return
        free, total = torch.cuda.mem_get_info()
        if free < total * 0.6:
            print(f"⚠ GPU đang bị dùng ({(total - free) / 2**30:.1f}/{total / 2**30:.1f} GB) — "
                  "hãy đóng app SteelSight / game trước khi train.")
    except Exception:
        pass


def per_class(weights: str, data: str, imgsz: int, batch: int) -> dict:
    """mAP50 + mAP50-95 theo lớp trên tập val của data.yaml."""
    from ultralytics import YOLO
    m = YOLO(weights)
    r = m.val(data=data, split="val", imgsz=imgsz, batch=batch, device=0, plots=False,
              verbose=False, workers=2)
    out = {"all": (float(r.box.map50), float(r.box.map))}
    for k, ci in enumerate(r.box.ap_class_index):
        name = r.names[int(ci)]
        out[name] = (float(r.box.ap50[k]), float(r.box.ap[k]))
    return out


def compare(old: str, new: str, data: str, imgsz: int, batch: int) -> bool:
    print("\nĐang đánh giá model CŨ và MỚI trên cùng tập val ...")
    a = per_class(old, data, imgsz, batch)
    b = per_class(new, data, imgsz, batch)
    print(f"\n{'lớp':10s} {'cũ mAP50':>9s} {'mới mAP50':>10s} {'chênh':>7s}   {'cũ 50-95':>8s} {'mới 50-95':>9s}")
    for n in FOCUS + ["all"]:
        if n not in a and n not in b:
            continue
        a50, a95 = a.get(n, (0.0, 0.0))
        b50, b95 = b.get(n, (0.0, 0.0))
        print(f"{n:10s} {a50:9.3f} {b50:10.3f} {b50 - a50:+7.3f}   {a95:8.3f} {b95:9.3f}")
    vest_up = b.get("Vest", (0, 0))[1] >= a.get("Vest", (0, 0))[1]
    novest_up = b.get("NoVest", (0, 0))[1] > a.get("NoVest", (0, 0))[1]
    helmet_ok = b.get("Helmet", (0, 0))[1] >= a.get("Helmet", (0, 0))[1] - 0.03
    better = vest_up and novest_up and helmet_ok
    print("\nKết luận: " + ("model MỚI tốt hơn về áo, mũ không giảm đáng kể." if better else
          "model mới CHƯA tốt hơn ("
          + ", ".join(t for t, ok in (("Vest", vest_up), ("NoVest", novest_up),
                                       ("Helmet giữ được", helmet_ok)) if not ok)
          + " chưa đạt) — giữ model cũ."))
    print("Lưu ý: đây là điểm trên ảnh của Ultralytics; hãy thử thêm compare_live.py trên camera thật.")
    return better


def export(new_pt: Path, name: str, imgsz: int) -> None:
    from ultralytics import YOLO
    dst = ROOT / "models" / f"{name}.pt"
    if dst.exists():
        dst = ROOT / "models" / f"{name}_{datetime.now():%Y%m%d_%H%M}.pt"
    shutil.copy2(new_pt, dst)
    print(f"\nĐã chép model mới -> {dst}")
    print("Đang build TensorRT engine (FP16, batch≤4) — vài phút ...")
    out = YOLO(str(dst)).export(format="engine", imgsz=imgsz, dynamic=True, batch=4, half=True,
                                workspace=2, device=0)
    print(f"Xong: {out}\nChọn file này trong dropdown model của app để dùng thử.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(HERE / "datasets" / "ppe5" / "data.yaml"))
    ap.add_argument("--base", default=str(ROOT / "models" / "yolo26m_best.pt"))
    ap.add_argument("--name", default="vest_ft", help="tên lần chạy + tên file model mới")
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=8, help="8 vừa với 8 GB VRAM ở imgsz 640")
    ap.add_argument("--freeze", type=int, default=10, help="số lớp đầu giữ nguyên (0 = train hết)")
    ap.add_argument("--lr0", type=float, default=0.001)
    ap.add_argument("--export", action="store_true", help="build .engine nếu model mới tốt hơn")
    ap.add_argument("--force-export", action="store_true", help="build .engine dù không tốt hơn")
    ap.add_argument("--compare-only", metavar="NEW_PT", help="bỏ qua train, chỉ so sánh")
    args = ap.parse_args()

    if not Path(args.data).exists():
        sys.exit(f"Chưa có {args.data} — chạy finetune/prepare_data.py trước.")
    if not Path(args.base).exists():
        sys.exit(f"Không thấy model gốc {args.base}")

    if args.compare_only:
        new_pt = Path(args.compare_only)
    else:
        gpu_busy_warning()
        from ultralytics import YOLO
        model = YOLO(args.base)
        model.train(
            data=args.data, epochs=args.epochs, imgsz=args.imgsz, batch=args.batch,
            freeze=args.freeze, lr0=args.lr0, lrf=0.1, optimizer="AdamW", cos_lr=True,
            warmup_epochs=1, patience=15, close_mosaic=5, device=0, workers=2, amp=True,
            project=str(HERE / "runs"), name=args.name, exist_ok=False, plots=True,
        )
        new_pt = Path(model.trainer.best)
        print(f"\nModel mới: {new_pt}")

    better = compare(args.base, str(new_pt), args.data, args.imgsz, args.batch)
    if args.force_export or (args.export and better):
        export(new_pt, f"yolo26m_{args.name}", args.imgsz)
    elif args.export:
        print("Không build engine vì model mới chưa tốt hơn (dùng --force-export nếu vẫn muốn thử).")


if __name__ == "__main__":
    main()
