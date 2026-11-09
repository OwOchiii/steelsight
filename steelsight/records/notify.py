"""
Notifier — gửi cảnh báo ra ngoài qua Telegram (CÓ CÔNG TẮC on/off: TELEGRAM_ENABLED).

Đọc EventBus (theo seq, không can thiệp pipeline) và gửi:
  - Vi phạm mới  -> tin nhắn kèm ẢNH bằng chứng (nếu có), chống spam theo (camera, loại).
  - Cảnh báo hệ thống ("alert": ổ đĩa sắp đầy, camera mất tín hiệu) -> tin nhắn.

Chỉ dùng thư viện chuẩn (urllib) — không thêm phụ thuộc. Tắt thì không tốn gì.
"""
import json
import os
import threading
import time
import urllib.request
import uuid
from typing import Optional, Tuple

from steelsight.core import config

_TYPE_LABEL = {"missing_helmet": "Thiếu mũ bảo hộ", "missing_vest": "Thiếu áo phản quang",
               "missing_both": "Thiếu cả mũ và áo", "intruder": "Người lạ xâm nhập"}


def _api_url(method: str) -> str:
    return f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/{method}"


def _post_form(method: str, fields: dict, timeout: float = 10) -> Tuple[bool, str]:
    """Gửi POST application/x-www-form-urlencoded (sendMessage)."""
    import urllib.parse
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(_api_url(method), data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (resp.status == 200), ""
    except Exception as ex:
        return False, str(ex)


def _post_photo(caption: str, photo_path: str, timeout: float = 15) -> Tuple[bool, str]:
    """Gửi sendPhoto bằng multipart/form-data (tự dựng, không cần thư viện ngoài)."""
    boundary = "----steelsight" + uuid.uuid4().hex
    try:
        with open(photo_path, "rb") as f:
            img = f.read()
    except Exception as ex:
        return False, f"đọc ảnh lỗi: {ex}"
    parts = []
    for name, value in (("chat_id", str(config.TELEGRAM_CHAT_ID)), ("caption", caption)):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n")
    head = "".join(parts).encode("utf-8")
    fname = os.path.basename(photo_path)
    file_head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
                 f"filename=\"{fname}\"\r\nContent-Type: image/jpeg\r\n\r\n").encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head + file_head + img + tail
    req = urllib.request.Request(
        _api_url("sendPhoto"), data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (resp.status == 200), ""
    except Exception as ex:
        return False, str(ex)


class Notifier:
    def __init__(self, bus):
        self.bus = bus
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_seq = 0
        self._last_sent: dict = {}     # (camera, type) -> thời điểm gửi gần nhất
        self.last_error = ""
        self.sent_count = 0

    @staticmethod
    def configured() -> bool:
        return bool(config.TELEGRAM_ENABLED and config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)

    def start(self):
        if not self.configured():
            return  # công tắc tắt hoặc thiếu token/chat_id -> không chạy
        self._last_seq = self.bus.seq
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="steelsight-notify")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    # ------------------------------------------------------------------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._last_seq, events = self.bus.since(self._last_seq)
                for e in events:
                    if e.get("kind") == "violation":
                        self._send_violation(e)
                    elif e.get("kind") == "alert":
                        self._send_text(e.get("message", "Cảnh báo hệ thống SteelSight."))
            except Exception as ex:
                self.last_error = str(ex)
            self._stop.wait(1.0)

    def _send_violation(self, ev: dict):
        key = (ev.get("camera"), ev.get("type"))
        now = time.time()
        gap = float(config.TELEGRAM_MIN_GAP_SECONDS or 0)
        if gap > 0 and (now - self._last_sent.get(key, 0.0)) < gap:
            return  # chống spam
        self._last_sent[key] = now

        label = _TYPE_LABEL.get(ev.get("type"), ev.get("type"))
        conf = round(float(ev.get("confidence") or 0) * 100)
        sev = "🔴 NGHIÊM TRỌNG" if ev.get("severity") == "critical" else "🟠 Cảnh báo"
        caption = (f"🚨 {sev}\n{label}\n📍 Camera: {ev.get('camera') or '?'}"
                   f"\n👤 Người #{ev.get('person_id')}  ·  độ tin cậy {conf}%"
                   f"\n🕒 {ev.get('time') or ''}")

        local = None
        if ev.get("evidence"):
            local = os.path.join(config.EVIDENCE_DIR,
                                 *ev["evidence"].replace("/evidence/", "").split("/"))
        if local and os.path.isfile(local):
            ok, err = _post_photo(caption, local)
        else:
            ok, err = self._send_text(caption)
        if ok:
            self.sent_count += 1
            self.last_error = ""
        else:
            self.last_error = err

    def _send_text(self, text: str) -> Tuple[bool, str]:
        ok, err = _post_form("sendMessage", {"chat_id": config.TELEGRAM_CHAT_ID, "text": text})
        if not ok:
            self.last_error = err
        return ok, err

    # Dùng cho nút "Gửi thử" trong UI (chạy đồng bộ, không cần thread).
    def test(self) -> Tuple[bool, str]:
        if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
            return False, "Chưa nhập Bot token / Chat ID."
        return _post_form("sendMessage", {
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": "✅ SteelSight AI: kết nối Telegram thành công. Bạn sẽ nhận cảnh báo tại đây."})
