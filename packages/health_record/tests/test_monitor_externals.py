"""HealthMonitor 的外部節點：註冊（規格 8.5）與評估（規格 8.2、8.3 規則 5a）。

輸出格式（topology、status、recent_transitions）的測試在 test_externals_output.py。
"""
import logging

import pytest
from monitor_support import simple

from smart_health_record import ExternalRecorder
from smart_health_record.evaluator import evaluate_node
from smart_health_record.recorder import RecorderSnapshot
from smart_health_record.topology import NodeSpec


def one_external(m, ext_id="mqtt", *, mode="connection", **node_kw):
    """lane main、外部 ext_id、節點 a（宣告 externals=[ext_id]）。"""
    m.add_lane("main", "Main")
    ext = m.add_external(ext_id, ext_id.upper(), kind="mqtt", mode=mode)
    node_kw.setdefault("startup_grace_s", 0)
    rec = m.add_node("a", "A", "main", externals=[ext_id], **node_kw)
    return ext, rec


def node_state(m, node_id):
    n = m.status()["nodes"][node_id]
    return n["state"], n["reason"], n["message"]


def ext_state(m, ext_id):
    e = m.status()["externals"][ext_id]
    return e["state"], e["reason"], e["message"]


# ================================================================ 註冊

def test_add_external_returns_recorder_and_external_returns_same(make):
    m = make()
    m.add_lane("main", "Main")
    api = m.add_external("event-api", "Event API", kind="http")
    mq = m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection")
    assert isinstance(api, ExternalRecorder)
    assert m.external("event-api") is api
    assert m.external("mqtt") is mq
    m.start()
    assert m.external("mqtt") is mq  # 開始後仍可取得


def test_external_missing_raises_key_error(make):
    m = make()
    simple(m)
    with pytest.raises(KeyError) as info:
        m.external("missing")
    assert info.value.args == ("external 'missing' 不存在",)
    with pytest.raises(KeyError):
        m.external("a")  # 內部節點不是外部節點


@pytest.mark.parametrize("bad", [None, 1, b"a", ["a"], {"a": 1}, ("a",)])
def test_external_non_string_raises_key_error(make, bad):
    m = make()
    m.add_external("a", "A", kind="http")
    with pytest.raises(KeyError) as info:
        m.external(bad)
    assert info.value.args == (f"external {bad!r} 不存在",)


def test_recorder_does_not_return_external(make):
    m = make()
    m.add_external("mqtt", "MQTT", kind="mqtt")
    with pytest.raises(KeyError):
        m.recorder("mqtt")


@pytest.mark.parametrize("kw", [
    {"external_id": "Bad"},
    {"external_id": "1a"},
    {"external_id": None},
    {"kind": "HTTP"},
    {"kind": "http api"},
    {"kind": ""},
    {"mode": "push"},
    {"mode": None},
    {"failure_threshold": 0},
    {"failure_threshold": -1},
    {"failure_threshold": 1.5},
    {"failure_threshold": True},
    {"probe_idle_s": 0},
    {"probe_idle_s": -1.0},
    {"error_window_s": -1},
    {"startup_grace_s": float("nan")},
    {"enabled": lambda: True},
    {"enabled": 1},
    {"probe_recovers": "api_unreachable"},
    {"probe_recovers": ["Bad"]},
    {"label": 1},
])
def test_add_external_invalid_raises_value_error(make, kw):
    m = make()
    args = {"external_id": "api", "label": "API", "kind": "http"}
    args.update(kw)
    ext_id, label = args.pop("external_id"), args.pop("label")
    with pytest.raises(ValueError):
        m.add_external(ext_id, label, **args)
    if isinstance(ext_id, str):
        with pytest.raises(KeyError):
            m.external(ext_id)  # 失敗的註冊不留下任何東西


def test_add_external_duplicate_raises(make):
    m = make()
    first = m.add_external("mqtt", "MQTT", kind="mqtt")
    with pytest.raises(ValueError):
        m.add_external("mqtt", "MQTT 2", kind="mqtt")
    assert m.external("mqtt") is first


def test_external_id_colliding_with_node_raises(make):
    m = make()
    simple(m)  # 節點 a
    with pytest.raises(ValueError):
        m.add_external("a", "A", kind="http")
    with pytest.raises(KeyError):
        m.external("a")


