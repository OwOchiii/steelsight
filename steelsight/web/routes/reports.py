"""Thử Telegram, xuất và tải báo cáo Excel."""
import asyncio
import os
from datetime import datetime, timedelta

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

from steelsight.core import config
from steelsight.records.report import parse_day
from steelsight.web.state import state

router = APIRouter()


@router.post("/api/notify/test")
async def api_notify_test():
    """Gửi 1 tin nhắn thử để khách kiểm tra cấu hình Telegram."""
    ok, err = await asyncio.to_thread(state.notifier.test)
    return {"ok": bool(ok), "error": err}


@router.post("/api/report/run")
async def api_report_run(body: dict):
    """Xuất báo cáo Excel ngay cho 1 ngày (mặc định hôm qua). Lưu máy + gửi email nếu bật."""
    raw = str(body.get("day") or "").strip()
    day = parse_day(raw) if raw else (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    if day is None:
        return JSONResponse({"ok": False, "error": "day phải dạng YYYY-MM-DD"}, status_code=400)
    ok, msg, path = await asyncio.to_thread(state.daily_report.run_for, day)
    return {"ok": bool(ok), "message": msg,
            "file": os.path.basename(path) if path else None}


@router.get("/api/reports")
def api_reports_list():
    """Danh sách file báo cáo đã lưu trong máy (mới nhất trước)."""
    items = []
    try:
        for name in os.listdir(config.REPORTS_DIR):
            if name.lower().endswith(".xlsx"):
                full = os.path.join(config.REPORTS_DIR, name)
                items.append({"name": name, "size_kb": round(os.path.getsize(full) / 1024),
                              "mtime": os.path.getmtime(full)})
    except Exception:
        pass
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"reports": items}


@router.get("/api/reports/download")
def api_reports_download(name: str):
    """Tải 1 file báo cáo. Chặn path traversal: chỉ nhận tên file .xlsx trong REPORTS_DIR."""
    safe = os.path.basename(name)
    if not safe.lower().endswith(".xlsx"):
        return JSONResponse({"error": "tên file không hợp lệ"}, status_code=400)
    full = os.path.join(config.REPORTS_DIR, safe)
    if not os.path.isfile(full):
        return JSONResponse({"error": "không tìm thấy file"}, status_code=404)
    return FileResponse(full, filename=safe,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
