"""Hàm dùng chung cho các route: IP khách, phiên đăng nhập, cookie."""
from typing import Optional

from fastapi import Request

from steelsight.web.auth import COOKIE_NAME, SESSION_TTL
from steelsight.web.state import state


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def current_user(request: Request) -> Optional[str]:
    return state.auth.session_user(request.cookies.get(COOKIE_NAME))


def set_session_cookie(resp, token: str):
    resp.set_cookie(COOKIE_NAME, token, max_age=SESSION_TTL, httponly=True,
                    samesite="lax", path="/")
