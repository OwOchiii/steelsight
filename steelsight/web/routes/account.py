"""Trang đăng nhập, phiên làm việc và kích hoạt bản quyền."""
import asyncio
import os

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from steelsight.core import config
from steelsight.licensing import offline as license_offline
from steelsight.web.auth import COOKIE_NAME
from steelsight.web.deps import client_ip, current_user, set_session_cookie
from steelsight.web.state import state

router = APIRouter()


@router.get("/")
def index():
    return FileResponse(os.path.join(config.STATIC_DIR, "index.html"))


@router.get("/login")
def login_page():
    return FileResponse(os.path.join(config.STATIC_DIR, "login.html"))


@router.get("/api/auth-status")
def api_auth_status(request: Request):
    user = current_user(request)
    return {"needs_setup": state.auth.needs_setup(),
            "user": user,
            "role": state.user_role(user),
            "license_blocked": not state.license_ok(),
            "license_status": state.license_status(),
            "license_mode": str(config.LICENSE_MODE or "off").lower(),
            "machine_id": license_offline.machine_fingerprint(),
            "license_message": state.license_message()}


@router.post("/api/activate")
async def api_activate(body: dict):
    """
    Kích hoạt lần đầu bằng tài khoản nhà cung cấp cấp: khách chỉ nhập
    USERNAME + PASSWORD + LICENSE_KEY (URL máy chủ đã nhúng sẵn trong bản build;
    account_id tách từ tiền tố license_key). App nạp tài khoản do vendor cấp rồi
    đăng nhập luôn. KHÔNG cho tự tạo admin.
    """
    raw = str(body.get("license_key") or "").strip()
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    if not (raw and username and password):
        return JSONResponse({"ok": False, "error": "Nhập đủ Tài khoản, Mật khẩu và License key."},
                            status_code=400)
    # License key dạng mới = base64(server_url||inner_key) -> tự lấy được ĐỊA CHỈ MÁY CHỦ,
    # không cần cấu hình gì. Dạng cũ (account_id.secret) -> dùng VENDOR_URL nhúng (nếu có).
    vendor_url, inner_key = "", raw
    try:
        import base64
        dec = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
        if "||" in dec:
            vendor_url, inner_key = dec.split("||", 1)
    except Exception:
        pass
    if not vendor_url:
        vendor_url = (config.VENDOR_URL or "").strip()
    if not vendor_url:
        return JSONResponse({"ok": False, "error": "License key không hợp lệ "
                             "(thiếu địa chỉ máy chủ) — kiểm tra lại key nhà cung cấp gửi."},
                            status_code=400)
    account_id = inner_key.split(".", 1)[0]
    res = await asyncio.to_thread(state.activate, vendor_url, account_id, inner_key)
    if not res.get("ok"):
        msg = {"bad_key": "Sai license key.",
               "not_found": "License key không hợp lệ.",
               "offline": "Không kết nối được máy chủ nhà cung cấp — kiểm tra mạng.",
               "expired": "License đã hết hạn — liên hệ nhà cung cấp.",
               "suspended": "License bị tạm ngưng — liên hệ nhà cung cấp."}.get(
                   res.get("status"), "Kích hoạt thất bại.")
        return JSONResponse({"ok": False, "error": msg, "status": res.get("status")},
                            status_code=400)
    # Đã nạp tài khoản vendor cấp -> xác thực đúng username/password khách nhập.
    ok, _ = state.auth.verify(username, password)
    if not ok:
        return JSONResponse({"ok": False, "error": "Sai tài khoản hoặc mật khẩu "
                             "(theo nhà cung cấp cấp)."}, status_code=401)
    token = state.auth.open_session(username)
    resp = JSONResponse({"ok": True, "user": username})
    set_session_cookie(resp, token)
    return resp


@router.get("/api/machine-id")
def api_machine_id():
    """Mã máy (fingerprint) để khách gửi cho nhà cung cấp khi xin license offline."""
    return {"machine_id": license_offline.machine_fingerprint()}


@router.post("/api/activate-offline")
async def api_activate_offline(body: dict, request: Request):
    """
    Kích hoạt OFFLINE bằng license ký Ed25519 (không cần internet). Verify ngay trên máy;
    hợp lệ thì lưu license + tạo tài khoản đăng nhập nhúng trong license, rồi đăng nhập luôn.
    """
    license_str = str(body.get("license") or "").strip()
    if not license_str:
        return JSONResponse({"ok": False, "error": "Dán chuỗi license do nhà cung cấp cấp."},
                            status_code=400)
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    res = await asyncio.to_thread(state.activate_offline, license_str, username, password)
    if not res.get("ok"):
        return JSONResponse({"ok": False, "error": res.get("error"), "status": res.get("status")},
                            status_code=400)
    # Đăng nhập luôn nếu có tài khoản/mật khẩu (khách nhập hoặc nhúng trong license) và khớp.
    username = username or str(res.get("payload_login") or "").strip()
    resp = JSONResponse({"ok": True, "user": username or None})
    if username and password:
        ok, _ = state.auth.verify(username, password, client_ip(request))
        if ok:
            set_session_cookie(resp, state.auth.open_session(username))
    return resp


@router.post("/api/login")
def api_login(body: dict, request: Request):
    user = (body.get("username") or "").strip()
    ok, msg = state.auth.verify(user, body.get("password", ""), client_ip(request))
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    token = state.auth.open_session(user)
    resp = JSONResponse({"ok": True, "user": user})
    set_session_cookie(resp, token)
    return resp


@router.post("/api/logout")
def api_logout(request: Request):
    state.auth.close_session(request.cookies.get(COOKIE_NAME))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@router.get("/logout")
def logout_redirect(request: Request):
    """Đăng xuất bằng GET -> xoá phiên rồi VỀ trang login. Nằm trong _PUBLIC nên
    bấm được cả khi license hết hạn/tạm ngưng (màn hình khoá dùng link này)."""
    state.auth.close_session(request.cookies.get(COOKIE_NAME))
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp
