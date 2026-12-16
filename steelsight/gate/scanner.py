"""
Máy quét khuôn mặt (kiosk) — camera vai trò "scanner". KHÔNG cần vạch cổng.

Khuôn mặt được xác nhận (FACE_CONFIRM_HITS lần khớp, BR-28) -> quyết định theo CA của người đó hôm nay
(nạp từ ERP, shifts_of) và nhật ký cổng cục bộ (gate_events):
  - đang trong khung vào ca (SHIFT_CHECKIN_EARLY_MINUTES = 60 phút trước giờ bắt đầu tới
    SHIFT_CHECKIN_LATE_MINUTES = 5 phút sau) -> CHẤM CÔNG VÀO ca đó;
  - đã chấm công vào một ca: quét lại TRƯỚC giờ hết ca -> bỏ qua, màn hình cổng báo "chưa hết ca, chấm
    công ra từ HH:MM"; từ giờ hết ca -> CHẤM CÔNG RA. Ngoại lệ: người đã gửi yêu cầu nghỉ phép cho ca đó
    trên ERP (chờ duyệt hoặc đã duyệt, has_time_off) được CHẤM CÔNG RA SỚM ngay; nghỉ phép có lương,
    không lương hay về sớm không phép là Admin quyết trên ERP;
  - không có ca / ngoài khung giờ vào ca -> lượt VÀO / RA thường (không nói "chấm công"), đảo vào <-> ra
    như trước: quét lại chưa đủ SCANNER_TOGGLE_SECONDS -> bỏ qua, báo giờ được quét lại.
Mọi lượt vẫn gửi ERP như cũ (lượt thường = lượt ra vào không gắn ca; ERP tự gắn ca theo giờ, BR-30).
Engine tắt xét mũ / áo trên máy quét (check_ppe = False) nên chốt ngay khi nhận ra mặt. Mỗi track chỉ
chốt MỘT lần (đứng lì trước máy không bị đảo vào/ra liên tục).

Đã chấm công vào ca nào được suy ra từ giờ lượt VÀO cuối cùng: nằm trong khung vào ca của ca nào thì là
ca đó — không cần thêm cột vào nhật ký cổng.
"""
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from steelsight.core import config
from steelsight.gate.monitor import BBox, GateMonitor, RepeatBook, _crop


