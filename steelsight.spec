# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec — đóng gói SteelSight-AI v3 thành app desktop (.exe, onedir).

Gom toàn bộ DLL/asset của torch CUDA + TensorRT + ONNX Runtime + OpenCV + WebView2.
KHÔNG đóng gói data/ và models/ (ghi được, đặt CẠNH exe) — xem build_exe.ps1.
"""
from PyInstaller.utils.hooks import collect_all, collect_submodules

# --- Vá bug "IndexError: tuple index out of range" của modulegraph ----------
# dis của Python 3.10 vấp khi quét bytecode một số module lớn (EXTENDED_ARG +
# LOAD_CONST). Bọc try/except quanh từng code object: chỉ bỏ qua module lỗi khi
# DÒ IMPORT — an toàn vì các gói lớn đã được collect_all (gom đủ DLL/data).
import types as _types
import dis as _dis
import PyInstaller.lib.modulegraph.util as _mgutil


def _safe_iterate_instructions(code_object):
    try:
        instructions = list(_dis.get_instructions(code_object))
    except Exception:
        instructions = []
    for inst in instructions:
        if inst.opname != "EXTENDED_ARG":
            yield inst
    for const in getattr(code_object, "co_consts", ()) or ():
        if isinstance(const, _types.CodeType):
            yield from _safe_iterate_instructions(const)


_mgutil.iterate_instructions = _safe_iterate_instructions
# ---------------------------------------------------------------------------

datas, binaries, hiddenimports = [], [], []

# Các gói nặng cần gom đầy đủ (DLL + data files).
_PKGS = [
    "torch", "torchvision", "ultralytics", "cv2", "onnxruntime",
    "tensorrt", "tensorrt_cu13", "tensorrt_cu13_bindings", "tensorrt_cu13_libs",
    "webview", "edge_tts", "lap", "openpyxl", "cryptography", "insightface",
    "easyocr", "skimage", "shapely", "pyclipper", "bidi", "sqlalchemy", "pyttsx3",
    "psycopg", "psycopg_binary",
]
for pkg in _PKGS:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:  # gói thiếu trên máy khác -> bỏ qua, không vỡ build
        print(f"[spec] bo qua {pkg}: {e}")

hiddenimports += collect_submodules("uvicorn")
hiddenimports += [
    "websockets", "websockets.legacy", "httptools", "anyio",
    "starlette", "fastapi", "clr_loader", "pythonnet",
    "sqlalchemy.dialects.sqlite",
    "comtypes", "pyttsx3.drivers", "pyttsx3.drivers.sapi5",
]

# Tài nguyên UI tĩnh + icon (data/ và models/ KHÔNG đóng gói).
datas += [
    ("steelsight/web/static", "steelsight/web/static"),
    ("assets/steelsight.ico", "assets"),
]

a = Analysis(
    ["desktop.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="SteelSightAI",
    console=False,           # app desktop: không hiện cửa sổ console đen
    icon="assets/steelsight.ico",
)
coll = COLLECT(exe, a.binaries, a.datas, name="SteelSightAI")
