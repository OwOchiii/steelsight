import os

import pytest

from steelsight.records import report


class EmptyStorage:
    def for_day(self, day):
        return []

    def counts_for_day(self, day):
        return {}


@pytest.mark.parametrize("day,expected", [("2026-11-08", "2026-11-08"), ("2026-1-5", "2026-01-05"),
                                          ("../../../evidence", None), ("2026-13-01", None),
                                          ("", None), (None, None)])
def test_parse_day_accepts_only_real_dates(day, expected):
    assert report.parse_day(day) == expected


def test_crafted_day_cannot_delete_folders(tmp_path, cfg):
    reports = tmp_path / "data" / "reports"
    victim = tmp_path / "data" / "evidence"
    reports.mkdir(parents=True)
    victim.mkdir()
    (victim / "keep.jpg").write_bytes(b"x")
    (reports / ".thumbs_..").mkdir()
    cfg(REPORTS_DIR=str(reports), REPORT_EMBED_EVIDENCE=True)

    assert report.build_report("../../../evidence", storage=EmptyStorage()) is None
    assert (victim / "keep.jpg").exists()


def test_valid_day_still_builds_a_report(tmp_path, cfg):
    cfg(REPORTS_DIR=str(tmp_path), REPORT_EMBED_EVIDENCE=True)
    path = report.build_report("2026-11-08", storage=EmptyStorage())
    assert os.path.basename(path) == "BaoCao_ViPham_2026-11-08.xlsx" and os.path.isfile(path)


def test_person_column_shows_the_name_or_not_identified(tmp_path, cfg):
    from openpyxl import load_workbook

    class TwoRows(EmptyStorage):
        def for_day(self, day):
            row = {"ts": "2026-11-08T09:00:00", "type": "missing_vest", "severity": "warning",
                   "confidence": 0.8, "location": "Khu B", "person_id": 12}
            return [{**row, "worker_name": "An"}, {**row, "worker_name": None}]

    cfg(REPORTS_DIR=str(tmp_path), REPORT_EMBED_EVIDENCE=False)
    ws = load_workbook(report.build_report("2026-11-08", storage=TwoRows())).active
    assert [ws.cell(row=r, column=6).value for r in (7, 8, 9)] == ["Người", "An", "Chưa xác định"]
