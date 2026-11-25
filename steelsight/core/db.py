"""
CSDL CỤC BỘ (SQLite, data/violations.db) qua SQLAlchemy 2.x.

Nguồn sự thật là CSDL Supabase của ERP. Bản cục bộ giữ:
  violations   : lịch sử vi phạm cho dashboard (giữ nguyên cột của bản trước).
  gate_events  : nhật ký qua cổng (vào / ra) cho tab Chấm công.
  active_links : liên kết áo <-> công nhân ĐANG hoạt động (sống qua lần khởi động lại).
  outbox       : sự kiện chờ đẩy lên ERP, theo thứ tự, mỗi sự kiện một event_id UUID.
  face_cache   : bản sao embedding khuôn mặt READY của ERP lần đồng bộ thành công gần nhất -> mở app
                 khi mất mạng vẫn nhận diện được. Chỉ vector (không lưu ảnh); ghi đè trọn mỗi lần
                 đồng bộ, nên công nhân bị xoá trên ERP cũng biến khỏi bản sao ở lần kế tiếp.

App KHÔNG BAO GIỜ tạo/sửa bảng của ERP — chỉ bảng cục bộ ở đây.
"""
import threading
from datetime import datetime
from typing import Optional

from sqlalchemy import (Column, DateTime, Float, Integer, LargeBinary, MetaData, String, Table, Text,
                        Unicode, create_engine, event, inspect, text)
from sqlalchemy.engine import Engine
from sqlalchemy.types import TypeDecorator

from steelsight.core import config


class IsoDateTime(TypeDecorator):
    """Thời gian lưu dạng chuỗi ISO-8601 (khớp dữ liệu cũ; so sánh theo chuỗi vẫn đúng)."""
    impl = String(40)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return value.isoformat()

    def process_result_value(self, value, dialect):
        if value is None or isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value))
        except ValueError:
            return None


metadata = MetaData()

violations = Table(
    "violations", metadata,
    Column("id", String(36), primary_key=True),
    Column("ts", IsoDateTime, index=True),
    Column("type", String(32)),
    Column("severity", String(16)),
    Column("confidence", Float),
    Column("location", Unicode(120)),
    Column("person_id", Integer),
    Column("evidence_path", Unicode(500)),
    Column("worker_id", String(40), index=True),
    Column("worker_name", Unicode(120)),
    Column("vest_number", String(10), index=True),
    Column("subject_type", String(16)),             # worker | vest | intruder | unknown
    Column("identity_source", String(16)),          # face | vest | none
    Column("camera_code", String(100)),             # mã camera ERP (camera.camera_code)
)

gate_events = Table(
    "gate_events", metadata,
    Column("event_id", String(36), primary_key=True),
    Column("ts", IsoDateTime, index=True),
    Column("direction", String(8)),                 # in | out
    Column("user_id", Integer, index=True),         # app_user.id của ERP
    Column("employee_code", Unicode(80)),
    Column("vest_code", Unicode(40)),
    Column("camera", Unicode(120)),
    Column("face_score", Float),                    # 0..1
    Column("snapshot_path", Unicode(500)),
    Column("note", Unicode(200)),
)

active_links = Table(
    "active_links", metadata,
    Column("vest_code", Unicode(40), primary_key=True),
    Column("user_id", Integer, nullable=False, unique=True),
    Column("employee_code", Unicode(80)),
    Column("link_id", Integer),                     # ppe_linking.id khi đã biết (nạp từ ERP)
    Column("link_event_id", String(36)),            # ppe_linking.event_id do app tạo
    Column("linked_at", IsoDateTime),
)

outbox = Table(
    "outbox", metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("event_id", String(36), nullable=False, unique=True),
    Column("lane", String(16), nullable=False, index=True),   # db (api / tg: bản cũ, xoá khi khởi động)
    Column("kind", String(32), nullable=False),
    Column("payload", Text, nullable=False),        # JSON
    Column("created_at", IsoDateTime, nullable=False),
    Column("status", String(12), nullable=False, index=True),  # pending | done | failed
    Column("attempts", Integer, nullable=False, default=0),
    Column("next_try", Float, nullable=False, default=0.0),
    Column("last_error", Unicode(1000)),
    Column("done_at", IsoDateTime),
)

face_cache = Table(
    "face_cache", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, nullable=False, index=True),   # nhiều dòng / người (góc FRONT/LEFT/RIGHT)
    Column("employee_code", Unicode(80)),
    Column("full_name", Unicode(200)),
    Column("model_name", String(40), nullable=False),         # vector khác model không so được
    Column("vector", LargeBinary, nullable=False),            # 512 float32 = 2 KB
    Column("cached_at", Float, nullable=False),               # time.time() lần đồng bộ
)

_engine: Optional[Engine] = None
_lock = threading.Lock()


def make_engine(path: str) -> Engine:
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 15})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")      # chịu lỗi tốt khi crash
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    migrate(eng)
    return eng


def migrate(eng: Engine):
    """create_all + THÊM CỘT còn thiếu cho bảng có sẵn (vd violations.db của bản cũ)."""
    metadata.create_all(eng)
    insp = inspect(eng)
    for table in metadata.sorted_tables:
        have = {c["name"].lower() for c in insp.get_columns(table.name)}
        missing = [col for col in table.columns if col.name.lower() not in have]
        if not missing:
            continue
        with eng.begin() as c:
            for col in missing:
                ddl_type = col.type.compile(dialect=eng.dialect)
                c.execute(text(f"ALTER TABLE {table.name} ADD {col.name} {ddl_type}"))
                print(f"[DB] migration: {table.name}.{col.name} {ddl_type}")


def get_engine() -> Engine:
    """Engine dùng chung cho cả process (tạo lần đầu gọi)."""
    global _engine
    if _engine is not None:
        return _engine
    with _lock:
        if _engine is None:
            _engine = make_engine(config.DB_PATH)
            print(f"[DB] SQLite: {config.DB_PATH}")
        return _engine


def status() -> dict:
    return {"backend": "sqlite", "error": "", "database": config.DB_PATH}


def dispose():
    global _engine
    with _lock:
        if _engine is not None:
            try:
                _engine.dispose()
            except Exception:
                pass
            _engine = None
