"""
Cổng ra vào — camera vai trò "gate".

Một VẠCH ẢO (2 điểm a, b theo tỉ lệ khung hình) + một điểm "inside" nằm phía công trường.
Theo dõi điểm CHÂN của mỗi track (giữa cạnh dưới box người); đổi phía so với vạch = qua cổng:
  - vào (sang phía inside): chờ khuôn mặt xác nhận (+ số áo nếu đọc được) tối đa
    GATE_IDENTIFY_SECONDS -> CHECK-IN + liên kết áo <-> công nhân. Không nhận ra mặt -> bỏ qua.
  - ra  (sang phía ngoài): nhận ra bằng mặt HOẶC số áo đang liên kết (người đi ra thường quay
    lưng -> số in sau lưng áo) -> CHECK-OUT + huỷ liên kết áo.
Vùng chết GATE_LINE_MARGIN quanh vạch chống rung; đổi chiều khi chưa chốt = huỷ (bước lùi lại);
cùng người + cùng chiều trong GATE_REPEAT_SECONDS = bỏ qua.

check_ppe = False (engine đặt cho mọi camera cổng / máy quét): không xét mũ / áo — chấm công ngay khi
nhận ra mặt, không chờ, không nhắc, không ghi món thiếu. Camera cổng chỉ chạy box người của YOLO.

GATE_REQUIRE_PPE (mặc định bật, chỉ khi check_ppe): khi vào, chờ thêm tới GATE_PPE_WAIT_SECONDS (tính từ lúc qua vạch)
để thấy ĐỦ mũ (đội trên đầu) + áo trên người. Hết giờ vẫn CHECK-IN — giờ vào luôn là lúc qua vạch —
và ghi món còn thiếu vào ghi chú (check_in.note). Check-in không bao giờ bị chặn (SRS EX-05).

Loa (speaker, gán từ ngoài): chốt vào -> đọc tên + "đã chấm công vào", kèm nhắc món PPE còn thiếu;
chốt ra -> đọc tên + "đã chấm công ra". SafetyMonitor của camera cổng không đọc, nên mỗi lượt qua
cổng chỉ có MỘT câu.
"""
import os
import threading
import uuid
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from steelsight.core import config
from steelsight.erp.mapping import aware, snapshot_object

BBox = Tuple[int, int, int, int]
Point = Tuple[float, float]


class GateLine:
    def __init__(self, a: Point, b: Point, inside: Point):
        self.a, self.b = (float(a[0]), float(a[1])), (float(b[0]), float(b[1]))
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        self._len = (dx * dx + dy * dy) ** 0.5
        if self._len < 1e-6:
            raise ValueError("vạch cổng: 2 điểm trùng nhau")
        d = self.signed_distance(inside)
        if abs(d) < 1e-6:
            raise ValueError("vạch cổng: điểm 'inside' nằm trên vạch")
        self.inside_sign = 1 if d > 0 else -1

    @classmethod
    def from_config(cls, spec) -> Optional["GateLine"]:
        """spec = {"a":[x,y], "b":[x,y], "inside":[x,y]} theo tỉ lệ 0..1; None nếu thiếu/sai."""
        try:
            return cls(tuple(spec["a"]), tuple(spec["b"]), tuple(spec["inside"]))
        except Exception:
            return None

    def to_config(self, inside: Point) -> dict:
        return {"a": list(self.a), "b": list(self.b), "inside": list(inside)}

    def signed_distance(self, p: Point) -> float:
        (ax, ay), (bx, by) = self.a, self.b
        return ((bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)) / self._len

    def side(self, p: Point, margin: float) -> int:
        """+1 / -1 theo phía; 0 khi nằm trong vùng chết quanh vạch."""
        d = self.signed_distance(p)
        if abs(d) <= margin:
            return 0
        return 1 if d > 0 else -1


def foot_point(bbox: BBox, width: int, height: int) -> Point:
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0 / max(1, width), y2 / max(1, height))


