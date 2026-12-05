"""
Báo cáo Excel hằng ngày — tổng hợp vi phạm của MỘT ngày ra file .xlsx đầy đủ thông tin,
NHÚNG ảnh bằng chứng vào file, rồi LƯU trong máy (REPORTS_DIR) và/hoặc GỬI EMAIL.

- DailyReport: thread nền, mỗi ngày vào giờ DAILY_REPORT_HOUR tự xuất báo cáo NGÀY HÔM TRƯỚC.
- build_report(day): dựng file .xlsx -> trả về đường dẫn (dùng cả cho nút "Xuất ngay").
- email_report(path, day): gửi file qua SMTP nếu REPORT_EMAIL_ENABLED.

openpyxl để ghi Excel + nhúng ảnh; cv2 để thu nhỏ ảnh (file gọn); smtplib (chuẩn) gửi email.
"""
import os
import shutil
import smtplib
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Optional, Tuple

from steelsight.core import config

_TYPE_LABEL = {"missing_helmet": "Thiếu mũ bảo hộ", "missing_vest": "Thiếu áo phản quang",
               "missing_both": "Thiếu cả mũ và áo", "intruder": "Người lạ xâm nhập"}
_SEV_LABEL = {"critical": "NGHIÊM TRỌNG", "warning": "Cảnh báo"}


