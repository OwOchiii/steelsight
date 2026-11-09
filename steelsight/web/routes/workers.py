"""Công nhân, Face ID và nhật ký qua cổng."""
import base64
from datetime import datetime
from typing import Optional

import cv2
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from steelsight.people.faceid import attendance_url
from steelsight.web.state import state

router = APIRouter()


@router.get("/api/faceid/status")
def api_faceid_status():
    return state.face.status()


@router.get("/api/workers")
def api_workers_list():
    """Công nhân có khuôn mặt READY trên ERP (đăng ký / xoá làm ở ERP)."""
    rows = state.gallery.list_workers()
    for r in rows:
        link = state.links.link_of_user(r["user_id"])
        r["vest_code"] = link["vest_code"] if link else None
    return {"workers": rows, "count": len(rows), "source": "erp",
            "loaded_at": state.gallery.loaded_at}


@router.post("/api/workers/capture-camera")
def api_workers_capture_camera(body: dict):
    """Chụp nhanh 1 frame thô từ camera (base64) — dùng cho màn hình vạch cổng."""
    cam_idx = int(body.get("cam_index", 0))
    if not state.engine:
        return JSONResponse({"ok": False, "error": "Engine chưa chạy."}, status_code=400)
    raw = state.engine.latest_raw(cam_idx)
    if raw is None:
        return JSONResponse({"ok": False, "error": f"Không có frame từ camera {cam_idx}."},
                            status_code=400)
    ok, buf = cv2.imencode(".jpg", raw, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        return JSONResponse({"ok": False, "error": "Lỗi nén ảnh."}, status_code=500)
    b64 = base64.b64encode(buf.tobytes()).decode("utf-8")
    return {"ok": True, "image_b64": f"data:image/jpeg;base64,{b64}"}


@router.get("/api/attendance")
def api_attendance_list(day: Optional[str] = None):
    """Nhật ký qua cổng (vào / ra) của 1 ngày (mặc định hôm nay)."""
    target_day = day or datetime.now().strftime("%Y-%m-%d")
    try:
        datetime.strptime(target_day, "%Y-%m-%d")
    except ValueError:
        return JSONResponse({"ok": False, "error": "day phải dạng YYYY-MM-DD"}, status_code=400)
    rows = state.storage.gate_for_day(target_day)
    for r in rows:
        r["snapshot_url"] = attendance_url(r.get("snapshot_path"))
    ins = [r for r in rows if r["direction"] == "in"]
    return {"day": target_day, "events": rows, "entries": len(ins),
            "exits": len(rows) - len(ins), "active_links": state.links.count}
