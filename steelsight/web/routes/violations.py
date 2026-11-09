"""Danh sách và xoá vi phạm."""
import os

from fastapi import APIRouter

from steelsight.core import config
from steelsight.web.state import state

router = APIRouter()


@router.get("/api/violations")
def api_violations(limit: int = 200):
    rows = state.storage.recent(min(int(limit), 1000))
    for r in rows:
        p = r.get("evidence_path")
        if p and os.path.isfile(p):
            # Đường dẫn lưu dạng <năm>/<ngày>/<ảnh>.jpg dưới EVIDENCE_DIR -> dựng URL
            # tương đối để khớp mọi mức thư mục (năm/ngày), dùng "/" cho web.
            rel = os.path.relpath(p, config.EVIDENCE_DIR).replace(os.sep, "/")
            r["evidence"] = f"/evidence/{rel}"
        else:
            r["evidence"] = None
        r.pop("evidence_path", None)
    return {"violations": rows}


@router.delete("/api/violations")
def api_clear_violations():
    state.storage.clear_all()
    return {"ok": True}
