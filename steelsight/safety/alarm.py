"""Cảnh báo âm thanh khi có vi phạm mới (Windows winsound; im lặng nếu không hỗ trợ)."""
import threading
import time

from steelsight.core import config as settings

_last_beep = [0.0]
_MIN_GAP = 1.0  # giây giữa 2 lần bíp để không ồn


def _beep(freq, dur):
    try:
        import winsound
        winsound.Beep(freq, dur)
    except Exception:
        pass


def alert(critical: bool = False):
    """Bíp khi có vi phạm. critical=True (thiếu cả hai) -> 2 tiếng cao."""
    if not settings.ALARM_SOUND:
        return
    now = time.time()
    if now - _last_beep[0] < _MIN_GAP:
        return
    _last_beep[0] = now

    def run():
        if critical:
            _beep(1200, 180)
            _beep(1200, 180)
        else:
            _beep(900, 150)

    threading.Thread(target=run, daemon=True).start()
