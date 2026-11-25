"""
Danh tính lấy từ ERP:

  ErpGallery : embedding khuôn mặt (face_embedding READY) trong RAM — mỗi công nhân có thể có
               NHIỀU vector (ERP V14: góc FRONT / LEFT / RIGHT); so khớp = 1 phép nhân ma trận,
               lấy vector giống nhất nên mặt quay nghiêng khớp với ảnh góc nghiêng. Mã định danh = str(app_user.id); tên hiển thị =
               full_name (GRANT ERP V13), thiếu thì employee_code. Mã nhân viên giữ riêng
               (code_of) cho các bản ghi gửi ERP.
  GalleryCache: bản sao gallery trên đĩa (bảng face_cache) -> mở app khi mất mạng vẫn có gallery.
  LinkBook   : liên kết áo <-> công nhân ĐANG hoạt động (bảng cục bộ active_links). Cổng ghi khi
               vào / xoá khi ra; đồng bộ lại từ ppe_linking của ERP khi outbox đã trống.
"""
import threading
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np
from sqlalchemy import delete, insert, or_, select

from steelsight.core import db
from steelsight.erp.mapping import vest_key

EMB_DIM = 512


class ErpGallery:
    def __init__(self):
        self._vecs = np.zeros((0, EMB_DIM), dtype=np.float32)
        self._ids: List[str] = []
        self._names: Dict[str, str] = {}         # tên hiển thị (họ tên, hoặc mã nếu thiếu)
        self._codes: Dict[str, str] = {}         # employee_code
        self.loaded_at: Optional[float] = None
        self.source = "none"                     # none | erp | cache (offline)

    def set_rows(self, rows, source: str = "erp", loaded_at: Optional[float] = None):
        """rows: [(user_id, employee_code, full_name|None, vector[512])]
        (dạng cũ 3 phần tử (user_id, employee_code, vector) vẫn nhận)."""
        vecs, ids, names, codes = [], [], {}, {}
        for row in rows:
            if len(row) == 3:
                uid, code, vec = row
                full = None
            else:
                uid, code, full, vec = row
            v = np.asarray(vec, dtype=np.float32).reshape(-1)
            if v.shape[0] != EMB_DIM:
                continue
            n = float(np.linalg.norm(v))
            if n <= 0:
                continue
            wid = str(int(uid))
            vecs.append(v / n)
            ids.append(wid)
            codes[wid] = str(code or wid)
            names[wid] = str(full).strip() if full and str(full).strip() else codes[wid]
        # Gán nguyên khối -> thread so khớp không bao giờ thấy trạng thái nửa vời.
        self._vecs = np.stack(vecs).astype(np.float32) if vecs else np.zeros((0, EMB_DIM), np.float32)
        self._ids, self._names, self._codes = ids, names, codes
        import time
        self.loaded_at = loaded_at if loaded_at is not None else time.time()
        self.source = source

    def match(self, embedding) -> Optional[Tuple[str, str, float]]:
        vecs, ids, names = self._vecs, self._ids, self._names
        if vecs.shape[0] == 0 or embedding is None:
            return None
        e = np.asarray(embedding, dtype=np.float32).reshape(-1)
        n = float(np.linalg.norm(e))
        if n <= 0:
            return None
        sims = vecs @ (e / n)
        k = int(np.argmax(sims))
        return ids[k], names.get(ids[k], ids[k]), float(sims[k])

    def name_of(self, worker_id: str) -> Optional[str]:
        """Tên hiển thị (họ tên nếu có)."""
        return self._names.get(worker_id)

    def code_of(self, worker_id: str) -> Optional[str]:
        """Mã nhân viên (employee_code) — dùng cho bản ghi chấm công / ERP."""
        return self._codes.get(worker_id)

    @property
    def worker_count(self) -> int:
        """Số công nhân (không phải số vector — một người có thể có nhiều góc)."""
        return len(self._names)

    def list_workers(self) -> List[dict]:
        return sorted(({"worker_id": w, "user_id": int(w), "name": self._names.get(w, w),
                        "employee_code": self._codes.get(w, w)}
                       for w in self._names), key=lambda r: r["name"].lower())


class GalleryCache:
    """
    Bản sao embedding READY lần đồng bộ ERP thành công gần nhất, để mở app khi mất mạng.

    save() ghi đè TRỌN trong một giao dịch (ERP trả 0 dòng -> bản sao rỗng), nên công nhân bị
    xoá / rút đồng ý trên ERP cũng bị xoá ở đây ở lần đồng bộ kế tiếp (ADR-007). Đồng bộ lỗi thì
    không gọi save() -> bản sao cũ giữ nguyên. Chỉ lưu vector, không lưu ảnh.
    """

    def __init__(self, engine=None):
        self._engine = engine or db.get_engine()
        self._t = db.face_cache

    def save(self, rows, model_name: str, at: Optional[float] = None):
        import time
        at = time.time() if at is None else at
        values = []
        for row in rows:
            uid, code, full, vec = row if len(row) == 4 else (row[0], row[1], None, row[2])
            v = np.asarray(vec, dtype=np.float32).reshape(-1)
            if v.shape[0] != EMB_DIM:
                continue
            values.append({"user_id": int(uid), "employee_code": code, "full_name": full,
                           "model_name": model_name, "vector": v.tobytes(), "cached_at": at})
        with self._engine.begin() as c:
            c.execute(delete(self._t))
            if values:
                c.execute(insert(self._t), values)

    def load(self, model_name: str) -> Tuple[list, Optional[float]]:
        """-> (rows dạng ErpGallery.set_rows, thời điểm đồng bộ) của đúng model đang dùng."""
        t = self._t
        with self._engine.connect() as c:
            found = c.execute(select(t.c.user_id, t.c.employee_code, t.c.full_name, t.c.vector,
                                     t.c.cached_at).where(t.c.model_name == model_name)).all()
        rows = [(uid, code, full, np.frombuffer(blob, dtype=np.float32).copy())
                for uid, code, full, blob, _ in found]
        return rows, (max(r[4] for r in found) if found else None)


