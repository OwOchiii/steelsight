"""Quét, thêm, sửa camera và vạch cổng."""
import asyncio
import zlib
from typing import Optional

import cv2
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from steelsight.core import config
from steelsight.vision import discovery
from steelsight.gate.monitor import GateLine
from steelsight.web.state import state

router = APIRouter()


@router.post("/api/scan")
async def api_scan(body: dict):
    user = str(body.get("user") or config.IP_CAMERA_USER)
    pwd = str(body.get("password") or config.IP_CAMERA_PASSWORD)
    port = int(body.get("port") or config.IP_CAMERA_RTSP_PORT)
    path = str(body.get("path") or config.IP_CAMERA_RTSP_PATH)
    cams = await asyncio.to_thread(discovery.discover_ip_cameras, user, pwd, path, port, 3.0)
    return {"cameras": cams}


@router.post("/api/nvr/channels")
async def api_nvr_channels(body: dict):
    """Dò các kênh có hình của đầu ghi Hikvision: {ip, user, password, port?, channels?, stream?}."""
    ip = str(body.get("ip") or "").strip()
    if not ip:
        return JSONResponse({"ok": False, "error": "Thiếu IP đầu ghi."}, status_code=400)
    cams = await asyncio.to_thread(
        discovery.discover_nvr_channels, ip,
        str(body.get("user") or config.IP_CAMERA_USER), str(body.get("password") or ""),
        int(body.get("port") or config.IP_CAMERA_RTSP_PORT), int(body.get("channels") or 8),
        str(body.get("stream") or "main"), 6.0, str(body.get("name") or ""))
    return {"ok": True, "cameras": cams}


def _normalize_camera(spec: dict) -> Optional[dict]:
    """
    Chuẩn hoá 1 khai báo camera của khách thành {name, id, source}:
      - Webcam:  {"kind":"webcam", "index":0}                  -> source = số nguyên
      - URL sẵn: {"source":"rtsp://..."} hoặc {"kind":"url", "url":"rtsp://..."}
      - Camera IP: {"kind":"ip", "ip","user","password","path","port"} -> tự dựng URL RTSP
    Trả về None nếu không đủ thông tin để có nguồn hợp lệ.
    """
    name = str(spec.get("name") or "").strip()
    kind = str(spec.get("kind") or "").strip().lower()
    cam_id = str(spec.get("id") or "").strip()

    if kind == "webcam" or spec.get("source") in (0, "0"):
        idx = int(spec.get("index", spec.get("source", 0)) or 0)
        return {"name": name or f"Webcam {idx}", "id": cam_id or f"CAM-WEBCAM-{idx}", "source": idx}

    if kind == "ip":
        ip = str(spec.get("ip") or "").strip()
        if not ip:
            return None
        url = discovery.build_rtsp_url(
            ip, str(spec.get("user") or config.IP_CAMERA_USER),
            str(spec.get("password") or ""),
            str(spec.get("path") or config.IP_CAMERA_RTSP_PATH),
            int(spec.get("port") or config.IP_CAMERA_RTSP_PORT))
        last = ip.split(".")[-1]
        return {"name": name or f"Camera IP {last}", "id": cam_id or f"CAM-IP-{last}", "source": url}

    # URL RTSP/RTMP/HTTP nhập tay hoặc từ kết quả quét.
    url = str(spec.get("url") or spec.get("source") or "").strip()
    if not url:
        return None
    # crc32, không dùng hash(): hash() của chuỗi đổi mỗi lần chạy Python -> cùng URL ra mã khác nhau.
    return {"name": name or "Camera", "id": cam_id or f"CAM-{zlib.crc32(url.encode('utf-8')) % 10000}",
            "source": url}


def _camera_key(cam: dict) -> str:
    return cam.get("id") or str(cam.get("source"))


def _erp_fields(cam: dict, spec: dict) -> dict:
    """Giữ tên hiển thị, vai trò (gate|scanner|zone), mã camera ERP và vạch cổng từ khai báo của khách."""
    name = str(spec.get("name") or "").strip()[:100]
    if name:
        cam["name"] = name
    role = str(spec.get("role") or cam.get("role") or "zone").lower()
    cam["role"] = role if role in ("gate", "scanner", "zone") else "zone"
    code = str(spec.get("code") or cam.get("code") or "").strip()[:100]
    if code:
        cam["code"] = code
    line = spec.get("gate_line", cam.get("gate_line"))
    if line is not None and GateLine.from_config(line) is not None:
        cam["gate_line"] = {k: [round(float(v), 4) for v in line[k]] for k in ("a", "b", "inside")}
    elif "gate_line" in spec and spec.get("gate_line") is None:
        cam.pop("gate_line", None)
    return cam


def _public_camera(c: dict) -> dict:
    return {"name": c.get("name", ""), "id": c.get("id", ""), "source": c.get("source"),
            "role": c.get("role", "zone"), "code": c.get("code", ""),
            "gate_line": c.get("gate_line"),
            "erp_known": state.reference.has_camera(c.get("code") or ""),
            "zone": state.reference.zone_of(c.get("code") or "")}


