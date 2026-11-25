"""Gallery: tên hiển thị = họ tên ERP, mã nhân viên giữ riêng cho bản ghi chấm công."""
import numpy as np

from steelsight.people.identity import ErpGallery


def _vec(seed):
    v = np.random.default_rng(seed).normal(size=512)
    return list(v / np.linalg.norm(v))


def test_full_name_is_display_name_and_code_kept_separately():
    g = ErpGallery()
    g.set_rows([(5, "An02", "Nguyễn Vũ An", _vec(1)), (6, "Man01", None, _vec(2)),
                (7, "HSE01", "   ", _vec(3))])
    assert g.name_of("5") == "Nguyễn Vũ An"
    assert g.code_of("5") == "An02"
    assert g.name_of("6") == "Man01"          # chưa có họ tên -> mã
    assert g.name_of("7") == "HSE01"          # họ tên rỗng -> mã
    wid, name, score = g.match(_vec(1))
    assert (wid, name) == ("5", "Nguyễn Vũ An") and score > 0.99
    row = next(r for r in g.list_workers() if r["user_id"] == 5)
    assert row["name"] == "Nguyễn Vũ An" and row["employee_code"] == "An02"


def test_legacy_three_tuple_rows_still_accepted():
    g = ErpGallery()
    g.set_rows([(9, "W009", _vec(4))])
    assert g.name_of("9") == "W009" and g.code_of("9") == "W009"


def test_several_angles_of_one_worker_match_by_the_closest_one():
    # ERP V14: một công nhân có thể có ảnh FRONT + LEFT + RIGHT -> nhiều dòng READY cùng user_id.
    front, left, other = _vec(10), _vec(11), _vec(12)
    g = ErpGallery()
    g.set_rows([(5, "An02", "Nguyễn Vũ An", front), (5, "An02", "Nguyễn Vũ An", left),
                (6, "Binh01", "Trần Bình", other)])
    assert g.worker_count == 2
    assert sorted(r["user_id"] for r in g.list_workers()) == [5, 6]
    # Mặt quay nghiêng (gần vector LEFT) vẫn ra đúng người, điểm theo góc giống nhất.
    wid, _, score = g.match(left)
    assert wid == "5" and score > 0.99
