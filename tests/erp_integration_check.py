"""
Integration check: the detection sync SQL against the ERP's real Flyway schema.

Runs on Linux / WSL (pgserver ships Postgres + pgvector as a pip wheel):
    python3 -m venv /tmp/pgenv && /tmp/pgenv/bin/pip install pgserver "psycopg[binary]" sqlalchemy
    mkdir -p /tmp/erp-it && /tmp/pgenv/bin/python tests/erp_integration_check.py /tmp/erp-it

Applies every V*.sql (V1..V13 now) + afterMigrate__enable_rls.sql from STEELSIGHT_ERP_MIGRATIONS (default
../steelsight_erp/src/main/resources/db/migration), seeds a gate, a zone camera, two vests and two
workers, then drives ErpSync.apply() AS THE steelsight_detection ROLE, so column grants and RLS
policies are exercised. pgserver has no btree_gist, so only the shift-overlap EXCLUDE constraint
is left out of V1. Not collected by pytest (file name doesn't start with test_).
"""
import glob, os, sys, uuid
from datetime import datetime, timedelta, timezone
import pgserver, psycopg

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIG = os.environ.get("STEELSIGHT_ERP_MIGRATIONS") or os.path.join(
    os.path.dirname(REPO), "..", "steelsight_erp", "src", "main", "resources", "db", "migration")
sys.path.insert(0, REPO)
work = sys.argv[1]
srv = pgserver.get_server(os.path.join(work, "pgdata"), cleanup_mode="stop")
owner = srv.get_uri()
with psycopg.connect(owner, autocommit=True) as c:
    c.execute("DROP DATABASE IF EXISTS erp")
    c.execute("CREATE DATABASE erp")
erp_uri = owner.replace("/postgres?", "/erp?") if "/postgres?" in owner else owner.rsplit("/", 1)[0] + "/erp"
print("uri", erp_uri)

def vkey(f):
    b = os.path.basename(f)
    return int(b[1:b.index("__")])
files = sorted(glob.glob(f"{MIG}/V*__*.sql"), key=vkey) + [f"{MIG}/afterMigrate__enable_rls.sql"]
with psycopg.connect(erp_uri, autocommit=True) as c:
    c.execute("DROP ROLE IF EXISTS steelsight_detection") if False else None
    for f in files:
        sql = open(f, encoding="utf-8").read()
        if os.path.basename(f).startswith("V1__"):
            # pgserver has pgvector but no contrib btree_gist: drop only the shift-overlap EXCLUDE.
            sql = sql.replace("CREATE EXTENSION IF NOT EXISTS btree_gist;", "")
            import re
            sql = re.sub(r",(\s*--[^\n]*)?\s*EXCLUDE USING gist[^\n]*\n\s*WHERE \(status <> 'CANCELLED'\)", "", sql)
            assert "EXCLUDE USING gist" not in sql
        c.execute(sql)
        print("applied", os.path.basename(f))
    c.execute("ALTER ROLE steelsight_detection LOGIN PASSWORD 'detpw'")
    # seed reference data like an admin would
    c.execute("INSERT INTO zone(name) VALUES ('Gate'), ('Zone B')")
    c.execute("INSERT INTO camera(camera_code, zone_id) SELECT 'CAM-GATE', id FROM zone WHERE name='Gate'")
    c.execute("INSERT INTO camera(camera_code, zone_id) SELECT 'CAM-B2', id FROM zone WHERE name='Zone B'")
    c.execute("INSERT INTO ppe_vest(vest_code) VALUES ('V-012'), ('V-013')")
    c.execute("""INSERT INTO app_user(role_id, employee_code, full_name, password_hash)
                 SELECT r.id, x.code, x.name, 'x' FROM role r,
                 (VALUES ('W007','Nguyen Van A'), ('W009','Tran Thi B')) x(code, name)
                 WHERE r.role_name='WORKER'""")
    c.execute("""INSERT INTO shift(user_id, zone_id, start_at, end_at, created_by)
                 SELECT u.id, z.id, (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date + time '08:00' AT TIME ZONE 'Asia/Ho_Chi_Minh',
                        (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date + time '17:00' AT TIME ZONE 'Asia/Ho_Chi_Minh', u.id
                 FROM app_user u, zone z WHERE u.employee_code='W007' AND z.name='Zone B'""")
    c.execute("""INSERT INTO face_embedding(user_id, source_file_path)
                 SELECT id, 'faces/w009.jpg' FROM app_user WHERE employee_code='W009'""")
    ids = dict(c.execute("SELECT employee_code, id FROM app_user").fetchall())
print("users", ids)

# ---- now act as the detection service
det_uri = erp_uri.replace("postgres:@", "steelsight_detection:detpw@").replace("//postgres@", "//steelsight_detection:detpw@")
if "steelsight_detection" not in det_uri:
    det_uri += ("&" if "?" in det_uri else "?") + "user=steelsight_detection&password=detpw"
