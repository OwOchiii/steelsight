"""Face ID phải nạp torch (DLL CUDA) TRƯỚC khi chọn CUDA cho onnxruntime — không phụ thuộc thứ tự thread."""
import sys
import types

from steelsight.people import faceid


def fake_ort(monkeypatch, providers):
    mod = types.SimpleNamespace(get_available_providers=lambda: list(providers))
    monkeypatch.setitem(sys.modules, "onnxruntime", mod)


def test_cuda_choice_preloads_torch_first(monkeypatch):
    fake_ort(monkeypatch, ["CUDAExecutionProvider", "CPUExecutionProvider"])
    calls = []
    monkeypatch.setattr(faceid, "_preload_cuda_libs", lambda: calls.append(1))
    assert faceid._ort_providers() == (["CUDAExecutionProvider", "CPUExecutionProvider"], 0)
    assert calls == [1]


def test_cpu_only_does_not_load_torch(monkeypatch):
    fake_ort(monkeypatch, ["CPUExecutionProvider"])
    calls = []
    monkeypatch.setattr(faceid, "_preload_cuda_libs", lambda: calls.append(1))
    assert faceid._ort_providers() == (["CPUExecutionProvider"], -1)
    assert calls == []


def test_preload_survives_missing_torch(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)   # import torch -> ImportError
    faceid._preload_cuda_libs()                        # không được ném lỗi
