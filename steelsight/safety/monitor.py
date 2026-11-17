"""
Luật an toàn THEO THỜI GIAN + định danh (khi VEST_ID_ENABLED) — thay CameraViolationState.

Mỗi người đang track (mỗi camera):
  - KHÔNG thấy mũ (box Helmet dương tính) liên tục >= HELMET_MISSING_SECONDS -> thiếu mũ.
  - KHÔNG thấy áo (box Vest hoặc số áo đọc được) liên tục >= VEST_MISSING_SECONDS -> thiếu áo.
    Chỉ cần THẤY lại 1 lần là đồng hồ đếm về 0 (thà bỏ sót hơn báo nhầm do YOLO chập chờn).

Định danh (ưu tiên từ trên xuống):
  worker   : khuôn mặt đã xác nhận (InsightFace) HOẶC số áo đã gắn với nhân viên hôm nay
             -> TTS đọc TÊN công nhân.
  vest     : đọc được số áo nhưng số đó CHƯA gắn với ai hôm nay (vd thanh tra mượn áo)
             -> "Người mặc áo số 123 đang vi phạm...".
  intruder : không mặc áo + không định danh được -> "Phát hiện người lạ xâm nhập...".
  unknown  : có áo nhưng chưa đọc được số (chờ OCR tối đa VEST_ID_WAIT_SECONDS rồi vẫn báo).

Chống spam: cùng NGƯỜI (theo mã NV / số áo, dùng chung mọi camera) + cùng LỖI chỉ ghi CSDL
và đọc TTS lại sau VIOLATION_COOLDOWN_SECONDS (mặc định 60s). Có khoá theo track để người
vừa được định danh muộn không bị báo trùng.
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


def speech_text(vtype: ViolationType, subject: str, name: Optional[str],
                vest_number: Optional[str], location: str) -> str:
    """Câu cảnh báo VI PHẠM (đã ghi CSDL) — nêu đích danh người vi phạm."""
    if vtype == ViolationType.INTRUDER:
        return f"Cảnh báo! Phát hiện người lạ xâm nhập công trường tại {location}."
    what = _WHAT.get(vtype, "vi phạm quy định an toàn")
    if subject == "worker" and name:
        return f"Cảnh báo! Công nhân {name} {what}."
    if subject == "vest" and vest_number:
        return f"Cảnh báo! Người mặc áo số {vest_number} {what}."
    return f"Cảnh báo! Có người {what} tại {location}."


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
    """Sổ cooldown dùng chung mọi camera: (khoá định danh, cờ lỗi) -> lần ghi cuối."""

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
            "helmet_seen": False, "vest_seen": False, "cond_since": None, "reminded": set()}


class SafetyMonitor:
    """Luật an toàn + sinh Violation cho MỘT camera."""

    def __init__(self, location: str, cam_index: int, cooldowns: CooldownBook, speaker=None):
        self.location = location
        self.cam = cam_index
        self.cooldowns = cooldowns
        self.speaker = speaker
        self._st: Dict[int, dict] = {}
        # pid -> {ViolationType} đang THIẾU để vẽ lên video (không có box Vest >= VEST_DISPLAY_SECONDS).
        self.display: Dict[int, set] = {}

    def reset(self):
        self._st.clear()
        self.display = {}

    def process(self, tracked: List[Tuple[BBox, int]], ppe_by_pid: Dict[int, Dict[str, float]],
                person_violations: Dict[int, Dict[ViolationType, float]],
                identities: Dict[int, dict], vest_info: Dict[int, dict],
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
            vi = vest_info.get(pid) or {}

            if bbox[3] - bbox[1] < min_px:
                # Quá xa để phán xét -> không cho đồng hồ chạy (tránh báo nhầm hàng loạt).
                st["last_helmet"] = st["last_vest"] = now
                st["cond_since"] = None
                continue
            if "helmet" in ppe:
                st["last_helmet"], st["helmet_seen"] = now, True
                st["reminded"].discard("helmet")      # đội lại -> lần thiếu sau được nhắc lại
            # Số áo đã xác nhận được NHỚ theo track -> không dùng nó làm bằng chứng đang mặc áo
            # (cởi áo ra vẫn còn số); chỉ tính box Vest thấy ở frame hiện tại.
            if "vest" in ppe or vi.get("has_vest_box"):
                st["last_vest"], st["vest_seen"] = now, True
                st["reminded"].discard("vest")
            # Có box Vest = đang mặc; không có (quá show_sec, bỏ qua 1-2 frame sót) = tô đỏ ngay.
            if now - st["last_vest"] >= show_sec:
                display.setdefault(pid, set()).add(ViolationType.MISSING_VEST)

            self._remind(st, now)

            no_helmet = now - st["last_helmet"] >= helmet_sec
            no_vest = now - st["last_vest"] >= vest_sec
            if not (no_helmet or no_vest):
                st["cond_since"] = None
                continue
            if st["cond_since"] is None:
                st["cond_since"] = now

            # ---- định danh
            face = identities.get(pid) or {}
            vest_number = vi.get("vest_number")
            if face.get("worker_id"):
                wid, name, source = face["worker_id"], face.get("name"), "face"
            elif vi.get("worker_id"):
                wid, name, source = vi["worker_id"], vi.get("name"), "vest"
            else:
                wid, name, source = None, None, "none"
            if wid:
                subject = "worker"
            elif vest_number:
                subject = "vest"
            elif no_vest:
                subject = "intruder"
            else:
                subject = "unknown"

            # Có áo nhưng OCR chưa ra số -> chờ thêm một chút để đọc được tên/số áo.
            if subject == "unknown" and now - st["cond_since"] < float(config.VEST_ID_WAIT_SECONDS):
                continue

            # ---- cooldown 60s theo người + loại lỗi
            id_key = f"w:{wid}" if wid else (f"v:{vest_number}" if vest_number else None)
            track_key = f"t:{self.cam}:{pid}"
            keys = [track_key] + ([id_key] if id_key else [])
            flags = [f for f, on in (("helmet", no_helmet), ("vest", no_vest)) if on]
            flags = [f for f in flags if not any(self.cooldowns.cooling(k, f, now) for k in keys)]
            if not flags:
                continue

            if "vest" in flags and subject == "intruder":
                vtype = ViolationType.INTRUDER
            elif len(flags) == 2:
                vtype = ViolationType.MISSING_BOTH
            elif flags[0] == "vest":
                vtype = ViolationType.MISSING_VEST
            else:
                vtype = ViolationType.MISSING_HELMET

            self.cooldowns.mark(keys, flags, now)
            conf = self._confidence(vtype, person_violations.get(pid, {}), ppe, vi)
            ev_path = None
            if evidence_saver and frame_bgr is not None:
                ev_path = evidence_saver(frame_bgr, bbox, vtype, self.location, pid)

            spoken = False
            if self.speaker is not None:
                spoken = self.speaker.say(speech_text(vtype, subject, name, vest_number,
                                                      self.location))
            # Liên kết áo dùng cho ERP: chỉ khi khớp đúng người đã định danh (trigger ERP từ
            # chối liên kết của người khác).
            link = vi.get("link")
            if link and wid and str(link.get("worker_id")) != str(wid):
                link = None
            new.append(Violation(
                id=str(uuid.uuid4()), violation_type=vtype, confidence=conf,
                timestamp=datetime.now(), bbox=bbox, location=self.location, person_id=pid,
                evidence_path=ev_path, worker_id=wid, worker_name=name, vest_number=vest_number,
                subject_type=subject, identity_source=source, spoken=spoken, link=link))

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
    def _confidence(vtype: ViolationType, boxes: Dict[ViolationType, float],
                    ppe: Dict[str, float], vi: dict) -> float:
        """Confidence THẬT của box NoHelmet/NoVest nếu có; luật thời gian thuần -> ngưỡng YOLO."""
        if vtype == ViolationType.MISSING_HELMET:
            c = boxes.get(ViolationType.MISSING_HELMET, 0.0)
        elif vtype in (ViolationType.MISSING_VEST, ViolationType.INTRUDER):
            c = boxes.get(ViolationType.MISSING_VEST, 0.0)
        else:
            c = min(boxes.get(ViolationType.MISSING_HELMET, 0.0),
                    boxes.get(ViolationType.MISSING_VEST, 0.0))
        return float(c) if c > 0 else float(config.CONFIDENCE_THRESHOLD)

    def _cleanup(self, now: float):
        for pid in [p for p, s in self._st.items() if now - s["last_seen"] > 10.0]:
            self._st.pop(pid, None)
