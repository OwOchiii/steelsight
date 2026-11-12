"""
FastAPI server — phục vụ dashboard, MJPEG stream, WebSocket sự kiện và REST API.

Cầu nối thread <-> asyncio cố ý đơn giản: engine (thread) ghi frame/stats/event vào
cấu trúc thread-safe; phía async chỉ ĐỌC theo nhịp (poll) — không cần queue asyncio,
không deadlock, dừng/khởi động lại engine thoải mái.
"""
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from steelsight.core import config
from steelsight.web import access
from steelsight.web.deps import current_user
from steelsight.web.routes import (account, live, settings, violations, erp, cameras, reports,
                                   workers, gate_board)
from steelsight.web.state import state

app = FastAPI(title="SteelSight AI v3")
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.mount("/evidence", StaticFiles(directory=config.EVIDENCE_DIR), name="evidence")
app.mount("/attendance-img", StaticFiles(directory=config.ATTENDANCE_DIR), name="attendance_img")

app.include_router(account.router)
app.include_router(live.router)
app.include_router(settings.router)
app.include_router(violations.router)
app.include_router(erp.router)
app.include_router(cameras.router)
app.include_router(reports.router)
app.include_router(workers.router)
app.include_router(gate_board.router)


# ---------------------------------------------------------------------- auth gate
# Đường công khai (không cần phiên đăng nhập): trang login, API auth, kích hoạt.
_PUBLIC = {"/login", "/logout", "/api/login", "/api/auth-status",
           "/api/activate", "/api/activate-offline", "/api/machine-id", "/favicon.ico"}



_BLOCKED_HTML = """<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>License</title><link rel="stylesheet" href="/static/app.css"></head>
<body style="display:grid;place-items:center;min-height:100vh;text-align:center">
<div style="max-width:460px">
<img src="/static/logo-mark.png" style="width:72px;background:#fff;border-radius:16px;padding:6px">
<h2 style="margin:16px 0 8px">Giấy phép không còn hiệu lực</h2>
<p class="muted" id="m">License đã hết hạn hoặc bị tạm ngưng. Vui lòng liên hệ nhà cung cấp.</p>
<p><a href="/logout" style="color:#3b82f6">Đăng xuất / Nhập license mới</a></p></div>
<script>fetch('/api/auth-status').then(r=>r.json()).then(s=>{const t={expired:'License đã HẾT HẠN.',suspended:'License bị TẠM NGƯNG.'}[s.license_status];if(t)document.getElementById('m').textContent=t+' Vui lòng liên hệ nhà cung cấp.'});</script>
</body></html>"""


_LOCKED_HTML = """<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>SteelSight</title></head>
<body style="font-family:sans-serif;text-align:center;margin-top:20vh">
<h2>Hãy mở SteelSight bằng ứng dụng</h2><p>Phiên này không hợp lệ hoặc ứng dụng đã khởi động lại.</p>
</body></html>"""


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    # Khoá phiên chạy: luôn bật, kể cả bản demo.
    launch = request.query_params.get(access.QUERY_PARAM)
    if access.is_valid(launch):
        resp = RedirectResponse(access.safe_next(request.query_params.get(access.NEXT_PARAM)),
                                status_code=303)
        resp.set_cookie(access.COOKIE_NAME, launch, httponly=True, samesite="strict", path="/")
        return resp
    if not access.is_valid(request.cookies.get(access.COOKIE_NAME)):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": "launch_token_required"}, status_code=401)
        return HTMLResponse(_LOCKED_HTML, status_code=401)
    # === BẢN DEMO: BỎ QUA TOÀN BỘ ĐĂNG NHẬP & LICENSE ===
    # Không dùng cho bản giao khách. Cho mọi request đi thẳng để test model nhanh.
    return await call_next(request)
    # ---- (logic gốc giữ lại bên dưới, không còn chạy) ----
    path = request.url.path
    if path in _PUBLIC or path.startswith("/static/"):
        return await call_next(request)
    # KHOÁ LICENSE theo LICENSE_MODE (off: bỏ qua; offline: cần key hợp lệ; online: heartbeat).
    if not state.license_ok():
        status = state.license_status()
        if path.startswith(("/api/", "/stream/", "/evidence/")):
            return JSONResponse({"error": "license_blocked", "status": status}, status_code=403)
        # Offline/keygen -> về trang kích hoạt (dán license mới); online hết hạn -> trang khoá.
        if str(config.LICENSE_MODE or "off").lower() in ("offline", "keygen"):
            return RedirectResponse("/login", status_code=302)
        return HTMLResponse(_BLOCKED_HTML, status_code=403)
    if current_user(request) is not None:
        return await call_next(request)
    # Chưa đăng nhập: API/stream trả 401, còn lại chuyển về trang login.
    if path.startswith(("/api/", "/stream/", "/evidence/")):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return RedirectResponse("/login", status_code=302)


@app.on_event("startup")
def _startup():
    state.startup()


@app.on_event("shutdown")
def _shutdown():
    state.shutdown()
