"""
Xác thực người dùng — bảo mật cao, không phụ thuộc thư viện ngoài.

- Mật khẩu KHÔNG bao giờ lưu dạng plaintext. Lưu PBKDF2-HMAC-SHA256 với salt ngẫu nhiên
  mỗi người + số vòng lặp cao (200k). So sánh hằng-thời-gian (hmac.compare_digest)
  chống timing attack.
- Phiên đăng nhập: token ngẫu nhiên 256-bit (secrets), lưu phía máy chủ, hết hạn sau
  SESSION_TTL. Cookie HttpOnly + SameSite=Lax (chống XSS đọc cookie / CSRF cơ bản).
- Chống dò mật khẩu: khoá tạm theo (user, IP) sau nhiều lần sai (exponential backoff).
- Thông báo lỗi chung chung -> không tiết lộ username có tồn tại hay không.

DB: data/users.db (tách khỏi violations.db). Máy chủ (máy này) là nơi DUY NHẤT lưu
tài khoản khách hàng.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from typing import Optional, Tuple

from steelsight.core import config

PBKDF2_ITERS = 200_000
SALT_BYTES = 16
SESSION_TTL = 12 * 3600          # phiên sống 12 giờ
COOKIE_NAME = "steelsight_session"

# Chống brute-force
_MAX_FAILS = 5                   # số lần sai trước khi bắt đầu khoá
_LOCK_BASE = 5                   # giây; khoá = _LOCK_BASE * 2^(fails - _MAX_FAILS)
_LOCK_MAX = 900                  # trần 15 phút

USERS_DB = os.path.join(config.DATA_DIR, "users.db")


class AuthStore:
    def __init__(self, db_path: str = None):
        # db_path tuỳ chọn -> dùng lại AuthStore cho DB khác (vd: app vendor riêng).
        self._lock = threading.Lock()
        os.makedirs(config.DATA_DIR, exist_ok=True)
        self._conn = sqlite3.connect(db_path or USERS_DB, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")     # chịu lỗi tốt khi crash
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                   username   TEXT PRIMARY KEY,
                   salt       BLOB NOT NULL,
                   pw_hash    BLOB NOT NULL,
                   iterations INTEGER NOT NULL,
                   role       TEXT NOT NULL DEFAULT 'user',
                   created_at TEXT NOT NULL
               )"""
        )
        self._conn.commit()
        # Lock RIÊNG cho các dict trong-bộ-nhớ (session/brute-force) — tách khỏi _lock của DB
        # để không lồng khoá. FastAPI chạy route sync trên threadpool -> phải khoá.
        self._sess_lock = threading.Lock()
        self._sessions: dict = {}            # token -> (username, expiry)
        self._fails: dict = {}               # key (user|ip) -> (count, locked_until)
        self._last_login: dict = {}          # username -> epoch (lần đăng nhập gần nhất)

    # Vai trò hợp lệ + nhãn quyền (RBAC).
    ROLES = {
        "admin": "Quản trị (toàn quyền, quản lý tài khoản & site)",
        "operator": "Vận hành (giám sát + cấu hình)",
        "viewer": "Chỉ xem",
    }

    # ------------------------------------------------------------------ hashing
    @staticmethod
    def _hash(password: str, salt: bytes, iters: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)

    # ------------------------------------------------------------------ users
    def user_count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def needs_setup(self) -> bool:
        """True khi chưa có tài khoản nào -> hiện màn hình tạo admin đầu tiên."""
        return self.user_count() == 0

    def create_user(self, username: str, password: str, role: str = "user") -> Tuple[bool, str]:
        username = (username or "").strip()
        if len(username) < 3:
            return False, "Tên đăng nhập tối thiểu 3 ký tự."
        if len(password or "") < 8:
            return False, "Mật khẩu tối thiểu 8 ký tự."
        salt = os.urandom(SALT_BYTES)
        pw_hash = self._hash(password, salt, PBKDF2_ITERS)
        from datetime import datetime
        with self._lock:
            exists = self._conn.execute(
                "SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
            if exists:
                return False, "Tên đăng nhập đã tồn tại."
            self._conn.execute(
                "INSERT INTO users VALUES (?,?,?,?,?,?)",
                (username, salt, pw_hash, PBKDF2_ITERS, role, datetime.now().isoformat()))
            self._conn.commit()
        return True, "OK"

    def upsert_provisioned(self, username: str, salt_hex: str, hash_hex: str,
                           iters: int, role: str = "operator") -> bool:
        """
        Tạo/cập nhật tài khoản LOCAL từ thông tin do máy chủ vendor cấp (salt+hash đã
        băm sẵn — KHÔNG cần mật khẩu thô). Nhờ cùng thuật toán PBKDF2 nên đăng nhập
        bằng đúng tài khoản vendor cấp sẽ khớp. Dùng khi kích hoạt bản quyền.
        """
        username = (username or "").strip()
        if not username:
            return False
        try:
            salt = bytes.fromhex(salt_hex)
            pw_hash = bytes.fromhex(hash_hex)
        except Exception:
            return False
        from datetime import datetime
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO users VALUES (?,?,?,?,?,?)",
                (username, salt, pw_hash, int(iters), role, datetime.now().isoformat()))
            self._conn.commit()
        return True

    def list_users(self) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT username, role, created_at FROM users ORDER BY created_at").fetchall()
        active = self.active_usernames()
        import datetime as _dt
        out = []
        for u, r, c in rows:
            ll = self._last_login.get(u)
            out.append({
                "username": u,
                "role": r,
                "role_label": self.ROLES.get(r, r),
                "created_at": c,
                "online": u in active,
                "last_login": (_dt.datetime.fromtimestamp(ll).isoformat() if ll else None),
            })
        return out

    def delete_user(self, username: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM users WHERE username=?", (username,))
            self._conn.commit()
            return cur.rowcount > 0

    def change_password(self, username: str, new_password: str) -> Tuple[bool, str]:
        if len(new_password or "") < 8:
            return False, "Mật khẩu tối thiểu 8 ký tự."
        salt = os.urandom(SALT_BYTES)
        pw_hash = self._hash(new_password, salt, PBKDF2_ITERS)
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET salt=?, pw_hash=?, iterations=? WHERE username=?",
                (salt, pw_hash, PBKDF2_ITERS, username))
            self._conn.commit()
            if cur.rowcount == 0:
                return False, "Không tìm thấy người dùng."
        return True, "OK"

    # ------------------------------------------------------------------ login
    def _fail_key(self, username: str, ip: str) -> str:
        return f"{username.lower()}|{ip}"

    def locked_for(self, username: str, ip: str) -> float:
        """Số giây còn bị khoá (0 nếu không bị khoá)."""
        with self._sess_lock:
            rec = self._fails.get(self._fail_key(username, ip))
        if not rec:
            return 0.0
        _, locked_until = rec
        return max(0.0, locked_until - time.time())

    def _register_fail(self, username: str, ip: str):
        key = self._fail_key(username, ip)
        with self._sess_lock:
            count = (self._fails.get(key, (0, 0))[0]) + 1
            locked_until = 0.0
            if count >= _MAX_FAILS:
                delay = min(_LOCK_MAX, _LOCK_BASE * (2 ** (count - _MAX_FAILS)))
                locked_until = time.time() + delay
            self._fails[key] = (count, locked_until)

    def _clear_fail(self, username: str, ip: str):
        with self._sess_lock:
            self._fails.pop(self._fail_key(username, ip), None)

    def verify(self, username: str, password: str, ip: str = "?") -> Tuple[bool, str]:
        """Kiểm tra đăng nhập. Trả (ok, thông báo)."""
        username = (username or "").strip()
        wait = self.locked_for(username, ip)
        if wait > 0:
            return False, f"Đăng nhập sai nhiều lần. Thử lại sau {int(wait)} giây."
        with self._lock:
            row = self._conn.execute(
                "SELECT salt, pw_hash, iterations FROM users WHERE username=?",
                (username,)).fetchone()
        if row is None:
            # Vẫn băm 1 lần để thời gian phản hồi không tiết lộ user tồn tại hay không.
            self._hash(password or "x", b"0" * SALT_BYTES, PBKDF2_ITERS)
            self._register_fail(username, ip)
            return False, "Sai tên đăng nhập hoặc mật khẩu."
        salt, stored, iters = row
        calc = self._hash(password or "", salt, int(iters))
        if hmac.compare_digest(calc, stored):
            self._clear_fail(username, ip)
            return True, "OK"
        self._register_fail(username, ip)
        return False, "Sai tên đăng nhập hoặc mật khẩu."

    # ------------------------------------------------------------------ sessions
    def open_session(self, username: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._sess_lock:
            self._sessions[token] = (username, time.time() + SESSION_TTL)
            self._last_login[username] = time.time()
        return token

    def active_usernames(self) -> set:
        """Tài khoản đang có phiên còn hiệu lực (đang đăng nhập)."""
        now = time.time()
        with self._sess_lock:
            return {u for (u, exp) in self._sessions.values() if exp > now}

    def role_of(self, username: str) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT role FROM users WHERE username=?", (username,)).fetchone()
        return row[0] if row else ""

    def set_role(self, username: str, role: str) -> tuple:
        if role not in self.ROLES:
            return False, "Vai trò không hợp lệ."
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET role=? WHERE username=?", (role, username))
            self._conn.commit()
            if cur.rowcount == 0:
                return False, "Không tìm thấy người dùng."
        return True, "OK"

    def session_user(self, token: Optional[str]) -> Optional[str]:
        if not token:
            return None
        with self._sess_lock:
            rec = self._sessions.get(token)
            if not rec:
                return None
            username, expiry = rec
            if time.time() > expiry:
                self._sessions.pop(token, None)
                return None
        return username

    def close_session(self, token: Optional[str]):
        if token:
            with self._sess_lock:
                self._sessions.pop(token, None)

    def backup(self, keep: int = 7) -> None:
        """Sao lưu users.db xoay vòng theo ngày (giữ tài khoản đã kích hoạt an toàn)."""
        import glob
        import datetime as _dt
        bdir = os.path.join(config.DATA_DIR, "backups")
        try:
            os.makedirs(bdir, exist_ok=True)
            dst = os.path.join(bdir, f"users-{_dt.datetime.now():%Y%m%d}.db")
            with self._lock:
                tgt = sqlite3.connect(dst)
                self._conn.backup(tgt)
                tgt.close()
            for old in sorted(glob.glob(os.path.join(bdir, "users-*.db")))[:-keep]:
                try:
                    os.remove(old)
                except Exception:
                    pass
        except Exception:
            pass

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
