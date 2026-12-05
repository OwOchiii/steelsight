"""ErpSync handlers against a scripted fake connection (no database needed)."""
from datetime import datetime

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
            "payload": {"camera_code": "CAM-B2", "violation_type": "NO_HARD_HAT_AND_VEST",
                        "detected_at": "2026-11-06T09:30:00+07:00", "confidence": 61.0,
                        "snapshot_path": "violations/x.jpg", "suggested_user_id": 7,
                        "suggestion_similarity": 0.612}}
    erp.apply(conn, item)
    assert kinds(conn) == ["SQL_EXISTS[violation]", "SQL_VIOLATION"]
    _, params = conn.log[1]
    assert params["event_id"] == "e1" and params["violation_type"] == "NO_HARD_HAT_AND_VEST"
    assert params["suggested_user_id"] == 7 and params["suggestion_similarity"] == 0.612
    conn.log.clear()
    erp.apply(conn, item)                        # retry after a lost confirmation
    assert kinds(conn) == ["SQL_EXISTS[violation]"]


def test_violation_sql_sends_a_suggestion_never_a_person():
    # BR-47 / BR-48 and CR-01: no user_id, no ppe_linking; the ERP starts it PENDING_REVIEW.
    assert "suggested_user_id" in sync.SQL_VIOLATION and "suggestion_similarity" in sync.SQL_VIOLATION
    assert "user_id," not in sync.SQL_VIOLATION.replace("suggested_user_id,", "")
    assert "ppe_linking" not in sync.SQL_VIOLATION


def test_an_old_queued_violation_with_a_person_sends_it_as_a_suggestion(erp):
    conn = FakeConn(lambda sql, params: (None, 1))
    erp.apply(conn, {"kind": "violation", "event_id": "e0", "payload": {
        "camera_code": "CAM-B2", "violation_type": "NO_VEST", "user_id": 9, "link_event_id": "l1"}})
    params = conn.log[1][1]
    assert params["suggested_user_id"] == 9 and "user_id" not in params


def test_unknown_camera_is_a_permanent_error(erp):
    def script(sql, params):
        if sql == sync.SQL_VIOLATION:
            return (None, 0)                     # SELECT ... FROM camera found nothing
        return (None, 1)
    with pytest.raises(PermanentError, match="CAM-ZZ"):
        erp.apply(FakeConn(script), {"kind": "violation", "event_id": "e2",
                                     "payload": {"camera_code": "CAM-ZZ"}})


def test_gate_in_closes_old_visit_then_checks_in(erp):
    conn = FakeConn(lambda sql, params: (None, 1))
    erp.apply(conn, {"kind": "gate_in", "event_id": "c1", "payload": {
        "user_id": 7, "at": "2026-11-06T07:55:00+07:00", "camera_code": "CAM-GATE",
        "face_similarity": 62.0, "missing_ppe": ["helmet"]}})
    assert kinds(conn) == ["SQL_EXISTS[check_in]", "SQL_CLOSE_STALE", "SQL_CLOSE_OPEN_VISIT",
                           "SQL_INSERT_CHECK_IN"]
    assert conn.log[1][1] == ("Asia/Ho_Chi_Minh",)
    check_in = conn.log[-1][1]
    assert check_in["user_id"] == 7 and check_in["event_id"] == "c1"
    assert check_in["shift_early"] == "60 minutes"          # BR-30
    assert "link_id" not in check_in and "ppe_linking" not in sync.SQL_INSERT_CHECK_IN
    assert conn.commits == 1
    assert erp.outbox.counts()["pending"] == 0              # no message queued: the ERP notifies


def test_gate_out_checks_out(erp):
    conn = FakeConn(lambda sql, params: (None, 1))
    erp.apply(conn, {"kind": "gate_out", "event_id": "o1",
                     "payload": {"user_id": 7, "at": "2026-11-06T11:30:00+07:00"}})
    assert kinds(conn) == ["SQL_CHECK_OUT"]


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


def test_reference_refresh_loads_cameras_and_gallery_only(erp):
    got = {}
    erp.on_gallery = lambda rows: got.setdefault("gallery", rows)

    def script(sql, params):
        if sql == sync.SQL_REF_CAMERAS:
            return ([("CAM-GATE", 1, 3, "Cổng chính")], 1)
        if sql == sync.SQL_REF_GALLERY:
            return ([(7, "W007", "Trần Văn Bảy", "[" + ",".join(["0.1"] * 512) + "]")], 1)
        if sql == sync.SQL_REF_SHIFTS:
            return ([(7, datetime(2026, 11, 30, 7, 0), datetime(2026, 11, 30, 11, 30))], 1)
        return pytest.fail(f"unexpected query: {sql}")
    conn = FakeConn(script)
    erp.refresh_reference(conn)
    assert erp.ref.shifts_of(7) == [(datetime(2026, 11, 30, 7, 0), datetime(2026, 11, 30, 11, 30))]
    assert erp.ref.shifts_of(8) == []
    assert erp.ref.has_camera("CAM-GATE")
    assert erp.ref.cameras["CAM-GATE"]["zone_name"] == "Cổng chính"
    assert got["gallery"][0][:3] == (7, "W007", "Trần Văn Bảy") and len(got["gallery"][0][3]) == 512
    assert not any("ppe_" in sql for sql, _ in conn.log)    # CR-01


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


def test_evidence_bucket_matches_the_erp():
    from steelsight.core import config
    assert config.SNAPSHOT_BUCKET == "evidence-photos"
    assert config._SECRET_ENV["SUPABASE_EVIDENCE_BUCKET"] == "SNAPSHOT_BUCKET"


