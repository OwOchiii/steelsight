"""
Đồng bộ với ERP Steelsight qua Supabase.

  ErpSync (thread "erp-sync"):
    - đẩy làn "db" của outbox lên PostgreSQL (psycopg, session pooler, vai trò steelsight_detection):
        violation  -> tải ảnh lên Storage rồi INSERT violation (gợi ý người, không gán người)
        gate_in    -> close_stale_check_ins(), đóng lượt cũ còn mở, INSERT check_in
        gate_out   -> check_out_at
    - mỗi REFERENCE_REFRESH_SECONDS: nạp camera và gallery khuôn mặt
    - mỗi CLOSE_STALE_INTERVAL_SECONDS: SELECT close_stale_check_ins(<múi giờ site>)
    - mỗi ENROLL_POLL_SECONDS: xử lý face_embedding PENDING (tải ảnh, tính embedding, READY/FAILED)

Theo SRS 23/11/2026 (docs ERP: detection-app-contract.md):
  - mỗi vi phạm bắt đầu PENDING_REVIEW, không có người; app chỉ gửi gợi ý (BR-47, BR-48);
  - không cảnh báo dồn dập (CR-02): trigger ERP báo HSE trực ca cho TỪNG vi phạm (BR-54);
  - không liên kết áo (CR-01), không Telegram: ERP gửi mọi thông báo (web, rồi Zalo, BR-15).

Câu lệnh SQL chỉ dùng cột mà vai trò steelsight_detection được GRANT.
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


# ---------------------------------------------------------------------------
# SQL (chỉ cột được GRANT cho steelsight_detection)
# ---------------------------------------------------------------------------
SQL_VIOLATION = """
INSERT INTO violation (suggested_user_id, suggestion_similarity, camera_id, violation_type,
                       detected_at, confidence, snapshot_path, box_x, box_y, box_w, box_h, event_id)
SELECT %(suggested_user_id)s::bigint, %(suggestion_similarity)s,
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

SQL_INSERT_CHECK_IN = """
INSERT INTO check_in (user_id, shift_id, zone_id, camera_id, check_in_at,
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
  %(at)s::timestamptz, 'FACE', %(face_similarity)s, %(snapshot_path)s,
  %(note)s, %(event_id)s::uuid)
ON CONFLICT (event_id) DO NOTHING
"""

SQL_CHECK_OUT = """
UPDATE check_in
SET check_out_at = GREATEST(%(at)s::timestamptz, check_in_at + interval '1 second')
WHERE user_id = %(user_id)s AND check_out_at IS NULL AND check_in_at <= %(at)s::timestamptz
RETURNING id
"""

# Ca hôm qua..ngày mai (đủ cho ca qua nửa đêm) để máy quét biết ai có ca, giờ chấm công vào / ra.
SQL_REF_SHIFTS = """
SELECT user_id, start_at, end_at FROM shift
WHERE status <> 'CANCELLED' AND end_at > now() - interval '1 day' AND start_at < now() + interval '1 day'
ORDER BY start_at
"""
# Ca có yêu cầu nghỉ phép đang chờ hoặc đã duyệt (hàm ERP V33, không đọc bảng ticket): máy quét cho những
# người này chấm công ra trước giờ hết ca. Duyệt có lương / không lương / từ chối là việc của Admin.
SQL_REF_TIME_OFF = """
SELECT s.user_id, s.start_at, s.end_at FROM shift s WHERE s.id IN (SELECT time_off_shift_ids())
"""
SQL_REF_CAMERAS = ("SELECT c.camera_code, c.id, c.zone_id, z.name "
                   "FROM camera c JOIN zone z ON z.id = c.zone_id")
_SQL_REF_GALLERY = """
SELECT fe.user_id, u.employee_code, {name} AS full_name, fe.embedding::text
FROM face_embedding fe JOIN app_user u ON u.id = fe.user_id
WHERE fe.status = 'READY' AND fe.model_name = %s AND u.is_active AND u.deleted_at IS NULL
"""
# full_name cần GRANT của ERP V13; thiếu quyền -> lùi về chỉ employee_code.
SQL_REF_GALLERY = _SQL_REF_GALLERY.format(name="u.full_name")
SQL_REF_GALLERY_NO_NAME = _SQL_REF_GALLERY.format(name="NULL::text")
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