def _thumb(src: str, dst: str, height: int = 120) -> bool:
    """Thu nhỏ ảnh bằng chứng để nhúng (giữ tỉ lệ) -> file nhẹ."""
    try:
        import cv2
        img = cv2.imread(src)
        if img is None:
            return False
        h, w = img.shape[:2]
        if h > height:
            img = cv2.resize(img, (max(1, int(w * height / h)), height), interpolation=cv2.INTER_AREA)
        cv2.imwrite(dst, img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return True
    except Exception:
        return False


def parse_day(day) -> Optional[str]:
    """Ngày hợp lệ -> 'YYYY-MM-DD' chuẩn; còn lại -> None."""
    try:
        return datetime.strptime(str(day), "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return None


def build_report(day: Optional[str] = None, storage=None) -> Optional[str]:
    """
    Dựng file Excel cho NGÀY 'day' (YYYY-MM-DD; mặc định hôm qua). Trả về đường dẫn file,
    hoặc None nếu lỗi. Cần truyền 'storage' (Storage) để đọc dữ liệu vi phạm.
    """
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    if storage is None:
        return None
    if not day:
        day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    day = parse_day(day)     # 'day' đi vào đường dẫn file + rmtree -> chỉ nhận ngày thật
    if day is None:
        return None

    rows = storage.for_day(day)
    counts = storage.counts_for_day(day)
    total = sum(counts.values())

    wb = Workbook()
    ws = wb.active
    ws.title = "Báo cáo vi phạm"

    site = config.SITE_NAME or config.SITE_ID or "SteelSight AI"
    bold = Font(bold=True)
    title_font = Font(bold=True, size=15, color="1F3864")
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(bold=True, color="FFFFFF")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    ws["A1"] = "BÁO CÁO VI PHẠM AN TOÀN LAO ĐỘNG (PPE)"
    ws["A1"].font = title_font
    ws["A2"] = f"Đơn vị/Site: {site}"
    ws["A3"] = f"Ngày báo cáo: {day}"
    ws["A4"] = f"Xuất lúc: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    ws["A5"] = (f"Tổng vi phạm: {total}  ·  Thiếu mũ: {counts.get('missing_helmet', 0)}  ·  "
                f"Thiếu áo: {counts.get('missing_vest', 0)}  ·  "
                f"Thiếu cả hai: {counts.get('missing_both', 0)}")
    for r in range(2, 6):
        ws[f"A{r}"].font = bold

    headers = ["STT", "Thời gian", "Loại vi phạm", "Mức độ", "Camera / Vị trí",
               "Người", "Độ tin cậy", "Bằng chứng"]
    header_row = 7
    for col, h in enumerate(headers, start=1):
        c = ws.cell(row=header_row, column=col, value=h)
        c.fill = head_fill
        c.font = head_font
        c.alignment = center
    widths = [6, 20, 20, 16, 22, 24, 12, 30]
    for col, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = w

    embed = bool(config.REPORT_EMBED_EVIDENCE)
    tmp_dir = os.path.join(config.REPORTS_DIR, f".thumbs_{day}")
    if embed:
        os.makedirs(tmp_dir, exist_ok=True)

    r = header_row + 1
    for i, row in enumerate(rows, start=1):
        ts = str(row.get("ts", "")).replace("T", " ")[:19]
        ws.cell(row=r, column=1, value=i).alignment = center
        ws.cell(row=r, column=2, value=ts).alignment = center
        ws.cell(row=r, column=3, value=_TYPE_LABEL.get(row.get("type"), row.get("type"))).alignment = left
        ws.cell(row=r, column=4, value=_SEV_LABEL.get(row.get("severity"), row.get("severity"))).alignment = center
        ws.cell(row=r, column=5, value=row.get("location") or "").alignment = left
        ws.cell(row=r, column=6, value=row.get("worker_name") or "Chưa xác định").alignment = center
        ws.cell(row=r, column=7, value=f"{round(float(row.get('confidence') or 0) * 100)}%").alignment = center

        ev = row.get("evidence_path")
        if embed and ev and os.path.isfile(ev):
            thumb = os.path.join(tmp_dir, f"{i}.jpg")
            if _thumb(ev, thumb):
                try:
                    img = XLImage(thumb)
                    ws.add_image(img, f"H{r}")
                    ws.row_dimensions[r].height = 95
                except Exception:
                    ws.cell(row=r, column=8, value=os.path.basename(ev))
            else:
                ws.cell(row=r, column=8, value=os.path.basename(ev))
        else:
            ws.cell(row=r, column=8, value=(os.path.basename(ev) if ev else "—")).alignment = center
        r += 1

    if not rows:
        ws.cell(row=r, column=1, value="Không có vi phạm nào trong ngày.").alignment = left

    os.makedirs(config.REPORTS_DIR, exist_ok=True)
    out = os.path.join(config.REPORTS_DIR, f"BaoCao_ViPham_{day}.xlsx")
    try:
        wb.save(out)
    except Exception as ex:
        print(f"[Report] lưu file lỗi: {ex}")
        out = None
    finally:
        if embed:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return out


def email_report(path: str, day: str) -> Tuple[bool, str]:
    """Gửi file báo cáo qua SMTP. Trả về (ok, lỗi)."""
    if not (config.SMTP_HOST and config.REPORT_EMAIL_TO):
        return False, "Chưa cấu hình SMTP_HOST hoặc người nhận (REPORT_EMAIL_TO)."
    if not (path and os.path.isfile(path)):
        return False, "Không tìm thấy file báo cáo."
    sender = config.REPORT_EMAIL_FROM or config.SMTP_USER
    recipients = [a.strip() for a in str(config.REPORT_EMAIL_TO).split(",") if a.strip()]
    msg = EmailMessage()
    msg["Subject"] = f"[SteelSight AI] Báo cáo vi phạm an toàn ngày {day}"
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(f"Đính kèm báo cáo vi phạm an toàn lao động ngày {day}.\n\n— SteelSight AI")
    try:
        with open(path, "rb") as f:
            msg.add_attachment(f.read(),
                               maintype="application",
                               subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               filename=os.path.basename(path))
    except Exception as ex:
        return False, f"đọc file lỗi: {ex}"
    try:
        with smtplib.SMTP(config.SMTP_HOST, int(config.SMTP_PORT or 587), timeout=20) as s:
            if config.SMTP_USE_TLS:
                s.starttls()
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
        return True, ""
    except Exception as ex:
        return False, str(ex)


class DailyReport:
    """Thread nền: mỗi ngày vào giờ DAILY_REPORT_HOUR xuất báo cáo cho NGÀY HÔM TRƯỚC."""

    def __init__(self, storage, bus):
        self.storage = storage
        self.bus = bus
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_run_day = ""        # ngày (YYYY-MM-DD) đã xuất, tránh chạy 2 lần/ngày
        self.last_error = ""
        self.last_file = ""

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="steelsight-report")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _loop(self):
        while not self._stop.is_set():
            try:
                if config.DAILY_REPORT_ENABLED:
                    now = datetime.now()
                    today = now.strftime("%Y-%m-%d")
                    if now.hour >= int(config.DAILY_REPORT_HOUR) and self._last_run_day != today:
                        self._last_run_day = today
                        yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
                        self.run_for(yesterday)
            except Exception as ex:
                self.last_error = str(ex)
            self._stop.wait(60.0)   # kiểm tra mỗi phút

    def run_for(self, day: str) -> Tuple[bool, str, Optional[str]]:
        """Xuất báo cáo cho 1 ngày (dùng cả cho nút Xuất ngay). Trả về (ok, thông điệp, path)."""
        path = build_report(day, storage=self.storage)
        if not path:
            self.last_error = "Tạo file thất bại."
            return False, self.last_error, None
        self.last_file = path
        msg = f"Đã xuất báo cáo ngày {day}: {os.path.basename(path)}"
        if config.REPORT_EMAIL_ENABLED:
            ok, err = email_report(path, day)
            msg += " · đã gửi email" if ok else f" · gửi email LỖI: {err}"
            if not ok:
                self.last_error = err
        self.bus.push("system", {"message": msg})
        return True, msg, path
