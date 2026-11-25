"""SRS 23/11/2026 desktop rules that are plain settings or small units (BR-28, BR-29, BR-30, BR-41..44,
BR-73, BR-75, BR-76, CR-01, CR-02)."""

from steelsight.core import config
from steelsight.erp import sync
from steelsight.web import auth


def test_ppe_and_attendance_defaults_match_the_srs():
    assert config.EARLY_WARNING_SECONDS == 1.5          # BR-42
    assert config.HELMET_MISSING_SECONDS == 10.0        # BR-43
    assert config.VEST_MISSING_SECONDS == 3.0           # BR-43
    assert config.VIOLATION_COOLDOWN_SECONDS == 60.0    # BR-44
    assert config.HELMET_HEAD_ZONE == 0.35              # BR-41
    assert config.SAFETY_MIN_PERSON_PX == 40            # BR-41
    assert config.FACE_MIN_PX == 36                     # BR-28
    assert config.FACE_MATCH_THRESHOLD == 0.45          # BR-28, BR-47
    assert config.FACE_CONFIRM_HITS == 2 and config.FACE_CONFIRM_GAP_SECONDS == 1.0   # BR-28
    assert config.SCANNER_TOGGLE_SECONDS == 300.0       # BR-29
    assert sync.SHIFT_EARLY == "60 minutes"             # BR-30
    assert config.SYNC_RETRY_MAX_SECONDS == 60.0        # BR-74
    assert config.CAMERA_RECONNECT_SECONDS == 5.0       # BR-75
    assert config.EVIDENCE_RETENTION_DAYS == 30 and config.DISK_MIN_FREE_GB == 5.0   # BR-76


def test_vest_numbers_burst_alerts_and_telegram_are_gone():
    assert config.VEST_ID_ENABLED is False                                   # CR-01
    for name in ("BURST_WINDOW_SECONDS", "BURST_VIOLATION_LIMIT",           # CR-02
                 "TELEGRAM_BOT_TOKEN", "TELEGRAM_ENABLED", "DETECTION_API_KEY"):
        assert not hasattr(config, name), name
    assert not hasattr(sync, "post_alert") and not hasattr(sync, "send_telegram")
    sql = " ".join(v for k, v in vars(sync).items() if k.startswith("SQL_") and isinstance(v, str))
    assert "ppe_vest" not in sql and "ppe_linking" not in sql and "telegram" not in sql


def test_five_failed_logins_lock_for_fifteen_minutes(tmp_path):
    store = auth.AuthStore(str(tmp_path / "users.db"))
    try:
        assert store.create_user("admin", "correct-horse-1")[0]
        for _ in range(4):
            assert store.verify("admin", "wrong", ip="1.2.3.4")[0] is False
        assert store.locked_for("admin", "1.2.3.4") == 0          # 4 failures: not locked yet
        store.verify("admin", "wrong", ip="1.2.3.4")
        wait = store.locked_for("admin", "1.2.3.4")
        assert 899 <= wait <= 900                                  # BR-73: 15 minutes
        ok, msg = store.verify("admin", "correct-horse-1", ip="1.2.3.4")
        assert ok is False and "Thử lại sau" in msg
    finally:
        store.close()


def test_sessions_last_twelve_hours():
    assert auth.SESSION_TTL == 12 * 3600                          # BR-73
