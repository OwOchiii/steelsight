from datetime import datetime, timedelta, timezone

import pytest

from steelsight.erp.mapping import (aware, box_pct, confidence_pct, erp_types, row_event_id,
                                    similarity, vest_key, violation_rows)


def test_types_map_to_erp_enum():
    # SRS BR-45 / CR-06: both items missing is ONE violation, NO_HARD_HAT_AND_VEST.
    assert erp_types("missing_helmet") == ("NO_HARD_HAT",)
    assert erp_types("missing_vest") == ("NO_VEST",)
    assert erp_types("missing_both") == ("NO_HARD_HAT_AND_VEST",)
    assert erp_types("intruder") == ("NO_VEST",)
    with pytest.raises(ValueError):
        erp_types("no_gloves")


def test_confidence_is_percent_and_clamped():
    assert confidence_pct(0.873) == 87.3
    assert confidence_pct(1.7) == 100.0
    assert confidence_pct(-0.2) == 0.0
    assert confidence_pct(None) is None


def test_box_is_percent_of_frame_and_clamped():
    assert box_pct((100, 50, 300, 450), 800, 500) == {
        "box_x": 12.5, "box_y": 10.0, "box_w": 25.0, "box_h": 80.0}
    clipped = box_pct((-20, -10, 900, 600), 800, 500)
    assert clipped == {"box_x": 0.0, "box_y": 0.0, "box_w": 100.0, "box_h": 100.0}
    assert box_pct(None, 800, 500)["box_x"] is None


@pytest.mark.parametrize("raw,key", [("12", "12"), ("012", "12"), ("V-012", "12"),
                                     ("0", "0"), ("000", "0"), ("", ""), ("ABC", "")])
def test_vest_key_matches_by_digits(raw, key):
    assert vest_key(raw) == key


def test_aware_adds_zone_only_to_naive_times():
    naive = datetime(2026, 11, 6, 9, 30)
    assert aware(naive).tzinfo is not None
    fixed = datetime(2026, 11, 6, 9, 30, tzinfo=timezone(timedelta(hours=7)))
    assert aware(fixed) is fixed


def _rows(local_type="missing_both", **kw):
    args = dict(local_id="11111111-2222-3333-4444-555555555555", local_type=local_type,
                ts=datetime(2026, 11, 6, 9, 30, 15), confidence=0.61,
                bbox=(80, 40, 240, 440), frame_size=(800, 500), camera_code="CAM-B2",
                local_snapshot="C:/x.jpg")
    args.update(kw)
    return violation_rows(**args)


def test_missing_both_becomes_one_row_with_a_stable_id():
    rows = _rows()
    assert [p["violation_type"] for _, p in rows] == ["NO_HARD_HAT_AND_VEST"]
    ids = [eid for eid, _ in rows]
    assert ids == [eid for eid, _ in _rows()]        # retry-safe: same input, same id
    assert ids[0] == row_event_id("11111111-2222-3333-4444-555555555555", "NO_HARD_HAT_AND_VEST")
    assert rows[0][1]["snapshot_path"] == "violations/2026-11-06/11111111-2222-3333-4444-555555555555.jpg"


def test_violation_row_contents():
    (_, p), = _rows("missing_helmet", suggested_user_id="7", suggestion_similarity=0.61234)
    assert p["camera_code"] == "CAM-B2"
    assert p["confidence"] == 61.0
    assert p["box_x"] == 10.0 and p["box_h"] == 80.0
    # BR-47 / BR-48: the person is only a suggestion with its similarity; never user_id.
    assert p["suggested_user_id"] == 7 and p["suggestion_similarity"] == 0.612
    assert "user_id" not in p and "link_id" not in p and "link_event_id" not in p
    assert datetime.fromisoformat(p["detected_at"]).tzinfo is not None


def test_no_suggestion_means_no_similarity():
    (_, p), = _rows("missing_vest", suggestion_similarity=0.9)
    assert p["suggested_user_id"] is None and p["suggestion_similarity"] is None


def test_similarity_is_clamped_to_zero_one():
    assert similarity(1.2) == 1.0
    assert similarity(-0.1) == 0.0
    assert similarity(None) is None