class ScannerMonitor(GateMonitor):
    """Camera máy quét khuôn mặt. Dùng lại phần ghi lượt của GateMonitor, thay cách quyết định vào / ra."""
    def __init__(self, cam_index: int, cam_name: str, camera_code: str,
                 last_event: Callable[[int], Optional[dict]], outbox=None, bus=None,
                 local_log=None, snapshot_dir: Optional[str] = None,
                 repeats: Optional[RepeatBook] = None):
        """last_event : hàm (user_id) -> {"direction": "in" | "out", "ts": datetime} lượt cuối hôm nay,
                     hoặc None; thực tế là Storage.last_gate_event
        Các tham số khác giống GateMonitor.__init__ (không có line).

        shifts_of, has_time_off, recheck_time_off là các HÀM; ở đây là bản rỗng, AppState._make_gate
        gán bản thật đọc dữ liệu từ ERP.
        """
        super().__init__(cam_index, cam_name, camera_code, None, outbox=outbox, bus=bus,
                         local_log=local_log, snapshot_dir=snapshot_dir, repeats=repeats)
        self.last_event = last_event        # uid -> lượt cuối hôm nay {"direction", "ts"} | None
        self.shifts_of: Callable[[int], list] = lambda uid: []   # uid -> [(bắt đầu, kết thúc)] giờ máy
        self.has_time_off: Callable[[int, tuple], bool] = lambda uid, shift: False  # có yêu cầu nghỉ phép
        self.recheck_time_off: Callable[[], None] = lambda: None   # chặn ra sớm -> nạp lại từ ERP ngay

    # ------------------------------------------------------------------
    def process(self, tracked: List[Tuple[BBox, int]], identities: Dict[int, dict],
                frame, now: float,
                frame_size: Optional[Tuple[int, int]] = None,
                ppe_by_pid: Optional[Dict[int, Dict[str, float]]] = None) -> List[dict]:
        """Gọi mỗi frame; tham số giống GateMonitor.process. Mỗi pid chỉ được quyết định MỘT lần."""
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
                    "face": None, "score": 0.0,
                    "helmet_seen": False, "vest_seen": False}
            self._observe(p, ident, ppe_by_pid.get(pid) or {})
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
    def _wait(self, p: dict) -> float:
        """Giữ lượt chờ p tối đa bao nhiêu giây."""
        t = float(config.SCANNER_IDENTIFY_SECONDS)
        if self._needs_ppe():
            t = max(t, float(config.GATE_PPE_WAIT_SECONDS))
        return t

    def _last_scan(self, uid: int) -> Tuple[Optional[str], Optional[datetime]]:
        """(chiều, giờ) lượt cuối hôm nay của người này; (None, None) khi chưa có."""
        last = None
        try:
            last = self.last_event(uid)
        except Exception as e:
            print(f"[Scanner] đọc nhật ký cổng lỗi: {e}")
        if not last:
            return None, None
        ts = last.get("ts")
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except ValueError:
                ts = None
        return last.get("direction"), ts

    # ------------------------------------------------------------------ quyết định vào / ra
    def _window_shift(self, uid: int, t: datetime):
        """Ca mà giờ t nằm trong khung chấm công vào (60 phút trước .. 5 phút sau giờ bắt đầu).

        uid = user_id; t = giờ cần xét. Trả (bắt đầu, kết thúc) của ca, hoặc None.
        """
        early = timedelta(minutes=float(config.SHIFT_CHECKIN_EARLY_MINUTES))
        late = timedelta(minutes=float(config.SHIFT_CHECKIN_LATE_MINUTES))
        try:
            shifts = list(self.shifts_of(uid) or [])
        except Exception as e:
            print(f"[Scanner] đọc ca làm việc lỗi: {e}")
            shifts = []
        for start, end in shifts:
            if start - early <= t <= start + late and t < end:
                return (start, end)
        return None

    def decide(self, uid: int, now_dt: Optional[datetime] = None) -> dict:
        """{"action": "in"|"out", "shift": (bắt đầu, kết thúc)|None} hoặc
        {"action": "wait", "reason": "shift"|"cooldown", "last_direction", "last_ts", "until", "shift"}.

        Quyết định lần quét này là VÀO, RA hay CHỜ. Không ghi gì, chỉ trả kết quả.

        uid    : user_id người vừa quét
        now_dt : giờ quét; None = bây giờ

        last_dir, last_ts : lượt cuối hôm nay, vd ("in", 07:55); (None, None) = chưa quét
        open_shift        : ca đang cho chấm công VÀO lúc này, hoặc None
        too_soon          : lần quét trước cách chưa đủ SCANNER_TOGGLE_SECONDS
        current           : ca mà lượt VÀO cuối cùng thuộc về, hoặc None

        Trong kết quả "wait": reason = "cooldown" (quét quá sớm) | "shift" (chưa hết ca);
        until = giờ được quét lại.
        """
        now_dt = now_dt or datetime.now()
        last_dir, last_ts = self._last_scan(uid)
        open_shift = self._window_shift(uid, now_dt)
        too_soon = last_ts is not None and \
            (now_dt - last_ts).total_seconds() < float(config.SCANNER_TOGGLE_SECONDS)
        cooldown = {"action": "wait", "reason": "cooldown", "last_direction": last_dir or "in",
                    "last_ts": last_ts, "shift": None,
                    "until": (last_ts or now_dt) + timedelta(seconds=float(config.SCANNER_TOGGLE_SECONDS))}

        if last_dir == "in":
            current = self._window_shift(uid, last_ts) if last_ts else None   # ca đã chấm công vào
            if open_shift and open_shift != current:
                return {"action": "in", "shift": open_shift}       # sang ca mới (vd ca chiều)
            if current:
                if now_dt < current[1]:
                    if self._time_off(uid, current):
                        return {"action": "out", "shift": current, "early": True}
                    return {"action": "wait", "reason": "shift", "last_direction": "in",
                            "last_ts": last_ts, "until": current[1], "shift": current}
                return {"action": "out", "shift": current}
            return cooldown if too_soon else {"action": "out", "shift": None}

        if too_soon:
            return cooldown
        return {"action": "in", "shift": open_shift}

    def _try_commit(self, pid: int, p: dict, now: float, timed_out: bool) -> Optional[dict]:
        """Biết mặt rồi thì gọi decide(): "wait" -> chỉ báo màn hình (_not_yet); "in" / "out" -> ghi lượt.

        Tham số giống GateMonitor._try_commit.
        """
        if not p["face"]:
            if timed_out:
                self._pending.pop(pid, None)
            return None
        uid = int(p["face"])
        if p["direction"] is None:
            plan = self.decide(uid, p["ts"])
            if plan["action"] == "wait":
                self._finish(pid)
                self._not_yet(uid, plan)
                return None
            p["direction"], p["shift"] = plan["action"], plan["shift"]
            p["attendance"] = plan["shift"] is not None
            p["early"] = bool(plan.get("early"))
        elapsed = now - p["t"]
        if p["direction"] == "in" and not timed_out:
            if (self._needs_ppe() and not (p["helmet_seen"] and p["vest_seen"])
                    and elapsed < float(config.GATE_PPE_WAIT_SECONDS)):
                return None                  # chờ đội mũ / mặc áo
        self._finish(pid)
        if p["direction"] == "in":
            return self._commit_in(uid, p, now)
        return self._commit_out(uid, p, now)

    def _not_yet(self, uid: int, plan: dict):
        """Quét lại khi chưa được: báo lượt trước và giờ được quét lại (bảng điều khiển + màn hình cổng).

        uid = user_id; plan = kết quả "wait" của decide(). KHÔNG ghi chấm công.
        """
        last = plan["last_ts"] or datetime.now()
        again = _minute_up(plan["until"])
        name = self._display(uid)
        last_dir = plan["last_direction"] if plan["last_direction"] in ("in", "out") else "in"
        shift = plan["shift"]
        if plan["reason"] == "shift":
            self.recheck_time_off()
            self._system(f"{self.place()}: {name} đã chấm công vào lúc {last:%H:%M} — chưa hết ca, "
                         f"chấm công ra từ {again:%H:%M} (về sớm: gửi Xin nghỉ phép trên ERP rồi quét lại)")
        else:
            self._system(f"{self.place()}: {name} đã quét lúc {last:%H:%M} — "
                         f"có thể quét lại từ {again:%H:%M} để đổi vào/ra")
        if self.bus is None:
            return
        self.bus.push("gate_rescan", {
            "camera": self.cam_name, "user_id": uid, "name": name, "reason": plan["reason"],
            "last_direction": last_dir, "last_time": f"{last:%H:%M}",
            "next_direction": "out" if last_dir == "in" else "in", "again_time": f"{again:%H:%M}",
            "shift_start": f"{shift[0]:%H:%M}" if shift else None,
            "shift_end": f"{shift[1]:%H:%M}" if shift else None})

    def _time_off(self, uid: int, shift: tuple) -> bool:
        """Người uid có yêu cầu nghỉ phép cho ca shift = (bắt đầu, kết thúc) không."""
        try:
            return bool(self.has_time_off(uid, shift))
        except Exception as e:
            print(f"[Scanner] đọc yêu cầu nghỉ phép lỗi: {e}")
            return False

    def _finish(self, pid: int):
        """Đánh dấu pid đã xử lý xong; người đó phải rời khung hình (pid mới) mới được xét lại."""
        self._pending.pop(pid, None)
        st = self._tracks.get(pid)
        if st is not None:
            st["done"] = True

    def _display(self, uid: int) -> str:
        return self._spoken_name(uid)


def _minute_up(t: datetime) -> datetime:
    """Làm tròn LÊN phút: giờ hiện "quét lại từ HH:MM" không bao giờ sớm hơn giờ thật."""
    whole = t.replace(second=0, microsecond=0)
    return whole if whole == t else whole + timedelta(minutes=1)