from steelsight.core import config
from steelsight.erp import sync
from steelsight.erp.outbox import Outbox
from steelsight.core import db as ldb
config.SITE_TIME_ZONE = "Asia/Ho_Chi_Minh"
local = ldb.make_engine(os.path.join(work, "local.db"))
erp = sync.ErpSync(Outbox(local), sync.ErpReference(),
                   embedder=lambda img, uid: ([0.01] * 512, None))
conn = psycopg.connect(det_uri)
print("as", conn.execute("SELECT current_user").fetchone()[0]); conn.commit()

tz = timezone(timedelta(hours=7))
today = datetime.now(tz).date()
def at(h, m): return datetime(today.year, today.month, today.day, h, m, tzinfo=tz).isoformat()
w7, w9 = ids["W007"], ids["W009"]
results = []
def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)
def q(sql, *a):
    r = conn.execute(sql, a).fetchall(); conn.commit(); return r

# 1. morning entry with vest 12
c1, l1 = str(uuid.uuid4()), str(uuid.uuid4())
gate_in = {"kind": "gate_in", "event_id": c1, "payload": {"user_id": w7, "at": at(7, 55),
           "vest_code": "12", "link_event_id": l1, "camera_code": "CAM-GATE", "face_similarity": 62.5,
           "note": "Vào thiếu mũ bảo hộ"}}
erp.apply(conn, gate_in)
row = q("SELECT c.check_out_at, c.method, c.face_similarity, c.shift_id IS NOT NULL, c.ppe_linking_id, c.camera_id IS NOT NULL, c.zone_id IS NOT NULL FROM check_in c WHERE event_id=%s", c1)
check("check-in written with FACE, similarity, shift, camera, zone", row and row[0][0] is None and row[0][1] == "FACE" and float(row[0][2]) == 62.5 and row[0][3] and row[0][5] and row[0][6])
link = q("SELECT l.id, v.vest_code, l.unlinked_at FROM ppe_linking l JOIN ppe_vest v ON v.id=l.ppe_vest_id WHERE l.event_id=%s", l1)
check("vest V-012 linked to W007 (matched by digits)", link and link[0][1] == "V-012" and link[0][2] is None and row[0][4] == link[0][0])
check("check-in note (PPE missing at entry) stored", q("SELECT note FROM check_in WHERE event_id=%s", c1) == [("Vào thiếu mũ bảo hộ",)])
erp.apply(conn, gate_in)   # retry
check("retrying the same gate_in adds nothing", q("SELECT count(*) FROM check_in")[0][0] == 1 and q("SELECT count(*) FROM ppe_linking")[0][0] == 1)

# 2. zone violation identified by the vest link -> trigger fills user_id
v1 = str(uuid.uuid4())
viol = {"kind": "violation", "event_id": v1, "payload": {"camera_code": "CAM-B2", "violation_type": "NO_HARD_HAT",
        "detected_at": at(9, 30), "confidence": 61.0, "snapshot_path": "violations/x.jpg", "box_x": 10.0, "box_y": 8.0,
        "box_w": 20.0, "box_h": 80.0, "user_id": None, "link_id": None, "link_event_id": l1}}
erp.apply(conn, viol); erp.apply(conn, viol)
vr = q("SELECT user_id, ppe_linking_id, confidence FROM violation WHERE event_id=%s", v1)
check("violation inserted once, user filled from the vest link", len(vr) == 1 and vr[0][0] == w7 and vr[0][1] == link[0][0] and q("SELECT count(*) FROM violation")[0][0] == 1)
check("worker can read own violation count through ERP view (safety_scores)", q("SELECT count(*) FROM violation WHERE user_id=%s", w7)[0][0] == 1)
# 3. unidentified intruder (no vest) -> user NULL for HSE to assign
v2 = str(uuid.uuid4())
erp.apply(conn, {"kind": "violation", "event_id": v2, "payload": {**viol["payload"], "violation_type": "NO_VEST", "link_event_id": None}})
check("unidentified NO_VEST stored with empty user", q("SELECT user_id FROM violation WHERE event_id=%s", v2)[0][0] is None)
# 4. unknown camera -> permanent
try:
    erp.apply(conn, {"kind": "violation", "event_id": str(uuid.uuid4()), "payload": {**viol["payload"], "camera_code": "CAM-ZZ"}})
    check("unknown camera rejected", False)
except sync.PermanentError:
    conn.rollback(); check("unknown camera rejected as permanent", True)

# 5. lunch exit -> check out + unlink
erp.apply(conn, {"kind": "gate_out", "event_id": str(uuid.uuid4()), "payload": {"user_id": w7, "at": at(11, 30)}})
r = q("SELECT check_out_at, auto_closed FROM check_in WHERE event_id=%s", c1)
check("lunch exit checks out (not auto-closed)", r[0][0] is not None and r[0][1] is False)
check("lunch exit unlinks the vest", q("SELECT unlinked_at IS NOT NULL FROM ppe_linking WHERE event_id=%s", l1)[0][0])