def test_node_id_colliding_with_external_raises(make):
    m = make()
    m.add_lane("main", "Main")
    m.add_external("a", "A", kind="http")
    with pytest.raises(ValueError):
        m.add_node("a", "A", "main")
    with pytest.raises(KeyError):
        m.recorder("a")


@pytest.mark.parametrize("call", ["start", "evaluate_once"])
def test_add_external_after_start_raises(make, call):
    m = make()
    simple(m)
    getattr(m, call)()
    with pytest.raises(ValueError):
        m.add_external("mqtt", "MQTT", kind="mqtt")


def test_add_node_externals_string_raises(make):
    m = make()
    m.add_lane("main", "Main")
    m.add_external("mqtt", "MQTT", kind="mqtt")
    with pytest.raises(ValueError):
        m.add_node("a", "A", "main", externals="mqtt")


def test_add_node_externals_bad_id_raises(make):
    m = make()
    m.add_lane("main", "Main")
    with pytest.raises(ValueError):
        m.add_node("a", "A", "main", externals=["MQTT"])


@pytest.mark.parametrize("call", ["start", "evaluate_once"])
def test_add_node_externals_missing_raises_at_start(make, call):
    m = make()
    m.add_lane("main", "Main")
    m.add_external("mqtt", "MQTT", kind="mqtt")
    m.add_node("a", "A", "main", externals=["mqtt", "event-api"])  # 新增時不檢查
    with pytest.raises(ValueError, match="event-api"):
        getattr(m, call)()


def test_add_node_externals_cannot_reference_internal_node(make):
    m = make()
    m.add_lane("main", "Main")
    m.add_node("b", "B", "main")
    m.add_node("a", "A", "main", externals=["b"])
    with pytest.raises(ValueError):
        m.start()


def test_add_node_externals_accepts_any_sequence(make):
    m = make()
    m.add_lane("main", "Main")
    m.add_external("mqtt", "MQTT", kind="mqtt")
    m.add_node("a", "A", "main", externals=("mqtt",))
    m.start()
    assert m.topology()["nodes"][0]["externals"] == ["mqtt"]


# ================================================================ 規則 5a（純函式）

STARTED = 1000.0


def _spec(**kw):
    base = dict(
        id="n", label="N", lane="main", upstream=(), dependencies=(),
        stale_after_s=None, stuck_after_s=None, startup_grace_s=0.0,
        error_window_s=30.0, stale_reason="stale_success",
    )
    base.update(kw)
    return NodeSpec(**base)


def _snap(**kw):
    base = dict(
        last_success_at=STARTED + 1, last_error_at=None, last_error_reason=None,
        last_error_message=None, in_progress_since=None, fatal_reason=None,
        fatal_message=None, metrics={},
    )
    base.update(kw)
    return RecorderSnapshot(**base)


def _ev(spec=None, snap=None, *, external_states=None, dependencies=None,
        upstream_states=None, lane_blocked=False, now=STARTED + 100):
    return evaluate_node(
        spec or _spec(externals=("mqtt",)), snap or _snap(), now=now, started_at=STARTED,
        enabled=True, dependencies=dependencies or {}, upstream_states=upstream_states or {},
        lane_blocked=lane_blocked, external_states=external_states or {},
    )


def test_nodespec_externals_defaults_to_empty():
    assert _spec().externals == ()


def test_evaluate_node_external_states_is_optional():
    spec = _spec()
    assert evaluate_node(spec, _snap(), now=STARTED + 10, started_at=STARTED, enabled=True,
                         dependencies={}, upstream_states={}, lane_blocked=False) \
        == ("ok", None, None)


def test_rule_5a_external_unavailable():
    assert _ev(external_states={"mqtt": "unavailable"}) == \
        ("waiting", "external_unavailable", "外部 mqtt 無法使用")


@pytest.mark.parametrize("state", ["ok", "degraded", "disabled", "waiting"])
def test_rule_5a_other_external_states_do_not_affect(state):
    assert _ev(external_states={"mqtt": state}) == ("ok", None, None)


def test_rule_5a_ignores_externals_not_declared_by_node():
    assert _ev(_spec(externals=()), external_states={"mqtt": "unavailable"}) == \
        ("ok", None, None)


def test_rule_5a_message_follows_node_declaration_order():
    spec = _spec(externals=("mqtt", "db", "event-api"))
    states = {"event-api": "unavailable", "db": "ok", "mqtt": "unavailable"}
    assert _ev(spec, external_states=states) == \
        ("waiting", "external_unavailable", "外部 mqtt、event-api 無法使用")


