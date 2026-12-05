"""
Console gỡ lỗi (debug.bat -> desktop.py --debug): mỗi dòng kèm file:dòng, hàm và việc hàm đó làm.

Chỉ hoạt động khi install() được gọi; chạy bằng run.bat thì không đổi gì. In ra 4 loại thông tin:
  - BẢN ĐỒ   : lúc mở, mỗi file trong steelsight/ làm việc gì (dòng đầu docstring của file);
  - log       : mọi print() của app, kèm nơi gọi;
  - SỰ KIỆN / HTTP : EventBus.push và thao tác từ giao diện (hoặc request lỗi), kèm hàm xử lý;
  - ĐANG CHẠY : định kỳ, từng thread đang ở file:dòng nào, và số liệu từng camera.
Mô tả lấy thẳng từ docstring trong mã nguồn nên không phải cập nhật riêng.
"""
import ast
import atexit
import builtins
import inspect
import json
import os
import queue
import re
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACKAGE = os.path.join(ROOT, "steelsight")
STATUS_SECONDS = 10.0
_print = builtins.print
_SECRET = re.compile(r"(://[^:/@\s]*):[^/\s]*@")     # rtsp://user:matkhau@ip
_index_cache: dict = {}


def mask(text: str) -> str:
    return _SECRET.sub(r"\1:***@", text)


def _first_line(doc) -> str:
    return next((ln.strip() for ln in (doc or "").splitlines() if ln.strip()), "")


def _index(path: str):
    """(mô tả file, [(dòng đầu, dòng cuối, tên hàm, mô tả hàm)]) — đọc mã nguồn một lần mỗi file."""
    if path not in _index_cache:
        funcs = []

        def walk(node, prefix=""):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = prefix + child.name
                    if not isinstance(child, ast.ClassDef):
                        funcs.append((child.lineno, child.end_lineno, name,
                                      _first_line(ast.get_docstring(child))))
                    walk(child, name + ".")
                else:
                    walk(child, prefix)

        try:
            with open(path, encoding="utf-8-sig") as f:
                tree = ast.parse(f.read())
            walk(tree)
            _index_cache[path] = (_first_line(ast.get_docstring(tree)), funcs)
        except (OSError, SyntaxError, ValueError):
            _index_cache[path] = ("", [])
    return _index_cache[path]


def describe(path: str, line: int) -> str:
    """'steelsight/erp/sync.py:365 ErpSync._db_loop — việc đang làm'."""
    path = os.path.abspath(path)
    file_job, funcs = _index(path)
    inside = [f for f in funcs if f[0] <= line <= f[1]]
    name, job = max(inside)[2:] if inside else ("", "")
    where = f"{os.path.relpath(path, ROOT).replace(os.sep, '/')}:{line} {name}".rstrip()
    return f"{where} — {job or file_job}" if job or file_job else where


def _is_ours(path: str) -> bool:
    path = os.path.abspath(path)
    return path != os.path.abspath(__file__) and (
        path.startswith(PACKAGE + os.sep) or path == os.path.join(ROOT, "desktop.py"))


def _our_frame(frame):
    """Frame trong cùng thuộc mã của app (bỏ qua thư viện và chính file này)."""
    while frame is not None and not _is_ours(frame.f_code.co_filename):
        frame = frame.f_back
    return frame


def _emit(text: str, where: str = ""):
    tail = f"\n         └ {where}" if where else ""
    _print(f"{time.strftime('%H:%M:%S')} {mask(text)}{tail}")


# ---------------------------------------------------------------------- đầu ra
class _QueuedStream:
    """
    Ghi ra console từ thread riêng. Bôi đen chữ trong cửa sổ cmd làm Windows CHẶN lệnh ghi; nếu ghi
    thẳng thì engine đứng hình theo. Hàng đợi đầy thì bỏ dòng mới, không bao giờ chặn app.
    """

    def __init__(self, raw):
        self._raw = raw
        self._q: queue.Queue = queue.Queue(maxsize=5000)
        threading.Thread(target=self._run, daemon=True, name="debug-writer").start()
        atexit.register(self.drain)

    def write(self, text):
        try:
            self._q.put_nowait(text)
        except queue.Full:
            pass
        return len(text)

    def flush(self):
        pass

    def drain(self, timeout: float = 2.0):
        """Chờ in nốt (traceback lúc thoát) nhưng không treo nếu console đang bị chặn."""
        end = time.monotonic() + timeout
        while self._q.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.02)

    def _run(self):
        while True:
            text = self._q.get()
            try:
                self._raw.write(text)
                self._raw.flush()
            except Exception:
                pass
            finally:
                self._q.task_done()

    def __getattr__(self, name):
        return getattr(self._raw, name)