def test_upload_creates_the_snapshot_bucket_once(erp, cfg, tmp_path, monkeypatch):
    cfg(SUPABASE_URL="https://ref.supabase.co", SUPABASE_SERVICE_KEY="k",
        SNAPSHOT_BUCKET="evidence-photos")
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
    assert calls[:2] == [("GET", "https://ref.supabase.co/storage/v1/bucket/evidence-photos"),
                         ("POST", "https://ref.supabase.co/storage/v1/bucket")]
    assert [m for m, _ in calls].count("GET") == 1
    assert calls[-1][1].endswith("/storage/v1/object/evidence-photos/check-ins/2026-11-06/e2.jpg")


def test_time_off_requests_are_loaded_for_the_scanner(erp):
    shift = (datetime(2026, 11, 30, 7, 0), datetime(2026, 11, 30, 17, 30))

    def script(sql, params):
        if sql == sync.SQL_REF_TIME_OFF:
            return ([(7, *shift)], 1)
        return pytest.fail(f"unexpected query: {sql}")
    conn = FakeConn(script)
    assert erp._time_off_rows(conn) == {7: {shift}}
    erp.ref.time_off = erp._time_off_rows(conn)
    assert erp.ref.has_time_off(7, shift)
    assert not erp.ref.has_time_off(8, shift)
    assert "ticket" not in sync.SQL_REF_TIME_OFF                 # chỉ gọi hàm ERP, không đọc ticket


def test_an_erp_without_the_time_off_function_stops_asking(erp):
    conn = FakeConn(lambda sql, params: psycopg.errors.UndefinedFunction(
        "function time_off_shift_ids() does not exist"))
    erp.ref.time_off = {7: {(datetime(2026, 11, 30, 7, 0), datetime(2026, 11, 30, 17, 30))}}
    assert erp._time_off_rows(conn) is None
    assert erp._time_off_supported is False and conn.rollbacks == 1


def test_a_blocked_early_check_out_makes_the_next_refresh_immediate(erp):
    erp._due["time_off"] = 10 ** 12
    erp.refresh_time_off_now()
    assert erp._due["time_off"] == 0.0


def test_gallery_refresh_is_not_starved_by_a_failing_queue(erp, cfg, monkeypatch):
    """Hàng đợi vi phạm gặp lỗi mạng (vd tải ảnh lên Storage) vẫn phải nạp gallery khuôn mặt."""
    from steelsight.erp.sync import TransientError
    cfg(ERP_SYNC_ENABLED=True)
    monkeypatch.setattr("steelsight.core.config.erp_configured", lambda: True)
    calls = []
    monkeypatch.setattr(erp, "_connect", lambda: object())
    monkeypatch.setattr(erp, "_timers", lambda conn: calls.append("timers"))

    def drain(conn):
        calls.append("drain")
        erp._stop.set()                       # chỉ chạy một vòng
        raise TransientError("mạng: WinError 10054")

    monkeypatch.setattr(erp, "_drain_db", drain)
    erp._db_loop()
    assert calls == ["timers", "drain"]


def test_an_old_queued_vest_fix_is_dropped_without_touching_the_erp(erp):
    conn = FakeConn(lambda sql, params: pytest.fail("no SQL for a vest fix (CR-01)"))
    erp.apply(conn, {"kind": "vest_fix", "event_id": "f1", "payload": {
        "user_id": 7, "vest_code": "3", "at": "2026-11-17T08:01:00+07:00", "link_event_id": "l9"}})
    assert conn.log == []


def test_start_discards_burst_alerts_and_telegram_messages_of_the_old_app(erp, monkeypatch):
    from datetime import datetime
    from sqlalchemy import insert
    from steelsight.core import db
    with erp.outbox._engine.begin() as c:
        for lane, kind in (("api", "alert"), ("tg", "telegram")):
            c.execute(insert(db.outbox).values(event_id=f"old-{lane}", lane=lane, kind=kind,
                                               payload="{}", created_at=datetime.now(),
                                               status="pending", next_try=0.0, attempts=0))
    erp.outbox.put("gate_out", {"user_id": 7, "at": "2026-11-06T11:30:00+07:00"})
    monkeypatch.setattr(erp, "_db_loop", lambda: None)
    erp.start()
    erp.stop()
    assert erp.outbox.counts()["pending"] == 1 and erp.outbox.pending("db") == 1
    assert sync.ErpSync.__dict__.get("_api_loop") is None
    assert sync.ErpSync.__dict__.get("_telegram_loop") is None


def test_gate_payload_carries_the_missing_ppe(engine, cfg):
    from steelsight.gate.monitor import GateLine, GateMonitor
    from steelsight.people.identity import LinkBook
    cfg(GATE_LINE_MARGIN=0.02, GATE_IDENTIFY_SECONDS=8.0, GATE_REPEAT_SECONDS=30.0,
        GATE_REQUIRE_PPE=True, GATE_PPE_WAIT_SECONDS=5.0)
    items = []
    out = type("O", (), {"put": lambda self, kind, payload, lane="db", event_id=None: items.append(payload)})()
    g = GateMonitor(0, "Gate", "CAM-GATE", GateLine((0.5, 0.0), (0.5, 1.0), inside=(0.8, 0.5)),
                    LinkBook(engine), outbox=out)
    for k, x in enumerate([200, 450, 700]):
        g.process([((x - 50, 300, x + 50, 900), 1)], {1: {"worker_id": "7", "score": 0.6}}, {}, None,
                  k * 0.1, frame_size=(1000, 1000), ppe_by_pid={1: {"vest": 0.9}})
    g.process([((650, 300, 750, 900), 1)], {}, {}, None, 8.5, frame_size=(1000, 1000))   # PPE wait over
    assert items[0]["missing_ppe"] == ["helmet"]
