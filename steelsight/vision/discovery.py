"""
Tự động phát hiện camera IP trên mạng LAN + kiểm tra nguồn camera có hoạt động không.

Hai cách dò:
  1. ONVIF WS-Discovery (UDP multicast 239.255.255.250:3702) — chuẩn của camera IP.
  2. Quét cổng RTSP 554 trên dải subnet hiện tại (fallback khi camera không bật ONVIF).

Sau khi có IP, dựng URL RTSP theo template (user/mật khẩu/đường dẫn) rồi PROBE thử mở
để chỉ trả về camera thực sự kết nối được.

Không cần thư viện ngoài — chỉ dùng socket + opencv.
"""
import concurrent.futures
import os
import re
import socket
import threading
import time
import uuid
from typing import List, Optional, Union
from urllib.parse import quote

import cv2

WS_DISCOVERY_ADDR = "239.255.255.250"
WS_DISCOVERY_PORT = 3702


# ---------------------------------------------------------------------------
# Mạng
# ---------------------------------------------------------------------------
def local_ip() -> str:
    """IP LAN của máy (không gửi gói thật, chỉ để biết route ra ngoài)."""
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


def local_subnet() -> str:
    """Tiền tố /24 của mạng hiện tại, ví dụ '192.168.1.'."""
    parts = local_ip().split(".")
    if len(parts) == 4:
        return ".".join(parts[:3]) + "."
    return "192.168.1."


