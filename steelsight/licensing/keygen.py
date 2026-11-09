"""
License KEYGEN (offline) — xác minh license do keygen.sh cấp, NGAY TRÊN MÁY khách,
KHÔNG cần internet, bằng PUBLIC KEY Ed25519 của tài khoản keygen.

Khớp với app Vendor (App/SteelSight-Vendor) — nơi tạo/quản lý license qua keygen.sh.
Dùng cùng cơ chế node-lock (mã máy) + chống chỉnh đồng hồ với license_offline.

Định dạng signed key của keygen (scheme ED25519_SIGN):
    key/<base64url(payload)>.<base64url(signature)>
  - Dữ liệu KÝ = toàn bộ phần bên trái dấu '.' (gồm cả tiền tố "key/").
  - signature = Ed25519, verify bằng public key tài khoản keygen.
  - payload (sau "key/") = base64url(JSON) chứa dữ liệu license (tuỳ scheme).

Khi CÓ internet: có thể gọi keygen validate-key để biết trạng thái thời gian thực
(suspend/revoke) — best-effort, mất mạng KHÔNG khoá.

Phụ thuộc `cryptography` (đã có) + thư viện chuẩn.
"""
import json
import os
import urllib.request
from datetime import date, datetime
from typing import Optional

from steelsight.core import config
# Tái dùng mã máy + watermark chống chỉnh giờ từ module license_offline.
from steelsight.licensing.offline import (_CLOCK_TOLERANCE_SEC, _b64decode, _bump_watermark,
                                      _read_watermark, machine_fingerprint)


def _public_key_hex() -> str:
    return (os.environ.get("STEELSIGHT_KEYGEN_PUBKEY") or config.KEYGEN_PUBLIC_KEY or "").strip()


def _try_b64_json(s: str):
    """Giải base64url -> JSON (dataset keygen dạng key/<b64(JSON)>). None nếu không phải."""
    try:
        return json.loads(_b64decode(s).decode("utf-8"))
    except Exception:
        return None


def _try_json(s: str):
    """Parse JSON thô (một số scheme ký thẳng chuỗi JSON). None nếu không phải."""
    try:
        return json.loads(s)
    except Exception:
        return None


def _parse_date(exp: str):
    """Parse hạn dùng an toàn cho mọi Python: nhận YYYY-MM-DD hoặc ISO có giờ/mili-giây/Z."""
    exp = str(exp).strip()
    if not exp:
        return None
    try:
        return date.fromisoformat(exp[:10])   # 10 ký tự đầu = YYYY-MM-DD (đủ cho cả ISO timestamp)
    except ValueError:
        return None


