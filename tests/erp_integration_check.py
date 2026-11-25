"""
Integration check: the detection sync SQL against the ERP's real Flyway schema (SRS 23/11/2026, V1..V26).

Two ways to get a Postgres with pgvector:
  - Docker (any OS):
        docker run -d --rm --name erp-it -e POSTGRES_PASSWORD=pw -p 55432:5432 pgvector/pgvector:pg17
        STEELSIGHT_IT_DSN=postgresql://postgres:pw@localhost:55432/postgres python tests/erp_integration_check.py /tmp/erp-it
  - pgserver (Linux / WSL, Postgres + pgvector as a pip wheel, no btree_gist):
        python3 -m venv /tmp/pgenv && /tmp/pgenv/bin/pip install pgserver "psycopg[binary]" sqlalchemy
        mkdir -p /tmp/erp-it && /tmp/pgenv/bin/python tests/erp_integration_check.py /tmp/erp-it

Applies every V*.sql + afterMigrate__enable_rls.sql from STEELSIGHT_ERP_MIGRATIONS (default
../steelsight_erp/src/main/resources/db/migration), seeds a gate, a work zone, workers, an HSE Officer on
duty and shifts, then drives ErpSync.apply() AS THE steelsight_detection ROLE, so column grants, triggers
and RLS policies are exercised. Not collected by pytest (file name doesn't start with test_).
"""
import glob
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone

import psycopg

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIG = os.environ.get("STEELSIGHT_ERP_MIGRATIONS") or os.path.join(
    os.path.dirname(REPO), "..", "steelsight_erp", "src", "main", "resources", "db", "migration")
sys.path.insert(0, REPO)
work = sys.argv[1]
os.makedirs(work, exist_ok=True)
tz = timezone(timedelta(hours=7))
SHIFT_START = datetime.now(tz).replace(second=0, microsecond=0) - timedelta(hours=3)


def at(minutes):
    """Time `minutes` after the workers' shift start (negative = before), as ISO text."""
    return (SHIFT_START + timedelta(minutes=minutes)).isoformat()


srv = None
owner = os.environ.get("STEELSIGHT_IT_DSN")
if not owner:
    import pgserver
    srv = pgserver.get_server(os.path.join(work, "pgdata"), cleanup_mode="stop")
    owner = srv.get_uri()
with psycopg.connect(owner, autocommit=True) as c:
    c.execute("DROP DATABASE IF EXISTS erp")
    c.execute("CREATE DATABASE erp")
erp_uri = re.sub(r"/postgres(\?|$)", r"/erp\1", owner, count=1)
print("uri", erp_uri)


def vkey(f):
    b = os.path.basename(f)
    return int(b[1:b.index("__")])