class LinkBook:
    def __init__(self, engine=None):
        self._engine = engine or db.get_engine()
        self._t = db.active_links
        self._lock = threading.Lock()
        self._by_key: Dict[str, dict] = {}       # vest_key -> info
        self._by_user: Dict[int, str] = {}       # user_id -> vest_key
        self._load()

    def _load(self):
        with self._engine.connect() as c:
            rows = c.execute(select(self._t)).mappings().all()
        with self._lock:
            self._by_key, self._by_user = {}, {}
            for r in rows:
                self._put_locked(dict(r))

    def _put_locked(self, info: dict):
        k = vest_key(info["vest_code"])
        if not k:
            return
        self._by_key[k] = info
        self._by_user[int(info["user_id"])] = k

    @staticmethod
    def _public(info: dict) -> dict:
        return {"worker_id": str(info["user_id"]), "user_id": int(info["user_id"]),
                "name": info.get("employee_code") or str(info["user_id"]),
                "vest_code": info["vest_code"], "link_id": info.get("link_id"),
                "link_event_id": info.get("link_event_id"),
                "linked_at": info["linked_at"].isoformat()
                if isinstance(info.get("linked_at"), datetime) else info.get("linked_at")}

    # ------------------------------------------------------------------ tra cứu
    def worker_for(self, vest_number) -> Optional[dict]:
        k = vest_key(vest_number)
        if not k:
            return None
        with self._lock:
            info = self._by_key.get(k)
            return self._public(info) if info else None

    def link_of_user(self, user_id: int) -> Optional[dict]:
        with self._lock:
            k = self._by_user.get(int(user_id))
            info = self._by_key.get(k) if k else None
            return self._public(info) if info else None

    def list(self) -> List[dict]:
        with self._lock:
            items = [self._public(i) for i in self._by_key.values()]
        return sorted(items, key=lambda r: r["linked_at"] or "")

    @property
    def count(self) -> int:
        return len(self._by_key)

    # ------------------------------------------------------------------ thay đổi
    def link(self, vest_code: str, user_id: int, employee_code: str,
             link_event_id: Optional[str], at: datetime, link_id: Optional[int] = None):
        """1 áo = 1 người, 1 người = 1 áo: xoá liên kết xung đột rồi ghi mới."""
        user_id = int(user_id)
        k = vest_key(vest_code)
        with self._lock:
            with self._engine.begin() as c:
                stale = [v["vest_code"] for kk, v in self._by_key.items()
                         if kk == k or int(v["user_id"]) == user_id]
                if stale:
                    c.execute(delete(self._t).where(or_(self._t.c.vest_code.in_(stale),
                                                        self._t.c.user_id == user_id)))
                else:
                    c.execute(delete(self._t).where(self._t.c.user_id == user_id))
                info = {"vest_code": vest_code, "user_id": user_id,
                        "employee_code": employee_code, "link_id": link_id,
                        "link_event_id": link_event_id, "linked_at": at}
                c.execute(insert(self._t).values(**info))
            for kk in [kk for kk, v in self._by_key.items()
                       if kk == k or int(v["user_id"]) == user_id]:
                self._by_key.pop(kk, None)
            self._by_user = {u: kk for u, kk in self._by_user.items()
                             if u != user_id and kk != k}
            self._put_locked(info)

    def unlink_user(self, user_id: int) -> Optional[str]:
        user_id = int(user_id)
        with self._lock:
            k = self._by_user.pop(user_id, None)
            info = self._by_key.pop(k, None) if k else None
            with self._engine.begin() as c:
                c.execute(delete(self._t).where(self._t.c.user_id == user_id))
        return info["vest_code"] if info else None

    def seed(self, rows):
        """Thay toàn bộ bằng liên kết đang hoạt động của ERP:
        rows [(link_id, event_id, vest_code, user_id, employee_code, linked_at)]."""
        infos = []
        seen_users, seen_keys = set(), set()
        for link_id, event_id, vest_code, user_id, code, linked_at in rows:
            k = vest_key(vest_code)
            if not k or k in seen_keys or int(user_id) in seen_users:
                continue
            seen_keys.add(k)
            seen_users.add(int(user_id))
            if isinstance(linked_at, datetime) and linked_at.tzinfo is not None:
                linked_at = linked_at.astimezone().replace(tzinfo=None)
            infos.append({"vest_code": vest_code, "user_id": int(user_id),
                          "employee_code": code, "link_id": link_id,
                          "link_event_id": event_id, "linked_at": linked_at})
        with self._lock:
            with self._engine.begin() as c:
                c.execute(delete(self._t))
                if infos:
                    c.execute(insert(self._t), infos)
            self._by_key, self._by_user = {}, {}
            for info in infos:
                self._put_locked(info)