@router.get("/api/cameras")
def api_cameras_list():
    """Danh sách camera hiện tại (kèm source) để khách quản lý ở màn hình Cài đặt."""
    return {"cameras": [_public_camera(c) for c in state.cameras]}


@router.post("/api/cameras/config")
async def api_cameras_config(body: dict):
    """Sửa vai trò / mã ERP / vạch cổng của camera có sẵn, lưu MỘT lần (engine khởi động lại một lần):
      - {id, role?, code?, gate_line?}           -> 1 camera
      - {"cameras": [{id, name?, role?, code?}, ...]} -> nhiều camera (nút "Lưu camera" ở Cài đặt)
    """
    changes = body["cameras"] if isinstance(body.get("cameras"), list) else [body]
    cams = [dict(c) for c in state.cameras]
    hits = []
    for change in changes:
        key = str((change or {}).get("id") or "")
        hit = next((c for c in cams if _camera_key(c) == key), None)
        if hit is None:
            return JSONResponse({"ok": False, "error": f"Không tìm thấy camera {key}."}, status_code=404)
        if change.get("gate_line") is not None and GateLine.from_config(change["gate_line"]) is None:
            return JSONResponse({"ok": False, "error": "Vạch cổng không hợp lệ (cần a, b, inside "
                                 "khác nhau, toạ độ 0..1)."}, status_code=400)
        hits.append((hit, change))
    for hit, change in hits:
        _erp_fields(hit, change)
    await asyncio.to_thread(state.set_cameras, cams)
    public = [_public_camera(hit) for hit, _ in hits]
    return {"ok": True, "camera": public[0] if public else None, "cameras": public}


@router.get("/api/cameras/{cam_index}/frame")
def api_camera_frame(cam_index: int):
    """1 frame THÔ (JPEG) của camera — để vẽ vạch cổng."""
    raw = state.engine.latest_raw(cam_index) if state.engine else None
    if raw is None:
        return JSONResponse({"ok": False, "error": "Chưa có hình từ camera này."}, status_code=404)
    ok, buf = cv2.imencode(".jpg", raw, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        return JSONResponse({"ok": False, "error": "Lỗi nén ảnh."}, status_code=500)
    from fastapi.responses import Response
    return Response(content=buf.tobytes(), media_type="image/jpeg")


@router.post("/api/cameras")
async def api_cameras(body: dict):
    """
    Quản lý camera của khách. Hỗ trợ các thao tác (ưu tiên theo thứ tự):
      - {"set":[...]}            -> thay toàn bộ danh sách
      - {"remove":"<id|source>"} -> xoá 1 camera theo id hoặc source
      - {"add":[{...}, ...]}     -> thêm (chuẩn hoá + bỏ trùng theo source)
    """
    cams = list(state.cameras)
    added, skipped = 0, []

    if isinstance(body.get("set"), list):
        cams = [_erp_fields(c, spec) for spec in body["set"]
                for c in [_normalize_camera(spec)] if c]
    elif body.get("remove") is not None:
        key = str(body["remove"])
        cams = [c for c in cams if c.get("id") != key and str(c.get("source")) != key]
        removed = len(state.cameras) - len(cams)
        if not removed:   # đã bị xoá trước đó -> khỏi lưu và khởi động lại engine
            return {"ok": True, "removed": 0, "count": len(state.cameras),
                    "cameras": [_public_camera(c) for c in state.cameras]}
        await asyncio.to_thread(state.set_cameras, cams)
        return {"ok": True, "removed": removed, "count": len(state.cameras),
                "cameras": [_public_camera(c) for c in state.cameras]}
    else:
        add = body.get("add") or []
        existing = {str(c.get("source")) for c in cams}
        for spec in add:
            cam = _normalize_camera(spec) if isinstance(spec, dict) else None
            if cam is None:
                skipped.append({"name": str((spec or {}).get("name") or "") if isinstance(spec, dict) else "",
                                "reason": "invalid"})
                continue
            if str(cam["source"]) in existing:
                skipped.append({"name": cam["name"], "reason": "duplicate"})
                continue
            _erp_fields(cam, spec)
            cams.append(cam)
            existing.add(str(cam["source"]))
            added += 1
        if not added:   # không có gì mới -> khỏi lưu và khởi động lại engine
            return {"ok": True, "added": 0, "skipped": skipped, "count": len(state.cameras),
                    "cameras": [_public_camera(c) for c in state.cameras]}

    await asyncio.to_thread(state.set_cameras, cams)
    return {"ok": True, "added": added, "skipped": skipped, "count": len(state.cameras),
            "cameras": [_public_camera(c) for c in state.cameras]}


@router.post("/api/cameras/test")
async def api_cameras_test(body: dict):
    """Thử kết nối 1 nguồn camera trước khi thêm (mở thử + đọc 1 frame)."""
    cam = _normalize_camera(body)
    if not cam:
        return JSONResponse({"ok": False, "error": "Thiếu thông tin nguồn camera."},
                            status_code=400)
    ok = await asyncio.to_thread(discovery.probe_source, cam["source"], 6.0)
    return {"ok": bool(ok), "source": cam["source"], "name": cam["name"]}
