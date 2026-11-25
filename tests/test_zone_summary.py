from types import SimpleNamespace

from steelsight.web.state import AppState


def _fake(cameras, ref):
    return SimpleNamespace(engine=SimpleNamespace(cameras=cameras), cameras=cameras,
                           reference=SimpleNamespace(cameras=ref))


def test_zone_summary_groups_live_counts_by_erp_zone():
    cams = [{"code": "CAM-B1"}, {"code": "CAM-B2"}, {"code": "CAM-GATE"}, {"id": "CAM-537"}]
    ref = {"CAM-B1": {"zone_name": "Zone B"}, "CAM-B2": {"zone_name": "Zone B"},
           "CAM-GATE": {"zone_name": "Gate"}}
    stats = {0: {"online": True, "persons": 3, "violations": 1},
             1: {"online": True, "persons": 2, "violations": 0},
             2: {"online": False, "persons": 9, "violations": 9},   # mất tín hiệu: không cộng số cũ
             3: {"online": True, "persons": 1, "violations": 1}}
    got = {z["zone"]: z for z in AppState.zone_summary(_fake(cams, ref), stats)}
    assert got["Zone B"] == {"zone": "Zone B", "linked": True, "cameras": 2, "online": 2,
                             "persons": 5, "violators": 1}
    assert got["Gate"]["persons"] == 0 and got["Gate"]["online"] == 0
    assert got["Chưa gán khu vực"]["linked"] is False and got["Chưa gán khu vực"]["violators"] == 1
