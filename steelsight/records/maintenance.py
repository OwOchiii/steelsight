"""
Maintenance — tự dọn ảnh bằng chứng cũ + giám sát dung lượng ổ đĩa.

Một thread nền chạy định kỳ:
  1. Xoá các thư mục ngày trong evidence/<năm>/<ngày>/ cũ hơn EVIDENCE_RETENTION_DAYS
     (đồng thời xoá bản ghi tương ứng trong DB). Giữ mãi nếu retention = 0.
  2. Kiểm tra dung lượng trống của ổ chứa dữ liệu; xuống dưới DISK_MIN_FREE_GB thì
     đẩy cảnh báo lên EventBus (dashboard hiển thị + Notifier gửi Telegram nếu bật).

Chỉ dùng thư viện chuẩn. Không can thiệp pipeline nhận diện.
"""
import os
import shutil
import threading
from datetime import datetime, timedelta
from typing import Optional

from steelsight.core import config


class Maintenance:
    CHECK_INTERVAL = 1800.0   # 30 phút/lần

    def __init__(self, bus, storage):
        self.bus = bus
        self.storage = storage
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._disk_was_low = False
        self.last_purge_count = 0

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="steelsight-maintenance")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    # ------------------------------------------------------------------
    def _loop(self):
        # Chạy ngay 1 lần lúc khởi động rồi lặp theo chu kỳ.
        while not self._stop.is_set():
            try:
                self.purge_old_evidence()
                self.check_disk()
            except Exception as ex:
                print(f"[Maintenance] lỗi: {ex}")
            self._stop.wait(self.CHECK_INTERVAL)

    # ------------------------------------------------------------------
    def purge_old_evidence(self) -> int:
        """Xoá ảnh + bản ghi cũ hơn retention. Trả về số thư mục ngày đã xoá."""
        days = int(config.EVIDENCE_RETENTION_DAYS or 0)
        if days <= 0:
            return 0  # giữ mãi
        cutoff = (datetime.now() - timedelta(days=days)).date()
        removed = 0
        root = config.EVIDENCE_DIR
        if not os.path.isdir(root):
            return 0
        for year in list(os.listdir(root)):
            ydir = os.path.join(root, year)
            if not os.path.isdir(ydir):
                continue
            for day in list(os.listdir(ydir)):
                ddir = os.path.join(ydir, day)
                if not os.path.isdir(ddir):
                    continue
                try:
                    d = datetime.strptime(day, "%Y-%m-%d").date()
                except ValueError:
                    continue  # tên thư mục không phải ngày -> bỏ qua cho an toàn
                if d < cutoff:
                    try:
                        shutil.rmtree(ddir)
                        removed += 1
                    except Exception:
                        pass
            # Xoá thư mục năm nếu đã rỗng.
            try:
                if not os.listdir(ydir):
                    os.rmdir(ydir)
            except Exception:
                pass

        # Dọn bản ghi DB cũ hơn cutoff (đồng bộ với ảnh đã xoá).
        deleted_rows = self.storage.delete_before(cutoff.strftime("%Y-%m-%d"))
        if removed or deleted_rows:
            self.last_purge_count = removed
            self.bus.push("system", {"message": f"Đã tự dọn bằng chứng cũ hơn {days} ngày "
                                                 f"({removed} ngày, {deleted_rows} bản ghi)."})
        return removed

    def check_disk(self):
        st = config.disk_status()
        if st.get("low"):
            # Chỉ cảnh báo khi CHUYỂN sang trạng thái sắp đầy (tránh spam mỗi 30 phút).
            if not self._disk_was_low:
                self._disk_was_low = True
                self.bus.push("alert", {
                    "level": "warning", "category": "disk",
                    "message": f"⚠️ Ổ đĩa sắp đầy: còn {st.get('free_gb')} GB "
                               f"(ngưỡng {st.get('min_free_gb')} GB). Hãy giảm số ngày lưu "
                               f"bằng chứng hoặc dọn bớt dữ liệu."})
        else:
            self._disk_was_low = False
