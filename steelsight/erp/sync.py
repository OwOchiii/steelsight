"""
Đồng bộ với ERP Steelsight qua Supabase.

  ErpSync (thread "erp-sync"):
    - đẩy làn "db" của outbox lên PostgreSQL (psycopg, session pooler, vai trò steelsight_detection):
        violation  -> tải ảnh lên Storage rồi INSERT violation
        gate_in    -> close_stale_check_ins(), đóng lượt cũ còn mở, đổi liên kết áo, INSERT check_in
        gate_out   -> check_out_at + unlinked_at
    - mỗi REFERENCE_REFRESH_SECONDS: nạp camera, áo, gallery khuôn mặt, liên kết áo đang hoạt động
    - mỗi CLOSE_STALE_INTERVAL_SECONDS: SELECT close_stale_check_ins(<múi giờ site>)
    - mỗi ENROLL_POLL_SECONDS: xử lý face_embedding PENDING (tải ảnh, tính embedding, READY/FAILED)
  ApiLane (thread "erp-api"): đẩy làn "api" (cảnh báo dồn dập) tới POST /api/v1/detection/alerts.

Câu lệnh SQL chỉ dùng cột mà vai trò steelsight_detection được GRANT (V1/V2 của ERP).
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Dict, List, Optional

from steelsight.core import config
from steelsight.erp.mapping import vest_key


class PermanentError(Exception):
    """ERP từ chối dữ liệu — thử lại cũng vô ích; đánh dấu failed và đi tiếp."""


class TransientError(Exception):
    """Mất mạng / timeout / ERP đang ngủ — giữ sự kiện, thử lại sau."""


# ---------------------------------------------------------------------------
# Supabase Storage + ERP REST
# ---------------------------------------------------------------------------
def _http(req: urllib.request.Request, timeout: float):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        return e.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TransientError(f"mạng: {e}")


def _classify(status: int, body: bytes, what: str):
    if 200 <= status < 300:
        return
    msg = f"{what}: HTTP {status} {body[:200].decode('utf-8', 'replace')}"
    if status in (408, 425, 429) or status >= 500:
        raise TransientError(msg)
    raise PermanentError(msg)


class StorageClient:
    def __init__(self, url: str, key: str):
        self.base = url.rstrip("/")
        self.key = key

    def _req(self, method: str, bucket: str, obj: str, data: Optional[bytes] = None,
             headers: Optional[dict] = None) -> urllib.request.Request:
        path = urllib.parse.quote(f"{bucket}/{obj}")
        h = {"Authorization": f"Bearer {self.key}", "apikey": self.key}
        h.update(headers or {})
        return urllib.request.Request(f"{self.base}/storage/v1/object/{path}", data=data,
                                      method=method, headers=h)

    def ensure_bucket(self, bucket: str):
        """Tạo bucket PRIVATE nếu chưa có (ERP chỉ hướng dẫn tạo ticket-photos và face-photos)."""
        h = {"Authorization": f"Bearer {self.key}", "apikey": self.key}
        name = urllib.parse.quote(bucket, safe="")
        status, body = _http(urllib.request.Request(
            f"{self.base}/storage/v1/bucket/{name}", headers=h), timeout=15)
        if 200 <= status < 300:
            return
        data = json.dumps({"id": bucket, "name": bucket, "public": False}).encode("utf-8")
        status, body = _http(urllib.request.Request(
            f"{self.base}/storage/v1/bucket", data=data, method="POST",
            headers={**h, "Content-Type": "application/json"}), timeout=15)
        if status == 409 or b"already exists" in body.lower() or b"duplicate" in body.lower():
            return
        _classify(status, body, f"Storage tạo bucket {bucket}")

    def upload(self, bucket: str, obj: str, local_path: str):
        with open(local_path, "rb") as f:
            data = f.read()
        req = self._req("POST", bucket, obj, data,
                        {"Content-Type": "image/jpeg", "x-upsert": "true"})
        status, body = _http(req, timeout=30)
        _classify(status, body, "Storage upload")

    def download(self, bucket: str, obj: str) -> bytes:
        status, body = _http(self._req("GET", bucket, obj), timeout=30)
        _classify(status, body, "Storage download")
        return body


def post_alert(payload: dict):
    """POST /api/v1/detection/alerts. 201 = tạo, 200 = gửi lặp (eventId đã có)."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        config.ERP_API_URL.rstrip("/") + "/api/v1/detection/alerts", data=data, method="POST",
        headers={"Content-Type": "application/json", "X-Api-Key": config.DETECTION_API_KEY})
    status, body = _http(req, timeout=float(config.ALERT_TIMEOUT_SECONDS))
    if status in (401, 403):
        # Sai / thiếu API key: lỗi cấu hình -> thử lại (không mất cảnh báo) khi đã sửa key.
        raise TransientError(f"ERP API từ chối key: HTTP {status}")
    _classify(status, body, "ERP alert")


