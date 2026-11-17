"""
Bước 1 — Tải bộ Ultralytics Construction-PPE và đổi nhãn về 5 lớp của model SteelSight.

  .venv/Scripts/python.exe finetune/prepare_data.py

Kết quả: finetune/datasets/ppe5/  (images/, labels/, data.yaml) — dùng cho train_vest.py.

  helmet -> Helmet     no_helmet -> NoHelmet     vest -> Vest     no_vest -> NoVest
  Person -> Person     (gloves, boots, goggles, forklift... bị bỏ: app không có luật cho chúng)

Giữ NGUYÊN nhãn mũ + người: ảnh có mũ mà không gắn nhãn sẽ dạy model rằng mũ là "nền"
-> nhận diện mũ kém đi sau khi fine-tune.

Thứ tự lớp trong data.yaml lấy ĐÚNG theo model gốc (đọc từ file .pt) để fine-tune tiếp được.
Script ĐẾM số box thật của từng lớp sau khi đổi — trang tài liệu ghi có no_vest nhưng có ý kiến
cho rằng nhãn không có; nếu NoVest = 0 script sẽ báo rõ.
"""
import argparse
import os
import shutil
import sys
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
URL = "https://github.com/ultralytics/assets/releases/download/v0.0.0/construction-ppe.zip"

# Danh sách lớp bản mới (12 lớp, có no_vest) — dùng khi zip không kèm file yaml.
UPSTREAM_NAMES = ["helmet", "gloves", "vest", "boots", "goggles", "Person", "no_helmet",
                  "no_goggle", "no_gloves", "no_boots", "forklift", "no_vest"]
# tên nguồn (chuẩn hoá) -> tên lớp của model SteelSight (chuẩn hoá)
REMAP = {"helmet": "helmet", "nohelmet": "nohelmet", "vest": "vest", "novest": "novest",
         "person": "person"}
IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def norm(name: str) -> str:
    return str(name).lower().replace("-", "").replace("_", "").replace(" ", "")


def base_names(pt_path: Path):
    """Tên lớp của model gốc theo đúng thứ tự index."""
    from ultralytics import YOLO
    names = YOLO(str(pt_path)).names
    return [names[i] for i in sorted(names)]


def download(url: str, dest: Path):
    if dest.exists() and dest.stat().st_size > 0:
        print(f"Đã có {dest.name} ({dest.stat().st_size / 1e6:.0f} MB) — bỏ qua tải.")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    print(f"Đang tải {url}")
    with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total:
                print(f"\r  {got / 1e6:6.0f} / {total / 1e6:.0f} MB", end="", flush=True)
    print()
    tmp.replace(dest)


def find_root(extract_dir: Path) -> Path:
    """Thư mục chứa images/ + labels/ bên trong zip."""
    for p in [extract_dir] + sorted(extract_dir.rglob("*")):
        if p.is_dir() and (p / "images").is_dir() and (p / "labels").is_dir():
            return p
    raise SystemExit(f"Không thấy images/ + labels/ trong {extract_dir}")


def source_names(root: Path):
    """Tên lớp từ yaml đi kèm zip (nếu có), ngược lại dùng danh sách bản mới."""
    import yaml
    for y in list(root.glob("*.yaml")) + list(root.parent.glob("*.yaml")):
        try:
            d = yaml.safe_load(y.read_text(encoding="utf-8"))
            names = d.get("names")
            if isinstance(names, dict):
                names = [names[k] for k in sorted(names)]
            if names:
                print(f"Tên lớp lấy từ {y.name}: {names}")
                return list(names)
        except Exception:
            continue
    print(f"Zip không kèm yaml — dùng danh sách lớp bản mới: {UPSTREAM_NAMES}")
    return UPSTREAM_NAMES


def place(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)          # hard link: không tốn thêm dung lượng
    except OSError:
        shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(ROOT / "models" / "yolo26m_best.pt"),
                    help="model gốc (.pt) — lấy thứ tự lớp")
    ap.add_argument("--work", default=str(HERE / "datasets"))
    ap.add_argument("--out", default=str(HERE / "datasets" / "ppe5"))
    args = ap.parse_args()

    work, out = Path(args.work), Path(args.out)
    target = base_names(Path(args.base))
    print(f"Lớp của model gốc: {target}")
    tidx = {norm(n): i for i, n in enumerate(target)}
    missing = [t for t in set(REMAP.values()) if t not in tidx]
    if missing:
        raise SystemExit(f"Model gốc thiếu lớp {missing} — không đổi nhãn được.")

    zip_path = work / "construction-ppe.zip"
    download(URL, zip_path)
    raw = work / "construction-ppe-raw"
    if not raw.exists():
        print("Đang giải nén ...")
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(raw)
    root = find_root(raw)
    src = source_names(root)
    sidx = {i: tidx[REMAP[norm(n)]] for i, n in enumerate(src) if norm(n) in REMAP}
    print("Đổi lớp: " + ", ".join(f"{src[i]}->{target[j]}" for i, j in sidx.items()))

    if out.exists():
        shutil.rmtree(out)
    counts, raw_counts, images = {}, Counter(), Counter()
    splits = [d.name for d in sorted((root / "images").iterdir()) if d.is_dir()]
    for split in splits:
        c = counts.setdefault(split, Counter())
        for img in sorted((root / "images" / split).rglob("*")):
            if img.suffix.lower() not in IMG_EXTS:
                continue
            rel = img.relative_to(root / "images" / split)
            lab = (root / "labels" / split / rel).with_suffix(".txt")
            lines = []
            if lab.exists():
                for line in lab.read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) < 5:
                        continue
                    k = int(float(parts[0]))
                    raw_counts[src[k] if k < len(src) else str(k)] += 1
                    if k in sidx:
                        lines.append(" ".join([str(sidx[k])] + parts[1:5]))
                        c[target[sidx[k]]] += 1
            place(img, out / "images" / split / rel)
            dst_lab = (out / "labels" / split / rel).with_suffix(".txt")
            dst_lab.parent.mkdir(parents=True, exist_ok=True)
            dst_lab.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            images[split] += 1

    import yaml
    data = {"path": str(out), "names": {i: n for i, n in enumerate(target)}}
    for split in splits:
        data[split] = f"images/{split}"
    if "val" not in data and "test" in data:
        data["val"] = data["test"]
    (out / "data.yaml").write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                                   encoding="utf-8")

    print("\nSố box GỐC theo lớp (cả bộ):")
    for k, v in raw_counts.most_common():
        print(f"  {k:12s} {v}")
    print(f"\n{'lớp':10s}" + "".join(f"{s:>9s}" for s in splits))
    for n in target:
        print(f"{n:10s}" + "".join(f"{counts[s][n]:9d}" for s in splits))
    print(f"{'ảnh':10s}" + "".join(f"{images[s]:9d}" for s in splits))
    print(f"\nĐã ghi {out / 'data.yaml'}")
    nv = sum(counts[s][target[tidx['novest']]] for s in splits)
    if nv == 0:
        print("\n⚠ KHÔNG có box NoVest nào trong bộ này — fine-tune sẽ KHÔNG dạy thêm được 'không mặc áo'."
              " Đừng chạy train_vest.py với bộ này; cần dữ liệu khác có nhãn no_vest.")
        sys.exit(2)


if __name__ == "__main__":
    main()