files = sorted(glob.glob(f"{MIG}/V*__*.sql"), key=vkey) + [f"{MIG}/afterMigrate__enable_rls.sql"]
with psycopg.connect(erp_uri, autocommit=True) as c:
    has_gist = c.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'btree_gist'").fetchone()
    for f in files:
        sql = open(f, encoding="utf-8").read()
        if os.path.basename(f).startswith("V1__") and not has_gist:
            # pgserver has pgvector but no contrib btree_gist: drop only the shift-overlap EXCLUDE.
            sql = sql.replace("CREATE EXTENSION IF NOT EXISTS btree_gist;", "")
            sql = re.sub(r",(\s*--[^\n]*)?\s*EXCLUDE USING gist[^\n]*\n\s*WHERE \(status <> 'CANCELLED'\)", "", sql)
            assert "EXCLUDE USING gist" not in sql
        c.execute(sql)
        print("applied", os.path.basename(f))
    c.execute("ALTER ROLE steelsight_detection LOGIN PASSWORD 'detpw'")
    # Reference data as the Admin would set it up: a gate (attendance camera) and a work zone (PPE camera).
    c.execute("INSERT INTO zone(name, kind) VALUES ('Gate', 'GATE_ATTENDANCE'), ('Zone B', 'WORK_AREA')")
    c.execute("INSERT INTO camera(camera_code, zone_id, role) SELECT 'CAM-GATE', id, 'ATTENDANCE' FROM zone WHERE name='Gate'")
    c.execute("INSERT INTO camera(camera_code, zone_id, role) SELECT 'CAM-B2', id, 'PPE' FROM zone WHERE name='Zone B'")
    c.execute("""INSERT INTO app_user(role_id, employee_code, full_name, password_hash)
                 SELECT r.id, x.code, x.name, 'x' FROM role r,
                 (VALUES ('W007','Nguyen Van A'), ('W009','Tran Thi B')) x(code, name)
                 WHERE r.role_name='WORKER'""")
    c.execute("""INSERT INTO app_user(role_id, employee_code, full_name, password_hash, staff_group)
                 SELECT r.id, 'H001', 'Le Van HSE', 'x', 'OFFICE' FROM role r WHERE r.role_name='HSE_OFFICER'""")
    # Shifts sit around the current time, so the check gives the same result at any hour:
    # W007 and W009 started 3 hours ago (8-hour shift); the HSE Officer is on duty now (BR-26).
    c.execute("""INSERT INTO shift(user_id, zone_id, start_at, end_at, created_by)
                 SELECT u.id, z.id, %(start)s, %(start)s + interval '8 hours', u.id
                 FROM app_user u, zone z WHERE u.employee_code IN ('W007', 'W009') AND z.name='Zone B'""",
              {"start": SHIFT_START})
    c.execute(f"""INSERT INTO shift(user_id, zone_id, start_at, end_at, created_by)
                  SELECT u.id, z.id, now() - interval '4 hours', now() + interval '4 hours', u.id
                  FROM app_user u, zone z WHERE u.employee_code = 'H001' AND z.name='Gate'""")
    c.execute("""INSERT INTO face_embedding(user_id, source_file_path)
                 SELECT id, 'faces/w009.jpg' FROM app_user WHERE employee_code='W009'""")
    ids = dict(c.execute("SELECT employee_code, id FROM app_user").fetchall())
print("users", ids)

# ---- now act as the detection service
det_uri = re.sub(r"//[^@/]+@", "//steelsight_detection:detpw@", erp_uri, count=1)
if "steelsight_detection" not in det_uri:
    det_uri += ("&" if "?" in det_uri else "?") + "user=steelsight_detection&password=detpw"
from steelsight.core import config  # noqa: E402
from steelsight.core import db as ldb  # noqa: E402
from steelsight.erp import sync  # noqa: E402
from steelsight.erp.mapping import violation_rows  # noqa: E402
from steelsight.erp.outbox import Outbox  # noqa: E402

config.SITE_TIME_ZONE = "Asia/Ho_Chi_Minh"
config.SUPABASE_URL = config.SUPABASE_SERVICE_KEY = ""
local = ldb.make_engine(os.path.join(work, "local.db"))
erp = sync.ErpSync(Outbox(local), sync.ErpReference(), embedder=lambda img, uid: ([0.01] * 512, None))
conn = psycopg.connect(det_uri)
print("as", conn.execute("SELECT current_user").fetchone()[0])
conn.commit()

w7, w9, hse = ids["W007"], ids["W009"], ids["H001"]
results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


def q(sql, *a):
    r = conn.execute(sql, a).fetchall()
    conn.commit()
    return r


def owner_q(sql, *a):
    with psycopg.connect(erp_uri) as oc:
        return oc.execute(sql, a).fetchall()


# 1. entry 5 minutes before the shift -> attached to it (BR-30)
c1 = str(uuid.uuid4())
gate_in = {"kind": "gate_in", "event_id": c1, "payload": {
    "user_id": w7, "at": at(-5), "camera_code": "CAM-GATE", "face_similarity": 62.5,
    "snapshot_path": None, "note": None, "missing_ppe": []}}
erp.apply(conn, gate_in)
row = q("""SELECT c.check_out_at, c.method, c.face_similarity, c.shift_id IS NOT NULL,
                  c.camera_id IS NOT NULL, c.zone_id IS NOT NULL FROM check_in c WHERE event_id=%s""", c1)