def _tcp_open(host: str, port: int, timeout: float) -> bool:
    """Kiểm tra cổng TCP có mở không (nhanh, dùng để lọc trước khi mở RTSP)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# ONVIF WS-Discovery
# ---------------------------------------------------------------------------
def _ws_probe_message() -> str:
    mid = uuid.uuid4()
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        "<e:Header>"
        f"<w:MessageID>uuid:{mid}</w:MessageID>"
        "<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>"
        "<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>"
        "</e:Header><e:Body><d:Probe>"
        "<d:Types>dn:NetworkVideoTransmitter</d:Types>"
        "</d:Probe></e:Body></e:Envelope>"
    )


def discover_onvif_ips(timeout: float = 3.0) -> List[str]:
    """Gửi WS-Discovery probe, gom IP của các camera ONVIF trả lời."""
    ips = set()
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(timeout)
        sock.sendto(_ws_probe_message().encode("utf-8"), (WS_DISCOVERY_ADDR, WS_DISCOVERY_PORT))
        start = time.time()
        while time.time() - start < timeout:
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                break
            except Exception:
                break
            ips.add(addr[0])
            for m in re.findall(r"https?://([0-9]{1,3}(?:\.[0-9]{1,3}){3})", data.decode("utf-8", "ignore")):
                ips.add(m)
    except Exception:
        pass
    finally:
        if sock:
            sock.close()
    return sorted(ips)


# ---------------------------------------------------------------------------
# Quét cổng RTSP trên subnet
# ---------------------------------------------------------------------------
def scan_rtsp_hosts(
    subnet: Optional[str] = None, port: int = 554, timeout: float = 0.3, workers: int = 120
) -> List[str]:
    """Quét subnet/24 tìm host mở cổng RTSP (554)."""
    subnet = subnet or local_subnet()
    hosts = [f"{subnet}{i}" for i in range(1, 255)]
    found = []

    def check(host):
        return host if _tcp_open(host, port, timeout) else None

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            for r in ex.map(check, hosts):
                if r:
                    found.append(r)
    except Exception:
        pass
    return found


# ---------------------------------------------------------------------------
# Dựng URL + probe
# ---------------------------------------------------------------------------
def build_rtsp_url(ip: str, user: str, password: str, path: str, port: int = 554) -> str:
    """Dựng URL RTSP, tự percent-encode user/mật khẩu (xử lý ký tự @, : ...)."""
    cred = ""
    if user:
        cred = quote(user, safe="")
        if password:
            cred += ":" + quote(password, safe="")
        cred += "@"
    if not path.startswith("/"):
        path = "/" + path
    return f"rtsp://{cred}{ip}:{port}{path}"


def hikvision_path(channel: int, stream: str = "main") -> str:
    """Đường dẫn RTSP Hikvision: kênh N, luồng chính (N01) hoặc luồng phụ (N02).

    Dùng được cho cả camera (luôn là kênh 1) lẫn đầu ghi NVR (kênh 1..8 của DS-7108).
    Luồng phụ của camera 4MP G2 chỉ ~640x360 -> quá nhỏ cho khuôn mặt / số áo ở xa.
    """
    ch = max(1, int(channel))
    return f"/Streaming/Channels/{ch}0{2 if str(stream).lower() == 'sub' else 1}"


def discover_nvr_channels(
    ip: str,
    user: str,
    password: str,
    port: int = 554,
    max_channels: int = 8,
    stream: str = "main",
    timeout: float = 6.0,
    name_prefix: str = "",
) -> List[dict]:
    """Thử mở từng kênh của đầu ghi Hikvision (vd DS-7108NI) qua RTSP của NVR.

    Trả về các kênh có hình (đã probe), mỗi kênh là 1 cam dict {name, id, source, ip, channel}.
    Kênh trống / camera mất kết nối trên NVR sẽ không có trong danh sách.
    """
    ip = ip.strip()
    if not ip or not _tcp_open(ip, port, 1.0):
        return []
    last = ip.split(".")[-1]
    prefix = name_prefix.strip() or f"NVR {last}"
    channels = list(range(1, max(1, min(int(max_channels), 64)) + 1))

    def try_ch(ch):
        url = build_rtsp_url(ip, user, password, hikvision_path(ch, stream), port)
        if probe_source(url, timeout=timeout):
            return {"name": f"{prefix} CH{ch}", "id": f"CAM-NVR{last}-CH{ch}",
                    "source": url, "ip": ip, "channel": ch}
        return None

    found = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(channels))) as ex:
            found = [r for r in ex.map(try_ch, channels) if r]
    except Exception:
        pass
    return found


def quick_reachable(source: Union[int, str], timeout: float = 0.6) -> bool:
    """
    Kiểm tra NHANH nguồn có khả năng kết nối không (không mở stream).
    - RTSP: chỉ check cổng TCP -> trả về cực nhanh nếu host không tồn tại.
    - Webcam index: luôn coi là 'có thể' (phải mở mới biết).
    """
    if isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
        return True
    if isinstance(source, str) and source.lower().startswith(("rtsp://", "rtmp://")):
        m = re.search(r"@?([0-9]{1,3}(?:\.[0-9]{1,3}){3})(?::(\d+))?", source)
        host = m.group(1) if m else None
        port = int(m.group(2)) if (m and m.group(2)) else 554
        if host:
            return _tcp_open(host, port, timeout)
    return True


def probe_source(source: Union[int, str], timeout: float = 5.0) -> bool:
    """Mở nguồn và đọc thử 1 frame trong giới hạn thời gian -> True nếu camera thật sự chạy."""
    # Lọc nhanh: RTSP mà cổng đóng thì khỏi tốn thời gian mở FFMPEG.
    if not quick_reachable(source, timeout=0.6):
        return False

    result = {"ok": False}

    def worker():
        cap = None
        try:
            if isinstance(source, str) and source.lower().startswith("rtsp://"):
                os.environ.setdefault(
                    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
                    "rtsp_transport;tcp|stimeout;5000000|fflags;nobuffer",
                )
                cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
            elif isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
                cap = cv2.VideoCapture(int(source))
            else:
                cap = cv2.VideoCapture(source)
            if cap and cap.isOpened():
                ok, frame = cap.read()
                result["ok"] = bool(ok and frame is not None)
        except Exception:
            pass
        finally:
            if cap is not None:
                cap.release()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(timeout)
    return result["ok"]


def discover_ip_cameras(
    user: str,
    password: str,
    path: str,
    port: int = 554,
    timeout: float = 3.0,
    use_onvif: bool = True,
    use_scan: bool = True,
) -> List[dict]:
    """
    Tìm camera IP trong mạng và trả về danh sách cam dict đã PROBE thành công:
        [{"name", "id", "source"(URL RTSP), "ip"}, ...]
    """
    ips = set()
    if use_onvif:
        ips.update(discover_onvif_ips(timeout=timeout))
    if use_scan:
        ips.update(scan_rtsp_hosts(port=port))

    cams = []

    def try_ip(ip):
        url = build_rtsp_url(ip, user, password, path, port)
        if probe_source(url, timeout=timeout + 2):
            last = ip.split(".")[-1]
            return {"name": f"Camera IP {last}", "id": f"CAM-IP-{last}", "source": url, "ip": ip}
        return None

    if ips:
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(ips))) as ex:
                for r in ex.map(try_ip, sorted(ips)):
                    if r:
                        cams.append(r)
        except Exception:
            pass
    return cams



def filter_reachable(cameras: List[dict], timeout: float = 5.0, workers: int = 8) -> List[dict]:
    """Lọc danh sách camera, chỉ giữ những cam PROBE mở được (song song)."""
    if not cameras:
        return []
    results = [False] * len(cameras)

    def check(i):
        results[i] = probe_source(cameras[i].get("source", 0), timeout=timeout)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(cameras))) as ex:
            list(ex.map(check, range(len(cameras))))
    except Exception:
        pass
    return [c for c, ok in zip(cameras, results) if ok]
