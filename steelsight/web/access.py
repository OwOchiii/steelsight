"""
Khoá phiên chạy: chỉ cửa sổ / trình duyệt do chính app mở mới gọi được server cục bộ.

Mỗi lần chạy sinh một token ngẫu nhiên. App mở "/?launch=<token>"; middleware đổi token thành
cookie HttpOnly rồi chuyển về "/" (token không ở lại trên thanh địa chỉ). Fetch, <img> và
WebSocket cùng origin tự mang cookie nên không phải sửa frontend. Chương trình khác trên máy
không biết token sẽ bị từ chối. Đây không thay cho đăng nhập theo người dùng.
"""
import hmac
import secrets
from typing import Optional

COOKIE_NAME = "steelsight_launch"
QUERY_PARAM = "launch"

_TOKEN = secrets.token_urlsafe(32)


def launch_url(base: str) -> str:
    """URL mở lần đầu cho cửa sổ app: base + token của lần chạy này."""
    return f"{base.rstrip('/')}/?{QUERY_PARAM}={_TOKEN}"


def is_valid(value: Optional[str]) -> bool:
    if not value:
        return False
    return hmac.compare_digest(str(value).encode("utf-8"), _TOKEN.encode("utf-8"))
