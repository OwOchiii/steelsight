"""
Reporter — máy con (agent) gửi báo cáo vi phạm lên máy chủ trung tâm.

MINH BẠCH: chỉ chạy khi REPORT_ENABLED=True và đã cấu hình CENTRAL_URL/SITE_ID/SITE_KEY.
Dashboard máy con hiển thị banner "đang báo cáo về <CENTRAL_URL>". Mặc định CHỈ gửi
metadata vi phạm (loại, giờ, độ tin cậy, camera) — KHÔNG gửi ảnh trừ khi bật
REPORT_SEND_EVIDENCE. Dùng EventBus có sẵn (đọc theo seq) nên không can thiệp pipeline.

Chỉ dùng thư viện chuẩn (urllib) — không thêm phụ thuộc.
"""
import base64
import json
import os
import threading
import time
import urllib.request
from typing import Optional

from steelsight.core import config


class Reporter:
    def __init__(self, bus):
        self.bus = bus
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_seq = 0
        self.last_error = ""
        self.sent_count = 0

    def start(self):
        if not config.report_status()["active"]:
            return  # tắt hoặc thiếu cấu hình -> không chạy
        self._last_seq = self.bus.seq
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="steelsight-reporter")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    # ------------------------------------------------------------------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._last_seq, events = self.bus.since(self._last_seq)
                for e in events:
                    if e.get("kind") == "violation":
                        self._send(e)
            except Exception as ex:
                self.last_error = str(ex)
            self._stop.wait(1.0)

    def _send(self, ev: dict):
        payload = {
            "site_id": config.SITE_ID,
            "event": {
                "id": ev.get("id"),
                "type": ev.get("type"),
                "severity": ev.get("severity"),
                "confidence": ev.get("confidence"),
                "person_id": ev.get("person_id"),
                "camera": ev.get("camera"),
                "time": ev.get("time"),
                "ts_iso": ev.get("ts_iso"),
            },
        }
        # Ảnh bằng chứng: CHỈ gửi khi người vận hành bật REPORT_SEND_EVIDENCE.
        if config.REPORT_SEND_EVIDENCE and ev.get("evidence"):
            local = os.path.join(config.EVIDENCE_DIR,
                                 *ev["evidence"].replace("/evidence/", "").split("/"))
            try:
                if os.path.isfile(local):
                    with open(local, "rb") as f:
                        payload["event"]["evidence_b64"] = base64.b64encode(f.read()).decode()
            except Exception:
                pass
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                config.CENTRAL_URL.rstrip("/") + "/api/ingest", data=data,
                headers={"Content-Type": "application/json",
                         "X-Site-Key": config.SITE_KEY}, method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 200:
                    self.sent_count += 1
                    self.last_error = ""
        except Exception as ex:
            self.last_error = str(ex)
