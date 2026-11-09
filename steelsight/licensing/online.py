"""
LicenseClient — máy doanh nghiệp gửi heartbeat BẢN QUYỀN lên máy chủ vendor.

Gửi định kỳ: account_id + license_key + thông tin MÁY (machine_id ổn định, hostname,
IP nội bộ, OS, phiên bản app, số camera). CHỈ thông tin license/asset — KHÔNG có
hình ảnh hay dữ liệu cá nhân. Dùng để nhà bán phần mềm biết máy nào đang chạy license
nào (quản lý giấy phép), và để app biết license còn hiệu lực không.

Chỉ dùng thư viện chuẩn (urllib).
"""
import json
import os
import platform
import socket
import threading
import urllib.request
import uuid
from typing import Optional

from steelsight import __version__
from steelsight.core import config

HEARTBEAT_SECONDS = int(os.environ.get("STEELSIGHT_HEARTBEAT_SEC", "60"))
# Trạng thái khiến KHOÁ app (máy chủ nói rõ). "offline"/"unknown" KHÔNG khoá (cho dùng tạm).
BLOCK_STATUSES = ("suspended", "expired", "not_found", "bad_key")


def _machine_id() -> str:
    """ID máy ổn định: lưu 1 lần ở data/machine_id."""
    path = os.path.join(config.DATA_DIR, "machine_id")
    try:
        if os.path.isfile(path):
            return open(path, encoding="utf-8").read().strip()
        mid = uuid.uuid4().hex
        os.makedirs(config.DATA_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(mid)
        return mid
    except Exception:
        return uuid.uuid4().hex


def _local_ip() -> str:
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        if s:
            s.close()


class LicenseClient:
    def __init__(self, get_camera_count=None, on_provision=None):
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._get_cams = get_camera_count or (lambda: 0)
        self._on_provision = on_provision   # callback(login_dict) -> tạo tài khoản local
        self._provisioned = False
        self.status = "unknown"     # active | expired | suspended | bad_key | not_found | offline
        self.last_error = ""

    @property
    def active(self) -> bool:
        return bool(config.LICENSE_ENABLED and config.VENDOR_URL
                    and config.ACCOUNT_ID and config.LICENSE_KEY)

    @property
    def blocked(self) -> bool:
        """True khi đã kích hoạt NHƯNG máy chủ nói rõ license không hợp lệ -> khoá app.
        Mất mạng (offline/unknown) KHÔNG khoá để tránh khoá nhầm khi rớt mạng."""
        return self.active and self.status in BLOCK_STATUSES

    def start(self):
        if not self.active:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="steelsight-license")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _loop(self):
        while not self._stop.is_set():
            self._beat()
            self._stop.wait(HEARTBEAT_SECONDS)

    def _beat(self):
        payload = {
            "account_id": config.ACCOUNT_ID,
            "license_key": config.LICENSE_KEY,
            "machine": {
                "machine_id": _machine_id(),
                "hostname": socket.gethostname(),
                "os": f"{platform.system()} {platform.release()}",
                "app_version": __version__,
                "cameras": int(self._get_cams() or 0),
            },
        }
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                config.VENDOR_URL.rstrip("/") + "/api/checkin", data=data,
                headers={"Content-Type": "application/json",
                         # UA rõ ràng -> tránh bị Cloudflare/WAF chặn client "bot"
                         # (python-urllib mặc định bị Browser Integrity Check chặn = lỗi 1010).
                         "User-Agent": f"SteelSight-AI/{__version__}"},
                method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode() or "{}")
                self.status = body.get("status", "active" if body.get("ok") else "unknown")
                self.last_error = ""
                # Tạo tài khoản đăng nhập local từ thông tin vendor cấp (1 lần).
                login = body.get("login")
                if login and self._on_provision and not self._provisioned:
                    try:
                        if self._on_provision(login):
                            self._provisioned = True
                    except Exception:
                        pass
            return body
        except urllib.error.HTTPError as e:
            try:
                self.status = json.loads(e.read().decode() or "{}").get("status", "bad_key")
            except Exception:
                self.status = "bad_key"
            self.last_error = f"HTTP {e.code}"
        except Exception as e:
            self.status = "offline"
            self.last_error = str(e)

    def status_info(self) -> dict:
        return {"active": self.active, "status": self.status, "blocked": self.blocked,
                "vendor_url": config.VENDOR_URL, "account_id": config.ACCOUNT_ID,
                "error": self.last_error}
