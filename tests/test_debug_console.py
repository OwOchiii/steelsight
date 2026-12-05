"""Console gỡ lỗi: chỉ đúng file / hàm, che mật khẩu RTSP, không chặn app khi console bị treo."""
import asyncio
import inspect
import threading
import time

from steelsight.core import debug_console as dc
from steelsight.gate import scanner


def test_describe_names_file_function_and_job():
    fn = scanner.ScannerMonitor.__init__
    line = fn.__code__.co_firstlineno + 1
    text = dc.describe(inspect.getsourcefile(scanner), line)
    assert text.startswith(f"steelsight/gate/scanner.py:{line} ScannerMonitor.__init__ — ")


def test_file_map_lists_every_area():
    text = dc.file_map()
    for rel in ("steelsight/engine.py", "steelsight/erp/sync.py", "steelsight/web/routes/live.py"):
        assert rel in text


def test_rtsp_password_is_masked():
    assert dc.mask("rtsp://admin:p@ss@10.0.0.2:554/1") == "rtsp://admin:***@10.0.0.2:554/1"
    assert dc.mask("http://127.0.0.1:8765/x") == "http://127.0.0.1:8765/x"


def test_blocked_console_does_not_block_writer():
    release = threading.Event()

    class Frozen:
        def write(self, text):
            release.wait(5)

        def flush(self):
            pass

    out = dc._QueuedStream(Frozen())
    t0 = time.monotonic()
    for _ in range(6000):
        out.write("x")
    assert time.monotonic() - t0 < 2
    release.set()


def test_requests_show_actions_and_errors_only(monkeypatch):
    seen = []
    monkeypatch.setattr(dc, "_emit", lambda text, where="": seen.append((text, where)))

    async def app(scope, receive, send):
        scope["endpoint"] = scanner.ScannerMonitor.__init__
        await send({"type": "http.response.start", "status": scope["want"]})

    async def send(_):
        pass

    for method, want in (("GET", 200), ("POST", 200), ("GET", 404)):
        asyncio.run(dc.trace_requests(app)(
            {"type": "http", "method": method, "path": "/api/x", "want": want}, None, send))
    assert len(seen) == 2
    assert "POST /api/x -> 200" in seen[0][0] and "scanner.py" in seen[0][1]


def test_tts_prints_the_exact_sentence(monkeypatch):
    from steelsight.safety import tts
    seen = []
    monkeypatch.setattr(dc, "_emit", lambda text, where="": seen.append((text, where)))
    monkeypatch.setattr("builtins.print", dc._debug_print)
    sp = tts.Speaker()
    monkeypatch.setattr(sp, "_mp3_for", lambda text: "x.mp3")
    monkeypatch.setattr(sp, "_play_mp3", lambda path: sp._stop.set() or True)
    sp._q.put("Xin chào Nguyễn Văn An")
    sp._run()
    assert len(seen) == 1
    assert seen[0][0] == '[TTS] đang đọc: "Xin chào Nguyễn Văn An"'
    assert "steelsight/safety/tts.py" in seen[0][1] and "Speaker._run" in seen[0][1]
