"""ErpSync handlers against a scripted fake connection (no database needed)."""
import psycopg
import pytest

from steelsight.erp import sync
from steelsight.erp.outbox import Outbox
from steelsight.erp.sync import ErpReference, ErpSync, PermanentError


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rowcount = 0
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.log.append((sql, params))
        result = self.conn.script(sql, params)
        if isinstance(result, Exception):
            raise result
        self._row, self.rowcount = result if isinstance(result, tuple) else (result, 1)

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._row or []


class FakeConn:
    def __init__(self, script):
        self.script = script
        self.log = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def transaction(self):                     # psycopg: SAVEPOINT trong giao dịch đang mở
        import contextlib
        return contextlib.nullcontext()


def kinds(conn):
    names = {v: k for k, v in vars(sync).items() if k.startswith("SQL_") and isinstance(v, str)}
    names.update({v: f"SQL_EXISTS[{k}]" for k, v in sync.SQL_EXISTS.items()})
    return [names.get(sql, sql) for sql, _ in conn.log]


@pytest.fixture
def erp(engine, cfg):
    cfg(SITE_TIME_ZONE="Asia/Ho_Chi_Minh", SUPABASE_URL="", SUPABASE_SERVICE_KEY="")
    return ErpSync(Outbox(engine), ErpReference())


def test_violation_insert_and_retry_is_a_no_op(erp):
    seen = {"exists": False}

    def script(sql, params):
        if sql == sync.SQL_EXISTS["violation"]:
            return ((1,) if seen["exists"] else None, 1)
        if sql == sync.SQL_VIOLATION:
            seen["exists"] = True
            return (None, 1)
    conn = FakeConn(script)
    item = {"kind": "violation", "event_id": "e1",
            "payload": {"camera_code": "CAM-B2", "violation_type": "NO_HARD_HAT",
                        "detected_at": "2026-11-06T09:30:00+07:00", "confidence": 61.0,
                        "snapshot_path": "violations/x.jpg", "link_event_id": "l1"}}
    erp.apply(conn, item)
    assert kinds(conn) == ["SQL_EXISTS[violation]", "SQL_VIOLATION"]
    _, params = conn.log[1]
    assert params["event_id"] == "e1" and params["link_event_id"] == "l1"
    conn.log.clear()
    erp.apply(conn, item)                        # retry after a lost confirmation
    assert kinds(conn) == ["SQL_EXISTS[violation]"]


def test_unknown_camera_is_a_permanent_error(erp):
    def script(sql, params):
        if sql == sync.SQL_VIOLATION:
            return (None, 0)                     # SELECT ... FROM camera found nothing
        return (None, 1)
    with pytest.raises(PermanentError, match="CAM-ZZ"):
        erp.apply(FakeConn(script), {"kind": "violation", "event_id": "e2",
                                     "payload": {"camera_code": "CAM-ZZ"}})


def test_gate_in_closes_old_visit_moves_the_link_then_checks_in(erp):
    def script(sql, params):
        if sql == sync.SQL_VEST_ID:
            return ((42,), 1)
        if sql == sync.SQL_LINK_BY_EVENT:
            return ((501,), 1)
        return (None, 1)
    conn = FakeConn(script)
    erp.apply(conn, {"kind": "gate_in", "event_id": "c1", "payload": {
        "user_id": 7, "at": "2026-11-06T07:55:00+07:00", "vest_code": "12",
        "link_event_id": "l1", "camera_code": "CAM-GATE", "face_similarity": 62.0}})
    assert kinds(conn) == ["SQL_EXISTS[check_in]", "SQL_CLOSE_STALE", "SQL_CLOSE_OPEN_VISIT",
                           "SQL_VEST_ID", "SQL_END_LINKS", "SQL_INSERT_LINK",
                           "SQL_LINK_BY_EVENT", "SQL_INSERT_CHECK_IN"]
    assert conn.log[1][1] == ("Asia/Ho_Chi_Minh",)
    assert conn.log[3][1] == ("12",)
    check_in = conn.log[-1][1]
    assert check_in["link_id"] == 501 and check_in["user_id"] == 7 and check_in["event_id"] == "c1"
    assert conn.commits == 1


def test_gate_in_with_unknown_vest_checks_in_without_a_link(erp):
    conn = FakeConn(lambda sql, params: (None, 1))
    erp.apply(conn, {"kind": "gate_in", "event_id": "c2", "payload": {
        "user_id": 7, "at": "2026-11-06T07:55:00+07:00", "vest_code": "99",
        "link_event_id": "l2", "camera_code": "CAM-GATE", "face_similarity": 50.0}})
    assert "SQL_INSERT_LINK" not in kinds(conn)
    assert "SQL_END_LINKS" in kinds(conn)          # the worker's old link still ends
    assert conn.log[-1][1]["link_id"] is None


def test_gate_out_checks_out_and_unlinks(erp):
    conn = FakeConn(lambda sql, params: (None, 1))
    erp.apply(conn, {"kind": "gate_out", "event_id": "o1",
                     "payload": {"user_id": 7, "at": "2026-11-06T11:30:00+07:00"}})
    assert kinds(conn) == ["SQL_CHECK_OUT", "SQL_UNLINK"]


def test_drain_marks_rejected_rows_failed_and_keeps_going(erp):
    erp.outbox.put("gate_out", {"user_id": 7, "at": "2026-11-06T11:30:00+07:00"})
    erp.outbox.put("gate_out", {"user_id": 9, "at": "2026-11-06T11:31:00+07:00"})

    def script(sql, params):
        if sql == sync.SQL_CHECK_OUT and params["user_id"] == 7:
            return psycopg.errors.CheckViolation("check_out_at > check_in_at")
        return (None, 1)
    conn = FakeConn(script)
    erp._drain_db(conn)
    counts = erp.outbox.counts()
    assert counts["failed"] == 1 and counts["done"] == 1 and counts["pending"] == 0
    assert conn.rollbacks == 1


