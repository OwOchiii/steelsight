"""
Máy quét khuôn mặt (kiosk) — camera vai trò "scanner". KHÔNG cần vạch cổng.

Công nhân đứng trước camera, khuôn mặt được xác nhận (FACE_CONFIRM_HITS lần khớp, BR-28) -> (BR-29)
  - lượt cuối HÔM NAY của người đó là "ra" hoặc chưa có -> CHECK-IN
    (khi GATE_REQUIRE_PPE: chờ thấy đủ mũ + áo tối đa GATE_PPE_WAIT_SECONDS, giống cổng);
  - lượt cuối hôm nay là "vào" và đã qua SCANNER_TOGGLE_SECONDS (5 phút) -> CHECK-OUT;
  - vừa quét (vào hoặc ra) chưa đủ SCANNER_TOGGLE_SECONDS -> bỏ qua, màn hình báo giờ được quét lại.

Trạng thái vào/ra đọc từ nhật ký cổng cục bộ (gate_events) — chung với camera cổng có vạch,
nên dùng lẫn kiosk + cổng vẫn đúng và sống qua lần khởi động lại. Mỗi track chỉ chốt MỘT lần
(đứng lì trước máy không bị đảo vào/ra liên tục).
"""
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from steelsight.core import config
from steelsight.gate.monitor import BBox, GateMonitor, RepeatBook, _crop


class ScannerMonitor(GateMonitor):
    def __init__(self, cam_index: int, cam_name: str, camera_code: str, links,
                 last_event: Callable[[int], Optional[dict]], outbox=None, bus=None,
                 local_log=None, snapshot_dir: Optional[str] = None,
                 repeats: Optional[RepeatBook] = None):
        super().__init__(cam_index, cam_name, camera_code, None, links, outbox=outbox, bus=bus,
                         local_log=local_log, snapshot_dir=snapshot_dir, repeats=repeats)
        self.last_event = last_event        # uid -> lượt cuối hôm nay {"direction", "ts"} | None

    # ------------------------------------------------------------------
    def process(self, tracked: List[Tuple[BBox, int]], identities: Dict[int, dict],
                vest_info: Dict[int, dict], frame, now: float,
                frame_size: Optional[Tuple[int, int]] = None,
                ppe_by_pid: Optional[Dict[int, Dict[str, float]]] = None) -> List[dict]:
        ppe_by_pid = ppe_by_pid or {}
        done: List[dict] = []
        for bbox, pid in tracked:
            st = self._tracks.setdefault(pid, {"last_seen": now, "done": False})
            st["last_seen"] = now
            if st["done"]:
                continue
            ident = identities.get(pid) or {}
            p = self._pending.get(pid)
            if p is None:
                if not ident.get("worker_id"):
                    continue                 # chưa xác nhận được mặt -> chờ frame sau
                p = self._pending[pid] = {
                    "direction": None, "t": now, "ts": datetime.now(), "crop": _crop(frame, bbox),
                    "face": None, "score": 0.0, "vest": None, "vest_worker": None,
                    "helmet_seen": False, "vest_seen": False}
            self._observe(p, ident, vest_info.get(pid) or {}, ppe_by_pid.get(pid) or {})
            ev = self._try_commit(pid, p, now, timed_out=False)
            if ev:
                done.append(ev)

        # Track mất trước khi kịp chốt -> chốt với những gì đã thấy.
        for pid, p in list(self._pending.items()):
            st = self._tracks.get(pid)
            lost = st is None or now - st["last_seen"] > 1.0
            if lost or now - p["t"] >= self._wait(p):
                ev = self._try_commit(pid, p, now, timed_out=True)
                if ev:
                    done.append(ev)
        for pid in [p for p, st in self._tracks.items() if now - st["last_seen"] > 10.0]:
            self._tracks.pop(pid, None)
        return done

    # ------------------------------------------------------------------
    @staticmethod
    def _wait(p: dict) -> float:
        t = float(config.SCANNER_IDENTIFY_SECONDS)
        if config.GATE_REQUIRE_PPE:
            t = max(t, float(config.GATE_PPE_WAIT_SECONDS))
        return t

    def direction_for(self, uid: int, now_dt: Optional[datetime] = None) -> Tuple[Optional[str], Optional[datetime]]:
        """("in"|"out"|None, giờ lượt cuối). None = vừa quét, chưa đủ SCANNER_TOGGLE_SECONDS."""
        now_dt = now_dt or datetime.now()
        last = None
        try:
            last = self.last_event(uid)
        except Exception as e:
            print(f"[Scanner] đọc nhật ký cổng lỗi: {e}")
        if not last:
            return "in", None
        ts = last.get("ts")
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except ValueError:
                ts = None
        if ts is not None and (now_dt - ts).total_seconds() < float(config.SCANNER_TOGGLE_SECONDS):
            return None, ts
        return ("out" if last.get("direction") == "in" else "in"), ts

    def _try_commit(self, pid: int, p: dict, now: float, timed_out: bool) -> Optional[dict]:
        if not p["face"]:
            if timed_out:
                self._pending.pop(pid, None)
            return None
        uid = int(p["face"])
        if p["direction"] is None:
            p["direction"], p["last_ts"] = self.direction_for(uid, p["ts"])
            if p["direction"] is None:
                self._finish(pid)
                last = p.get("last_ts") or p["ts"]
                again = last + timedelta(seconds=float(config.SCANNER_TOGGLE_SECONDS))
                self._system(f"{self.cam_name}: {self._display(uid)} đã quét lúc {last:%H:%M} — "
                             f"có thể quét lại từ {again:%H:%M} để đổi vào/ra")
                return None
        elapsed = now - p["t"]
        if p["direction"] == "in" and not timed_out:
            if (config.GATE_REQUIRE_PPE and not (p["helmet_seen"] and p["vest_seen"])
                    and elapsed < float(config.GATE_PPE_WAIT_SECONDS)):
                return None                  # chờ đội mũ / mặc áo
        self._finish(pid)
        if p["direction"] == "in":
            return self._commit_in(uid, p, now)
        return self._commit_out(uid, p, now)

    def _finish(self, pid: int):
        self._pending.pop(pid, None)
        st = self._tracks.get(pid)
        if st is not None:
            st["done"] = True

    def _display(self, uid: int) -> str:
        return self._spoken_name(uid)
