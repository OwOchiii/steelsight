"""
Luật an toàn THEO THỜI GIAN cho mỗi người đang track, mỗi camera (SRS BR-40 .. BR-47):
  - mũ chỉ tính là đang đội khi tâm nằm trong 35% phía trên box người; người thấp hơn
    SAFETY_MIN_PERSON_PX bị bỏ qua (BR-41);
  - thiếu một món liên tục EARLY_WARNING_SECONDS (1,5s) -> nhắc 1 lần, không ghi gì (BR-42);
  - không thấy mũ HELMET_MISSING_SECONDS (10s) hoặc không thấy áo VEST_MISSING_SECONDS (3s) liên tục
    -> vi phạm; chỉ cần THẤY lại 1 lần là đồng hồ về 0 (BR-43);
  - cùng người được track + cùng món thiếu + cùng camera chỉ ghi lại sau VIOLATION_COOLDOWN_SECONDS
    (60s, BR-44);
  - thiếu cả hai -> MỘT vi phạm MISSING_BOTH (ERP: NO_HARD_HAT_AND_VEST, BR-45).

Người vi phạm KHÔNG được quyết định ở đây: khuôn mặt khớp (>= FACE_MATCH_THRESHOLD) chỉ là GỢI Ý
kèm độ giống (BR-47); HSE xác nhận người, người lạ hoặc bỏ qua trên ERP (BR-48). Loa vẫn đọc tên
người được gợi ý (để người đó sửa ngay) — câu đọc không phải quyết định, HSE vẫn xác nhận trên ERP.
Không nhận ra mặt -> "Có người ...".

quiet=True (camera cổng / máy quét): không đọc gì — GateMonitor đã đọc một câu cho lượt đó —
và đánh dấu spoken để trình duyệt cũng không đọc câu chung chồng lên lời chào.
"""
import threading
import uuid
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from steelsight.core import config
from steelsight.core.domain import Violation, ViolationType

BBox = Tuple[int, int, int, int]

_WHAT = {
    ViolationType.MISSING_HELMET: "không đội mũ bảo hộ",
    ViolationType.MISSING_VEST: "không mặc áo phản quang",
    ViolationType.MISSING_BOTH: "không đội mũ bảo hộ và không mặc áo phản quang",
}


def speech_text(vtype: ViolationType, location: str, name: Optional[str] = None) -> str:
    """Câu cảnh báo VI PHẠM (đã ghi CSDL). name = người khuôn mặt GỢI Ý (HSE vẫn xác nhận, BR-48)."""
    what = _WHAT.get(vtype, "vi phạm quy định an toàn")
    who = str(name).strip() if name else ""
    return f"Cảnh báo! {who or 'Có người'} {what} tại {location}."


# Nhắc nhở NHANH (chưa phải vi phạm, không ghi CSDL): câu cố định -> sinh sẵn mp3 lúc khởi động.
_REMIND = {
    frozenset({"helmet"}): "Vui lòng đội mũ bảo hộ.",
    frozenset({"vest"}): "Vui lòng mặc áo phản quang.",
    frozenset({"helmet", "vest"}): "Vui lòng đội mũ bảo hộ và mặc áo phản quang.",
}


def reminder_text(items) -> str:
    return _REMIND[frozenset(items)]


def reminder_texts() -> List[str]:
    return list(_REMIND.values())


