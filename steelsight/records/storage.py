"""
Lưu trữ vi phạm CỤC BỘ: SQLite qua SQLAlchemy (steelsight/core/db.py) + ảnh bằng chứng ra đĩa
(CSDL chỉ lưu ĐƯỜNG DẪN ảnh). Bản ghi lên ERP đi qua outbox (steelsight/erp/outbox.py).
Thread-safe: engine SQLAlchemy có connection pool; mỗi thao tác mở/đóng transaction riêng.
API công khai giữ nguyên như bản SQLite cũ (report, maintenance, server dùng).
"""
import os
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

import cv2
import numpy as np
from sqlalchemy import delete, func, insert, select, update

from steelsight.core import config as settings
from steelsight.core import db
from steelsight.core.domain import Violation, ViolationType

_T = db.violations
_KEYS = ["id", "ts", "type", "severity", "confidence", "location", "person_id", "evidence_path",
         "worker_id", "worker_name", "vest_number", "subject_type", "identity_source", "camera_code"]
_COLS = [_T.c[k] for k in _KEYS]


def _day_range(day: str) -> Tuple[datetime, datetime]:
    start = datetime.strptime(day, "%Y-%m-%d")
    return start, start + timedelta(days=1)


def _row_dict(row) -> dict:
    d = dict(zip(_KEYS, row))
    ts = d.get("ts")
    d["ts"] = ts.isoformat() if isinstance(ts, datetime) else ts
    return d


