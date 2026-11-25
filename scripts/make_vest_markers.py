"""
Tạo trang in marker số áo (ArUco, ADR-122): mỗi áo một trang PNG 300 dpi gồm marker, số áo chữ to
cho người đọc, vạch 10 cm để kiểm tra in đúng kích thước.

    .venv\\Scripts\\python.exe scripts\\make_vest_markers.py --from 1 --to 50              (15 cm, A4)
    .venv\\Scripts\\python.exe scripts\\make_vest_markers.py --from 1 --to 50 --size-cm 20 --paper A3

In ở chế độ "Kích thước thực / Actual size / 100%", giấy hoặc màng ép MỜ (bóng sẽ loá), dán phẳng
(miếng cứng hoặc bao thẻ). Đo vạch 10 cm trên bản in: lệch thì máy in đã co giãn trang.
Marker cần lề trắng ít nhất 1 ô (= 1/6 cạnh marker) mỗi phía: 20 cm cần ~27 cm giấy -> dùng A3.
"""
import argparse
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from steelsight.core import config  # noqa: E402
from steelsight.people.marker import dictionary  # noqa: E402

DPI = 300
PAPER_CM = {"A4": (21.0, 29.7), "A3": (29.7, 42.0)}


def cm(v: float) -> int:
    return int(round(v / 2.54 * DPI))


def _text(img, text, center_x, baseline_y, height_px, thick):
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = height_px / cv2.getTextSize("0", font, 1.0, thick)[0][1]
    (tw, _), _ = cv2.getTextSize(text, font, scale, thick)
    cv2.putText(img, text, (int(center_x - tw / 2), int(baseline_y)), font, scale, 0, thick, cv2.LINE_AA)


def make_page(vest_id: int, size_cm: float = 15.0, paper: str = "A4", dict_name: str = None) -> np.ndarray:
    """Một trang trắng-đen (uint8) cho áo `vest_id`. Lỗi nếu lề trắng nhỏ hơn nửa ô marker."""
    pw_cm, ph_cm = PAPER_CM[paper.upper()]
    W, H = cm(pw_cm), cm(ph_cm)
    side = cm(size_cm)
    cell = side / 6.0                                   # 4x4 bit + 1 ô viền đen mỗi phía
    margin = (W - side) / 2
    if margin < cell / 2:
        raise ValueError(f"Marker {size_cm} cm không vừa giấy {paper} với lề trắng đủ rộng; "
                         f"giảm --size-cm hoặc dùng --paper A3.")
    page = np.full((H, W), 255, np.uint8)
    marker = cv2.aruco.generateImageMarker(dictionary(dict_name), int(vest_id), side, borderBits=1)
    top = cm(2.5)
    x0 = (W - side) // 2
    page[top:top + side, x0:x0 + side] = marker
    # Số áo cho người đọc + nhắc in đúng cỡ (font Hershey không có dấu tiếng Việt).
    num_top = top + side + cm(1.5)
    _text(page, str(int(vest_id)), W / 2, num_top + cm(5.0), cm(5.0), max(8, cm(0.35)))
    bar_y = num_top + cm(7.0)
    bx = (W - cm(10)) // 2
    cv2.line(page, (bx, bar_y), (bx + cm(10), bar_y), 0, max(3, cm(0.08)))
    for k in range(11):
        tick = cm(0.6) if k in (0, 5, 10) else cm(0.3)
        cv2.line(page, (bx + cm(k), bar_y - tick), (bx + cm(k), bar_y), 0, max(2, cm(0.04)))
    _text(page, "10 cm", W / 2, bar_y + cm(1.0), cm(0.5), 3)
    _text(page, f"SteelSight - ao so {int(vest_id)} - marker {size_cm:g} cm", W / 2, bar_y + cm(2.2), cm(0.45), 3)
    _text(page, "In dung kich thuoc (100% / Actual size), giay mo, dan phang", W / 2, bar_y + cm(3.1), cm(0.4), 2)
    if margin < cell:
        print(f"[!] Lề trắng chỉ {margin / DPI * 2.54:.1f} cm (< 1 ô = {cell / DPI * 2.54:.1f} cm): "
              f"giữ lề giấy khi cắt, hoặc dùng giấy lớn hơn.")
    return page


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # console Windows cp1252
    ap = argparse.ArgumentParser(description="Tạo trang in marker số áo (ArUco)")
    ap.add_argument("--from", dest="first", type=int, default=1)
    ap.add_argument("--to", dest="last", type=int, default=50)
    ap.add_argument("--size-cm", type=float, default=15.0)
    ap.add_argument("--paper", choices=sorted(PAPER_CM), default="A4")
    ap.add_argument("--dict", dest="dict_name", default=None, help=f"mặc định {config.VEST_MARKER_DICT}")
    ap.add_argument("--out", default=os.path.join(config.DATA_DIR, "markers"))
    a = ap.parse_args()
    max_id = int(config.VEST_MARKER_MAX_ID)
    if not (1 <= a.first <= a.last <= max_id):
        sys.exit(f"Số áo phải trong 1..{max_id}")
    os.makedirs(a.out, exist_ok=True)
    try:
        from PIL import Image     # ghi 300 dpi vào file -> máy in in đúng cỡ; cv2 không ghi được dpi
    except ImportError:
        Image = None
    pages = []
    for n in range(a.first, a.last + 1):
        page = make_page(n, a.size_cm, a.paper, a.dict_name)
        path = os.path.join(a.out, f"vest_{n:03d}.png")
        if Image is not None:
            img = Image.fromarray(page)
            img.save(path, dpi=(DPI, DPI))
            pages.append(img)
        else:
            cv2.imwrite(path, page, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    if pages:
        pdf = os.path.join(a.out, f"vest_{a.first:03d}-{a.last:03d}_{a.size_cm:g}cm_{a.paper}.pdf")
        pages[0].save(pdf, save_all=True, append_images=pages[1:], resolution=DPI)
        print(f"PDF để in: {pdf}")
    else:
        print("[!] Không có Pillow: PNG không ghi 300 dpi, nhớ chọn đúng khổ giấy và 100% khi in.")
    print(f"Đã tạo {a.last - a.first + 1} trang trong {a.out} (in 100%, {a.paper})")


if __name__ == "__main__":
    main()
