import time

from steelsight.erp.outbox import Outbox, SyncGate


def test_events_come_out_in_order(engine):
    ob = Outbox(engine)
    a = ob.put("gate_in", {"n": 1})
    ob.put("violation", {"n": 2})
    ob.put("gate_out", {"n": 3})
    head = ob.head("db")
    assert head["event_id"] == a and head["payload"] == {"n": 1}
    ob.mark_done(head["seq"])
    assert ob.head("db")["kind"] == "violation"


def test_burst_alert_and_telegram_lanes_are_gone(engine):
    import pytest
    ob = Outbox(engine)
    for lane in ("api", "tg"):                    # CR-02 and Telegram removal
        with pytest.raises(ValueError):
            ob.put("alert", {}, lane=lane)


def test_retry_keeps_the_head_until_its_time(engine):
    ob = Outbox(engine)
    ob.put("gate_in", {})
    ob.put("gate_out", {})
    head = ob.head("db")
    ob.mark_retry(head["seq"], "offline", delay=30)
    # The lane waits: a later event must not overtake an earlier one for the same worker.
    assert ob.head("db") is None
    later = ob.head("db", now=time.time() + 31)
    assert later["seq"] == head["seq"] and later["attempts"] == 1


def test_failed_events_step_aside_and_can_be_requeued(engine):
    ob = Outbox(engine)
    ob.put("violation", {"n": 1})
    ob.put("violation", {"n": 2})
    first = ob.head("db")
    ob.mark_failed(first["seq"], "unknown camera")
    assert ob.head("db")["payload"] == {"n": 2}
    assert ob.counts()["failed"] == 1
    assert ob.failures()[0]["error"] == "unknown camera"
    assert ob.requeue_failed() == 1
    assert ob.head("db")["payload"] == {"n": 1}


def test_event_id_is_kept(engine):
    ob = Outbox(engine)
    eid = ob.put("violation", {}, event_id="6f1d2c3a-5b7e-4c1f-9a2d-8e3b4c5d6e7f")
    assert eid == "6f1d2c3a-5b7e-4c1f-9a2d-8e3b4c5d6e7f"
    assert ob.head("db")["event_id"] == eid


def test_sync_gate_drops_events_while_sync_is_off(engine, cfg):
    ob = Outbox(engine)
    gate = SyncGate(ob)
    cfg(ERP_SYNC_ENABLED=False)
    assert gate.put("violation", {}) is None
    assert ob.counts()["pending"] == 0
    cfg(ERP_SYNC_ENABLED=True)
    assert gate.put("violation", {}) is not None
    assert ob.pending("db") == 1