def test_rule_5a_before_lane_upstream_and_stale():
    spec = _spec(externals=("mqtt",), stale_after_s=5)
    snap = _snap(last_success_at=STARTED + 1)  # stale 早已超過
    res = _ev(spec, snap, external_states={"mqtt": "unavailable"}, lane_blocked=True,
              upstream_states={"u": "unavailable"})
    assert res[1] == "external_unavailable"
    never = _snap(last_success_at=None)  # 規則 8 也排在後面
    assert _ev(spec, never, external_states={"mqtt": "unavailable"})[1] == \
        "external_unavailable"


def test_rule_5a_after_fatal_stuck_and_dependency():
    red = {"mqtt": "unavailable"}
    fatal = _snap(fatal_reason="boom", fatal_message="壞了")
    assert _ev(snap=fatal, external_states=red)[1] == "boom"
    stuck = _spec(externals=("mqtt",), stuck_after_s=5)
    assert _ev(stuck, _snap(in_progress_since=STARTED + 1), external_states=red)[1] == "stuck"
    assert _ev(external_states=red, dependencies={"db": False})[1] == \
        "dependency_unavailable"


def test_rule_5a_after_starting():
    spec = _spec(externals=("mqtt",), startup_grace_s=30)
    res = _ev(spec, _snap(last_success_at=None), external_states={"mqtt": "unavailable"},
              now=STARTED + 10)
    assert res[1] == "starting"


# ================================================================ 評估（HealthMonitor）

def test_external_unavailable_makes_dependent_node_waiting(make, clock):
    m = make()
    ext, rec = one_external(m, stale_after_s=5)
    ext.set_connected(True)
    rec.record_success()
    m.evaluate_once()
    assert node_state(m, "a") == ("ok", None, None)
    ext.set_connected(False)
    clock.advance(60)  # stale 已超過，仍不轉紅
    m.evaluate_once()
    assert ext_state(m, "mqtt") == ("unavailable", "disconnected", None)
    assert node_state(m, "a") == ("waiting", "external_unavailable", "外部 mqtt 無法使用")


def test_fatal_stuck_dependency_still_win_over_external(make, clock):
    m = make()
    m.add_lane("main", "Main")
    mq = m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection")
    fat = m.add_node("fat", "F", "main", externals=["mqtt"], startup_grace_s=0)
    stk = m.add_node("stk", "S", "main", externals=["mqtt"], startup_grace_s=0,
                     stuck_after_s=5)
    dep = m.add_node("dep", "D", "main", externals=["mqtt"], startup_grace_s=0,
                     dependencies={"db": lambda: False})
    for r in (fat, stk, dep):
        r.record_success()
    fat.set_fatal("boom", "壞了")
    stk.record_start()
    mq.set_connected(False)
    clock.advance(10)
    m.evaluate_once()
    assert node_state(m, "fat")[1] == "boom"
    assert node_state(m, "stk")[1] == "stuck"
    assert node_state(m, "dep")[1] == "dependency_unavailable"


@pytest.mark.parametrize("setup,state", [
    (lambda e: (e.set_connected(True), e.set_connected(False), e.set_connected(True)),
     "degraded"),
    (lambda e: None, "waiting"),
])
def test_external_degraded_or_waiting_does_not_affect_node(make, setup, state):
    m = make()
    ext, rec = one_external(m)
    rec.record_success()
    setup(ext)
    m.evaluate_once()
    assert ext_state(m, "mqtt")[0] == state
    assert node_state(m, "a") == ("ok", None, None)


def test_external_disabled_does_not_affect_node(make, clock):
    m = make()
    m.add_lane("main", "Main")
    m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection", enabled=False)
    rec = m.add_node("a", "A", "main", externals=["mqtt"], startup_grace_s=0)
    rec.record_success()
    clock.advance(100)
    m.evaluate_once()
    assert ext_state(m, "mqtt") == ("disabled", "disabled", None)
    assert node_state(m, "a") == ("ok", None, None)


def test_two_red_externals_message_in_declared_order(make):
    m = make()
    m.add_lane("main", "Main")
    api = m.add_external("event-api", "API", kind="http", failure_threshold=1)
    mq = m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection")
    rec = m.add_node("a", "A", "main", externals=["mqtt", "event-api"], startup_grace_s=0)
    rec.record_success()
    api.record_failure("api_unreachable", "timeout")
    mq.set_connected(False)
    m.evaluate_once()
    assert node_state(m, "a") == ("waiting", "external_unavailable",
                                  "外部 mqtt、event-api 無法使用")


