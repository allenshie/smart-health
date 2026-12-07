import dataclasses

import pytest

from smart_health_record.external import (
    ExternalRecorder, ExternalSpec, ExternalSnapshot, make_external_spec,
)


def request_spec(**kw):
    base = dict(id="api", label="API", kind="http", mode="request")
    base.update(kw)
    return ExternalSpec(**base)


def conn_spec(**kw):
    return request_spec(id="mq", label="MQ", kind="mqtt", mode="connection", **kw)


@pytest.fixture
def req(clock, logger):
    return ExternalRecorder(request_spec(probe_idle_s=30), clock, logger)


@pytest.fixture
def conn(clock, logger):
    return ExternalRecorder(conn_spec(), clock, logger)


def test_initial_snapshot(req):
    s = req.snapshot()
    assert s.last_result_at is None and s.last_success_at is None
    assert s.consecutive_failures == 0 and s.connected is None
    assert s.reconnects == 0 and dict(s.metrics) == {}


def test_snapshot_fields_and_frozen(req):
    assert [f.name for f in dataclasses.fields(ExternalSnapshot)] == [
        "last_result_at", "last_success_at", "last_failure_at", "last_failure_reason",
        "last_failure_message", "consecutive_failures", "streak_recoverable", "connected",
        "disconnected_since", "reconnects", "metrics",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        req.snapshot().reconnects = 1


def test_failure_accumulates_and_success_resets(req, clock):
    req.record_failure("api_unreachable", "boom")
    clock.advance(1)
    req.record_failure("api_unreachable")
    s = req.snapshot()
    assert s.consecutive_failures == 2 and s.last_failure_at == 1001.0
    assert s.last_failure_reason == "api_unreachable" and s.last_failure_message is None
    clock.advance(1)
    req.record_success()
    s = req.snapshot()
    assert s.consecutive_failures == 0 and s.last_success_at == 1002.0
    assert s.last_result_at == 1002.0


def test_probe_success_resets_all_recoverable_streak(req, clock):
    for _ in range(3):
        req.record_failure("api_unreachable")
    clock.advance(5)
    req.record_probe_success()
    s = req.snapshot()
    assert s.consecutive_failures == 0
    assert s.last_success_at is None
    assert s.last_result_at == 1005.0


def test_probe_success_does_not_reset_streak_with_rejected(req):
    for _ in range(3):
        req.record_failure("api_rejected")
    req.record_failure("api_unreachable")
    req.record_probe_success()
    s = req.snapshot()
    assert s.consecutive_failures == 4
    assert s.last_failure_reason == "api_unreachable"


def test_probe_success_does_not_reset_when_first_is_not_recoverable(req):
    req.record_failure("api_rejected")
    req.record_probe_success()
    assert req.snapshot().consecutive_failures == 1


def test_streak_flag_resets_after_success(req):
    req.record_failure("api_rejected")
    req.record_success()
    req.record_failure("api_unreachable")
    req.record_probe_success()
    assert req.snapshot().consecutive_failures == 0


def test_custom_probe_recovers(clock, logger):
    r = ExternalRecorder(request_spec(probe_recovers=frozenset({"api_rejected"})), clock, logger)
    r.record_failure("api_rejected")
    r.record_probe_success()
    assert r.snapshot().consecutive_failures == 0


def test_next_probe_in_s(req, clock, logger):
    assert req.next_probe_in_s() == 0
    req.record_success()
    clock.advance(10)
    assert req.next_probe_in_s() == 20
    clock.advance(25)
    assert req.next_probe_in_s() == 0


def test_next_probe_counts_after_red(req, clock):
    for _ in range(5):
        req.record_failure("api_unreachable")
    clock.advance(4)
    assert req.next_probe_in_s() == 26


def test_next_probe_restarted_by_probe_success(req, clock):
    req.record_failure("api_unreachable")
    clock.advance(30)
    req.record_probe_success()
    assert req.next_probe_in_s() == 30


def test_next_probe_none_without_config_or_in_connection(clock, logger, conn):
    assert ExternalRecorder(request_spec(), clock, logger).next_probe_in_s() is None
    assert conn.next_probe_in_s() is None
    r = ExternalRecorder(conn_spec(probe_idle_s=30), clock, logger)
    assert r.next_probe_in_s() is None


def test_set_connected_reconnects(conn, clock):
    conn.set_connected(True)
    s = conn.snapshot()
    assert s.connected is True and s.reconnects == 0 and s.last_failure_at is None
    clock.advance(5)
    conn.set_connected(False, "broker_down", "password=x")
    s = conn.snapshot()
    assert s.connected is False and s.disconnected_since == 1005.0
    assert s.last_failure_reason == "broker_down" and s.last_failure_message == "password=***"
    clock.advance(5)
    conn.set_connected(False, "broker_down")  # 重複斷線不改起點
    assert conn.snapshot().disconnected_since == 1005.0
    clock.advance(5)
    conn.set_connected(True)
    s = conn.snapshot()
    assert s.reconnects == 1 and s.disconnected_since is None
    assert s.last_failure_at == 1015.0 and s.connected is True


def test_set_connected_default_reason(conn):
    conn.set_connected(False)
    assert conn.snapshot().last_failure_reason == "disconnected"


def test_first_disconnect_counts_as_result(conn, clock):
    conn.set_connected(False)
    assert conn.snapshot().last_result_at == 1000.0


@pytest.mark.parametrize("call", [
    lambda r: r.set_connected(True),
])
def test_wrong_mode_in_request(req, log_handler, call):
    call(req)
    call(req)
    assert req.snapshot().connected is None
    assert len(log_handler.messages) == 1 and "api" in log_handler.messages[0]


def test_wrong_mode_in_connection(conn, log_handler):
    conn.record_failure("api_unreachable")
    conn.record_success()
    conn.record_probe_success()
    s = conn.snapshot()
    assert s.consecutive_failures == 0 and s.last_result_at is None
    assert len(log_handler.messages) == 1


def test_invalid_reason(req, log_handler):
    req.record_failure("Bad Reason!")
    req.record_failure(123)
    assert req.snapshot().last_failure_reason == "invalid_reason"
    assert len(log_handler.messages) == 1
    assert "Bad Reason" not in log_handler.messages[0]


def test_invalid_reason_in_connection(conn):
    conn.set_connected(False, "No Good")
    assert conn.snapshot().last_failure_reason == "invalid_reason"


def test_message_masked(req):
    req.record_failure("api_rejected", "password=x")
    assert req.snapshot().last_failure_message == "password=***"


def test_metrics(req, log_handler):
    req.set_metric("last_status", 404)
    req.set_metric("note", "token=abc")
    req.set_metric("bad", object())
    req.set_metric(5, 1)
    m = dict(req.snapshot().metrics)
    assert m == {"last_status": 404, "note": "token=***"}
    assert len(log_handler.messages) == 2


def test_nothing_raises_when_clock_raises(logger):
    def bad():
        raise RuntimeError("clock")

    for spec in (request_spec(probe_idle_s=5), conn_spec()):
        r = ExternalRecorder(spec, bad, logger)
        r.record_success()
        r.record_failure("api_unreachable", "x")
        r.record_probe_success()
        r.set_connected(True)
        r.set_connected(False)
        r.set_metric("a", 1)
        assert r.next_probe_in_s() is None
        assert r.snapshot() is not None


def test_message_str_failure_does_not_raise(req):
    class Bad:
        def __str__(self):
            raise RuntimeError("no")

    req.record_failure("api_unreachable", Bad())
    assert req.snapshot().consecutive_failures == 1


def test_make_external_spec_defaults():
    s = make_external_spec("api", "API", kind="http")
    assert s == ExternalSpec("api", "API", "http", "request", True, 3, 30.0, 30.0, None,
                             frozenset({"api_unreachable"}))


@pytest.mark.parametrize("kw", [
    dict(kind="HTTP"), dict(kind=1), dict(mode="x"), dict(enabled=lambda: True),
    dict(failure_threshold=0), dict(failure_threshold=1.5), dict(failure_threshold=True),
    dict(error_window_s=-1), dict(error_window_s=float("nan")),
    dict(startup_grace_s=float("inf")), dict(probe_idle_s=0), dict(probe_idle_s=-3),
    dict(probe_recovers=["Bad"]), dict(probe_recovers="api_unreachable"),
])
def test_make_external_spec_rejects(kw):
    args = dict(kind="http")
    args.update(kw)
    with pytest.raises(ValueError):
        make_external_spec("api", "API", **args)


def test_make_external_spec_rejects_bad_id_and_label():
    with pytest.raises(ValueError):
        make_external_spec("Bad", "API", kind="http")
    with pytest.raises(ValueError):
        make_external_spec("api", 5, kind="http")


def test_make_external_spec_probe_recovers_frozen():
    s = make_external_spec("api", "API", kind="http", probe_recovers=["a_b", "c_d"])
    assert s.probe_recovers == frozenset({"a_b", "c_d"})


def test_first_connect_after_initial_disconnect_is_not_a_reconnect(conn, clock):
    from smart_health_record.external_rules import evaluate_external

    conn.set_connected(False)
    clock.advance(5)
    conn.set_connected(True)
    s = conn.snapshot()
    assert s.reconnects == 0
    assert s.last_failure_at == 1005.0  # 從紅燈恢復，失敗窗口照算
    state = evaluate_external(conn_spec(), s, now=1010.0, started_at=1000.0)
    assert state[0] == "degraded"
    clock.advance(5)
    conn.set_connected(False)
    clock.advance(5)
    conn.set_connected(True)
    assert conn.snapshot().reconnects == 1