class RepeatBook:
    """Sổ "đã qua cổng" DÙNG CHUNG mọi camera cổng: (worker_id, chiều) -> lần chốt cuối.

    Hai camera nhìn cùng một cổng thấy cùng một người qua vạch -> chỉ camera chốt TRƯỚC
    ghi check-in/out; camera kia bỏ qua trong GATE_REPEAT_SECONDS. Mỗi làn một camera
    (người khác nhau) thì không ảnh hưởng gì.
    """

    def __init__(self):
        self._t: Dict[Tuple[int, str], float] = {}
        self._lock = threading.Lock()

    def seen(self, uid: int, direction: str, now: float) -> bool:
        """True nếu người này vừa qua cùng chiều gần đây; ngược lại ghi nhận và trả False."""
        gap = float(config.GATE_REPEAT_SECONDS)
        with self._lock:
            last = self._t.get((uid, direction))
            if last is not None and now - last < gap:
                return True
            self._t[(uid, direction)] = now
            if len(self._t) > 5000:
                self._t = {k: t for k, t in self._t.items() if now - t < gap}
            return False


_PPE_REMINDER = {
    ("helmet",): "Vui lòng đội mũ bảo hộ.",
    ("vest",): "Vui lòng mặc áo phản quang.",
    ("helmet", "vest"): "Vui lòng đội mũ bảo hộ và mặc áo phản quang.",
}


def checkin_speech(name: str, missing=()) -> str:
    """Câu đọc khi chốt check-in. missing = các món chưa thấy, trong {"helmet", "vest"}."""
    text = f"Xin chào {name}, đã chấm công vào."
    key = tuple(k for k in ("helmet", "vest") if k in set(missing))
    return f"{text} {_PPE_REMINDER[key]}" if key else text


def checkout_speech(name: str) -> str:
    return f"Tạm biệt {name}, đã chấm công ra."


def visit_in_speech(name: str) -> str:
    """Lượt VÀO không phải chấm công (không có ca, hoặc ngoài khung giờ vào ca)."""
    return f"Xin chào {name}."


def visit_out_speech(name: str) -> str:
    return f"Tạm biệt {name}."


def _shift_fields(p: dict) -> dict:
    """attendance = lượt này là chấm công vào / ra một ca; kèm giờ ca để màn hình cổng hiện."""
    shift = p.get("shift")
    return {"attendance": bool(p.get("attendance", True)), "early": bool(p.get("early")),
            "shift_start": f"{shift[0]:%H:%M}" if shift else None,
            "shift_end": f"{shift[1]:%H:%M}" if shift else None}