# ---------------------------------------------------------------------- nguồn tin
def _debug_print(*args, **kwargs):
    frame = _our_frame(sys._getframe(1)) if kwargs.get("file") is None else None
    # Chỉ gắn vị trí cho print() gọi trực tiếp từ mã của app, không phải từ thư viện.
    if frame is None or frame is not sys._getframe(1):
        return _print(*args, **kwargs)
    if frame.f_code.co_name == "_log":          # hàm in phụ -> chỉ ra nơi gọi nó
        frame = _our_frame(frame.f_back) or frame
    text = (kwargs.get("sep") or " ").join(str(a) for a in args)
    _emit(text, describe(frame.f_code.co_filename, frame.f_lineno))


def _watch_events():
    from steelsight.engine import EventBus
    original = EventBus.push

    def push(self, kind, payload):
        original(self, kind, payload)
        try:
            frame = _our_frame(sys._getframe(1))
            text = payload.get("message") or json.dumps(payload, ensure_ascii=False, default=str)
            _emit(f"[SỰ KIỆN {kind}] {str(text)[:300]}",
                  describe(frame.f_code.co_filename, frame.f_lineno) if frame else "")
        except Exception:
            pass                    # gỡ lỗi không được làm hỏng luồng chính

    EventBus.push = push


def trace_requests(app):
    """Bọc ASGI: in thao tác từ giao diện (không phải GET) và mọi request lỗi, kèm hàm xử lý."""
    async def traced(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        t0, status = time.perf_counter(), [500]

        async def send_traced(message):
            if message["type"] == "http.response.start":
                status[0] = message["status"]
            await send(message)

        try:
            await app(scope, receive, send_traced)
        finally:
            if scope["method"] != "GET" or status[0] >= 400:
                where = ""
                code = getattr(inspect.unwrap(scope.get("endpoint") or (lambda: 0)), "__code__", None)
                if code is not None and _is_ours(code.co_filename):
                    where = describe(code.co_filename, code.co_firstlineno + 1)
                # Chỉ in path, không in query string (có thể chứa khoá phiên chạy).
                _emit(f"[HTTP] {scope['method']} {scope['path']} -> {status[0]} "
                      f"({(time.perf_counter() - t0) * 1000:.0f} ms)", where)
    return traced


# ---------------------------------------------------------------------- bản đồ + trạng thái
def file_map() -> str:
    lines = ["===== BẢN ĐỒ: file nào làm việc gì ====="]
    for folder, dirs, files in os.walk(PACKAGE):
        dirs.sort()
        for name in sorted(files):
            if name.endswith(".py") and name != "__init__.py":
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
                lines.append(f"  {rel:<38} {_index(path)[0]}")
    return "\n".join(lines)


def status_text() -> str:
    names = {t.ident: t.name for t in threading.enumerate()}
    lines = ["===== ĐANG CHẠY: thread nào ở đâu ====="]
    for ident, frame in sorted(sys._current_frames().items(), key=lambda kv: names.get(kv[0], "")):
        frame = _our_frame(frame)
        if frame is not None and ident != threading.get_ident():
            lines.append(f"  {names.get(ident, ident)!s:<24} "
                         f"{describe(frame.f_code.co_filename, frame.f_lineno)}")
    state = getattr(sys.modules.get("steelsight.web.state"), "state", None)
    engine = getattr(state, "engine", None)
    for i, st in (list(engine.stats.items()) if engine is not None else []):
        lines.append(f"  camera {i + 1}: " + "  ".join(f"{k}={v}" for k, v in st.items()))
    return "\n".join(lines)


def _status_loop():
    while True:
        time.sleep(STATUS_SECONDS)
        try:
            _emit(status_text())
        except Exception as e:
            _emit(f"[Debug] không đọc được trạng thái: {e}")


def install():
    """Bật console gỡ lỗi. Gọi trước khi nạp steelsight.web để thấy cả log lúc khởi động."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout = _QueuedStream(sys.stdout)
    sys.stderr = _QueuedStream(sys.stderr)
    builtins.print = _debug_print
    _emit(file_map())
    _watch_events()
    threading.Thread(target=_status_loop, daemon=True, name="debug-status").start()