def _deep_find(obj, key):
    """Tìm 'key' ở mọi mức trong dict/list lồng nhau (dataset keygen có thể lồng)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = _deep_find(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _deep_find(v, key)
            if r is not None:
                return r
    return None


def _extract(payload: dict) -> dict:
    """Rút các trường app cần từ dataset keygen (linh hoạt theo scheme/license-file)."""
    meta = _deep_find(payload, "metadata") or _deep_find(payload, "meta") or {}
    if not isinstance(meta, dict):
        meta = {}
    ents = _deep_find(payload, "entitlements")
    codes = []
    if isinstance(ents, list):
        for e in ents:
            c = e.get("code") if isinstance(e, dict) else None
            c = c or (_deep_find(e, "code") if isinstance(e, dict) else None)
            if c:
                codes.append(c)
    if not codes and isinstance(meta.get("features"), list):
        codes = meta["features"]
    if not codes and isinstance(_deep_find(payload, "features"), list):
        codes = _deep_find(payload, "features")
    # Hỗ trợ cả dataset NHÚNG dạng phẳng (vendor đặt machine_fp/expiry ở top-level)
    # lẫn dạng keygen (nằm trong metadata / lồng nhau).
    machine_fp = meta.get("machine_fp") or _deep_find(payload, "machine_fp") or ""
    return {
        "customer": meta.get("customer", "") or _deep_find(payload, "name") or "",
        "expiry": _deep_find(payload, "expiry") or "",
        "machine_fp": str(machine_fp).upper(),
        "max_cameras": meta.get("max_cameras") if meta.get("max_cameras") is not None
                       else _deep_find(payload, "max_cameras"),
        "entitlements": codes,
        "raw": payload,
    }


def verify(license_str: Optional[str], check_machine: bool = True) -> dict:
    """Xác minh signed key keygen offline. Trả {ok, status, payload}."""
    if not license_str or "." not in str(license_str):
        return {"ok": False, "status": "no_license", "payload": {}}
    pub_hex = _public_key_hex()
    if not pub_hex:
        return {"ok": False, "status": "no_pubkey", "payload": {}}
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except Exception:
        return {"ok": False, "status": "no_pubkey", "payload": {}}

    s = str(license_str).strip()
    try:
        signing_data, sig_b64 = s.split(".", 1)
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
        pub.verify(_b64decode(sig_b64), signing_data.encode("utf-8"))
    except InvalidSignature:
        return {"ok": False, "status": "invalid_signature", "payload": {}}
    except Exception:
        return {"ok": False, "status": "bad_format", "payload": {}}

    # Lấy dataset đã ký: phần sau tiền tố "key/" (nếu có). keygen có thể trả base64url(JSON)
    # HOẶC chuỗi JSON thô tuỳ scheme -> thử cả hai cho chắc.
    raw = signing_data.split("/", 1)[1] if signing_data.startswith("key/") else signing_data
    payload = {}
    for candidate in (_try_b64_json(raw), _try_json(raw)):
        if isinstance(candidate, dict):
            payload = candidate
            break
    fields = _extract(payload) if isinstance(payload, dict) else {}

    # Node-lock (nếu license có nhúng mã máy).
    fp = fields.get("machine_fp") or ""
    if check_machine and fp and fp != machine_fingerprint():
        return {"ok": False, "status": "wrong_machine", "payload": fields}

    now = datetime.now()
    if now.timestamp() < _read_watermark() - _CLOCK_TOLERANCE_SEC:
        return {"ok": False, "status": "clock_tampered", "payload": fields}

    exp = str(fields.get("expiry") or "")
    if exp:
        exp_date = _parse_date(exp)
        if exp_date is None:
            # Không parse được hạn dùng -> KHÔNG bỏ qua âm thầm: nếu bật online thì để online
            # quyết; nếu không, coi là không hợp lệ (fail-safe) thay vì cho qua.
            if not config.KEYGEN_VALIDATE_ONLINE:
                return {"ok": False, "status": "bad_format", "payload": fields}
        elif exp_date < now.date():
            return {"ok": False, "status": "expired", "payload": fields}

    # Khi bật KEYGEN_VALIDATE_ONLINE và CÓ mạng: hỏi keygen trạng thái thời gian thực
    # (bắt suspend/revoke). Mất mạng -> bỏ qua (KHÔNG khoá nhầm). Chỉ chặn khi keygen
    # TRẢ LỜI RÕ là không hợp lệ (không phải lỗi mạng).
    if config.KEYGEN_VALIDATE_ONLINE:
        ov = validate_online(s, machine_fingerprint())
        # Chỉ chặn khi keygen nói RÕ là bị thu hồi/tạm ngưng/hết hạn — KHÔNG chặn vì máy chưa
        # đăng ký (no_machine...) hay lỗi mạng, để giữ tính offline-first.
        if ov.get("status") in ("suspended", "expired", "banned", "revoked", "overdue"):
            return {"ok": False, "status": ov["status"], "payload": fields}

    _bump_watermark(now.timestamp())
    return {"ok": True, "status": "valid", "payload": fields}


def validate_online(key: str, fingerprint: str = "", timeout: float = 5) -> dict:
    """(Tuỳ chọn) Gọi keygen validate-key khi CÓ mạng -> trạng thái thời gian thực.
    Lỗi mạng trả status 'offline' (KHÔNG khoá app)."""
    if not (config.KEYGEN_ACCOUNT_ID and key):
        return {"ok": False, "status": "not_configured"}
    url = f"{config.KEYGEN_API_BASE.rstrip('/')}/accounts/{config.KEYGEN_ACCOUNT_ID}/licenses/actions/validate-key"
    meta = {"key": key}
    if fingerprint:
        meta["scope"] = {"fingerprint": fingerprint}
    body = json.dumps({"meta": meta}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/vnd.api+json", "Accept": "application/vnd.api+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            j = json.loads(resp.read().decode() or "{}")
            m = j.get("meta") or {}
            return {"ok": bool(m.get("valid")), "status": (m.get("code") or "").lower(),
                    "detail": m.get("detail", "")}
    except Exception as ex:
        return {"ok": False, "status": "offline", "detail": str(ex)}


STATUS_MESSAGE = {
    "no_license": "Chưa kích hoạt — dán license keygen do nhà cung cấp cấp.",
    "no_pubkey": "Bản build thiếu KEYGEN_PUBLIC_KEY — liên hệ nhà cung cấp.",
    "bad_format": "License sai định dạng — kiểm tra lại chuỗi đã dán.",
    "invalid_signature": "License không hợp lệ (chữ ký sai hoặc đã bị sửa).",
    "wrong_machine": "License cấp cho MÁY KHÁC — gửi đúng mã máy cho nhà cung cấp.",
    "expired": "License đã HẾT HẠN — liên hệ nhà cung cấp để gia hạn.",
    "suspended": "License bị TẠM NGƯNG — liên hệ nhà cung cấp.",
    "banned": "License bị KHOÁ — liên hệ nhà cung cấp.",
    "revoked": "License đã bị THU HỒI — liên hệ nhà cung cấp.",
    "overdue": "License QUÁ HẠN kiểm tra — liên hệ nhà cung cấp.",
    "clock_tampered": "Phát hiện đồng hồ bị chỉnh lùi — chỉnh lại giờ đúng.",
    "valid": "License hợp lệ.",
}
