"""Luồng MJPEG, WebSocket sự kiện và ảnh chụp trạng thái."""
import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from steelsight.core import config
from steelsight.web import access
from steelsight.web.state import state

_BOUNDARY = b"--steelsight-frame"

router = APIRouter()


@router.get("/stream/{cam_index}")
async def stream(cam_index: int):
    async def gen():
        last_ver = -1
        # nhịp đọc nhanh hơn nhịp encode một chút để không bỏ lỡ frame
        interval = 1.0 / (max(1, int(config.STREAM_FPS_CAP)) + 5)
        while True:
            eng = state.engine
            if eng is not None:
                ver, buf = eng.frame(cam_index)
                if buf is not None and ver != last_ver:
                    last_ver = ver
                    yield (_BOUNDARY + b"\r\nContent-Type: image/jpeg\r\n"
                           + f"Content-Length: {len(buf)}\r\n\r\n".encode() + buf + b"\r\n")
            await asyncio.sleep(interval)

    return StreamingResponse(gen(),
                             media_type="multipart/x-mixed-replace; boundary=steelsight-frame")


@router.websocket("/ws")
async def ws(sock: WebSocket):
    # Middleware HTTP không chạy cho WebSocket -> kiểm tra khoá phiên chạy tại đây.
    if not access.is_valid(sock.cookies.get(access.COOKIE_NAME)):
        await sock.close(code=1008)
        return
    # === BẢN DEMO: BỎ QUA kiểm tra phiên + license cho WebSocket ===
    await sock.accept()
    last_seq = state.bus.seq  # chỉ nhận sự kiện mới kể từ lúc kết nối
    try:
        while True:
            last_seq, events = state.bus.since(last_seq)
            eng = state.engine
            await sock.send_json({
                "stats": eng.stats if eng else {},
                "events": events,
                "snapshot": state.snapshot(),
            })
            await asyncio.sleep(0.5)
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.get("/api/state")
def api_state():
    return state.snapshot()