class CooldownBook:
    """Sổ cooldown: (khoá người được track trên camera, cờ lỗi) -> lần ghi cuối (BR-44)."""

    def __init__(self):
        self._t: Dict[Tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def cooling(self, key: str, flag: str, now: float) -> bool:
        with self._lock:
            last = self._t.get((key, flag))
        return last is not None and now - last < float(config.VIOLATION_COOLDOWN_SECONDS)

    def mark(self, keys: List[str], flags, now: float):
        with self._lock:
            for k in keys:
                for f in flags:
                    self._t[(k, f)] = now
            if len(self._t) > 5000:
                cd = float(config.VIOLATION_COOLDOWN_SECONDS)
                self._t = {k: t for k, t in self._t.items() if now - t < cd}


def _new_state(now: float) -> dict:
    return {"first_seen": now, "last_seen": now, "last_helmet": now, "last_vest": now,
            "helmet_seen": False, "vest_seen": False, "reminded": set()}


class SafetyMonitor:
    """Luật an toàn + sinh Violation cho MỘT camera."""

    @property
    def location(self) -> str:
        loc = self._location
        if callable(loc):
            try:
                return loc()
            except Exception:
                return ""
        return loc

    def __init__(self, location, cam_index: int, cooldowns: CooldownBook, speaker=None,
                 quiet: bool = False):
        # Nơi xảy ra vi phạm, hiện trên thông báo + đọc ở loa: chuỗi, hoặc hàm trả về tên khu vực ERP
        # (khu vực nạp từ ERP sau khi engine chạy, và có thể đổi lúc nạp lại).
        self._location = location
        self.cam = cam_index
        self.cooldowns = cooldowns
        self.quiet = quiet
        self.speaker = None if quiet else speaker
        self._st: Dict[int, dict] = {}
        # pid -> {ViolationType} đang THIẾU để vẽ lên video (không có box Vest >= VEST_DISPLAY_SECONDS).
        self.display: Dict[int, set] = {}

    def reset(self):
        self._st.clear()
        self.display = {}

    def process(self, tracked: List[Tuple[BBox, int]], ppe_by_pid: Dict[int, Dict[str, float]],
                person_violations: Dict[int, Dict[ViolationType, float]],
                identities: Dict[int, dict],
                frame_bgr: Optional[np.ndarray], evidence_saver: Optional[Callable],
                now: float) -> List[Violation]:
        helmet_sec = float(config.HELMET_MISSING_SECONDS)
        vest_sec = float(config.VEST_MISSING_SECONDS)
        min_px = int(config.SAFETY_MIN_PERSON_PX)
        show_sec = float(config.VEST_DISPLAY_SECONDS)
        new: List[Violation] = []
        display: Dict[int, set] = {}
        self.display = display

        for bbox, pid in tracked:
            st = self._st.get(pid)
            if st is None:
                st = self._st[pid] = _new_state(now)
            st["last_seen"] = now
            ppe = ppe_by_pid.get(pid, {})

            if bbox[3] - bbox[1] < min_px:
                # Quá xa để phán xét -> không cho đồng hồ chạy (tránh báo nhầm hàng loạt).
                st["last_helmet"] = st["last_vest"] = now
                continue
            if "helmet" in ppe:
                st["last_helmet"], st["helmet_seen"] = now, True
                st["reminded"].discard("helmet")      # đội lại -> lần thiếu sau được nhắc lại
            if "vest" in ppe:
                st["last_vest"], st["vest_seen"] = now, True
                st["reminded"].discard("vest")
            # Có box Vest = đang mặc; không có (quá show_sec, bỏ qua 1-2 frame sót) = tô đỏ ngay.
            if now - st["last_vest"] >= show_sec:
                display.setdefault(pid, set()).add(ViolationType.MISSING_VEST)

            self._remind(st, now)

            no_helmet = now - st["last_helmet"] >= helmet_sec
            no_vest = now - st["last_vest"] >= vest_sec
            if not (no_helmet or no_vest):
                continue

            # ---- cooldown 60s: cùng người được track + cùng món thiếu + cùng camera (BR-44)
            keys = [f"t:{self.cam}:{pid}"]
            flags = [f for f, on in (("helmet", no_helmet), ("vest", no_vest)) if on]
            flags = [f for f in flags if not any(self.cooldowns.cooling(k, f, now) for k in keys)]
            if not flags:
                continue

            if len(flags) == 2:
                vtype = ViolationType.MISSING_BOTH
            elif flags[0] == "vest":
                vtype = ViolationType.MISSING_VEST
            else:
                vtype = ViolationType.MISSING_HELMET

            # ---- gợi ý người (BR-47): khuôn mặt đã xác nhận trên camera này, kèm độ giống
            face = identities.get(pid) or {}
            wid = face.get("worker_id") or None
            name = face.get("name") if wid else None
            score = face.get("score") if wid else None

            self.cooldowns.mark(keys, flags, now)
            conf = self._confidence(vtype, person_violations.get(pid, {}))
            ev_path = None
            if evidence_saver and frame_bgr is not None:
                ev_path = evidence_saver(frame_bgr, bbox, vtype, self.location, pid)

            spoken = self.quiet          # camera cổng: trình duyệt cũng không đọc
            if self.speaker is not None:
                spoken = self.speaker.say(speech_text(vtype, self.location, name))
            new.append(Violation(
                id=str(uuid.uuid4()), violation_type=vtype, confidence=conf,
                timestamp=datetime.now(), bbox=bbox, location=self.location, person_id=pid,
                evidence_path=ev_path, worker_id=wid, worker_name=name,
                subject_type="suggested" if wid else "unknown",
                identity_source="face" if wid else "none", spoken=spoken,
                suggestion_similarity=float(score) if score is not None else None))

        self._cleanup(now)
        return new

    def _remind(self, st: dict, now: float):
        """Thiếu mũ / áo liên tục EARLY_WARNING_SECONDS -> nhắc 1 lần (mỗi lần thiếu), chưa ghi CSDL."""
        if not config.EARLY_WARNING_ENABLED or self.speaker is None:
            return
        sec = float(config.EARLY_WARNING_SECONDS)
        items = {i for i, last in (("helmet", st["last_helmet"]), ("vest", st["last_vest"]))
                 if now - last >= sec and i not in st["reminded"]}
        if items:
            st["reminded"].update(items)
            self.speaker.say(reminder_text(items))

    @staticmethod
    def _confidence(vtype: ViolationType, boxes: Dict[ViolationType, float]) -> float:
        """Confidence THẬT của box NoHelmet/NoVest nếu có; luật thời gian thuần -> ngưỡng YOLO."""
        if vtype == ViolationType.MISSING_HELMET:
            c = boxes.get(ViolationType.MISSING_HELMET, 0.0)
        elif vtype == ViolationType.MISSING_VEST:
            c = boxes.get(ViolationType.MISSING_VEST, 0.0)
        else:
            c = min(boxes.get(ViolationType.MISSING_HELMET, 0.0),
                    boxes.get(ViolationType.MISSING_VEST, 0.0))
        return float(c) if c > 0 else float(config.CONFIDENCE_THRESHOLD)

    def _cleanup(self, now: float):
        for pid in [p for p, s in self._st.items() if now - s["last_seen"] > 10.0]:
            self._st.pop(pid, None)