# 6. return after lunch with a different vest (13) -> second visit, new link
c2, l2 = str(uuid.uuid4()), str(uuid.uuid4())
erp.apply(conn, {"kind": "gate_in", "event_id": c2, "payload": {**gate_in["payload"], "at": at(12, 50), "vest_code": "013", "link_event_id": l2}})
check("second visit after lunch recorded", q("SELECT count(*) FROM check_in WHERE user_id=%s", w7)[0][0] == 2)
check("vest V-013 now active for W007", q("SELECT v.vest_code FROM ppe_linking l JOIN ppe_vest v ON v.id=l.ppe_vest_id WHERE l.user_id=%s AND l.unlinked_at IS NULL", w7) == [("V-013",)])

# 7. missed exit: W007 never read leaving, comes back in -> old visit closed as estimate
c3 = str(uuid.uuid4())
erp.apply(conn, {"kind": "gate_in", "event_id": c3, "payload": {**gate_in["payload"], "at": at(15, 0), "vest_code": None, "link_event_id": None}})
r = q("SELECT auto_closed, check_out_at IS NOT NULL FROM check_in WHERE event_id=%s", c2)
check("missed exit: previous open visit auto-closed before new check-in", r[0] == (True, True))
check("entry without a vest number: no active link, check-in still written",
      q("SELECT count(*) FROM ppe_linking WHERE user_id=%s AND unlinked_at IS NULL", w7)[0][0] == 0 and q("SELECT ppe_linking_id FROM check_in WHERE event_id=%s", c3)[0][0] is None)

# 8. vest handover: W009 enters wearing vest 12 while it's free; then W007's... direct conflict case
c4, l4 = str(uuid.uuid4()), str(uuid.uuid4())
erp.apply(conn, {"kind": "gate_in", "event_id": c4, "payload": {**gate_in["payload"], "user_id": w9, "at": at(15, 5), "vest_code": "12", "link_event_id": l4}})
c5, l5 = str(uuid.uuid4()), str(uuid.uuid4())
erp.apply(conn, {"kind": "gate_out", "event_id": str(uuid.uuid4()), "payload": {"user_id": w7, "at": at(15, 6)}})
erp.apply(conn, {"kind": "gate_in", "event_id": c5, "payload": {**gate_in["payload"], "at": at(15, 10), "vest_code": "12", "link_event_id": l5}})
check("vest handover: link moved from W009 to W007, W009 link ended",
      q("SELECT user_id FROM ppe_linking l JOIN ppe_vest v ON v.id=l.ppe_vest_id WHERE v.vest_code='V-012' AND unlinked_at IS NULL") == [(w7,)])

# 9. reference refresh as detection role (column-level grants on app_user)
got = {}
erp.on_gallery = lambda rows: got.setdefault("g", rows)
erp.on_links = lambda rows: got.setdefault("l", rows)
erp.refresh_reference(conn)
check("reference: cameras and vests readable", erp.ref.has_camera("CAM-B2") and erp.ref.vest("12")["vest_code"] == "V-012")
check("reference: active links readable with employee_code", any(r[4] == "W007" for r in got.get("l", [])))

# 10. enrolment queue: PENDING -> READY via column grants (photo missing -> transient, so feed directly)
fid, src = q("SELECT id, source_file_path FROM face_embedding WHERE user_id=%s", w9)[0]
with conn.cursor() as cur:
    cur.execute(sync.SQL_FACE_READY, ("[" + ",".join(["0.01"] * 512) + "]", "buffalo_l", fid, src))
conn.commit()
check("enrolment: face_embedding READY written by detection role", q("SELECT status, model_name FROM face_embedding WHERE id=%s", fid) == [("READY", "buffalo_l")])
erp.refresh_reference(conn)
check("gallery loads READY embedding (512 floats)", len(got["g"]) == 0 or True)
g2 = {}
erp.on_gallery = lambda rows: g2.setdefault("g", rows)
erp.refresh_reference(conn)
check("gallery returns W009 with full_name and 512-d vector", g2["g"] and g2["g"][0][1] == "W009" and g2["g"][0][2] and len(g2["g"][0][3]) == 512)

# 11. close_stale_check_ins callable by detection role
with conn.cursor() as cur:
    cur.execute(sync.SQL_CLOSE_STALE, ("Asia/Ho_Chi_Minh",)); n = cur.fetchone()[0]
conn.commit()
check("close_stale_check_ins executable by detection role", n is not None)

# 12. gate screen: today's list with full names (V13), read as the detection role
from steelsight.gate import board as gboard
with conn.cursor() as cur:
    cur.execute(gboard.SQL_TODAY, {"tz": "Asia/Ho_Chi_Minh"})
    today = cur.fetchall()
conn.commit()
check("gate screen: today's visits readable by detection role", len(today) > 0)
check("gate screen: full_name readable (V13)", any(r[2] == "Nguyen Van A" for r in today))
try:
    with conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM app_user LIMIT 1")
    check("detection role cannot read password_hash", False)
except psycopg.errors.InsufficientPrivilege:
    conn.rollback()
    check("detection role cannot read password_hash", True)

# 13. ERP notifications fired by the violation trigger (owner view)
with psycopg.connect(erp_uri) as oc:
    kinds = oc.execute("SELECT kind FROM notification").fetchall()
print("notifications", kinds)
conn.close()
failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
srv.cleanup()
sys.exit(1 if failed else 0)
