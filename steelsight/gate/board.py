"""
Màn hình cổng (/gate): danh sách lượt vào / ra HÔM NAY đọc thẳng từ check_in trên Supabase.

Chỉ đọc. Một dòng xuất hiện ở đây nghĩa là lượt qua cổng ĐÃ LƯU vào ERP (outbox đã đẩy lên),
đúng điều công nhân cần biết khi nhìn màn hình. Giờ đổi sang múi giờ site ngay trong SQL nên
không phụ thuộc múi giờ / tzdata của máy Windows.

Không còn cột số áo (SRS CR-01: bỏ ppe_vest / ppe_linking).

Họ tên (app_user.full_name): vai trò steelsight_detection đọc được từ migration V13 của ERP.
CSDL chưa chạy V13 -> bị từ chối cột này -> tự lùi về mã nhân viên, thử lại sau NAME_RETRY_SECONDS.
"""
import threading
import time
from typing import Callable, Optional

from steelsight.core import config

NAME_RETRY_SECONDS = 300.0

# Lượt bắt đầu hôm nay, hoặc lượt từ hôm qua mà ra trong hôm nay (ca đêm).
_SQL = """
SELECT c.id, c.user_id, {name} AS full_name, u.employee_code,
       to_char(c.check_in_at  AT TIME ZONE %(tz)s, 'HH24:MI:SS') AS time_in,
       to_char(c.check_out_at AT TIME ZONE %(tz)s, 'HH24:MI:SS') AS time_out,
       c.auto_closed,
       extract(epoch FROM coalesce(c.check_out_at, c.check_in_at))::float8 AS last_at
FROM check_in c JOIN app_user u ON u.id = c.user_id
WHERE c.check_in_at  >= date_trunc('day', now() AT TIME ZONE %(tz)s) AT TIME ZONE %(tz)s
   OR c.check_out_at >= date_trunc('day', now() AT TIME ZONE %(tz)s) AT TIME ZONE %(tz)s
ORDER BY c.check_in_at, c.id
"""
SQL_TODAY = _SQL.format(name="u.full_name")
SQL_TODAY_NO_NAME = _SQL.format(name="NULL::text")
SQL_DAY = "SELECT to_char(now() AT TIME ZONE %s, 'YYYY-MM-DD')"


def attach_photos(rows: list, gate_events: list, url_of: Callable[[Optional[str]], Optional[str]]):
    """Gắn ảnh cắt khung người (lưu trên máy này lúc qua cổng) vào từng dòng của bảng.

    Khớp theo (user_id, chiều, HH:MM:SS): giờ trong Supabase chính là giờ qua vạch mà cổng ghi.
    Lượt từ camera cổng của máy khác / nhập tay thì không có ảnh -> None.
    """
    photos = {}
    for e in gate_events:
        ts = str(e.get("ts") or "")
        if len(ts) >= 19 and e.get("snapshot_path"):
            photos[(int(e["user_id"]), e.get("direction"), ts[11:19])] = e["snapshot_path"]
    out = []
    for r in rows:
        r = dict(r)
        uid = int(r["user_id"])
        r["photo_in"] = url_of(photos.get((uid, "in", r.get("time_in"))))
        r["photo_out"] = url_of(photos.get((uid, "out", r.get("time_out")))) if r.get("time_out") else None
        out.append(r)
    return out


# Phát hiện kết nối đã chết (mất mạng, không có gói RST) sau ~25 giây thay vì vài phút.
DEAD_LINK = {"keepalives": 1, "keepalives_idle": 10, "keepalives_interval": 5, "keepalives_count": 3}


def _default_connect(params: dict):
    import psycopg
    params = dict(params)
    conninfo = params.pop("conninfo")
    return psycopg.connect(conninfo, connect_timeout=10, autocommit=True,
                           application_name="steelsight-gate-board", **{**DEAD_LINK, **params})


def _is_privilege_error(e: Exception) -> bool:
    try:
        from psycopg import errors
        return isinstance(e, errors.InsufficientPrivilege)
    except ImportError:
        return False