# ---------------------------------------------------------------------------
# SQL (chỉ cột được GRANT cho steelsight_detection)
# ---------------------------------------------------------------------------
SQL_VIOLATION = """
INSERT INTO violation (user_id, ppe_linking_id, camera_id, violation_type, detected_at,
                       confidence, snapshot_path, box_x, box_y, box_w, box_h, event_id)
SELECT %(user_id)s::bigint,
       COALESCE(%(link_id)s::bigint,
                (SELECT l.id FROM ppe_linking l WHERE l.event_id = %(link_event_id)s::uuid)),
       c.id, %(violation_type)s, %(detected_at)s::timestamptz, %(confidence)s,
       %(snapshot_path)s, %(box_x)s, %(box_y)s, %(box_w)s, %(box_h)s, %(event_id)s::uuid
FROM camera c
WHERE c.camera_code = %(camera_code)s
ON CONFLICT (event_id) DO NOTHING
"""

SQL_EXISTS = {
    "violation": "SELECT 1 FROM violation WHERE event_id = %s::uuid",
    "check_in": "SELECT 1 FROM check_in WHERE event_id = %s::uuid",
}

SQL_CLOSE_STALE = "SELECT close_stale_check_ins(%s)"

# Lượt cũ còn mở (công nhân ra mà không đọc được) -> đóng ước lượng tại giờ vào mới.
SQL_CLOSE_OPEN_VISIT = """
UPDATE check_in
SET check_out_at = GREATEST(%(at)s::timestamptz, check_in_at + interval '1 minute'),
    auto_closed = true
WHERE user_id = %(user_id)s AND check_out_at IS NULL AND check_in_at < %(at)s::timestamptz
"""

# Số áo đọc bằng OCR chỉ có chữ số -> so theo CHỮ SỐ của vest_code ('V-012' khớp '12').
SQL_VEST_ID = """
SELECT id FROM ppe_vest
WHERE COALESCE(NULLIF(ltrim(regexp_replace(vest_code, '\\D', '', 'g'), '0'), ''),
               CASE WHEN regexp_replace(vest_code, '\\D', '', 'g') <> '' THEN '0' END) = %s
ORDER BY id LIMIT 1
"""

SQL_END_LINKS = """
UPDATE ppe_linking
SET unlinked_at = GREATEST(%(at)s::timestamptz, linked_at + interval '1 second')
WHERE unlinked_at IS NULL AND (user_id = %(user_id)s OR ppe_vest_id = %(vest_id)s)
"""

SQL_INSERT_LINK = """
INSERT INTO ppe_linking (ppe_vest_id, user_id, linked_at, event_id)
VALUES (%(vest_id)s, %(user_id)s, %(at)s::timestamptz, %(link_event_id)s::uuid)
ON CONFLICT (event_id) DO NOTHING
"""

SQL_LINK_BY_EVENT = "SELECT id FROM ppe_linking WHERE event_id = %s::uuid"