check("check-in written by face, attached to the shift, camera and zone set",
      row and row[0][0] is None and row[0][1] == "FACE" and float(row[0][2]) == 62.5 and all(row[0][3:]))
erp.apply(conn, gate_in)
check("retrying the same gate_in adds nothing", q("SELECT count(*) FROM check_in")[0][0] == 1)

# 2. entry 90 minutes before the shift -> kept, but not attached (BR-30: at most 60 minutes before)
c9 = str(uuid.uuid4())
erp.apply(conn, {"kind": "gate_in", "event_id": c9, "payload": {**gate_in["payload"], "user_id": w9, "at": at(-90)}})
check("check-in 90 minutes early is kept without a shift", q("SELECT shift_id FROM check_in WHERE event_id=%s", c9) == [(None,)])

# 3. zone violation, both items missing, with a face suggestion (BR-45, BR-47, BR-48)
v1 = str(uuid.uuid4())
(eid, payload), = violation_rows(local_id=v1, local_type="missing_both", ts=datetime.now(tz),
                                 confidence=0.61, bbox=(100, 100, 300, 600), frame_size=(1000, 1000),
                                 camera_code="CAM-B2", local_snapshot=None, suggested_user_id=w7,
                                 suggestion_similarity=0.6123)
viol = {"kind": "violation", "event_id": eid, "payload": payload}
erp.apply(conn, viol)
erp.apply(conn, viol)                                   # retried: still one row
vr = owner_q("""SELECT v.violation_type, v.user_id, v.suggested_user_id, v.suggestion_similarity, v.review_status,
                       v.subject, v.zone_id = c.zone_id, v.confidence
                FROM violation v JOIN camera c ON c.id = v.camera_id WHERE v.event_id=%s""", eid)
check("both items missing is ONE NO_HARD_HAT_AND_VEST row", len(vr) == 1 and vr[0][0] == "NO_HARD_HAT_AND_VEST"
      and owner_q("SELECT count(*) FROM violation")[0][0] == 1)
check("violation starts PENDING_REVIEW with no person (BR-48)", vr[0][1] is None and vr[0][4] == "PENDING_REVIEW" and vr[0][5] is None)
check("the face is kept as a suggestion with its similarity (BR-47)", vr[0][2] == w7 and float(vr[0][3]) == 0.612)
check("zone comes from the camera; confidence in percent", vr[0][6] and float(vr[0][7]) == 61.0)

# 4. an event queued by the old app (user_id in the payload) becomes a suggestion, never a person
v2 = str(uuid.uuid4())
erp.apply(conn, {"kind": "violation", "event_id": v2, "payload": {
    **payload, "violation_type": "NO_VEST", "suggested_user_id": None, "suggestion_similarity": None, "user_id": w9}})
check("old payload with user_id: stored as a suggestion, no person",
      owner_q("SELECT user_id, suggested_user_id, review_status FROM violation WHERE event_id=%s", v2) == [(None, w9, "PENDING_REVIEW")])

# 5. each violation alerts the HSE Officer on duty by a database trigger (BR-54, CR-02)
alerts = owner_q("SELECT user_id FROM notification WHERE kind = 'VIOLATION_ALERT'")
check("one VIOLATION_ALERT per violation, to the HSE Officer on duty", sorted(alerts) == [(hse,), (hse,)])

