"""Hikvision RTSP paths and NVR channel discovery (no network: probe is faked)."""
from steelsight.vision import discovery


def test_hikvision_path_main_and_sub():
    assert discovery.hikvision_path(1) == "/Streaming/Channels/101"
    assert discovery.hikvision_path(1, "sub") == "/Streaming/Channels/102"
    assert discovery.hikvision_path(8, "main") == "/Streaming/Channels/801"
    assert discovery.hikvision_path(0) == "/Streaming/Channels/101"


def test_discover_nvr_channels_keeps_only_live_channels(monkeypatch):
    live = {"/Streaming/Channels/101", "/Streaming/Channels/301"}
    monkeypatch.setattr(discovery, "_tcp_open", lambda h, p, t: True)
    monkeypatch.setattr(discovery, "probe_source",
                        lambda url, timeout=0: any(url.endswith(x) for x in live))
    cams = discovery.discover_nvr_channels("192.168.1.100", "admin", "p@ss", max_channels=8)
    assert [c["channel"] for c in cams] == [1, 3]
    assert cams[0]["source"] == "rtsp://admin:p%40ss@192.168.1.100:554/Streaming/Channels/101"
    assert cams[1]["id"] == "CAM-NVR100-CH3" and cams[1]["name"] == "NVR 100 CH3"


def test_discover_nvr_channels_unreachable(monkeypatch):
    monkeypatch.setattr(discovery, "_tcp_open", lambda h, p, t: False)
    assert discovery.discover_nvr_channels("192.168.1.100", "admin", "x") == []