def test_downstream_of_blocked_node_is_upstream_not_ready(make):
    m = make()
    ext, rec = one_external(m)
    down = m.add_node("b", "B", "main", upstream=["a"], startup_grace_s=0)
    rec.record_success()
    down.record_success()
    ext.set_connected(False)
    m.evaluate_once()
    assert node_state(m, "a")[1] == "external_unavailable"
    assert node_state(m, "b")[:2] == ("waiting", "upstream_not_ready")


def test_external_evaluated_before_ready_while_nodes_starting(make, clock):
    m = make(wait_for_ready=True)
    ext, rec = one_external(m)
    rec.record_success()
    ext.set_connected(True)
    ext.set_connected(False)
    m.evaluate_once()
    assert ext_state(m, "mqtt") == ("unavailable", "disconnected", None)
    assert node_state(m, "a")[:2] == ("waiting", "starting")  # 就緒前不套用 5a
    m.mark_ready()
    m.evaluate_once()
    assert node_state(m, "a")[1] == "external_unavailable"


def test_external_grace_counts_from_start_not_ready(make, clock):
    m = make(wait_for_ready=True)
    m.add_lane("main", "Main")
    m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection", startup_grace_s=30)
    m.add_node("a", "A", "main")
    m.evaluate_once()  # 隱含 start
    clock.advance(30)
    m.evaluate_once()
    assert ext_state(m, "mqtt")[:2] == ("waiting", "starting")
    clock.advance(1)
    m.evaluate_once()  # 仍未就緒：從 start() 起算已超過寬限期
    assert ext_state(m, "mqtt")[:2] == ("unavailable", "never_connected")
    m.mark_ready()  # 就緒不重新計算外部節點的寬限期
    m.evaluate_once()
    assert ext_state(m, "mqtt")[:2] == ("unavailable", "never_connected")


def test_external_metrics_use_same_round_now(make, clock):
    m = make()
    m.add_lane("main", "Main")
    mq = m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection")
    api = m.add_external("api", "API", kind="http")
    m.add_node("a", "A", "main")
    mq.set_connected(True)
    api.record_success()
    mq.set_connected(False)
    mq.set_metric("note", "x")
    clock.advance(12.5)
    m.evaluate_once()
    ext = m.status()["externals"]
    assert ext["mqtt"]["metrics"] == {"note": "x", "reconnects": 0, "disconnected_for_s": 12.5}
    assert ext["api"]["metrics"] == {"consecutive_failures": 0, "last_success_age_s": 12.5}


def test_external_transition_logs(make, records):
    m = make()
    ext, rec = one_external(m)
    ext.set_connected(True)
    m.evaluate_once()
    ext.set_connected(False)
    m.evaluate_once()
    texts = records.texts()
    assert "external mqtt: None -> ok (reason=None)" in texts
    assert "external mqtt: ok -> unavailable (reason=disconnected)" in texts
    warn = [r.getMessage() for r in records.at(logging.WARNING)]
    assert "external mqtt: ok -> unavailable (reason=disconnected)" in warn
    info = [r.getMessage() for r in records.at(logging.INFO)]
    assert "external mqtt: None -> ok (reason=None)" in info
    assert not any(t.startswith("node mqtt") for t in texts)
    ext.set_connected(True)
    m.evaluate_once()
    assert "external mqtt: unavailable -> degraded (reason=disconnected)" in \
        [r.getMessage() for r in records.at(logging.INFO)]


def test_external_recorder_works_from_evaluation_thread(make, clock):
    """背景執行緒評估：外部節點與內部節點都有結果。"""
    from monitor_support import wait_until

    m = make(tick_interval_s=0.01)
    ext, rec = one_external(m)
    rec.record_success()
    ext.set_connected(False)
    m.start()
    wait_until(lambda: m.status()["evaluated_at"] is not None)
    assert ext_state(m, "mqtt")[0] == "unavailable"
    assert node_state(m, "a")[1] == "external_unavailable"


def test_add_node_duplicate_externals_raises_value_error(make):
    m = make()
    m.add_lane("main", "Main")
    m.add_external("mqtt", "MQTT", kind="mqtt", mode="connection")
    with pytest.raises(ValueError):
        m.add_node("a", "A", "main", externals=["mqtt", "mqtt"])
