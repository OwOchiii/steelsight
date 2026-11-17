"""Màn hình cổng cho công nhân: hình camera cổng + lượt vào / ra hôm nay từ Supabase."""
import os

from fastapi import APIRouter
from fastapi.responses import FileResponse

from steelsight.core import config
from steelsight.gate.board import attach_photos
from steelsight.people.faceid import attendance_url
from steelsight.web import windows
from steelsight.web.state import state

router = APIRouter()


def gate_cameras() -> list:
    """Camera cổng (có vạch) + máy quét khuôn mặt (index dùng cho /stream/{index})."""
    return [{"index": i, "name": c.get("name", f"Camera {i + 1}")}
            for i, c in enumerate(state.cameras)
            if str(c.get("role") or "zone").lower() in ("gate", "scanner")]


@router.get("/gate")
def gate_page():
    return FileResponse(os.path.join(config.STATIC_DIR, "gate.html"))


@router.post("/api/gate-window")
def api_gate_window():
    """Mở màn hình cổng thành cửa sổ riêng (bản app). False -> giao diện tự mở tab trình duyệt."""
    return {"ok": windows.open_gate(), "path": windows.GATE_PATH}


@router.get("/api/gate-board")
def api_gate_board():
    # def thường (không async): FastAPI chạy trong threadpool, truy vấn CSDL không chặn event loop.
    data = dict(state.gate_board.today())
    if data.get("rows") and data.get("day"):
        data["rows"] = attach_photos(data["rows"], state.storage.gate_for_day(data["day"]),
                                     attendance_url)
    return {**data, "cameras": gate_cameras()}