class GateBoard:
    def __init__(self, connect: Optional[Callable[[dict], object]] = None,
                 clock: Callable[[], float] = time.time):
        self._connect_fn = connect or _default_connect
        self._clock = clock
        self._conn = None
        self._lock = threading.Lock()
        self._cache: Optional[dict] = None
        self._cache_at = 0.0
        self._names_ok = True
        self._names_failed_at = 0.0
        self._loading = False

    # ------------------------------------------------------------------
    def today(self) -> dict:
        """{ok, day, tz, names, rows:[{no, user_id, name, employee_code, time_in, time_out,
        auto_closed, last_at}], error}. last_at = epoch của thao tác gần nhất (ra, nếu chưa ra thì vào). Kết quả được giữ GATE_BOARD_REFRESH_SECONDS giây.

        Chỉ MỘT request đọc Supabase một lúc, và không giữ khoá trong lúc đọc: mất mạng thì kết nối / truy
        vấn có thể treo nhiều giây, các request khác nhận ngay kết quả cũ thay vì xếp hàng giữ thread của
        threadpool (hết thread -> ô xem camera trên dashboard đứng hình).
        """
        with self._lock:
            now = self._clock()
            fresh = self._cache is not None and now - self._cache_at < float(config.GATE_BOARD_REFRESH_SECONDS)
            if fresh or self._loading:
                return self._cache or {"ok": False, "tz": config.SITE_TIME_ZONE, "rows": [],
                                       "names": self._names_ok, "error": "Đang kết nối Supabase…"}
            self._loading = True
        try:
            result = self._load(now)
        finally:
            with self._lock:
                self._loading = False
        with self._lock:
            self._cache, self._cache_at = result, self._clock()
        return result

    def close(self):
        with self._lock:
            self._drop()

    # ------------------------------------------------------------------
    def _load(self, now: float) -> dict:
        tz = config.SITE_TIME_ZONE
        params = config.erp_db_params()
        if params is None:
            return {"ok": False, "tz": tz, "rows": [], "names": False,
                    "error": "Chưa cấu hình CSDL: đặt DETECTION_DB_HOST, DETECTION_DB_USER, "
                             "DETECTION_DB_PASSWORD (hoặc STEELSIGHT_DB_URL) trong .env rồi mở lại app."}
        if not self._names_ok and now - self._names_failed_at >= NAME_RETRY_SECONDS:
            self._names_ok = True
        try:
            conn = self._conn or self._connect_fn(params)
            self._conn = conn
            day, raw = self._query(conn, tz, now)
        except Exception as e:
            self._drop()
            return {"ok": False, "tz": tz, "rows": [], "names": self._names_ok,
                    "error": f"Không đọc được Supabase: {str(e).strip()[:200]}"}
        rows = []
        for i, (cid, uid, full_name, code, t_in, t_out, auto_closed, last_at) in enumerate(raw, start=1):
            rows.append({"no": i, "id": cid, "user_id": uid,
                         "name": full_name or code or str(uid), "employee_code": code,
                         "time_in": t_in, "time_out": t_out, "auto_closed": bool(auto_closed),
                         "last_at": float(last_at) if last_at is not None else None})
        return {"ok": True, "day": day, "tz": tz, "rows": rows, "names": self._names_ok,
                "error": "" if self._names_ok else
                "CSDL chưa cho đọc họ tên (cần migration V13 của ERP) — đang hiện mã nhân viên."}

    def _query(self, conn, tz: str, now: float):
        with conn.cursor() as cur:
            cur.execute(SQL_DAY, (tz,))
            day = cur.fetchone()[0]
            if self._names_ok:
                try:
                    cur.execute(SQL_TODAY, {"tz": tz})
                    return day, cur.fetchall()
                except Exception as e:
                    if not _is_privilege_error(e):
                        raise
                    self._names_ok = False
                    self._names_failed_at = now
            cur.execute(SQL_TODAY_NO_NAME, {"tz": tz})
            return day, cur.fetchall()

    def _drop(self):
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:
            pass
        self._conn = None