SHIFT_EARLY = "60 minutes"  # vào sớm tối đa ngần này trước giờ bắt đầu ca vẫn gắn vào ca đó (BR-30)


def _local(t):
    """timestamptz -> giờ máy không múi giờ, so được với datetime.now()."""
    return t.astimezone().replace(tzinfo=None) if getattr(t, "tzinfo", None) else t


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
        self.cameras: Dict[str, dict] = {}       # camera_code -> {id, zone_id, zone_name}
        self.shifts: Dict[int, list] = {}        # user_id -> [(bắt đầu, kết thúc)] giờ máy, không múi giờ
        self.time_off: Dict[int, set] = {}       # user_id -> {(bắt đầu, kết thúc)} ca có yêu cầu nghỉ phép
        self.loaded_at: float = 0.0

    def has_camera(self, code: str) -> bool:
        return code in self.cameras

    def zone_of(self, code) -> Optional[str]:
        """Tên khu vực ERP của camera (theo mã camera); None khi chưa nạp / không có trên ERP."""
        return (self.cameras.get(str(code or "").strip()) or {}).get("zone_name")

    def has_time_off(self, user_id, shift) -> bool:
        """Người này đã gửi yêu cầu nghỉ phép (chờ duyệt hoặc đã duyệt) cho ca (bắt đầu, kết thúc) chưa."""
        try:
            return tuple(shift) in self.time_off.get(int(user_id), set())
        except (TypeError, ValueError):
            return False

    def shifts_of(self, user_id) -> list:
        """Ca (không huỷ) của người này từ hôm qua tới ngày mai, theo giờ bắt đầu."""
        try:
            return self.shifts.get(int(user_id), [])
        except (TypeError, ValueError):
            return []