class GateMonitor:
    """Một camera cổng. Gọi process() mỗi frame sau khi có identities / vest_info."""

    def __init__(self, cam_index: int, cam_name: str, camera_code: str, line: GateLine,
                 links, outbox=None, bus=None, local_log=None, snapshot_dir: Optional[str] = None,
                 repeats: Optional[RepeatBook] = None):
        self.cam = cam_index
        self.cam_name = cam_name
        self.place: Callable[[], str] = lambda: cam_name   # tên hiện trên thông báo (khu vực ERP)
        self.camera_code = camera_code
        self.line = line
        self.links = links              # identity.LinkBook
        self.outbox = outbox            # outbox.Outbox hoặc None (chưa bật đồng bộ ERP)
        self.bus = bus
        self.local_log = local_log      # callable(dict) ghi nhật ký cổng cục bộ, hoặc None
        self.snapshot_dir = snapshot_dir or config.ATTENDANCE_DIR
        self._tracks: Dict[int, dict] = {}
        self._pending: Dict[int, dict] = {}
        self.repeats = repeats or RepeatBook()   # truyền chung 1 sổ cho mọi camera cổng
        self.speaker = None             # tts.Speaker hoặc None (gán từ ngoài)
        self.check_ppe = True           # engine đặt False: camera cổng không có kết quả mũ / áo

    def reset(self):
        self._tracks.clear()
        self._pending.clear()

    # ------------------------------------------------------------------
    def process(self, tracked: List[Tuple[BBox, int]], identities: Dict[int, dict],
                vest_info: Dict[int, dict], frame, now: float,
                frame_size: Optional[Tuple[int, int]] = None,
                ppe_by_pid: Optional[Dict[int, Dict[str, float]]] = None) -> List[dict]:
        ppe_by_pid = ppe_by_pid or {}
        if frame_size is None:
            h, w = frame.shape[:2]
        else:
            w, h = frame_size
        margin = float(config.GATE_LINE_MARGIN)
        done: List[dict] = []

        for bbox, pid in tracked:
            st = self._tracks.setdefault(pid, {"side": None, "last_seen": now})
            st["last_seen"] = now
            s = self.line.side(foot_point(bbox, w, h), margin)
            if s != 0:
                if st["side"] is None:
                    st["side"] = s
                elif s != st["side"]:
                    st["side"] = s
                    self._crossed(pid, "in" if s == self.line.inside_sign else "out",
                                  bbox, frame, now)
            p = self._pending.get(pid)
            if p is not None:
                self._observe(p, identities.get(pid) or {}, vest_info.get(pid) or {},
                              ppe_by_pid.get(pid) or {})
                ev = self._try_commit(pid, p, now, timed_out=False)
                if ev:
                    done.append(ev)

        # Hết giờ chờ (kể cả track đã mất): chốt với danh tính tốt nhất đã thấy.
        for pid, p in list(self._pending.items()):
            if now - p["t"] >= self._timeout(p):
                ev = self._try_commit(pid, p, now, timed_out=True)
                if ev:
                    done.append(ev)
        for pid in [p for p, st in self._tracks.items() if now - st["last_seen"] > 10.0]:
            self._tracks.pop(pid, None)
        return done

    # ------------------------------------------------------------------
    def _needs_ppe(self) -> bool:
        return bool(config.GATE_REQUIRE_PPE) and self.check_ppe

    def _timeout(self, p: dict) -> float:
        t = float(config.GATE_IDENTIFY_SECONDS)
        if p["direction"] == "in" and self._needs_ppe():
            t = max(t, float(config.GATE_PPE_WAIT_SECONDS))
        return t

    def _crossed(self, pid: int, direction: str, bbox: BBox, frame, now: float):
        old = self._pending.get(pid)
        if old is not None and old["direction"] != direction:
            self._pending.pop(pid, None)        # bước qua rồi lùi lại -> huỷ
            return
        self._pending[pid] = {"direction": direction, "t": now, "ts": datetime.now(),
                              "crop": _crop(frame, bbox), "face": None, "score": 0.0,
                              "vest": None, "vest_worker": None,
                              "helmet_seen": False, "vest_seen": False}

    @staticmethod
    def _observe(p: dict, face: dict, vi: dict, ppe: dict):
        if face.get("worker_id"):
            if p["face"] is None or face["worker_id"] == p["face"]:
                p["score"] = max(p["score"], float(face.get("score") or 0.0))
            p["face"] = face["worker_id"]
        if "helmet" in ppe:
            p["helmet_seen"] = True
        if "vest" in ppe or vi.get("has_vest_box"):
            p["vest_seen"] = True

    def _try_commit(self, pid: int, p: dict, now: float, timed_out: bool) -> Optional[dict]:
        if p["direction"] == "in":
            if not p["face"]:
                if timed_out:
                    self._pending.pop(pid, None)
                    self._system(f"{self.place()}: có người vào nhưng không nhận ra khuôn mặt")
                return None
            elapsed = now - p["t"]
            if (self._needs_ppe() and not timed_out
                    and not (p["helmet_seen"] and p["vest_seen"])
                    and elapsed < float(config.GATE_PPE_WAIT_SECONDS)):
                return None                     # chờ công nhân đội mũ / mặc áo
            self._pending.pop(pid, None)
            return self._commit_in(int(p["face"]), p, now)
        uid = p["face"]
        if not uid:
            if timed_out:
                self._pending.pop(pid, None)
                self._system(f"{self.place()}: có người ra nhưng không nhận ra khuôn mặt")
            return None
        self._pending.pop(pid, None)
        return self._commit_out(int(uid), p, now)

    def _repeat(self, uid: int, direction: str, now: float) -> bool:
        return self.repeats.seen(uid, direction, now)

    def _commit_in(self, uid: int, p: dict, now: float) -> Optional[dict]:
        if self._repeat(uid, "in", now):
            return None
        ts = p["ts"]
        event_id = str(uuid.uuid4())
        code = self._code_of(uid)
        snap = self._save(p["crop"], "in", uid, ts)
        notes = []
        missing = []
        if self._needs_ppe():
            missing = [key for seen, key in ((p["helmet_seen"], "helmet"), (p["vest_seen"], "vest"))
                       if not seen]
            if missing:
                labels = {"helmet": "mũ bảo hộ", "vest": "áo phản quang"}
                notes.append("Vào thiếu " + " và ".join(labels[k] for k in missing))
        note = "; ".join(notes) or None
        ev = {"event_id": event_id, "direction": "in", "user_id": uid, "employee_code": code,
              "vest_code": None, "camera": self.cam_name, "face_score": round(p["score"], 3),
              "ts": ts, "snapshot_path": snap, "note": note,
              "helmet": p["helmet_seen"], "vest": p["vest_seen"], "missing_ppe": missing,
              **_shift_fields(p)}
        name = self._spoken_name(uid)
        self._say(checkin_speech(name, missing) if ev["attendance"] else visit_in_speech(name))
        if self.outbox is not None:
            self.outbox.put("gate_in", {
                "user_id": uid, "at": aware(ts).isoformat(), "camera_code": self.camera_code,
                "face_similarity": round(min(100.0, max(0.0, p["score"] * 100.0)), 2),
                "local_snapshot": snap,
                "snapshot_path": snapshot_object("check-ins", ts, event_id) if snap else None,
                "note": note, "missing_ppe": missing,
            }, lane="db", event_id=event_id)
        self._log(ev)
        return ev

    def _commit_out(self, uid: int, p: dict, now: float) -> Optional[dict]:
        if self._repeat(uid, "out", now):
            return None
        ts = p["ts"]
        event_id = str(uuid.uuid4())
        snap = self._save(p["crop"], "out", uid, ts)
        ev = {"event_id": event_id, "direction": "out", "user_id": uid,
              "employee_code": self._code_of(uid), "vest_code": None, "camera": self.cam_name,
              "face_score": round(p["score"], 3) if p["face"] else None, "ts": ts,
              "snapshot_path": snap, "note": None, **_shift_fields(p)}
        name = self._spoken_name(uid)
        self._say(checkout_speech(name) if ev["attendance"] else visit_out_speech(name))
        if self.outbox is not None:
            self.outbox.put("gate_out", {"user_id": uid, "at": aware(ts).isoformat(),
                                         "local_snapshot": snap},
                            lane="db", event_id=event_id)
        self._log(ev)
        return ev

    # ------------------------------------------------------------------
    def _code_of(self, uid: int) -> str:
        link = self.links.link_of_user(uid)
        if link and link.get("name"):
            return link["name"]
        namer = getattr(self, "code_of", None)
        if callable(namer):
            n = namer(str(uid))
            if n:
                return n
        return str(uid)

    def _spoken_name(self, uid: int) -> str:
        """Họ tên (ERP V13) để đọc; chưa có thì mã nhân viên."""
        namer = getattr(self, "name_of", None)
        name = namer(str(uid)) if callable(namer) else None
        return name or self._code_of(uid)

    def _say(self, text: str):
        if self.speaker is None:
            return
        try:
            self.speaker.say(text)
        except Exception as e:
            print(f"[Gate] đọc loa lỗi: {e}")

    def _log(self, ev: dict):
        if self.local_log is not None:
            try:
                self.local_log(ev)
            except Exception as e:
                print(f"[Gate] ghi nhật ký cổng lỗi: {e}")
        if self.bus is not None:
            self.bus.push("gate", {**ev, "ts": ev["ts"].isoformat(),
                                   "time": ev["ts"].strftime("%H:%M:%S"),
                                   "snapshot_url": _photo_url(ev.get("snapshot_path"))})

    def _system(self, msg: str):
        if self.bus is not None:
            self.bus.push("system", {"message": msg})

    def _save(self, crop, direction: str, uid: int, ts: datetime) -> Optional[str]:
        if crop is None:
            return None
        try:
            import cv2
            folder = os.path.join(self.snapshot_dir, ts.strftime("%Y-%m-%d"))
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"{direction}_{uid}_{ts.strftime('%H%M%S_%f')[:-3]}.jpg")
            cv2.imwrite(path, crop)
            return path
        except Exception:
            return None


def _photo_url(path: Optional[str]) -> Optional[str]:
    """URL ảnh cắt khung người (YOLO) để màn hình cổng hiện ngay."""
    try:
        from steelsight.people.faceid import attendance_url
        return attendance_url(path)
    except Exception:
        return None


def _crop(frame, bbox: BBox):
    if frame is None or not hasattr(frame, "shape"):
        return None
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    px, py = int((x2 - x1) * 0.12), int((y2 - y1) * 0.08)
    x1, y1 = max(0, x1 - px), max(0, y1 - py)
    x2, y2 = min(w, x2 + px), min(h, y2 + py)
    if x2 <= x1 or y2 <= y1:
        return None
    return frame[y1:y2, x1:x2].copy()
