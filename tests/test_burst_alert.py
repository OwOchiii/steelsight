from steelsight.erp.mapping import BurstCounter


def test_five_violations_inside_ten_minutes_alert_once():
    b = BurstCounter(window_seconds=600, limit=5)
    assert [b.add("CAM-B2", t) for t in (0, 120, 240, 360)] == [None] * 4
    assert b.add("CAM-B2", 480) == {"violationCount": 5, "windowSeconds": 600, "cameraCode": "CAM-B2"}
    assert b.add("CAM-B2", 500) is None


def test_five_violations_spread_over_more_than_ten_minutes_do_not_alert():
    b = BurstCounter(window_seconds=600, limit=5)
    assert [b.add("CAM-B2", t) for t in (0, 200, 400, 601, 802)] == [None] * 5