# 6. the detection role may not decide the review
try:
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO violation(camera_id, violation_type, detected_at, event_id, review_status)
                       SELECT id, 'NO_VEST', now(), gen_random_uuid(), 'CONFIRMED' FROM camera LIMIT 1""")
    check("detection role cannot write review_status", False)
except psycopg.errors.InsufficientPrivilege:
    conn.rollback()
    check("detection role cannot write review_status", True)

# 7. unknown camera -> permanent
try:
    erp.apply(conn, {"kind": "violation", "event_id": str(uuid.uuid4()), "payload": {**payload, "camera_code": "CAM-ZZ"}})
    check("unknown camera rejected", False)
except sync.PermanentError:
    conn.rollback()
    check("unknown camera rejected as permanent", True)

# 8. break: exit -> check out; return -> second visit, still the same shift
erp.apply(conn, {"kind": "gate_out", "event_id": str(uuid.uuid4()), "payload": {"user_id": w7, "at": at(60)}})
r = q("SELECT check_out_at, auto_closed FROM check_in WHERE event_id=%s", c1)
check("exit checks out (not auto-closed)", r[0][0] is not None and r[0][1] is False)
c2 = str(uuid.uuid4())
erp.apply(conn, {"kind": "gate_in", "event_id": c2, "payload": {**gate_in["payload"], "at": at(80)}})
check("second visit after the break recorded on the same shift",
      q("SELECT count(DISTINCT shift_id), count(*) FROM check_in WHERE user_id=%s", w7) == [(1, 2)])

# 9. an old queued vest fix is dropped without touching the ERP (CR-01)
erp.apply(conn, {"kind": "vest_fix", "event_id": str(uuid.uuid4()), "payload": {
    "user_id": w7, "vest_code": "12", "at": at(90), "link_event_id": str(uuid.uuid4())}})
check("old vest fix dropped; the ERP has no vest tables (V26)",
      owner_q("SELECT to_regclass('public.ppe_linking')")[0][0] is None)

# 10. reference refresh as the detection role: cameras + gallery, no vest tables
got = {}
erp.on_gallery = lambda rows: got.setdefault("g", rows)
erp.refresh_reference(conn)
check("reference: cameras readable", erp.ref.has_camera("CAM-B2") and erp.ref.has_camera("CAM-GATE"))
check("reference: zone names readable",
      erp.ref.cameras["CAM-B2"]["zone_name"] == "Zone B" and erp.ref.cameras["CAM-GATE"]["zone_name"] == "Gate")

# 11. enrolment queue: PENDING -> READY via column grants (photo missing -> transient, so feed directly)
fid, src = q("SELECT id, source_file_path FROM face_embedding WHERE user_id=%s", w9)[0]
with conn.cursor() as cur:
    cur.execute(sync.SQL_FACE_READY, ("[" + ",".join(["0.01"] * 512) + "]", "buffalo_l", fid, src))
conn.commit()
check("enrolment: face_embedding READY written by detection role",
      q("SELECT status, model_name FROM face_embedding WHERE id=%s", fid) == [("READY", "buffalo_l")])
g2 = {}
erp.on_gallery = lambda rows: g2.setdefault("g", rows)
erp.refresh_reference(conn)
check("gallery returns W009 with full_name and 512-d vector",
      g2["g"] and g2["g"][0][1] == "W009" and g2["g"][0][2] and len(g2["g"][0][3]) == 512)

# 12. close_stale_check_ins callable by the detection role (BR-35)
with conn.cursor() as cur:
    cur.execute(sync.SQL_CLOSE_STALE, ("Asia/Ho_Chi_Minh",))
    n = cur.fetchone()[0]
conn.commit()
check("close_stale_check_ins executable by detection role", n is not None)

# 13. gate screen: today's list with full names, read as the detection role
from steelsight.gate import board as gboard  # noqa: E402
with conn.cursor() as cur:
    cur.execute(gboard.SQL_TODAY, {"tz": "Asia/Ho_Chi_Minh"})
    rows = cur.fetchall()
conn.commit()
check("gate screen: today's visits readable with full_name", any(r[2] == "Nguyen Van A" for r in rows))
try:
    with conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM app_user LIMIT 1")
    check("detection role cannot read password_hash", False)
except psycopg.errors.InsufficientPrivilege:
    conn.rollback()
    check("detection role cannot read password_hash", True)

# 14. Telegram is gone from the ERP (V19); the app no longer asks for it
check("app_user.telegram_chat_id no longer exists",
      owner_q("SELECT count(*) FROM information_schema.columns WHERE table_name='app_user' AND column_name='telegram_chat_id'")[0][0] == 0)

conn.close()
failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
if srv is not None:
    srv.cleanup()
sys.exit(1 if failed else 0)
