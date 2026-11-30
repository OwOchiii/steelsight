"""Camera display names, and alerts named after the camera's ERP zone."""
from steelsight.engine import Engine
from steelsight.erp.sync import ErpReference
from steelsight.safety.monitor import CooldownBook, SafetyMonitor
from steelsight.web.routes.cameras import _erp_fields


def test_a_camera_can_be_renamed_and_a_blank_name_keeps_the_old_one():
    cam = {"id": "c1", "name": "Camera 1", "role": "zone", "code": "CAM-B2"}
    assert _erp_fields(dict(cam), {"name": "  Kho thép phía Bắc  "})["name"] == "Kho thép phía Bắc"
    assert _erp_fields(dict(cam), {"name": "   "})["name"] == "Camera 1"
    assert len(_erp_fields(dict(cam), {"name": "x" * 300})["name"]) == 100


def test_the_reference_names_the_zone_of_a_camera_code():
    ref = ErpReference()
    ref.cameras = {"CAM-B2": {"id": 2, "zone_id": 5, "zone_name": "Khu B2"}}
    assert ref.zone_of(" CAM-B2 ") == "Khu B2"
    assert ref.zone_of("CAM-X") is None and ref.zone_of(None) is None


def test_alerts_use_the_zone_once_the_erp_knows_it_and_the_camera_name_before():
    ref = ErpReference()
    cam = {"name": "Camera 1", "code": "CAM-B2"}
    eng = Engine([cam], None, None, None, place_of=lambda c: ref.zone_of(c.get("code")))
    monitor = SafetyMonitor(lambda: eng.place_of(cam, 0), 0, CooldownBook())
    assert monitor.location == "Camera 1"                      # ERP not loaded yet
    ref.cameras = {"CAM-B2": {"id": 2, "zone_id": 5, "zone_name": "Khu B2"}}
    assert monitor.location == "Khu B2"
    assert SafetyMonitor("Cổng", 0, CooldownBook()).location == "Cổng"
