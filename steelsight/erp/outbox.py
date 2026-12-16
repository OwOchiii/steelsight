"""
Outbox — hàng đợi sự kiện bền vững (SQLite) chờ đẩy lên ERP.

Mỗi sự kiện có một event_id UUID tạo MỘT LẦN lúc ghi vào outbox; phía ERP chèn với
ON CONFLICT (event_id) DO NOTHING nên gửi lặp sau khi mất mạng không tạo bản ghi trùng.

Sự kiện được xử lý TUẦN TỰ trong làn "db": ghi CSDL Supabase (vi phạm, vào cổng, ra cổng).
Thứ tự quan trọng: "ra" của một công nhân phải đi sau "vào" của chính họ (SRS BR-74).
Làn cũ "api" (cảnh báo dồn dập, bỏ theo CR-02) và "tg" (Telegram, đã bỏ) không còn dùng;
sự kiện còn sót của chúng được xoá khi đồng bộ khởi động (discard_retired_lanes).

Lỗi TẠM THỜI (mất mạng, timeout) -> giữ sự kiện ở đầu làn, thử lại với backoff.
Lỗi VĨNH VIỄN (dữ liệu bị ERP từ chối) -> đánh dấu failed, chuyển sang sự kiện kế tiếp.
"""
import json
import threading
import time
import uuid
from datetime import datetime
from typing import List, Optional

from sqlalchemy import and_, func, insert, select, update

from steelsight.core import db

_T = db.outbox
LANES = ("db",)
RETIRED_LANES = ("api", "tg")


