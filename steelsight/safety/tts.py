"""
Giọng nói cảnh báo tiếng Việt phát trên LOA MÁY CHỦ (không phụ thuộc trình duyệt đang mở).

Luồng: Speaker.say(text) -> hàng đợi -> 1 thread phát lần lượt (không chồng tiếng):
  1. Cache: data/tts_cache/<hash>.mp3 đã có -> phát luôn (offline).
  2. Chưa có -> edge-tts sinh mp3 giọng neural vi-VN (cần internet LẦN ĐẦU mỗi câu) -> lưu cache.
  3. edge-tts lỗi (mất mạng...) -> Windows SAPI qua pyttsx3 (ưu tiên giọng tiếng Việt
     "Microsoft An" nếu máy đã cài gói ngôn ngữ Vietnamese; không có thì giọng mặc định).
Phát mp3 bằng MCI của Windows (winmm.dll) -> không cần cài thêm thư viện âm thanh.
"""
import asyncio
import ctypes
import hashlib
import os
import queue
import threading
import time
import uuid
from typing import Dict, Optional

from steelsight.core import config


def _mci(cmd: str) -> int:
    try:
        return ctypes.windll.winmm.mciSendStringW(cmd, None, 0, None)
    except Exception:
        return -1


def _log(msg: str):
    try:
        print(f"[TTS] {msg}")
    except (UnicodeError, OSError):
        pass                    # stdout không in được tiếng Việt -> không được làm chết thread loa


class Speaker:
    def __init__(self):
        self._q: "queue.Queue[str]" = queue.Queue(maxsize=6)
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._sapi = None
        self.last_error = ""
        self.spoken_count = 0

    # ------------------------------------------------------------------ vòng đời
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="steelsight-tts")
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            self._q.put_nowait("")       # đánh thức thread
        except queue.Full:
            pass
        if self._thread:
            self._thread.join(timeout=2.0)

    # ------------------------------------------------------------------ API
    def say(self, text: str) -> bool:
        """Xếp câu vào hàng đợi. Trả False nếu TTS tắt / câu vừa đọc gần đây."""
        text = str(text or "").strip()
        if not text or not config.TTS_ENABLED:
            return False
        now = time.time()
        with self._lock:
            if now - self._last.get(text, 0.0) < float(config.TTS_REPEAT_GAP_SECONDS):
                return False
            self._last[text] = now
            if len(self._last) > 500:
                self._last = {k: t for k, t in self._last.items() if now - t < 600}
        try:
            self._q.put_nowait(text)
        except queue.Full:
            try:                          # bỏ câu CŨ nhất, ưu tiên cảnh báo mới
                self._q.get_nowait()
                self._q.put_nowait(text)
            except (queue.Empty, queue.Full):
                return False
        return True

    def prewarm(self, texts):
        """Sinh sẵn mp3 cho các câu cố định (chạy nền) -> lúc cảnh báo thật phát ngay."""
        def work():
            for t in texts:
                if self._stop.is_set():
                    return
                self._mp3_for(t)
        threading.Thread(target=work, daemon=True, name="tts-prewarm").start()

    def status(self) -> dict:
        return {"enabled": bool(config.TTS_ENABLED), "voice": config.TTS_VOICE,
                "spoken": self.spoken_count, "error": self.last_error}

    # ------------------------------------------------------------------ worker
    def _run(self):
        """Lấy từng câu trong hàng đợi và đọc ra loa, lần lượt."""
        while not self._stop.is_set():
            try:
                text = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if not text or self._stop.is_set():
                continue
            ok = False
            path = self._mp3_for(text)
            if path:
                _log(f'đang đọc: "{text}"')
                ok = self._play_mp3(path)
            if not ok:
                _log(f'đang đọc bằng giọng Windows (SAPI): "{text}"')
                ok = self._speak_sapi(text)
            if ok:
                self.spoken_count += 1
            else:
                _log(f'KHÔNG đọc được: "{text}" ({self.last_error})')

    def _mp3_for(self, text: str) -> Optional[str]:
        key = hashlib.sha1(f"{config.TTS_VOICE}|{text}".encode("utf-8")).hexdigest()[:20]
        os.makedirs(config.TTS_CACHE_DIR, exist_ok=True)
        path = os.path.join(config.TTS_CACHE_DIR, f"{key}.mp3")
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
        tmp = path + f".{uuid.uuid4().hex[:6]}.tmp"
        try:
            import edge_tts

            async def synth():
                await edge_tts.Communicate(text, config.TTS_VOICE).save(tmp)

            asyncio.run(asyncio.wait_for(synth(), timeout=10.0))
            if os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
                os.replace(tmp, path)
                return path
        except Exception as e:
            self.last_error = f"edge-tts: {e}"
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
        return None

    def _play_mp3(self, path: str) -> bool:
        alias = f"ss{uuid.uuid4().hex[:8]}"
        if _mci(f'open "{path}" type mpegvideo alias {alias}') != 0:
            return False
        try:
            return _mci(f"play {alias} wait") == 0
        finally:
            _mci(f"close {alias}")

    def _speak_sapi(self, text: str) -> bool:
        try:
            if self._sapi is None:
                try:
                    import comtypes
                    comtypes.CoInitialize()   # COM cho thread TTS (không phải main thread)
                except Exception:
                    pass
                import pyttsx3
                eng = pyttsx3.init()
                for v in eng.getProperty("voices") or []:
                    tag = f"{v.id} {v.name} {getattr(v, 'languages', '')}".lower()
                    if "vi-vn" in tag or "vietnam" in tag or " an " in f" {v.name.lower()} ":
                        eng.setProperty("voice", v.id)
                        break
                eng.setProperty("rate", 165)
                self._sapi = eng
            self._sapi.say(text)
            self._sapi.runAndWait()
            return True
        except Exception as e:
            self.last_error = f"SAPI: {e}"
            self._sapi = None
            return False