# Ca của chính công nhân: đang diễn ra, hoặc sắp bắt đầu trong SHIFT_EARLY.
SQL_INSERT_CHECK_IN = """
INSERT INTO check_in (user_id, shift_id, zone_id, camera_id, ppe_linking_id, check_in_at,
                      method, face_similarity, snapshot_path, note, event_id)
VALUES (
  %(user_id)s,
  (SELECT s.id FROM shift s
    WHERE s.user_id = %(user_id)s AND s.status <> 'CANCELLED'
      AND %(at)s::timestamptz >= s.start_at - %(shift_early)s::interval
      AND %(at)s::timestamptz < s.end_at
    ORDER BY abs(extract(epoch FROM s.start_at - %(at)s::timestamptz)) LIMIT 1),
  (SELECT zone_id FROM camera WHERE camera_code = %(camera_code)s),
  (SELECT id FROM camera WHERE camera_code = %(camera_code)s),
  %(link_id)s, %(at)s::timestamptz, 'FACE', %(face_similarity)s, %(snapshot_path)s,
  %(note)s, %(event_id)s::uuid)
ON CONFLICT (event_id) DO NOTHING
"""

SQL_CHECK_OUT = """
UPDATE check_in
SET check_out_at = GREATEST(%(at)s::timestamptz, check_in_at + interval '1 second')
WHERE user_id = %(user_id)s AND check_out_at IS NULL AND check_in_at <= %(at)s::timestamptz
RETURNING id
"""

SQL_UNLINK = """
UPDATE ppe_linking
SET unlinked_at = GREATEST(%(at)s::timestamptz, linked_at + interval '1 second')
WHERE user_id = %(user_id)s AND unlinked_at IS NULL AND linked_at <= %(at)s::timestamptz
"""

SQL_REF_CAMERAS = "SELECT camera_code, id, zone_id FROM camera"
SQL_REF_VESTS = "SELECT id, vest_code FROM ppe_vest"
_SQL_REF_GALLERY = """
SELECT fe.user_id, u.employee_code, {name} AS full_name, fe.embedding::text
FROM face_embedding fe JOIN app_user u ON u.id = fe.user_id
WHERE fe.status = 'READY' AND fe.model_name = %s AND u.is_active AND u.deleted_at IS NULL
"""
# full_name cần GRANT của ERP V13; thiếu quyền -> lùi về chỉ employee_code.
SQL_REF_GALLERY = _SQL_REF_GALLERY.format(name="u.full_name")
SQL_REF_GALLERY_NO_NAME = _SQL_REF_GALLERY.format(name="NULL::text")
SQL_REF_LINKS = """
SELECT l.id, l.event_id::text, v.vest_code, l.user_id, u.employee_code, l.linked_at
FROM ppe_linking l JOIN ppe_vest v ON v.id = l.ppe_vest_id JOIN app_user u ON u.id = l.user_id
WHERE l.unlinked_at IS NULL
"""
SQL_PENDING_FACES = """
SELECT id, user_id, source_file_path FROM face_embedding
WHERE status = 'PENDING' ORDER BY updated_at LIMIT 5
"""
SQL_FACE_READY = """
UPDATE face_embedding SET status = 'READY', embedding = %s::vector, model_name = %s,
                          error_message = NULL
WHERE id = %s AND status = 'PENDING' AND source_file_path = %s
"""
SQL_FACE_FAILED = """
UPDATE face_embedding SET status = 'FAILED', error_message = %s
WHERE id = %s AND status = 'PENDING' AND source_file_path = %s
"""

def checkout_object(at_iso: str, check_in_id) -> str:
    """Đường dẫn ảnh check-out trong bucket: check-outs/<YYYY-MM-DD giờ site>/<check_in.id>.jpg."""
    return f"check-outs/{str(at_iso)[:10]}/{int(check_in_id)}.jpg"


SHIFT_EARLY = "2 hours"     # vào sớm tối đa ngần này trước giờ bắt đầu ca vẫn gắn vào ca đó


def is_transient_db_error(e: Exception) -> bool:
    try:
        import psycopg
    except ImportError:
        return True
    return isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError))