def test_drain_keeps_the_event_when_the_network_drops(erp):
    erp.outbox.put("gate_out", {"user_id": 7, "at": "2026-11-06T11:30:00+07:00"})
    conn = FakeConn(lambda sql, params: psycopg.OperationalError("server closed the connection"))
    with pytest.raises(psycopg.OperationalError):
        erp._drain_db(conn)
    counts = erp.outbox.counts()
    assert counts["pending"] == 1 and counts["failed"] == 0


def test_reference_refresh_loads_gallery_and_links_only_when_outbox_is_empty(erp):
    got = {}
    erp.on_gallery = lambda rows: got.setdefault("gallery", rows)
    erp.on_links = lambda rows: got.setdefault("links", rows)

    def script(sql, params):
        if sql == sync.SQL_REF_CAMERAS:
            return ([("CAM-GATE", 1, 3)], 1)
        if sql == sync.SQL_REF_VESTS:
            return ([(42, "V-012")], 1)
        if sql == sync.SQL_REF_GALLERY:
            return ([(7, "W007", "Trần Văn Bảy", "[" + ",".join(["0.1"] * 512) + "]")], 1)
        if sql == sync.SQL_REF_LINKS:
            return ([(501, None, "V-012", 7, "W007", None)], 1)
    erp.outbox.put("gate_out", {"user_id": 9, "at": "2026-11-06T11:31:00+07:00"})
    erp.refresh_reference(FakeConn(script))
    assert erp.ref.has_camera("CAM-GATE") and erp.ref.vest("12")["id"] == 42
    assert got["gallery"][0][:3] == (7, "W007", "Trần Văn Bảy") and len(got["gallery"][0][3]) == 512
    assert "links" not in got                     # pending gate event: ERP links are stale


def test_gallery_falls_back_to_employee_code_without_full_name_grant(erp):
    import psycopg
    got = {}
    erp.on_gallery = lambda rows: got.setdefault("gallery", rows)
    vec = "[" + ",".join(["0.1"] * 512) + "]"

    def script(sql, params):
        if sql == sync.SQL_REF_GALLERY:
            raise psycopg.errors.InsufficientPrivilege("permission denied for table app_user")
        if sql == sync.SQL_REF_GALLERY_NO_NAME:
            return ([(7, "W007", None, vec)], 1)
        return ([], 1)
    erp.refresh_reference(FakeConn(script))
    assert got["gallery"][0][:3] == (7, "W007", None)
    assert erp._gallery_has_name is False         # không thử lại câu có full_name mỗi lần nạp


def test_gate_out_uploads_the_checkout_photo_to_a_fixed_path(erp, tmp_path, monkeypatch):
    photo = tmp_path / "out.jpg"
    photo.write_bytes(b"jpg")
    uploads = []
    monkeypatch.setattr(erp, "_upload", lambda local, obj: uploads.append((local, obj)))

    def script(sql, params):
        if sql == sync.SQL_CHECK_OUT:
            return ([(314,)], 1)                   # RETURNING id of the closed visit
        return (None, 1)
    conn = FakeConn(script)
    erp.apply(conn, {"kind": "gate_out", "event_id": "o2", "payload": {
        "user_id": 7, "at": "2026-11-06T11:30:00+07:00", "local_snapshot": str(photo)}})
    assert uploads == [(str(photo), "check-outs/2026-11-06/314.jpg")]
    assert conn.commits == 1


def test_gate_out_without_an_open_visit_uploads_nothing(erp, monkeypatch):
    monkeypatch.setattr(erp, "_upload", lambda *a: pytest.fail("no visit, no photo"))
    erp.apply(FakeConn(lambda sql, params: ([], 0)), {"kind": "gate_out", "event_id": "o3",
              "payload": {"user_id": 7, "at": "2026-11-06T11:30:00+07:00", "local_snapshot": "x.jpg"}})


def test_rejected_checkout_photo_still_checks_out(erp, monkeypatch):
    def boom(local, obj):
        raise PermanentError("HTTP 400")
    monkeypatch.setattr(erp, "_upload", boom)

    def script(sql, params):
        return ([(5,)], 1) if sql == sync.SQL_CHECK_OUT else (None, 1)
    conn = FakeConn(script)
    erp.apply(conn, {"kind": "gate_out", "event_id": "o4", "payload": {
        "user_id": 7, "at": "2026-11-06T11:30:00+07:00", "local_snapshot": "x.jpg"}})
    assert conn.commits == 1


def test_upload_creates_the_snapshot_bucket_once(erp, cfg, tmp_path, monkeypatch):
    cfg(SUPABASE_URL="https://ref.supabase.co", SUPABASE_SERVICE_KEY="k",
        SNAPSHOT_BUCKET="detection-snapshots")
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"jpg")
    calls = []

    def fake_http(req, timeout):
        calls.append((req.get_method(), req.full_url))
        if req.get_method() == "GET":
            return 400, b'{"error":"Bucket not found"}'
        return 200, b"{}"
    monkeypatch.setattr(sync, "_http", fake_http)
    erp._upload(str(photo), "check-ins/2026-11-06/e1.jpg")
    erp._upload(str(photo), "check-ins/2026-11-06/e2.jpg")
    assert calls[:2] == [("GET", "https://ref.supabase.co/storage/v1/bucket/detection-snapshots"),
                         ("POST", "https://ref.supabase.co/storage/v1/bucket")]
    assert [m for m, _ in calls].count("GET") == 1
    assert calls[-1][1].endswith("/storage/v1/object/detection-snapshots/check-ins/2026-11-06/e2.jpg")
