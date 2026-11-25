"""Trạng thái đồng bộ ERP."""
from fastapi import APIRouter

from steelsight.core import config
from steelsight.web.state import state

router = APIRouter()


@router.get("/api/erp/status")
def api_erp_status():
    return {**state.erp.status(), "failures": state.outbox.failures()}


@router.post("/api/erp/retry")
def api_erp_retry():
    """Đưa các sự kiện bị ERP từ chối về hàng đợi (sau khi sửa camera / quyền bên ERP)."""
    n = state.outbox.requeue_failed()
    state.erp.refresh_now()
    return {"ok": True, "requeued": n}


@router.post("/api/erp/clear")
def api_erp_clear(body: dict):
    """
    Bỏ hẳn sự kiện khỏi hàng đợi ERP (lịch sử vi phạm cục bộ vẫn giữ):
      {"what": "failed"}             -> mọi sự kiện bị ERP từ chối
      {"what": "pending_violations"} -> vi phạm đang chờ gửi. KHÔNG xoá chấm công / gắn áo đang chờ:
                                        mất chúng là mất giờ vào / ra của công nhân trên ERP.
    """
    what = str((body or {}).get("what") or "")
    if what == "failed":
        n = state.outbox.clear("failed")
    elif what == "pending_violations":
        n = state.outbox.clear("pending", kind="violation")
    else:
        return {"ok": False, "error": "what phải là \"failed\" hoặc \"pending_violations\""}
    return {"ok": True, "cleared": n, "outbox": state.outbox.counts()}


@router.post("/api/erp/refresh")
def api_erp_refresh():
    """Nạp lại ngay camera, áo, gallery khuôn mặt, liên kết áo và xử lý ảnh đăng ký PENDING."""
    if not config.ERP_SYNC_ENABLED:
        return {"ok": False, "error": "Đồng bộ ERP đang TẮT — bật công tắc \"Bật đồng bộ ERP\" trước."}
    if not config.erp_configured():
        return {"ok": False, "error": "Thiếu cấu hình CSDL ERP trong .env (DETECTION_DB_HOST / USER / PASSWORD)."}
    state.erp.refresh_now()
    return {"ok": True}
