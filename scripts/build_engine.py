#!/usr/bin/env python3
"""
Build TensorRT engine cho model hiện tại — dùng trong setup.bat / setup.ps1.

- Có GPU NVIDIA (CUDA): build .engine FP16 cho ĐÚNG GPU của máy này (nhanh nhất).
- KHÔNG có GPU: bỏ qua, app vẫn chạy bình thường trên CPU bằng .pt/.onnx.

Luôn thoát mã 0 (không chặn cài đặt) — build engine là tối ưu, không bắt buộc.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    from steelsight.core import config
    from steelsight.vision import optimizer
    from steelsight.vision.detector import cuda_available

    if not cuda_available():
        print("[build_engine] Không thấy GPU CUDA -> bỏ qua TensorRT. "
              "App sẽ chạy CPU bằng .pt/.onnx.")
        return 0

    pt = optimizer.source_pt_for(config.MODEL_PATH)
    if not pt:
        print("[build_engine] Không tìm thấy file .pt nguồn trong models/ -> bỏ qua.")
        return 0

    print(f"[build_engine] Build TensorRT engine từ: {pt}")
    out = optimizer.export_engine(pt, on_log=lambda m: print("  " + m))
    if out and os.path.isfile(out):
        print(f"[build_engine] Xong: {out}")
    else:
        print("[build_engine] Build engine không thành công "
              "(không sao — app vẫn chạy bằng .pt/.onnx trên GPU).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
