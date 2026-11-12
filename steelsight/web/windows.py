"""
Cửa sổ thứ hai cho màn hình cổng (công nhân xem đã vào / ra thành công chưa).

desktop.py (bản app có pywebview) đăng ký hàm mở cửa sổ qua register(). Chạy bằng trình duyệt
thì không có hàm nào -> open_gate() trả False và giao diện tự window.open("/gate").
"""
from typing import Callable, Optional

GATE_PATH = "/gate?kiosk=1"

_opener: Optional[Callable[[], None]] = None


def register(opener: Optional[Callable[[], None]]):
    global _opener
    _opener = opener


def open_gate() -> bool:
    if _opener is None:
        return False
    _opener()
    return True