class Storage:
    def __init__(self):
        os.makedirs(settings.DATA_DIR, exist_ok=True)
        os.makedirs(settings.EVIDENCE_DIR, exist_ok=True)
        self._engine = db.get_engine()

    @staticmethod
    def _log(op: str, e: Exception):
        print(f"[Storage] {op} lỗi: {e}")

    # ------------------------------------------------------------------
    def save_evidence(self, frame_bgr: np.ndarray, bbox: Tuple[int, int, int, int],
                      vtype: ViolationType, location: str, person_id: int) -> Optional[str]:
        """Cắt vùng người vi phạm (mở rộng nhẹ) và lưu ảnh JPG. Trả về đường dẫn."""
        if not settings.SAVE_EVIDENCE or frame_bgr is None:
            return None
        try:
            h, w = frame_bgr.shape[:2]
            x1, y1, x2, y2 = bbox
            pad_x = int((x2 - x1) * 0.15)
            pad_y = int((y2 - y1) * 0.15)
            x1 = max(0, x1 - pad_x); y1 = max(0, y1 - pad_y)
            x2 = min(w, x2 + pad_x); y2 = min(h, y2 + pad_y)
            if x2 <= x1 or y2 <= y1:
                crop = frame_bgr
            else:
                crop = frame_bgr[y1:y2, x1:x2]
            # Sắp xếp bằng chứng theo NĂM -> NGÀY: evidence/<YYYY>/<YYYY-MM-DD>/<ảnh>.jpg
            # Mỗi thư mục ngày gom toàn bộ ảnh vi phạm trong ngày; các ngày gom trong thư mục năm.
            now = datetime.now()
            year = now.strftime("%Y")
            day = now.strftime("%Y-%m-%d")
            folder = os.path.join(settings.EVIDENCE_DIR, year, day)
            os.makedirs(folder, exist_ok=True)
            safe_loc = "".join(c for c in str(location) if c.isalnum() or c in ("-", "_"))[:20] or "cam"
            ts = now.strftime("%H%M%S_%f")[:-3]
            fname = f"{safe_loc}_id{person_id}_{vtype.value}_{ts}.jpg"
            path = os.path.join(folder, fname)
            cv2.imwrite(path, crop)
            return path
        except Exception:
            return None

    def insert(self, v: Violation):
        try:
            with self._engine.begin() as c:
                c.execute(insert(_T).values(
                    id=v.id, ts=v.timestamp, type=v.violation_type.value,
                    severity=v.severity.value, confidence=float(v.confidence),
                    location=v.location, person_id=v.person_id, evidence_path=v.evidence_path,
                    worker_id=v.worker_id, worker_name=v.worker_name, vest_number=v.vest_number,
                    subject_type=v.subject_type, identity_source=v.identity_source,
                    camera_code=v.camera_code))
        except Exception as e:
            self._log("insert", e)

    def recent(self, limit: int = 100) -> List[dict]:
        try:
            with self._engine.connect() as c:
                rows = c.execute(select(*_COLS).order_by(_T.c.ts.desc()).limit(int(limit))).all()
        except Exception as e:
            self._log("recent", e)
            return []
        return [_row_dict(r) for r in rows]

    def for_day(self, day: str) -> List[dict]:
        """Toàn bộ vi phạm của một NGÀY (YYYY-MM-DD), cũ -> mới, để xuất báo cáo."""
        try:
            start, end = _day_range(day)
            with self._engine.connect() as c:
                rows = c.execute(select(*_COLS).where(_T.c.ts >= start, _T.c.ts < end)
                                 .order_by(_T.c.ts.asc())).all()
        except Exception as e:
            self._log("for_day", e)
            return []
        return [_row_dict(r) for r in rows]

    def counts_for_day(self, day: str) -> dict:
        try:
            start, end = _day_range(day)
            with self._engine.connect() as c:
                rows = c.execute(select(_T.c.type, func.count())
                                 .where(_T.c.ts >= start, _T.c.ts < end)
                                 .group_by(_T.c.type)).all()
        except Exception as e:
            self._log("counts_for_day", e)
            return {}
        return {t: int(n) for t, n in rows}

    def delete_before(self, cutoff_day: str) -> int:
        """Xoá bản ghi vi phạm có ngày < cutoff_day (YYYY-MM-DD). Trả về số dòng đã xoá."""
        try:
            cutoff = datetime.strptime(cutoff_day, "%Y-%m-%d")
            with self._engine.begin() as c:
                return c.execute(delete(_T).where(_T.c.ts < cutoff)).rowcount or 0
        except Exception as e:
            self._log("delete_before", e)
            return 0

    def counts_today(self) -> dict:
        return self.counts_for_day(datetime.now().strftime("%Y-%m-%d"))

    def clear_all(self):
        try:
            with self._engine.begin() as c:
                c.execute(delete(_T))
        except Exception as e:
            self._log("clear_all", e)

    # ------------------------------------------------------------------ nhật ký cổng
    def log_gate(self, ev: dict):
        with self._engine.begin() as c:
            c.execute(insert(db.gate_events).values(
                event_id=ev["event_id"], ts=ev["ts"], direction=ev["direction"],
                user_id=ev["user_id"], employee_code=ev.get("employee_code"),
                vest_code=ev.get("vest_code"), camera=ev.get("camera"),
                face_score=ev.get("face_score"), snapshot_path=ev.get("snapshot_path"),
                note=ev.get("note")))

    def set_last_entry_vest(self, user_id: int, vest_code: Optional[str]) -> bool:
        """Sửa tay số áo: ghi vào lượt VÀO gần nhất hôm nay của người này (tab Chấm công hiện số đúng)."""
        g = db.gate_events
        start, end = _day_range(datetime.now().strftime("%Y-%m-%d"))
        with self._engine.begin() as c:
            eid = c.execute(select(g.c.event_id).where(
                g.c.user_id == int(user_id), g.c.direction == "in", g.c.ts >= start, g.c.ts < end)
                .order_by(g.c.ts.desc()).limit(1)).scalar()
            if eid is None:
                return False
            c.execute(update(g).where(g.c.event_id == eid).values(vest_code=vest_code))
        return True

    def last_gate_event(self, user_id: int, day: Optional[str] = None) -> Optional[dict]:
        """Lượt qua cổng / quét mặt CUỐI CÙNG trong ngày (mặc định hôm nay) của 1 người."""
        g = db.gate_events
        start, end = _day_range(day or datetime.now().strftime("%Y-%m-%d"))
        with self._engine.connect() as c:
            r = c.execute(select(g.c.direction, g.c.ts)
                          .where(g.c.user_id == int(user_id), g.c.ts >= start, g.c.ts < end)
                          .order_by(g.c.ts.desc()).limit(1)).first()
        return {"direction": r[0], "ts": r[1]} if r else None

    def on_site_now(self) -> int:
        """Số người có lượt CUỐI hôm nay là "vào" (đang trong công trường theo nhật ký cổng)."""
        g = db.gate_events
        start, end = _day_range(datetime.now().strftime("%Y-%m-%d"))
        with self._engine.connect() as c:
            rows = c.execute(select(g.c.user_id, g.c.direction)
                             .where(g.c.ts >= start, g.c.ts < end).order_by(g.c.ts)).all()
        last = {}
        for uid, direction in rows:
            last[uid] = direction
        return sum(1 for d in last.values() if d == "in")

    def gate_for_day(self, day: str) -> List[dict]:
        g = db.gate_events
        try:
            start, end = _day_range(day)
            with self._engine.connect() as c:
                rows = c.execute(select(g).where(g.c.ts >= start, g.c.ts < end)
                                 .order_by(g.c.ts.asc())).mappings().all()
        except Exception as e:
            self._log("gate_for_day", e)
            return []
        out = []
        for r in rows:
            d = dict(r)
            d["ts"] = d["ts"].isoformat() if isinstance(d["ts"], datetime) else d["ts"]
            out.append(d)
        return out

    def close(self):
        """Engine dùng chung — server gọi db.dispose() khi tắt hẳn."""
        pass
