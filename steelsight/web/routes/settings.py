"""Đổi model, cài đặt và xuất model."""
import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from steelsight.core import config
from steelsight.web.state import state

router = APIRouter()


@router.post("/api/model")
async def api_model(body: dict):
    name = str(body.get("name", ""))
    path = next((m["path"] for m in config.list_models() if m["name"] == name), None)
    if not path:
        return JSONResponse({"ok": False, "error": "model không tồn tại"}, status_code=404)
    await asyncio.to_thread(state.switch_model, path)
    return {"ok": True}


@router.post("/api/settings")
async def api_settings(body: dict):
    allowed = {"confidence_threshold", "detect_imgsz", "violation_throttle_seconds",
               "save_evidence", "alarm_sound", "stream_fps_cap",
               # nhận diện khuôn mặt + luật an toàn
               "face_id_enabled", "face_match_threshold", "helmet_missing_seconds",
               "early_warning_enabled", "early_warning_seconds",
               "vest_missing_seconds", "vest_display_seconds", "violation_cooldown_seconds",
               # đồng bộ ERP (bí mật KHÔNG nhận ở đây — chỉ từ .env)
               "erp_sync_enabled", "site_time_zone", "burst_window_seconds",
               "burst_violation_limit", "gate_require_ppe", "gate_ppe_wait_seconds",
               "scanner_identify_seconds", "scanner_toggle_minutes",
               # dọn bằng chứng + ổ đĩa
               "evidence_retention_days", "disk_min_free_gb",
               # cảnh báo Telegram
               "telegram_enabled", "telegram_bot_token", "telegram_chat_id",
               "telegram_min_gap_seconds",
               # báo cáo Excel hằng ngày + email
               "daily_report_enabled", "daily_report_hour", "report_embed_evidence",
               "report_email_enabled", "smtp_host", "smtp_port", "smtp_user",
               "smtp_password", "smtp_use_tls", "report_email_from", "report_email_to"}
    # Bí mật (token/mật khẩu): chỉ cập nhật khi gửi giá trị KHÁC RỖNG -> tránh xoá mất
    # khoá đã lưu khi UI gửi ô trống (UI không bao giờ hiển thị lại giá trị bí mật).
    secret_keys = {"telegram_bot_token", "smtp_password"}
    updates = {}
    for k, v in body.items():
        if k not in allowed:
            continue
        if k in secret_keys and not str(v or "").strip():
            continue
        updates[k] = v
    await asyncio.to_thread(state.apply_settings, updates)
    return {"ok": True, "settings": config.public_settings()}


@router.post("/api/export")
def api_export(body: dict):
    fmt = str(body.get("format", "engine")).lower()
    if fmt not in ("onnx", "engine"):
        return JSONResponse({"ok": False, "error": "format phải là onnx|engine"}, status_code=400)
    started = state.export_model(fmt)
    return {"ok": started, "busy": not started}
