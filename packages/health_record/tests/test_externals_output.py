"""外部節點的輸出（規格 8.4）：topology、status、recent_transitions 與舊輸出逐字相同。"""
import json

from jsonschema import Draft202012Validator
from monitor_support import load, simple, status_validator

FIELDS = ("state", "reason", "message")


def without_schema_version(doc):
    return {k: v for k, v in doc.items() if k != "schema_version"}


def status_before_first_round(m):
    """持有評估鎖時啟動，讀到第一輪之前的狀態。"""
    m._eval_lock.acquire()
    try:
        m.start()
        return m.status()
    finally:
        m._eval_lock.release()


def topology_validator():
    return Draft202012Validator(load("topology.schema.json"))


# ================================================================ 沒有外部節點：輸出不變

def test_no_externals_topology_unchanged(make, edge_builder):
    m = edge_builder(make("CamA-northbound-1"))
    m.evaluate_once()
    topo = m.topology()
    fixture = load("fixtures/topology_edge.json")
    assert topo["topology_version"] == fixture["topology_version"]
    assert topo == fixture
    assert "externals" not in topo
    assert all("externals" not in n for n in topo["nodes"])
    # 逐字相同：欄位順序也相同
    assert json.dumps(topo, ensure_ascii=False) == json.dumps(fixture, ensure_ascii=False)


def test_no_externals_status_has_no_new_keys(make, edge_builder):
    m = edge_builder(make())
    before = status_before_first_round(m)
    assert "externals" not in before
    m.evaluate_once()
    st = m.status()
    assert list(st) == ["schema_version", "service", "instance", "topology_version",
                        "started_at", "ready_at", "evaluated_at", "evaluation_age_s",
                        "nodes", "recent_transitions"]
    assert st["recent_transitions"]
    for t in st["recent_transitions"]:
        assert list(t) == ["node", "from", "to", "reason", "at"]
    status_validator().validate(st)


# ================================================================ relay 架構

def test_relay_topology_equals_fixture(relay):
    m = relay()
    m.start()
    topo = m.topology()
    fixture = load("fixtures/topology_relay.json")
    assert without_schema_version(topo) == without_schema_version(fixture)
    assert list(topo) == list(fixture)  # 欄位順序同 fixture
    assert [list(n) for n in topo["nodes"]] == [list(n) for n in fixture["nodes"]]
    topology_validator().validate(topo)


def test_relay_topology_version_changes_with_externals(make):
    def build(kind):
        m = make(f"m-{kind}")
        m.add_lane("main", "Main")
        m.add_external("x", "X", kind=kind)
        m.add_node("a", "A", "main")
        m.start()
        return m.topology()["topology_version"]

    assert build("http") != build("mqtt")


def test_topology_with_externals_returns_independent_copy(relay):
    m = relay()
    m.start()
    first = m.topology()
    first["externals"].append({"id": "hack"})
    first["nodes"][1]["externals"].append("hack")
    second = m.topology()
    assert len(second["externals"]) == 2
    assert second["nodes"][1]["externals"] == ["mqtt"]


def test_relay_status_before_first_round(relay):
    m = relay()
    st = status_before_first_round(m)
    assert st["evaluated_at"] is None
    assert st["externals"] == {}
    assert st["nodes"] == {}
    assert st["recent_transitions"] == []
    status_validator().validate(st)


def mqtt_down(m):
    for node_id in ("receive", "publish", "deliver"):
        m.recorder(node_id).record_success()
    m.external("event-api").record_success()
    mq = m.external("mqtt")
    mq.set_connected(True)
    m.evaluate_once()
    mq.set_connected(False)
    m.evaluate_once()


def test_relay_mqtt_down_matches_fixture_states(relay):
    m = relay()
    mqtt_down(m)
    st = m.status()
    status_validator().validate(st)
    fixture = load("fixtures/status_relay_mqtt_down.json")
    assert st["topology_version"] == fixture["topology_version"]
    for node_id, expected in fixture["nodes"].items():
        assert [st["nodes"][node_id][f] for f in FIELDS] == [expected[f] for f in FIELDS]
    assert list(st["externals"]) == list(fixture["externals"])
    for ext_id, expected in fixture["externals"].items():
        assert [st["externals"][ext_id][f] for f in FIELDS] == [expected[f] for f in FIELDS]
        assert set(st["externals"][ext_id]["metrics"]) == set(expected["metrics"])
    # 欄位順序：nodes 之後是 externals
    keys = list(st)
    assert keys.index("externals") == keys.index("nodes") + 1


def test_relay_transitions_carry_scope(relay):
    m = relay()
    mqtt_down(m)
    trans = m.status()["recent_transitions"]
    assert trans[:2] == [
        {"node": "publish", "scope": "node", "from": "ok", "to": "waiting",
         "reason": "external_unavailable", "at": trans[0]["at"]},
        {"node": "mqtt", "scope": "external", "from": "ok", "to": "unavailable",
         "reason": "disconnected", "at": trans[1]["at"]},
    ]
    for t in trans:
        assert list(t) == ["node", "scope", "from", "to", "reason", "at"]
        assert t["scope"] == ("external" if t["node"] in ("event-api", "mqtt") else "node")
    assert {t["node"] for t in trans} == {"receive", "publish", "deliver", "event-api", "mqtt"}


def test_external_since_only_changes_on_state_change(relay, wall):
    m = relay()
    mqtt_down(m)
    since = m.status()["externals"]["mqtt"]["since"]
    wall.advance(5)
    m.external("mqtt").set_connected(False, "broker_gone", "x")
    m.evaluate_once()
    ext = m.status()["externals"]["mqtt"]
    assert (ext["reason"], ext["since"]) == ("broker_gone", since)


def test_status_externals_are_independent_copies(relay):
    m = relay()
    mqtt_down(m)
    first = m.status()
    first["externals"]["mqtt"]["metrics"]["reconnects"] = 99
    first["externals"]["mqtt"]["state"] = "hack"
    second = m.status()
    assert second["externals"]["mqtt"]["metrics"]["reconnects"] == 0
    assert second["externals"]["mqtt"]["state"] == "unavailable"


def test_external_message_truncated_to_200(make):
    m = make()
    m.add_lane("main", "Main")
    api = m.add_external("api", "API", kind="http", failure_threshold=1)
    m.add_node("a", "A", "main")
    api.record_failure("api_rejected", "x" * 300)
    m.evaluate_once()
    st = m.status()
    assert len(st["externals"]["api"]["message"]) == 200
    status_validator().validate(st)


def test_service_with_externals_only_and_no_dependent_node(make):
    """有外部節點但沒有節點宣告 externals：每個節點仍輸出 externals: []。"""
    m = make()
    simple(m)
    m.add_external("api", "API", kind="http")
    m.evaluate_once()
    topo = m.topology()
    assert topo["externals"] == [{"id": "api", "label": "API", "kind": "http"}]
    assert topo["nodes"][0]["externals"] == []
    st = m.status()
    assert set(st["externals"]) == {"api"}
    assert all("scope" in t for t in st["recent_transitions"])
    topology_validator().validate(topo)
    status_validator().validate(st)
