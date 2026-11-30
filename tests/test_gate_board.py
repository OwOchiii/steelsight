import pytest

from steelsight.core import config
from steelsight.gate import board as boardmod
from steelsight.gate.board import GateBoard


class PrivilegeError(Exception):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._result = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.sql.append(sql)
        if sql == boardmod.SQL_DAY:
            self._result = [("2026-11-12",)]
        elif sql == boardmod.SQL_TODAY:
            if not self.conn.names_allowed:
                raise PrivilegeError("permission denied for column full_name")
            self._result = self.conn.rows
        else:
            self._result = [(r[0], r[1], None) + r[3:] for r in self.conn.rows]

    def fetchone(self):
        return self._result[0]

    def fetchall(self):
        return self._result


class FakeConn:
    def __init__(self, rows, names_allowed=True):
        self.rows = rows
        self.names_allowed = names_allowed
        self.sql = []
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True


ROWS = [
    (1, 7, "Nguyễn Văn A", "W-007", "07:01:02", "11:30:00", False, 1763010600.0),
    (2, 9, "Trần Thị B", "W-009", "07:15:40", None, False, 1762993540.0),
]


@pytest.fixture
def db_cfg(cfg):
    cfg(ERP_DB_URL="", DETECTION_DB_HOST="pooler", DETECTION_DB_USER="steelsight_detection.ref",
        DETECTION_DB_PASSWORD="p@ss:w/rd", GATE_BOARD_REFRESH_SECONDS=2.0)


def make(conn, now=None):
    t = {"now": 1000.0 if now is None else now}
    seen = []

    def connect(params):
        seen.append(params)
        return conn

    b = GateBoard(connect=connect, clock=lambda: t["now"])
    return b, t, seen


def test_detection_login_from_env_becomes_psycopg_params(db_cfg):
    assert config.erp_db_params() == {
        "conninfo": "postgresql://pooler:5432/postgres?sslmode=require",
        "user": "steelsight_detection.ref", "password": "p@ss:w/rd"}


def test_erp_owner_login_is_never_used(cfg, monkeypatch):
    """ADR-004: DB_URL / DB_USERNAME / DB_PASSWORD are the ERP owner's login; ignore them."""
    monkeypatch.setenv("DB_URL", "jdbc:postgresql://pooler:5432/postgres?sslmode=require")
    monkeypatch.setenv("DB_USERNAME", "postgres.ref")
    monkeypatch.setenv("DB_PASSWORD", "owner")
    cfg(ERP_DB_URL="", DETECTION_DB_HOST="", DETECTION_DB_USER="", DETECTION_DB_PASSWORD="")
    monkeypatch.setattr(config, "_read_env_file", lambda path: {})
    config.load_secrets()
    assert config.erp_db_params() is None


def test_steelsight_db_url_wins(db_cfg, cfg):
    cfg(ERP_DB_URL="postgresql://steelsight_detection.ref:x@pooler:5432/postgres")
    assert config.erp_db_params() == {
        "conninfo": "postgresql://steelsight_detection.ref:x@pooler:5432/postgres"}


def test_not_configured(cfg):
    cfg(ERP_DB_URL="", DETECTION_DB_HOST="", DETECTION_DB_USER="")
    out = GateBoard(connect=lambda p: pytest.fail("must not connect")).today()
    assert out["ok"] is False and "DETECTION_DB_HOST" in out["error"]


def test_rows_numbered_with_names(db_cfg):
    b, _, seen = make(FakeConn(ROWS))
    out = b.today()
    assert out["ok"] and out["day"] == "2026-11-12" and out["names"]
    assert [(r["no"], r["name"], r["time_in"], r["time_out"]) for r in out["rows"]] == [
        (1, "Nguyễn Văn A", "07:01:02", "11:30:00"), (2, "Trần Thị B", "07:15:40", None)]
    # CR-01: no vest number on the gate screen and no ppe_vest / ppe_linking query.
    assert [r["last_at"] for r in out["rows"]] == [1763010600.0, 1762993540.0]
    assert all("vest_code" not in r for r in out["rows"])
    from steelsight.gate import board
    assert "ppe_" not in board.SQL_TODAY
    assert seen[0]["user"] == "steelsight_detection.ref"