# ---------------------------------------------------------------------------
class ErpReference:
    """Dữ liệu tham chiếu nạp từ ERP (đọc từ nhiều thread — gán nguyên khối)."""

    def __init__(self):
        self.cameras: Dict[str, dict] = {}       # camera_code -> {id, zone_id}
        self.vests: Dict[str, dict] = {}         # vest_key -> {id, vest_code}
        self.loaded_at: float = 0.0

    def vest(self, number) -> Optional[dict]:
        return self.vests.get(vest_key(number))

    def has_camera(self, code: str) -> bool:
        return code in self.cameras


class ErpSync:
    def __init__(self, outbox, reference: ErpReference, *,
                 on_gallery: Optional[Callable[[List[tuple]], None]] = None,
                 on_links: Optional[Callable[[List[tuple]], None]] = None,
                 embedder: Optional[Callable] = None, bus=None):
        self.outbox = outbox
        self.ref = reference
        self.on_gallery = on_gallery     # rows (user_id, employee_code, full_name|None, [512 float])
        self.on_links = on_links         # rows (link_id, event_id, vest_code, user_id, code, linked_at)
        self.embedder = embedder         # (img_bgr, user_id) -> (vec|None, error|None)
        self.bus = bus
        self._conn = None
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self._due = {"ref": 0.0, "stale": 0.0, "enroll": 0.0}
        self._gallery_has_name = True
        self._retry_delay = 1.0
        self._buckets_ok: set = set()    # bucket đã kiểm tra / tạo trong lần chạy này
        self.state = "off"               # off | connecting | online | offline
        self.last_error = ""
        self.api_error = ""
        self.last_sync_at: Optional[float] = None
        self.synced_count = 0

    # ------------------------------------------------------------------ vòng đời
    def start(self):
        self._stop.clear()
        for name, target in (("erp-sync", self._db_loop), ("erp-api", self._api_loop)):
            t = threading.Thread(target=target, daemon=True, name=name)
            t.start()
            self._threads.append(t)

    def stop(self):
        self._stop.set()
        self.outbox.wake()
        for t in self._threads:
            t.join(timeout=3.0)
        self._threads.clear()
        self._close()

    def refresh_now(self):
        self._due["ref"] = 0.0
        self._due["enroll"] = 0.0      # xử lý luôn ảnh đăng ký PENDING, không đợi ENROLL_POLL_SECONDS
        self.outbox.wake()

    def status(self) -> dict:
        counts = {}
        try:
            counts = self.outbox.counts()
            counts["pending_db"] = self.outbox.pending("db")
            counts["pending_api"] = self.outbox.pending("api")
        except Exception:
            pass
        return {"enabled": bool(config.ERP_SYNC_ENABLED), "configured": config.erp_configured(),
                "storage": config.erp_storage_ready(), "api": config.erp_api_ready(),
                "state": self.state, "error": self.last_error, "api_error": self.api_error,
                "last_sync_at": self.last_sync_at, "synced": self.synced_count,
                "cameras": len(self.ref.cameras), "vests": len(self.ref.vests),
                "outbox": counts}

    # ------------------------------------------------------------------ kết nối
    def _connect(self):
        if self._conn is not None and not self._conn.closed:
            return self._conn
        import psycopg
        self.state = "connecting"
        params = dict(config.erp_db_params() or {})
        self._conn = psycopg.connect(params.pop("conninfo", ""), connect_timeout=10,
                                     application_name="steelsight-detection", **params)
        self.state = "online"
        return self._conn

    def _close(self):
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:
            pass
        self._conn = None

    def _offline(self, err: Exception):
        self.state = "offline"
        self.last_error = str(err)[:300]
        self._close()

    # ------------------------------------------------------------------ làn db
    def _db_loop(self):
        while not self._stop.is_set():
            if not config.erp_configured():
                self.state = "off"
                self.outbox.wait(2.0)
                continue
            try:
                conn = self._connect()
                self._drain_db(conn)
                self._timers(conn)
                self._retry_delay = 1.0
            except Exception as e:
                if is_transient_db_error(e) or isinstance(e, TransientError):
                    self._offline(e)
                    self._stop.wait(self._retry_delay)
                    self._retry_delay = min(float(config.SYNC_RETRY_MAX_SECONDS),
                                            self._retry_delay * 2)
                    continue
                self.last_error = str(e)[:300]
                print(f"[ERP] lỗi: {e}")
                try:
                    if self._conn is not None:
                        self._conn.rollback()
                except Exception:
                    self._close()
            self.outbox.wait(1.0)

    def _drain_db(self, conn, budget: int = 100):
        for _ in range(budget):
            item = self.outbox.head("db")
            if item is None:
                return
            try:
                self.apply(conn, item)
            except PermanentError as e:
                conn.rollback()
                self.outbox.mark_failed(item["seq"], str(e))
                self.last_error = f"{item['kind']}: {e}"[:300]
                print(f"[ERP] bỏ sự kiện {item['kind']} {item['event_id']}: {e}")
                continue
            except TransientError as e:
                conn.rollback()
                self.outbox.mark_retry(item["seq"], str(e), self._retry_delay)
                raise
            except Exception as e:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if is_transient_db_error(e):
                    self.outbox.mark_retry(item["seq"], str(e), self._retry_delay)
                    raise
                # Lỗi CSDL khác (ràng buộc, quyền, trigger RAISE): dữ liệu bị từ chối.
                self.outbox.mark_failed(item["seq"], f"{type(e).__name__}: {e}")
                self.last_error = f"{item['kind']}: {e}"[:300]
                print(f"[ERP] ERP từ chối {item['kind']} {item['event_id']}: {e}")
                continue
            self.outbox.mark_done(item["seq"])
            self.synced_count += 1
            self.last_sync_at = time.time()
            self.last_error = ""

    def apply(self, conn, item: dict):
        """Áp 1 sự kiện trong MỘT transaction (commit ở đây). Public để test với CSDL thật."""
        kind, p, eid = item["kind"], item["payload"], item["event_id"]
        handler = {"violation": self._violation, "gate_in": self._gate_in,
                   "gate_out": self._gate_out}.get(kind)
        if handler is None:
            raise PermanentError(f"loại sự kiện không hỗ trợ: {kind}")
        handler(conn, p, eid)
        conn.commit()

    def _upload(self, local_path: Optional[str], obj: Optional[str]):
        if not obj or not local_path or not os.path.isfile(local_path):
            return
        if not config.erp_storage_ready():
            return          # chưa cấu hình Storage: vẫn ghi dòng, ảnh sẽ thiếu bên ERP
        client = StorageClient(config.SUPABASE_URL, config.SUPABASE_SERVICE_KEY)
        bucket = config.SNAPSHOT_BUCKET
        if bucket not in self._buckets_ok:
            client.ensure_bucket(bucket)
            self._buckets_ok.add(bucket)
        client.upload(bucket, obj, local_path)

    def _exists(self, conn, table: str, eid: str) -> bool:
        with conn.cursor() as cur:
            cur.execute(SQL_EXISTS[table], (eid,))
            return cur.fetchone() is not None

    def _violation(self, conn, p: dict, eid: str):
        if self._exists(conn, "violation", eid):
            return
        self._upload(p.get("local_snapshot"), p.get("snapshot_path"))
        params = {k: p.get(k) for k in ("user_id", "link_id", "link_event_id", "violation_type",
                                        "detected_at", "confidence", "snapshot_path", "box_x",
                                        "box_y", "box_w", "box_h", "camera_code")}
        params["event_id"] = eid
        with conn.cursor() as cur:
            cur.execute(SQL_VIOLATION, params)
            inserted = cur.rowcount
        if inserted == 0 and not self._exists(conn, "violation", eid):
            raise PermanentError(f"mã camera '{p.get('camera_code')}' không có trong bảng camera")

    def _gate_in(self, conn, p: dict, eid: str):
        if self._exists(conn, "check_in", eid):
            return
        self._upload(p.get("local_snapshot"), p.get("snapshot_path"))
        at, uid = p["at"], int(p["user_id"])
        with conn.cursor() as cur:
            cur.execute(SQL_CLOSE_STALE, (config.SITE_TIME_ZONE,))
            cur.execute(SQL_CLOSE_OPEN_VISIT, {"at": at, "user_id": uid})
            link_id, vest_id = None, None
            key = vest_key(p.get("vest_code"))
            if key:
                cur.execute(SQL_VEST_ID, (key,))
                row = cur.fetchone()
                vest_id = row[0] if row is not None else None
            # Lượt mới = liên kết mới: luôn kết thúc liên kết cũ của công nhân (và của áo này),
            # kể cả khi vào mà không đọc được số áo — khớp với LinkBook cục bộ.
            cur.execute(SQL_END_LINKS, {"at": at, "user_id": uid, "vest_id": vest_id})
            if vest_id is not None:
                cur.execute(SQL_INSERT_LINK, {"vest_id": vest_id, "user_id": uid, "at": at,
                                              "link_event_id": p["link_event_id"]})
                cur.execute(SQL_LINK_BY_EVENT, (p["link_event_id"],))
                got = cur.fetchone()
                link_id = got[0] if got else None
            cur.execute(SQL_INSERT_CHECK_IN, {
                "user_id": uid, "at": at, "shift_early": SHIFT_EARLY,
                "camera_code": p.get("camera_code"), "link_id": link_id,
                "face_similarity": p.get("face_similarity"),
                "snapshot_path": p.get("snapshot_path") if config.erp_storage_ready() else None,
                "note": p.get("note"), "event_id": eid})

    def _gate_out(self, conn, p: dict, eid: str):
        params = {"at": p["at"], "user_id": int(p["user_id"])}
        with conn.cursor() as cur:
            cur.execute(SQL_CHECK_OUT, params)
            closed = cur.fetchall() or []
            cur.execute(SQL_UNLINK, params)
        # Ảnh check-out: check_in không có cột cho ảnh này -> chỉ tải lên Storage tại đường dẫn
        # cố định check-outs/<ngày>/<check_in.id>.jpg để ERP tìm được sau. Ảnh lỗi (bị từ chối)
        # không được làm mất lượt ra; lỗi mạng thì thử lại cả sự kiện.
        if closed and p.get("local_snapshot"):
            obj = checkout_object(p["at"], closed[0][0])
            try:
                self._upload(p["local_snapshot"], obj)
            except PermanentError as e:
                print(f"[ERP] ảnh check-out {obj} không tải lên được: {e}")

    # ------------------------------------------------------------------ định kỳ
    def _timers(self, conn):
        now = time.time()
        if now >= self._due["ref"]:
            self._due["ref"] = now + float(config.REFERENCE_REFRESH_SECONDS)
            self.refresh_reference(conn)
        if now >= self._due["stale"]:
            self._due["stale"] = now + float(config.CLOSE_STALE_INTERVAL_SECONDS)
            with conn.cursor() as cur:
                cur.execute(SQL_CLOSE_STALE, (config.SITE_TIME_ZONE,))
                n = cur.fetchone()[0]
            conn.commit()
            if n:
                print(f"[ERP] close_stale_check_ins đóng {n} lượt")
        if self.embedder is not None and now >= self._due["enroll"]:
            self._due["enroll"] = now + float(config.ENROLL_POLL_SECONDS)
            self.process_enrolments(conn)

    def refresh_reference(self, conn):
        with conn.cursor() as cur:
            cur.execute(SQL_REF_CAMERAS)
            cams = {code: {"id": cid, "zone_id": zid} for code, cid, zid in cur.fetchall()}
            cur.execute(SQL_REF_VESTS)
            vests = {}
            for vid, code in cur.fetchall():
                k = vest_key(code)
                if k:
                    vests[k] = {"id": vid, "vest_code": code}
            gallery = []
            for uid, code, name, emb in self._gallery_rows(conn, cur):
                try:
                    gallery.append((int(uid), code, name, json.loads(emb)))
                except Exception:
                    continue
            cur.execute(SQL_REF_LINKS)
            links = cur.fetchall()
        conn.commit()
        self.ref.cameras, self.ref.vests, self.ref.loaded_at = cams, vests, time.time()
        if self.on_gallery:
            self.on_gallery(gallery)
        # Chỉ lấy liên kết của ERP khi không còn sự kiện cổng chờ gửi (nếu không, ERP còn cũ).
        if self.on_links and self.outbox.pending("db") == 0:
            self.on_links(links)

    def _gallery_rows(self, conn, cur):
        """Embedding READY kèm họ tên; vai trò chưa được GRANT full_name -> chỉ mã nhân viên."""
        if self._gallery_has_name:
            try:
                with conn.transaction():
                    cur.execute(SQL_REF_GALLERY, (config.FACE_MODEL_PACK,))
                    return cur.fetchall()
            except Exception as e:
                import psycopg
                if not isinstance(e, psycopg.errors.InsufficientPrivilege):
                    raise
                self._gallery_has_name = False
                print("[ERP] vai trò detection chưa được đọc app_user.full_name — hiển thị mã nhân viên")
        cur.execute(SQL_REF_GALLERY_NO_NAME, (config.FACE_MODEL_PACK,))
        return cur.fetchall()

    def process_enrolments(self, conn):
        with conn.cursor() as cur:
            cur.execute(SQL_PENDING_FACES)
            rows = cur.fetchall()
        conn.commit()
        changed = False
        for fid, uid, src in rows:
            try:
                img = self._load_photo(src)
            except TransientError as e:
                print(f"[ERP] ảnh đăng ký user {uid}: {e} — thử lại sau")
                continue
            except PermanentError as e:
                vec, err = None, f"Không tải được ảnh: {e}"[:300]
            else:
                vec, err = (self.embedder(img, uid) if img is not None
                            else (None, "Ảnh không đọc được"))
            with conn.cursor() as cur:
                if vec is not None:
                    lit = "[" + ",".join(f"{float(x):.7f}" for x in vec) + "]"
                    cur.execute(SQL_FACE_READY, (lit, config.FACE_MODEL_PACK, fid, src))
                    changed = True
                else:
                    cur.execute(SQL_FACE_FAILED, (err or "Không tìm thấy khuôn mặt", fid, src))
            conn.commit()
        if changed:
            self.refresh_reference(conn)

    def _load_photo(self, src: str):
        import cv2
        import numpy as np
        if src and os.path.isfile(src):            # máy dev: ERP lưu ảnh trên đĩa local
            return cv2.imread(src)
        if not config.erp_storage_ready():
            raise TransientError("chưa cấu hình Supabase Storage")
        raw = StorageClient(config.SUPABASE_URL, config.SUPABASE_SERVICE_KEY).download(
            config.FACE_PHOTO_BUCKET, src)
        return cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)

    # ------------------------------------------------------------------ làn api
    def _api_loop(self):
        delay = 2.0
        while not self._stop.is_set():
            if not (config.ERP_SYNC_ENABLED and config.erp_api_ready()):
                self._stop.wait(5.0)
                continue
            item = self.outbox.head("api")
            if item is None:
                self._stop.wait(1.0)
                continue
            try:
                if item["kind"] != "alert":
                    raise PermanentError(f"loại sự kiện không hỗ trợ: {item['kind']}")
                post_alert({**item["payload"], "eventId": item["event_id"]})
            except PermanentError as e:
                self.outbox.mark_failed(item["seq"], str(e))
                self.api_error = str(e)[:300]
            except Exception as e:
                self.outbox.mark_retry(item["seq"], str(e), delay)
                self.api_error = str(e)[:300]
                delay = min(float(config.SYNC_RETRY_MAX_SECONDS), delay * 2)
            else:
                self.outbox.mark_done(item["seq"])
                self.api_error = ""
                delay = 2.0