class Outbox:
    """Hàng đợi trong SQLite: mất mạng hay tắt app thì sự kiện vẫn còn."""
    def __init__(self, engine=None):
        self._engine = engine or db.get_engine()
        self._lock = threading.Lock()
        self._wake = threading.Event()  # chuông gọi thread erp-sync dậy khi có việc mới

    # ------------------------------------------------------------------ ghi
    def put(self, kind: str, payload: dict, lane: str = "db",
            event_id: Optional[str] = None) -> str:
        """Xếp một sự kiện chờ gửi ERP, trả event_id.

        kind     : "violation" | "gate_in" | "gate_out"
        payload  : dict dữ liệu, lưu dạng JSON
        lane     : luôn là "db"
        event_id : UUID chống ghi trùng; None = tự tạo
        """
        if lane not in LANES:
            raise ValueError(f"lane không hợp lệ: {lane}")
        event_id = event_id or str(uuid.uuid4())
        with self._engine.begin() as c:
            c.execute(insert(_T).values(
                event_id=event_id, lane=lane, kind=kind,
                payload=json.dumps(payload, ensure_ascii=False, default=_json_default),
                created_at=datetime.now(), status="pending", attempts=0, next_try=0.0))
        self._wake.set()
        return event_id

    # ------------------------------------------------------------------ đọc / cập nhật
    def head(self, lane: str, now: Optional[float] = None) -> Optional[dict]:
        """Sự kiện pending CŨ NHẤT của làn nếu đã tới giờ thử; None nếu rỗng / đang chờ backoff.

        Trả {"seq", "event_id", "kind", "payload", "attempts"}; seq = số thứ tự trong hàng đợi.
        """
        now = time.time() if now is None else now
        with self._engine.connect() as c:
            row = c.execute(select(_T.c.seq, _T.c.event_id, _T.c.kind, _T.c.payload,
                                   _T.c.attempts, _T.c.next_try)
                            .where(_T.c.lane == lane, _T.c.status == "pending")
                            .order_by(_T.c.seq).limit(1)).first()
        if row is None or row.next_try > now:
            return None
        return {"seq": row.seq, "event_id": row.event_id, "kind": row.kind,
                "payload": json.loads(row.payload), "attempts": row.attempts}

    def mark_done(self, seq: int):
        """Đã gửi xong sự kiện seq."""
        with self._engine.begin() as c:
            c.execute(update(_T).where(_T.c.seq == seq)
                      .values(status="done", done_at=datetime.now(), last_error=None))

    def mark_retry(self, seq: int, error: str, delay: float):
        """Lỗi tạm thời (mất mạng): giữ lại, thử lại sau delay giây."""
        with self._engine.begin() as c:
            c.execute(update(_T).where(_T.c.seq == seq)
                      .values(attempts=_T.c.attempts + 1, next_try=time.time() + delay,
                              last_error=str(error)[:1000]))

    def mark_failed(self, seq: int, error: str):
        """ERP từ chối dữ liệu: bỏ qua, không tự thử lại."""
        with self._engine.begin() as c:
            c.execute(update(_T).where(_T.c.seq == seq)
                      .values(status="failed", attempts=_T.c.attempts + 1,
                              last_error=str(error)[:1000], done_at=datetime.now()))

    def requeue_failed(self) -> int:
        """Đưa các sự kiện failed về pending (sau khi sửa cấu hình ERP / dữ liệu tham chiếu)."""
        with self._engine.begin() as c:
            return c.execute(update(_T).where(_T.c.status == "failed")
                             .values(status="pending", next_try=0.0, done_at=None)).rowcount or 0

    def clear(self, status: str, kind: Optional[str] = None) -> int:
        """
        Xoá hẳn sự kiện khỏi hàng đợi (không gửi nữa). Chỉ hàng đợi ERP — lịch sử vi phạm cục bộ
        cho dashboard vẫn còn. status: "failed" | "pending"; kind: vd "violation" (None = mọi loại).
        """
        if status not in ("failed", "pending"):
            raise ValueError(f"status không hợp lệ: {status}")
        from sqlalchemy import delete
        cond = [_T.c.status == status]
        if kind:
            cond.append(_T.c.kind == kind)
        with self._engine.begin() as c:
            return c.execute(delete(_T).where(and_(*cond))).rowcount or 0

    def discard_retired_lanes(self) -> int:
        """Xoá sự kiện chưa gửi của làn đã bỏ (cảnh báo dồn dập, Telegram) từ bản app cũ."""
        from sqlalchemy import delete
        with self._engine.begin() as c:
            return c.execute(delete(_T).where(and_(_T.c.lane.in_(RETIRED_LANES),
                                                   _T.c.status != "done"))).rowcount or 0

    def purge_done(self, older_than_days: int = 7) -> int:
        from datetime import timedelta
        cutoff = datetime.now() - timedelta(days=older_than_days)
        from sqlalchemy import delete
        with self._engine.begin() as c:
            return c.execute(delete(_T).where(and_(_T.c.status == "done",
                                                   _T.c.done_at < cutoff))).rowcount or 0

    def counts(self) -> dict:
        with self._engine.connect() as c:
            rows = c.execute(select(_T.c.status, func.count()).group_by(_T.c.status)).all()
        out = {"pending": 0, "done": 0, "failed": 0}
        out.update({s: int(n) for s, n in rows})
        return out

    def pending(self, lane: str) -> int:
        with self._engine.connect() as c:
            return int(c.execute(select(func.count()).select_from(_T)
                                 .where(_T.c.lane == lane, _T.c.status == "pending")).scalar() or 0)

    def failures(self, limit: int = 20) -> List[dict]:
        with self._engine.connect() as c:
            rows = c.execute(select(_T.c.event_id, _T.c.kind, _T.c.created_at, _T.c.last_error)
                             .where(_T.c.status == "failed").order_by(_T.c.seq.desc())
                             .limit(limit)).all()
        return [{"event_id": e, "kind": k, "created_at": t.isoformat() if t else None,
                 "error": err} for e, k, t, err in rows]

    # ------------------------------------------------------------------ đánh thức thread
    def wait(self, timeout: float) -> bool:
        hit = self._wake.wait(timeout)
        self._wake.clear()
        return hit

    def wake(self):
        self._wake.set()


class SyncGate:
    """Bọc Outbox: chỉ ghi khi ERP_SYNC_ENABLED đang bật (tắt -> không tích sự kiện cũ)."""

    def __init__(self, outbox: Outbox):
        self.outbox = outbox

    def put(self, kind: str, payload: dict, lane: str = "db",
            event_id: Optional[str] = None) -> Optional[str]:
        from steelsight.core import config
        if not config.ERP_SYNC_ENABLED:
            return None
        return self.outbox.put(kind, payload, lane=lane, event_id=event_id)


def _json_default(o):
    if isinstance(o, datetime):
        return o.isoformat()
    raise TypeError(f"không tuần tự hoá được {type(o).__name__}")
