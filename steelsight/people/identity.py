"""
Danh tính lấy từ ERP:

  ErpGallery : embedding khuôn mặt (face_embedding READY) trong RAM — mỗi công nhân có thể có
               NHIỀU vector (ERP V14: góc FRONT / LEFT / RIGHT); so khớp = 1 phép nhân ma trận,
               lấy vector giống nhất nên mặt quay nghiêng khớp với ảnh góc nghiêng. Mã định danh = str(app_user.id); tên hiển thị =
               full_name (GRANT ERP V13), thiếu thì employee_code. Mã nhân viên giữ riêng
               (code_of) cho các bản ghi gửi ERP.
  GalleryCache: bản sao gallery trên đĩa (bảng face_cache) -> mở app khi mất mạng vẫn có gallery.
"""
from typing import Dict, List, Optional, Tuple

import numpy as np
from sqlalchemy import delete, insert, select

from steelsight.core import db

EMB_DIM = 512


class ErpGallery:
    """Khuôn mặt đã đăng ký, giữ trong RAM để so khớp nhanh."""
    def __init__(self):
        self._vecs = np.zeros((0, EMB_DIM), dtype=np.float32)  # bảng N x 512, mỗi dòng một khuôn mặt
        self._ids: List[str] = []  # worker_id của từng dòng trong _vecs
        self._names: Dict[str, str] = {}         # tên hiển thị (họ tên, hoặc mã nếu thiếu)
        self._codes: Dict[str, str] = {}         # employee_code
        self.loaded_at: Optional[float] = None  # lúc đồng bộ (time.time()), None = chưa nạp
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
        """Tìm người giống nhất. embedding = 512 số của mặt vừa thấy.

        Trả (worker_id, tên, độ giống), vd ("7", "Nguyễn Văn An", 0.62); None = gallery rỗng.
        KHÔNG xét ngưỡng: người gọi tự so với FACE_MATCH_THRESHOLD.
        """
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
