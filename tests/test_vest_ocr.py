"""Vest OCR: không thấy box áo vẫn đọc thân trên (giấy / thẻ cầm trước ngực) khi bật chế độ lỏng."""
import numpy as np
import pytest

from steelsight.core.domain import Detection
from steelsight.people.vest import VestService, torso_crop


@pytest.fixture(autouse=True)
def _ocr_mode(cfg):
    """Các test này kiểm tra đường OCR chữ số; mặc định của app giờ là marker (ADR-122)."""
    cfg(VEST_ID_METHOD="ocr")


class _Links:
    count = 0

    def worker_for(self, number):
        return None


def _service():
    s = VestService(_Links())
    s.ocr._reader = object()          # coi như EasyOCR đã nạp; test không chạy thread OCR
    return s


FRAME = np.zeros((720, 1280, 3), np.uint8)
PERSON = (400, 100, 600, 700)


def test_no_vest_box_still_queues_upper_body_when_loose(cfg):
    cfg(VEST_ID_ENABLED=True, VEST_OCR_REQUIRE_VEST_BOX=False)
    s = _service()
    out = s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {}, now=10.0)
    assert out[1]["ocr_pending"] is True
    assert out[1]["has_vest_box"] is False     # PPE vẫn theo box áo thật, không theo tờ giấy
    _, crop = s._q.get_nowait()
    h, w = crop.shape[:2]
    assert h == 600 - int(0.15 * 600) and w == 240   # bỏ phần đầu -> tận đáy box người, nới 10% hai bên


def test_strict_mode_needs_a_vest_box(cfg):
    cfg(VEST_ID_ENABLED=True, VEST_OCR_REQUIRE_VEST_BOX=True)
    s = _service()
    out = s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {}, now=10.0)
    assert out[1]["ocr_pending"] is False and s._q.empty()
    vest = Detection(cls_id=1, name="Vest", conf=0.9, bbox=(430, 250, 570, 450))
    out = s.update(0, "Cổng", FRAME, [(PERSON, 1)], [vest], {}, now=11.0)
    assert out[1]["ocr_pending"] is True and out[1]["has_vest_box"] is True


def test_vest_box_crop_is_still_preferred():
    crop = torso_crop(FRAME, PERSON, (430, 250, 570, 450))
    assert crop.shape[:2] == (232, 162)       # box áo nới 8%, không phải cả thân trên


def test_known_face_is_cut_off_so_it_cannot_be_read_as_zero(cfg):
    cfg(VEST_ID_ENABLED=True, VEST_OCR_REQUIRE_VEST_BOX=False)
    s = _service()
    face = (460, 120, 540, 260)                         # máy quét đứng gần: mặt chiếm phần trên lớn
    s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {1: {"face_bbox_full": face}}, now=10.0)
    _, crop = s._q.get_nowait()
    top = int(260 + 0.10 * 140)                          # ngay dưới cằm
    assert crop.shape[0] == 700 - top


class _Reader:
    def __init__(self, results):
        self.results = results

    def readtext(self, img, **kw):
        return self.results


def _box(h):
    return [[0, 0], [10, 0], [10, h], [0, h]]


def test_zero_reads_are_ignored_and_the_real_number_wins(cfg):
    cfg(VEST_OCR_MIN_CONF=0.45, VEST_NUMBER_MIN_DIGITS=1, VEST_NUMBER_MAX_DIGITS=4)
    from steelsight.people.vest import VestOCR
    ocr = VestOCR()
    # "0" to (mặt bị đọc nhầm) lẽ ra thắng nhờ cao hơn — giờ bị bỏ, số "3" trên giấy được chọn.
    ocr._reader = _Reader([(_box(300), "0", 0.9), (_box(120), "3", 0.8), (_box(40), "00", 0.95)])
    assert ocr.read_number(np.zeros((400, 300, 3), np.uint8)) == ("3", 0.8)
    ocr._reader = _Reader([(_box(300), "0", 0.9)])
    assert ocr.read_number(np.zeros((400, 300, 3), np.uint8)) is None


