"""Số áo bằng marker ArUco (ADR-122): đọc nghiêng / mờ, không đọc nhầm, nối vào VestService như OCR."""
import importlib.util
import os
import time

import cv2
import numpy as np
import pytest

from steelsight.people.marker import MarkerReader, dictionary, marker_crop
from steelsight.people.vest import VestService

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _marker_scene(vest_id, side=160, size=(480, 360)):
    """Ảnh BGR xám nhạt có marker `vest_id` (lề trắng) ở giữa."""
    img = np.full((size[1], size[0]), 170, np.uint8)
    m = cv2.aruco.generateImageMarker(dictionary("4X4_100"), vest_id, side, borderBits=1)
    pad = side // 6
    card = np.full((side + 2 * pad, side + 2 * pad), 255, np.uint8)
    card[pad:pad + side, pad:pad + side] = m
    y0, x0 = (size[1] - card.shape[0]) // 2, (size[0] - card.shape[1]) // 2
    img[y0:y0 + card.shape[0], x0:x0 + card.shape[1]] = card
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


@pytest.fixture
def marker_cfg(cfg):
    cfg(VEST_ID_METHOD="marker", VEST_MARKER_DICT="4X4_100", VEST_MARKER_MAX_ID=99, VEST_MARKER_CONFIRM_HITS=2)


def test_reads_straight_turned_and_blurred(marker_cfg):
    r = MarkerReader()
    scene = _marker_scene(3)
    assert r.read_number(scene) == ("3", 1.0)
    h, w = scene.shape[:2]
    # Xoay ~50° quanh trục đứng: cạnh xa co lại.
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[0, 0], [w * 0.64, h * 0.18], [w * 0.64, h * 0.82], [0, h]])
    turned = cv2.warpPerspective(scene, cv2.getPerspectiveTransform(src, dst), (w, h), borderValue=(170, 170, 170))
    assert r.read_number(turned) == ("3", 1.0)
    k = np.zeros((7, 7), np.float32); k[3, :] = 1 / 7                  # nhoè chuyển động ngang
    assert r.read_number(cv2.filter2D(scene, -1, k)) == ("3", 1.0)


def test_no_marker_reads_nothing_and_never_guesses(marker_cfg):
    best, raw, _ = MarkerReader().read_detail(np.full((300, 300, 3), 200, np.uint8))
    assert best is None and raw == []


def test_id_zero_and_ids_above_the_max_are_ignored(marker_cfg, cfg):
    best, raw, _ = MarkerReader().read_detail(_marker_scene(0))
    assert best is None and raw == [("M0", 1.0)]
    cfg(VEST_MARKER_MAX_ID=50)
    best, raw, _ = MarkerReader().read_detail(_marker_scene(77))
    assert best is None and raw == [("M77", 1.0)]


def test_marker_crop_is_the_whole_person_with_a_margin():
    frame = np.zeros((720, 1280, 3), np.uint8)
    crop = marker_crop(frame, (400, 100, 600, 700))
    assert crop.shape[:2] == (min(720, 760) - 40, 240)            # nới 10%, cắt theo mép khung hình


class _Links:
    count = 0

    def worker_for(self, number):
        return None


def test_marker_mode_confirms_after_two_sightings_without_a_vest_box(marker_cfg, cfg):
    cfg(VEST_ID_ENABLED=True, VEST_OCR_DEBUG=False, VEST_OCR_RECHECK_SECONDS=0.1)
    s = VestService(_Links())
    assert s.method == "marker" and s.ocr.ready
    frame = np.full((720, 1280, 3), 120, np.uint8)
    scene = _marker_scene(12, side=150, size=(300, 400))
    frame[200:600, 500:800] = scene
    person = [((480, 150, 820, 700), 1)]
    s.start()
    try:
        out = s.update(0, "Cổng", frame, person, [], {}, now=time.time())
        assert out[1]["has_vest_box"] is False
        deadline = time.time() + 3
        while time.time() < deadline and out[1]["vest_number"] is None:
            time.sleep(0.05)
            out = s.update(0, "Cổng", frame, person, [], {}, now=time.time())
    finally:
        s.stop()
    assert out[1]["vest_number"] == "12" and out[1]["ocr_debug"] == "M12:1.00"


def test_setting_switches_the_reader_at_runtime(marker_cfg, cfg):
    s = VestService(_Links())
    assert isinstance(s.ocr, MarkerReader)
    cfg(VEST_ID_METHOD="ocr")
    assert s.method == "ocr" and not isinstance(s.ocr, MarkerReader)


def _generator():
    spec = importlib.util.spec_from_file_location("make_vest_markers", os.path.join(ROOT, "scripts", "make_vest_markers.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def test_printed_page_reads_back_as_its_vest_number(marker_cfg):
    gen = _generator()
    page = gen.make_page(7, size_cm=15, paper="A4")
    assert page.shape == (gen.cm(29.7), gen.cm(21.0))
    small = cv2.resize(page, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)   # như camera thấy từ xa
    assert MarkerReader().read_number(cv2.cvtColor(small, cv2.COLOR_GRAY2BGR)) == ("7", 1.0)


def test_twenty_cm_does_not_fit_a4_but_fits_a3(marker_cfg):
    gen = _generator()
    with pytest.raises(ValueError):
        gen.make_page(3, size_cm=20, paper="A4")
    assert gen.make_page(3, size_cm=20, paper="A3").shape == (gen.cm(42.0), gen.cm(29.7))
