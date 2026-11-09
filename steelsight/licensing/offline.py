"""
License OFFLINE — xác minh giấy phép NGAY TRÊN MÁY, KHÔNG cần internet, KHÔNG cần
máy chủ vendor chạy 24/24. Hợp với công trường không có mạng.

Cơ chế: chữ ký số bất đối xứng Ed25519.
  - Vendor giữ PRIVATE KEY (bí mật), ký một "license" (JSON: khách, hạn dùng, mã máy,
    số camera, tài khoản đăng nhập...).
  - App nhúng sẵn PUBLIC KEY và TỰ xác minh chữ ký -> sửa 1 ký tự là chữ ký sai.

Định dạng license (1 chuỗi text, dán vào app):
    <payload_b64url> "." <signature_b64url>
  payload_b64url = base64url(JSON), signature = Ed25519 ký trên đúng bytes payload_b64url.

Node-lock theo PHẦN CỨNG (mã máy) -> copy thư mục sang máy khác là license vô hiệu.
Chống chỉnh đồng hồ lùi: lưu mốc thời gian cao nhất đã chạy (best-effort).

Chỉ phụ thuộc `cryptography` (đã có trong requirements) + thư viện chuẩn.
"""
import base64
import hashlib
import json
import os
import uuid
from datetime import date, datetime
from typing import Optional, Tuple

from steelsight.core import config

# Public key (32 byte, hex) do vendor tạo bằng vendor-license-tools/generate_keys.py.
# Dán hex public key vào đây khi build bản giao khách. Có thể ghi đè bằng biến môi trường
# STEELSIGHT_LICENSE_PUBKEY (tiện cho build/test). PRIVATE KEY KHÔNG BAO GIỜ nằm trong app.
EMBEDDED_PUBLIC_KEY_HEX = ""

LICENSE_PATH = os.path.join(config.DATA_DIR, "license.key")
_WATERMARK_PATH = os.path.join(config.DATA_DIR, ".license_wm")
_CLOCK_TOLERANCE_SEC = 86400      # cho phép lệch ±1 ngày trước khi coi là chỉnh đồng hồ


# --------------------------------------------------------------------------- helpers
def _b64decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _public_key_hex() -> str:
    return (os.environ.get("STEELSIGHT_LICENSE_PUBKEY") or EMBEDDED_PUBLIC_KEY_HEX or "").strip()


def machine_fingerprint() -> str:
    """
    Mã máy ổn định theo PHẦN CỨNG (không đổi khi cài lại app, ĐỔI khi sang máy khác).
    Windows: MachineGuid trong registry. Mọi nền tảng: + địa chỉ MAC (uuid.getnode).
    """
    parts = []
    try:
        import winreg  # chỉ có trên Windows
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Cryptography") as k:
            parts.append(winreg.QueryValueEx(k, "MachineGuid")[0])
    except Exception:
        pass
    try:
        parts.append(format(uuid.getnode(), "x"))  # MAC
    except Exception:
        pass
    if not parts:
        parts.append("unknown")
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:32].upper()


# --------------------------------------------------------------------------- watermark (chống chỉnh giờ lùi)
def _read_watermark() -> float:
    try:
        return float(open(_WATERMARK_PATH, encoding="utf-8").read().strip())
    except Exception:
        return 0.0


def _bump_watermark(now_ts: float):
    try:
        if now_ts > _read_watermark():
            os.makedirs(config.DATA_DIR, exist_ok=True)
            with open(_WATERMARK_PATH, "w", encoding="utf-8") as f:
                f.write(str(int(now_ts)))
    except Exception:
        pass


# --------------------------------------------------------------------------- verify
def verify(license_str: Optional[str], check_machine: bool = True) -> dict:
    """
    Xác minh 1 chuỗi license. Trả về dict:
      {ok, status, payload}
    status: valid | no_license | no_pubkey | bad_format | invalid_signature
            | wrong_machine | expired | clock_tampered
    """
    if not license_str or "." not in str(license_str):
        return {"ok": False, "status": "no_license", "payload": {}}

    pub_hex = _public_key_hex()
    if not pub_hex:
        return {"ok": False, "status": "no_pubkey", "payload": {}}

    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
    except Exception:
        return {"ok": False, "status": "no_pubkey", "payload": {}}

    try:
        payload_b64, sig_b64 = str(license_str).strip().split(".", 1)
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
        pub.verify(_b64decode(sig_b64), payload_b64.encode("utf-8"))  # ném lỗi nếu sai
    except InvalidSignature:
        return {"ok": False, "status": "invalid_signature", "payload": {}}
    except Exception:
        return {"ok": False, "status": "bad_format", "payload": {}}

    try:
        payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
    except Exception:
        return {"ok": False, "status": "bad_format", "payload": {}}

    # Node-lock: mã máy phải khớp (machine_fp rỗng = không khoá máy).
    fp = str(payload.get("machine_fp") or "")
    if check_machine and fp and fp.upper() != machine_fingerprint():
        return {"ok": False, "status": "wrong_machine", "payload": payload}

    # Chống chỉnh đồng hồ lùi.
    now = datetime.now()
    now_ts = now.timestamp()
    if now_ts < _read_watermark() - _CLOCK_TOLERANCE_SEC:
        return {"ok": False, "status": "clock_tampered", "payload": payload}

    # Hạn dùng (expiry rỗng = vĩnh viễn).
    exp = str(payload.get("expiry") or "")
    if exp:
        try:
            if date.fromisoformat(exp) < now.date():
                return {"ok": False, "status": "expired", "payload": payload}
        except ValueError:
            return {"ok": False, "status": "bad_format", "payload": payload}

    _bump_watermark(now_ts)
    return {"ok": True, "status": "valid", "payload": payload}


# --------------------------------------------------------------------------- lưu trữ
def load_license() -> str:
    try:
        if os.path.isfile(LICENSE_PATH):
            return open(LICENSE_PATH, encoding="utf-8-sig").read().strip()
    except Exception:
        pass
    return ""


def save_license(license_str: str) -> bool:
    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        tmp = LICENSE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(str(license_str).strip())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, LICENSE_PATH)
        return True
    except Exception:
        return False


# Thông điệp tiếng Việt cho từng trạng thái (UI dùng).
STATUS_MESSAGE = {
    "no_license": "Chưa kích hoạt — dán license do nhà cung cấp cấp.",
    "no_pubkey": "Bản build thiếu khoá công khai — liên hệ nhà cung cấp.",
    "bad_format": "License sai định dạng — kiểm tra lại chuỗi đã dán.",
    "invalid_signature": "License không hợp lệ (chữ ký sai hoặc đã bị sửa).",
    "wrong_machine": "License này cấp cho MÁY KHÁC — gửi đúng mã máy cho nhà cung cấp.",
    "expired": "License đã HẾT HẠN — liên hệ nhà cung cấp để gia hạn.",
    "clock_tampered": "Phát hiện đồng hồ hệ thống bị chỉnh lùi — chỉnh lại giờ đúng.",
    "valid": "License hợp lệ.",
}