def test_debug_mode_shows_every_candidate_and_keeps_only_recent_crops(cfg, tmp_path):
    import time
    cfg(VEST_ID_ENABLED=True, VEST_OCR_REQUIRE_VEST_BOX=False, VEST_OCR_DEBUG=True,
        OCR_DEBUG_DIR=str(tmp_path), VEST_OCR_MIN_CONF=0.45, VEST_OCR_CONFIRM_HITS=1,
        VEST_OCR_CONFIRM_CONF=0.5)
    s = _service()
    s.ocr._reader = _Reader([(_box(120), "4", 0.62), (_box(100), "3", 0.41)])
    s._DEBUG_KEEP = 3
    for n in range(5):
        s._save_debug((0, 9), np.zeros((20, 20), np.uint8), "x", None)
    s.start()
    try:
        s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {}, now=10.0)
        deadline = time.time() + 3
        out = {}
        while time.time() < deadline:
            out = s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {}, now=10.1)
            if out[1]["ocr_debug"]:
                break
            time.sleep(0.02)
    finally:
        s.stop()
    assert out[1]["ocr_debug"] == "4:0.62 3:0.41"          # cả số bị bỏ (3, dưới 0.45) cũng hiện
    assert out[1]["vest_number"] == "4"
    files = sorted(p.name for p in tmp_path.iterdir())
    assert len(files) == 3 and "pick-4" in files[-1]


def test_camera_clock_band_is_greyed_out_before_ocr(cfg):
    cfg(VEST_OCR_OSD_BAND=0.07, VEST_OCR_MIN_PX=48)
    frame = np.full((1000, 800, 3), 255, np.uint8)
    person = (200, 0, 600, 1000)                 # đứng sát camera: box chạm mép trên / dưới
    crop = torso_crop(frame, person, (250, 600, 550, 1000))   # box áo chạm đáy khung hình
    y1 = 600 - int(0.08 * 400)
    bottom_band = (1000 - 70) - y1               # từ đây trở xuống là dải giờ / ngày
    assert (crop[bottom_band:] == 128).all()
    assert (crop[:bottom_band] == 255).all()


def _run_reads(cfg, reads, hits=3, conf_min=0.90):
    """Đưa một chuỗi lần đọc (số, độ tin cậy) qua VestService; trả các số đã xác nhận theo thứ tự."""
    import time
    cfg(VEST_ID_ENABLED=True, VEST_OCR_REQUIRE_VEST_BOX=False, VEST_OCR_DEBUG=False,
        VEST_OCR_MIN_CONF=0.45, VEST_OCR_CONFIRM_HITS=hits, VEST_OCR_CONFIRM_CONF=conf_min,
        VEST_OCR_RECHECK_SECONDS=0.1)
    s = _service()
    it = iter(reads)
    done = {"n": 0}

    class _Seq:
        def readtext(self, img, **kw):
            nxt = next(it, None)
            if nxt is None:
                return []
            done["n"] += 1
            return [(_box(100), nxt[0], nxt[1])]

    s.ocr._reader = _Seq()
    s.start()
    seen = []
    try:
        t0 = time.time()
        while time.time() - t0 < 5 and done["n"] < len(reads) + 1:
            out = s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {}, now=time.time())
            n = out[1]["vest_number"]
            if n and (not seen or seen[-1] != n):
                seen.append(n)
            time.sleep(0.03)
        time.sleep(0.2)
        n = s.update(0, "Cổng", FRAME, [(PERSON, 1)], [], {}, now=time.time())[1]["vest_number"]
        if n and (not seen or seen[-1] != n):
            seen.append(n)
    finally:
        s.stop()
    return seen


def test_number_needs_n_confident_reads_in_a_row(cfg):
    # 2 lần chắc -> chưa đủ; lần 0.70 bị bỏ qua (không cắt chuỗi); lần chắc thứ 3 -> xác nhận "3".
    assert _run_reads(cfg, [("3", 0.95), ("3", 0.97), ("3", 0.70), ("3", 0.93)]) == ["3"]
    assert _run_reads(cfg, [("3", 0.95), ("3", 0.97)]) == []


def test_fluctuating_reads_never_confirm(cfg):
    assert _run_reads(cfg, [("3", 0.95), ("8", 0.95), ("3", 0.95), ("8", 0.95), ("3", 0.95), ("2", 0.92)]) == []


def test_low_confidence_reads_never_confirm(cfg):
    assert _run_reads(cfg, [("4", 0.80)] * 6) == []


def test_confirmed_number_changes_only_after_a_full_run_of_another(cfg):
    reads = [("3", 0.95)] * 3 + [("2", 0.95)] * 2 + [("3", 0.95)] + [("2", 0.95)] * 3
    assert _run_reads(cfg, reads) == ["3", "2"]
