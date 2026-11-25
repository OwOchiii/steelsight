"""Trang đăng nhập, phiên làm việc và tạo tài khoản admin đầu tiên."""
import os

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from steelsight.core import config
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
            "role": state.user_role(user)}


@router.post("/api/setup")
def api_setup(body: dict):
    """Tạo tài khoản admin đầu tiên — chỉ được khi máy chưa có tài khoản nào."""
    if not state.auth.needs_setup():
        return JSONResponse({"ok": False, "error": "Đã có tài khoản — hãy đăng nhập."},
                            status_code=403)
    user = str(body.get("username") or "").strip()
    ok, msg = state.auth.create_user(user, str(body.get("password") or ""), role="admin")
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=400)
    resp = JSONResponse({"ok": True, "user": user})
    set_session_cookie(resp, state.auth.open_session(user))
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
    """Đăng xuất bằng GET -> xoá phiên rồi VỀ trang login."""
    state.auth.close_session(request.cookies.get(COOKIE_NAME))
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp
