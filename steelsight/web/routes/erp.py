"""Liên kết áo và trạng thái đồng bộ ERP."""
from fastapi import APIRouter

from steelsight.core import config
from steelsight.web.state import state

router = APIRouter()


@router.get("/api/vest")
def api_vest_list():
    """Liên kết áo <-> công nhân ĐANG hoạt động (do cổng tạo khi vào, xoá khi ra)."""
    return {"ok": True, "links": state.links.list(), "status": state.vest.status()}


@router.get("/api/erp/status")
def api_erp_status():
    return {**state.erp.status(), "failures": state.outbox.failures()}


@router.post("/api/erp/retry")
def api_erp_retry():
    """Đưa các sự kiện bị ERP từ chối về hàng đợi (sau khi sửa camera / áo / quyền bên ERP)."""
    n = state.outbox.requeue_failed()
    state.erp.refresh_now()
    return {"ok": True, "requeued": n}


@router.post("/api/erp/refresh")
def api_erp_refresh():
    """Nạp lại ngay camera, áo, gallery khuôn mặt, liên kết áo và xử lý ảnh đăng ký PENDING."""
    if not config.ERP_SYNC_ENABLED:
        return {"ok": False, "error": "Đồng bộ ERP đang TẮT — bật công tắc \"Bật đồng bộ ERP\" trước."}
    if not config.erp_configured():
        return {"ok": False, "error": "Thiếu cấu hình CSDL ERP trong .env (DETECTION_DB_HOST / USER / PASSWORD)."}
    state.erp.refresh_now()
    return {"ok": True}