def test_cached_between_polls(db_cfg):
    conn = FakeConn(ROWS)
    b, t, _ = make(conn)
    b.today()
    n = len(conn.sql)
    t["now"] += 1.0
    b.today()
    assert len(conn.sql) == n
    t["now"] += 2.0
    b.today()
    assert len(conn.sql) > n


def test_falls_back_to_employee_code_without_name_grant(db_cfg, monkeypatch):
    monkeypatch.setattr(boardmod, "_is_privilege_error", lambda e: isinstance(e, PrivilegeError))
    b, _, _ = make(FakeConn(ROWS, names_allowed=False))
    out = b.today()
    assert out["ok"] and out["names"] is False
    assert [r["name"] for r in out["rows"]] == ["W-007", "W-009"]
    assert out["error"]


def test_connection_error_reported_and_dropped(db_cfg):
    def boom(params):
        raise OSError("timeout")

    out = GateBoard(connect=boom).today()
    assert out["ok"] is False and "timeout" in out["error"]


def test_erp_sync_uses_the_detection_login_from_env(db_cfg, cfg, monkeypatch):
    import sys
    import types
    from steelsight.erp.sync import ErpSync

    calls = []
    fake = types.SimpleNamespace(connect=lambda conninfo, **kw: calls.append((conninfo, kw))
                                 or types.SimpleNamespace(closed=False))
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    cfg(ERP_SYNC_ENABLED=True)
    assert config.erp_configured()
    sync = ErpSync(outbox=None, reference=None)
    sync._connect()
    conninfo, kw = calls[0]
    assert conninfo == "postgresql://pooler:5432/postgres?sslmode=require"
    assert kw["user"] == "steelsight_detection.ref" and kw["password"] == "p@ss:w/rd"


def test_photos_matched_by_worker_direction_and_time():
    rows = [{"user_id": 7, "time_in": "07:01:02", "time_out": "11:30:00"},
            {"user_id": 9, "time_in": "07:15:40", "time_out": None}]
    events = [{"user_id": 7, "direction": "in", "ts": "2026-11-12T07:01:02.123", "snapshot_path": "a.jpg"},
              {"user_id": 7, "direction": "out", "ts": "2026-11-12T11:30:00.500", "snapshot_path": "b.jpg"},
              {"user_id": 9, "direction": "in", "ts": "2026-11-12T07:15:41.000", "snapshot_path": "c.jpg"}]
    out = boardmod.attach_photos(rows, events, lambda p: p and "/attendance-img/" + p)
    assert (out[0]["photo_in"], out[0]["photo_out"]) == ("/attendance-img/a.jpg", "/attendance-img/b.jpg")
    assert out[1]["photo_in"] is None and out[1]["photo_out"] is None   # 1 s off: not this visit
    assert "photo_in" not in rows[0]                                      # cached rows untouched


def test_while_supabase_hangs_other_requests_get_an_answer_at_once(db_cfg):
    """Lost network: one request waits on Supabase; the others must not queue behind it and hold the
    server's thread pool (that froze the camera tiles on the dashboard)."""
    import threading
    import time

    started, release = threading.Event(), threading.Event()

    def hang(params):
        started.set()
        release.wait(5)
        raise OSError("timeout")

    b = GateBoard(connect=hang)
    first = threading.Thread(target=b.today)
    first.start()
    assert started.wait(2)
    t0 = time.monotonic()
    out = b.today()                                     # while the first is still stuck
    assert time.monotonic() - t0 < 0.5
    assert out["ok"] is False and "Đang kết nối" in out["error"]
    release.set()
    first.join(2)
    assert "timeout" in b.today()["error"]              # the failure is then what everyone sees


def test_connections_notice_a_dead_link(db_cfg, monkeypatch):
    import sys
    import types
    calls = []
    monkeypatch.setitem(sys.modules, "psycopg",
                        types.SimpleNamespace(connect=lambda conninfo, **kw: calls.append(kw)))
    boardmod._default_connect({"conninfo": "postgresql://x/postgres"})
    assert calls[0]["keepalives"] == 1 and calls[0]["keepalives_idle"] == 10


def test_the_dashboard_still_image_does_not_use_the_thread_pool():
    import inspect
    from steelsight.web.routes.live import stream_still
    assert inspect.iscoroutinefunction(stream_still)