class ErpSync:
    """Thread nền nối app với ERP: gửi outbox lên, kéo camera / khuôn mặt / ca làm về."""
    def __init__(self, outbox, reference: ErpReference, *,
                 on_gallery: Optional[Callable[[List[tuple]], None]] = None,
                 embedder: Optional[Callable] = None, bus=None):
        """outbox     : hàng đợi sự kiện chờ gửi
        reference  : ErpReference — nơi cất camera, ca làm, nghỉ phép kéo về
        on_gallery : hàm nhận danh sách khuôn mặt mới (AppState._gallery_from_erp)
        embedder   : hàm đổi ảnh đăng ký thành 512 số (FaceService.embed_photo)
        bus        : EventBus
        """
        self.outbox = outbox
        self.ref = reference
        self.on_gallery = on_gallery     # rows (user_id, employee_code, full_name|None, [512 float])
        self.embedder = embedder         # (img_bgr, user_id) -> (vec|None, error|None)
        self.bus = bus
        self._conn = None  # kết nối PostgreSQL; None = chưa nối / đã mất
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []  # thread erp-sync
        # việc định kỳ -> giờ chạy kế tiếp (0.0 = chạy ngay)
        self._due = {"ref": 0.0, "stale": 0.0, "enroll": 0.0, "time_off": 0.0}
        self._time_off_supported = True  # ERP trước V33 không có time_off_shift_ids()
        self._gallery_has_name = True  # False = ERP không cho đọc họ tên, dùng mã nhân viên
        self._retry_delay = 1.0  # mất mạng: chờ 1, 2, 4... giây, tối đa SYNC_RETRY_MAX_SECONDS
        self._buckets_ok: set = set()    # bucket đã kiểm tra / tạo trong lần chạy này
        self.state = "off"               # off | connecting | online | offline
        self.last_error = ""  # lỗi gần nhất, hiện ở Cài đặt
        self.last_sync_at: Optional[float] = None  # lúc gửi thành công gần nhất
        self.synced_count = 0  # số sự kiện đã gửi từ lúc mở app

    # ------------------------------------------------------------------ vòng đời
    def start(self):
        self._stop.clear()
        try:
            n = self.outbox.discard_retired_lanes()
            if n:
                print(f"[ERP] bỏ {n} sự kiện cảnh báo dồn dập / Telegram của bản cũ")
        except Exception as e:
            print(f"[ERP] không dọn được làn cũ: {e}")
        t = threading.Thread(target=self._db_loop, daemon=True, name="erp-sync")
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

    def refresh_time_off_now(self):
        """Máy quét vừa chặn một lượt ra sớm: nạp lại ngay, người vừa gửi yêu cầu nghỉ phép quét lại là được."""
        self._due["time_off"] = 0.0
        self.outbox.wake()

    def status(self) -> dict:
        counts = {}
        try:
            counts = self.outbox.counts()
            counts["pending_db"] = self.outbox.pending("db")
        except Exception:
            pass
        return {"enabled": bool(config.ERP_SYNC_ENABLED), "configured": config.erp_configured(),
                "storage": config.erp_storage_ready(),
                "state": self.state, "error": self.last_error,
                "last_sync_at": self.last_sync_at, "synced": self.synced_count,
                "cameras": len(self.ref.cameras), "outbox": counts}

    # ------------------------------------------------------------------ kết nối
    def _connect(self):
        if self._conn is not None and not self._conn.closed:
            return self._conn
        import psycopg
        self.state = "connecting"
        params = dict(config.erp_db_params() or {})
        from steelsight.gate.board import DEAD_LINK
        self._conn = psycopg.connect(params.pop("conninfo", ""), connect_timeout=10,
                                     application_name="steelsight-detection", **{**DEAD_LINK, **params})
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
        """Vòng lặp của thread: kết nối -> việc định kỳ (_timers) -> gửi hàng đợi (_drain_db) -> chờ."""
        while not self._stop.is_set():
            if not config.erp_configured():
                self.state = "off"
                self.outbox.wait(2.0)
                continue
            try:
                conn = self._connect()
                # Camera / gallery khuôn mặt TRƯỚC hàng đợi: hàng đợi dài (vd vài trăm vi phạm
                # tải ảnh lên) hay một lỗi mạng khi gửi không được làm app mãi không nạp được gallery.
                self._timers(conn)
                self._drain_db(conn)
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
        """Gửi lần lượt tối đa budget sự kiện, cũ trước mới sau. conn = kết nối PostgreSQL."""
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
        """Áp 1 sự kiện trong MỘT transaction (commit ở đây). Public để test với CSDL thật.

        item = kết quả Outbox.head(). Gọi _violation / _gate_in / _gate_out tuỳ item["kind"].
        """
        kind, p, eid = item["kind"], item["payload"], item["event_id"]
        if kind == "vest_fix":
            return                      # bản cũ: sửa số áo — ERP không còn liên kết áo (CR-01)
        handler = {"violation": self._violation, "gate_in": self._gate_in,
                   "gate_out": self._gate_out}.get(kind)
        if handler is None:
            raise PermanentError(f"loại sự kiện không hỗ trợ: {kind}")
        handler(conn, p, eid)
        conn.commit()

    def _upload(self, local_path: Optional[str], obj: Optional[str]):
        """Tải ảnh local_path trên máy lên Supabase Storage tại đường dẫn obj. Thiếu ảnh thì bỏ qua."""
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
        """Ghi một dòng vào bảng violation của ERP. p = payload từ violation_rows(); eid = event_id."""
        if self._exists(conn, "violation", eid):
            return
        self._upload(p.get("local_snapshot"), p.get("snapshot_path"))
        params = {k: p.get(k) for k in ("suggested_user_id", "suggestion_similarity", "violation_type",
                                        "detected_at", "confidence", "snapshot_path", "box_x",
                                        "box_y", "box_w", "box_h", "camera_code")}
        # Sự kiện của bản cũ (trước khi đổi sang gợi ý): người được nêu chỉ còn là gợi ý.
        if params["suggested_user_id"] is None and p.get("user_id") is not None:
            params["suggested_user_id"] = p.get("user_id")
        params["event_id"] = eid
        with conn.cursor() as cur:
            cur.execute(SQL_VIOLATION, params)
            inserted = cur.rowcount
        if inserted == 0 and not self._exists(conn, "violation", eid):
            raise PermanentError(f"mã camera '{p.get('camera_code')}' không có trong bảng camera")

    def _gate_in(self, conn, p: dict, eid: str):
        """Ghi một dòng check_in. p = payload "gate_in" từ GateMonitor._commit_in; eid = event_id."""
        if self._exists(conn, "check_in", eid):
            return
        self._upload(p.get("local_snapshot"), p.get("snapshot_path"))
        at, uid = p["at"], int(p["user_id"])
        with conn.cursor() as cur:
            cur.execute(SQL_CLOSE_STALE, (config.SITE_TIME_ZONE,))
            cur.execute(SQL_CLOSE_OPEN_VISIT, {"at": at, "user_id": uid})
            cur.execute(SQL_INSERT_CHECK_IN, {
                "user_id": uid, "at": at, "shift_early": SHIFT_EARLY,
                "camera_code": p.get("camera_code"),
                "face_similarity": p.get("face_similarity"),
                "snapshot_path": p.get("snapshot_path") if config.erp_storage_ready() else None,
                "note": p.get("note"), "event_id": eid})

    def _gate_out(self, conn, p: dict, eid: str):
        """Điền giờ ra vào dòng check_in đang mở của người đó. p = payload "gate_out"."""
        params = {"at": p["at"], "user_id": int(p["user_id"])}
        with conn.cursor() as cur:
            cur.execute(SQL_CHECK_OUT, params)
            closed = cur.fetchall() or []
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
        """Chạy các việc định kỳ đã tới giờ (xem self._due)."""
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
        if self._time_off_supported and now >= self._due["time_off"]:
            self._due["time_off"] = now + float(config.TIME_OFF_REFRESH_SECONDS)
            time_off = self._time_off_rows(conn)
            if time_off is not None:
                self.ref.time_off = time_off
        if self.embedder is not None and now >= self._due["enroll"]:
            self._due["enroll"] = now + float(config.ENROLL_POLL_SECONDS)
            self.process_enrolments(conn)

    def refresh_reference(self, conn):
        """Kéo camera, khuôn mặt và ca làm từ ERP về."""
        with conn.cursor() as cur:
            cur.execute(SQL_REF_CAMERAS)
            cams = {code: {"id": cid, "zone_id": zid, "zone_name": zname}
                    for code, cid, zid, zname in cur.fetchall()}
            gallery = []
            for uid, code, name, emb in self._gallery_rows(conn, cur):
                try:
                    gallery.append((int(uid), code, name, json.loads(emb)))
                except Exception:
                    continue
        conn.commit()
        shifts = self._shift_rows(conn)
        self.ref.cameras, self.ref.loaded_at = cams, time.time()
        if shifts is not None:
            self.ref.shifts = shifts
        if self.on_gallery:
            self.on_gallery(gallery)

    def _shift_rows(self, conn) -> Optional[Dict[int, list]]:
        """Ca theo người, giờ máy (như datetime.now() của máy quét). None = đọc lỗi -> giữ bản cũ."""
        try:
            with conn.cursor() as cur:
                cur.execute(SQL_REF_SHIFTS)
                rows = cur.fetchall()
            conn.commit()
        except Exception as e:
            if is_transient_db_error(e):
                raise
            print(f"[ERP] không đọc được ca làm việc: {e}")
            try:
                conn.rollback()
            except Exception:
                pass
            return None
        shifts: Dict[int, list] = {}
        for uid, start, end in rows:
            shifts.setdefault(int(uid), []).append((_local(start), _local(end)))
        return shifts

    def _time_off_rows(self, conn) -> Optional[Dict[int, set]]:
        """Ca có yêu cầu nghỉ phép theo người, giờ máy. None = đọc lỗi -> giữ bản cũ."""
        try:
            with conn.cursor() as cur:
                cur.execute(SQL_REF_TIME_OFF)
                rows = cur.fetchall()
            conn.commit()
        except Exception as e:
            if is_transient_db_error(e):
                raise
            try:
                conn.rollback()
            except Exception:
                pass
            if "time_off_shift_ids" in str(e):
                self._time_off_supported = False
                print("[ERP] ERP chưa có time_off_shift_ids() (cần migration V33): "
                      "máy quét không cho ai chấm công ra trước giờ hết ca")
            else:
                print(f"[ERP] không đọc được yêu cầu nghỉ phép: {e}")
            return None
        time_off: Dict[int, set] = {}
        for uid, start, end in rows:
            time_off.setdefault(int(uid), set()).add((_local(start), _local(end)))
        return time_off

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
        """Xử lý ảnh đăng ký đang PENDING trên ERP: tải ảnh -> 512 số -> READY, hoặc FAILED kèm lý do."""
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
