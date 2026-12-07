from types import MappingProxyType

from smart_health_record.external import ExternalRecorder, ExternalSnapshot, ExternalSpec
from smart_health_record.external_rules import (
    MSG_EXT_STARTING, MSG_NEVER_CONNECTED, evaluate_external, external_metrics,
)

START = 1000.0


def req_spec(**kw):
    base = dict(id="api", label="API", kind="http", mode="request")
    base.update(kw)
    return ExternalSpec(**base)


def conn_spec(**kw):
    return req_spec(id="mq", kind="mqtt", mode="connection", **kw)


def snap(**kw):
    base = dict(last_result_at=None, last_success_at=None, last_failure_at=None,
                last_failure_reason=None, last_failure_message=None, consecutive_failures=0,
                streak_recoverable=True, connected=None, disconnected_since=None,
                reconnects=0, metrics=MappingProxyType({}))
    base.update(kw)
    return ExternalSnapshot(**base)


def ev(spec, s, at):
    return evaluate_external(spec, s, now=START + at, started_at=START)


def test_rule1_disabled_beats_everything():
    s = snap(consecutive_failures=9, last_failure_reason="x", last_result_at=START)
    assert ev(req_spec(enabled=False), s, 1) == ("disabled", "disabled", None)


def test_rule2_waiting_within_grace_and_boundary():
    for spec in (req_spec(), conn_spec()):
        assert ev(spec, snap(), 0) == ("waiting", "starting", MSG_EXT_STARTING)
        assert ev(spec, snap(), 30)[0] == "waiting"  # <= 邊界


def test_request_idle_after_grace_is_ok():
    assert ev(req_spec(), snap(), 30.1) == ("ok", None, None)


def test_connection_never_connected_after_grace():
    assert ev(conn_spec(), snap(), 31) == ("unavailable", "never_connected", MSG_NEVER_CONNECTED)


def test_connection_disconnect_in_grace_is_red_immediately():
    s = snap(last_result_at=START + 1, connected=False, disconnected_since=START + 1,
             last_failure_reason="disconnected", last_failure_message="lost")
    assert ev(conn_spec(), s, 2) == ("unavailable", "disconnected", "lost")


def test_connection_connected_in_grace_is_ok():
    assert ev(conn_spec(), snap(last_result_at=START, connected=True), 1) == ("ok", None, None)


def test_rule4_threshold():
    spec = req_spec(failure_threshold=3)
    base = dict(last_result_at=START + 5, last_failure_at=START + 5,
                last_failure_reason="api_rejected", last_failure_message="HTTP 404")
    assert ev(spec, snap(consecutive_failures=2, **base), 6)[0] == "degraded"
    assert ev(spec, snap(consecutive_failures=3, **base), 6) == (
        "unavailable", "api_rejected", "連續 3 次失敗：HTTP 404")


def test_rule4_without_message():
    s = snap(consecutive_failures=4, last_result_at=START, last_failure_at=START,
             last_failure_reason="api_unreachable")
    assert ev(req_spec(), s, 1) == ("unavailable", "api_unreachable", "連續 4 次失敗")


def test_rule4_stays_red_after_error_window():
    s = snap(consecutive_failures=3, last_result_at=START, last_failure_at=START,
             last_failure_reason="r")
    assert ev(req_spec(), s, 500)[0] == "unavailable"


def test_rule6_window_boundary_request():
    s = snap(consecutive_failures=0, last_result_at=START + 1, last_success_at=START + 1,
             last_failure_at=START, last_failure_reason="api_unreachable",
             last_failure_message="m")
    spec = req_spec(error_window_s=30)
    assert ev(spec, s, 30) == ("degraded", "api_unreachable", "m")
    assert ev(spec, s, 30.01) == ("ok", None, None)


def test_connection_reconnect_degraded_then_green():
    s = snap(last_result_at=START + 100, connected=True, reconnects=1,
             last_failure_at=START + 100, last_failure_reason="disconnected",
             last_failure_message="lost")
    spec = conn_spec(error_window_s=30)
    assert ev(spec, s, 110) == ("degraded", "disconnected", "lost")
    assert ev(spec, s, 130)[0] == "degraded"
    assert ev(spec, s, 131) == ("ok", None, None)


def test_connection_ignores_failure_threshold():
    s = snap(last_result_at=START, connected=True, consecutive_failures=9)
    assert ev(conn_spec(), s, 1) == ("ok", None, None)


def test_not_affected_by_wait_for_ready_inputs():
    # 只用 started_at：沒有就緒概念，寬限期一律從 started_at 起算
    assert ev(req_spec(startup_grace_s=5), snap(), 6) == ("ok", None, None)


def test_section4_example_table(clock, logger):
    spec = req_spec(probe_idle_s=30, failure_threshold=3, error_window_s=30)
    r = ExternalRecorder(spec, clock, logger)

    def state():
        return evaluate_external(spec, r.snapshot(), now=clock(), started_at=START)

    r.record_failure("api_unreachable")  # 0 s
    assert state()[0] == "degraded"
    clock.advance(30)
    r.record_failure("api_unreachable")  # 30 s 探測失敗
    assert state()[0] == "degraded"
    clock.advance(30)
    r.record_failure("api_unreachable")  # 60 s
    assert state()[:2] == ("unavailable", "api_unreachable")
    clock.advance(30)
    r.record_probe_success()  # 90 s
    assert state()[0] == "degraded"
    clock.advance(0.01)  # 最後失敗在 60 s，窗口到 90 s 為止
    assert state() == ("ok", None, None)


def test_probe_with_rejected_streak_stays_red(clock, logger):
    spec = req_spec(probe_idle_s=30)
    r = ExternalRecorder(spec, clock, logger)
    for _ in range(3):
        r.record_failure("api_rejected", "HTTP 404")
    r.record_failure("api_unreachable")
    r.record_probe_success()
    state = evaluate_external(spec, r.snapshot(), now=clock(), started_at=START)
    assert state[:2] == ("unavailable", "api_unreachable")


def test_metrics_request(clock, logger):
    spec = req_spec()
    r = ExternalRecorder(spec, clock, logger)
    assert external_metrics(spec, r.snapshot(), clock()) == {
        "consecutive_failures": 0, "last_success_age_s": None}
    r.record_success()
    clock.advance(10)
    r.record_probe_success()
    clock.advance(5)
    m = external_metrics(spec, r.snapshot(), clock())
    assert m["last_success_age_s"] == 15  # 探測成功不更新
    r.record_failure("api_unreachable")
    assert external_metrics(spec, r.snapshot(), clock())["consecutive_failures"] == 1


def test_metrics_connection(clock, logger):
    spec = conn_spec()
    r = ExternalRecorder(spec, clock, logger)
    r.set_connected(True)
    assert external_metrics(spec, r.snapshot(), clock()) == {
        "reconnects": 0, "disconnected_for_s": None}
    r.set_connected(False)
    clock.advance(7)
    assert external_metrics(spec, r.snapshot(), clock())["disconnected_for_s"] == 7
    r.set_connected(True)
    m = external_metrics(spec, r.snapshot(), clock())
    assert m["reconnects"] == 1 and m["disconnected_for_s"] is None


def test_metrics_auto_overrides_user_and_keeps_others(clock, logger):
    spec = req_spec()
    r = ExternalRecorder(spec, clock, logger)
    r.set_metric("consecutive_failures", 99)
    r.set_metric("last_status", 404)
    m = external_metrics(spec, r.snapshot(), clock())
    assert m["consecutive_failures"] == 0 and m["last_status"] == 404
