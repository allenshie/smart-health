"""契約測試：以 JSON Schema 驗證 fixtures 與各種錯誤輸入。"""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

CONTRACT_DIR = Path(__file__).resolve().parents[1]
FIXTURES = CONTRACT_DIR / "fixtures"

TOPOLOGY_FIXTURES = ["topology_edge.json", "topology_api.json"]
STATUS_FIXTURES = ["status_edge_camera_down.json", "status_before_first_evaluation.json"]
RELAY_TOPOLOGY = "topology_relay.json"
RELAY_STATUS = "status_relay_mqtt_down.json"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def validator(name: str) -> Draft202012Validator:
    schema = load(CONTRACT_DIR / name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def compute_topology_version(doc: dict) -> str:
    keys = {"lanes", "nodes"} | ({"externals"} if "externals" in doc else set())
    text = json.dumps(
        {k: doc[k] for k in keys},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@pytest.fixture
def status_validator():
    return validator("status.schema.json")


@pytest.fixture
def topology_validator():
    return validator("topology.schema.json")


@pytest.fixture
def status_doc():
    return load(FIXTURES / "status_edge_camera_down.json")


@pytest.fixture
def topology_doc():
    return load(FIXTURES / "topology_edge.json")


def test_fixtures_match_schema(status_validator, topology_validator):
    for name in TOPOLOGY_FIXTURES:
        topology_validator.validate(load(FIXTURES / name))
    for name in STATUS_FIXTURES:
        status_validator.validate(load(FIXTURES / name))


@pytest.mark.parametrize("name", [*TOPOLOGY_FIXTURES, RELAY_TOPOLOGY])
def test_topology_version_matches_fixture(name):
    doc = load(FIXTURES / name)
    assert doc["topology_version"] == compute_topology_version(doc)


def test_status_fixture_version_matches_topology(status_doc, topology_doc):
    assert status_doc["topology_version"] == topology_doc["topology_version"]
    assert set(status_doc["nodes"]) == {n["id"] for n in topology_doc["nodes"]}


def test_api_fixture_covers_generality():
    doc = load(FIXTURES / "topology_api.json")
    assert doc["service"] != "edge"
    nodes = {n["id"]: n for n in doc["nodes"]}
    assert any(set(n["dependencies"]) == {"database", "cache"} for n in nodes.values())
    assert any(len(n["upstream"]) >= 2 for n in nodes.values())
    lanes = {lane["id"]: lane for lane in doc["lanes"]}
    node_lane = {nid: lane["id"] for lane in doc["lanes"] for nid in lane["nodes"]}
    assert any(
        lane["parent"] is not None and lanes[node_lane[lane["parent"]]]["parent"] is not None
        for lane in lanes.values()
    ), "需要巢狀 lane（parent 節點位於非頂層 lane）"


def test_rejects_unknown_state(status_validator, status_doc):
    status_doc["nodes"]["ingest-worker"]["state"] = "broken"
    assert not status_validator.is_valid(status_doc)


def test_rejects_bad_reason(status_validator, status_doc):
    status_doc["nodes"]["ingest-worker"]["reason"] = "Bad Reason"
    assert not status_validator.is_valid(status_doc)


def test_rejects_long_message(status_validator, status_doc):
    status_doc["nodes"]["ingest-worker"]["message"] = "x" * 201
    assert not status_validator.is_valid(status_doc)


def test_accepts_null_message_and_reason(status_validator, status_doc):
    node = status_doc["nodes"]["ingest-worker"]
    node["message"] = None
    node["reason"] = None
    status_validator.validate(status_doc)


def test_accepts_unknown_fields(status_validator, topology_validator, status_doc, topology_doc):
    status_doc["future_field"] = {"a": 1}
    status_doc["nodes"]["ingest-worker"]["extra"] = True
    topology_doc["future_field"] = "x"
    topology_doc["nodes"][0]["extra"] = 1
    status_validator.validate(status_doc)
    topology_validator.validate(topology_doc)


def test_rejects_wrong_schema_version(status_validator, status_doc):
    status_doc["schema_version"] = 999
    assert not status_validator.is_valid(status_doc)


def test_rejects_time_without_timezone(status_validator, status_doc):
    status_doc["started_at"] = "2026-11-05T10:00:00"
    assert not status_validator.is_valid(status_doc)


def test_rejects_fullwidth_digits_in_time(status_validator, status_doc):
    status_doc["started_at"] = "２０２６-11-05T10:00:00+08:00"
    assert not status_validator.is_valid(status_doc)
    status_doc["started_at"] = "2026-11-05T10:00:00+08:00"
    status_doc["nodes"]["ingest-worker"]["since"] = "2026-11-05T１0:32:03+08:00"
    assert not status_validator.is_valid(status_doc)


def test_rejects_non_scalar_metric(status_validator, status_doc):
    status_doc["nodes"]["ingest-worker"]["metrics"] = {"fps": [1]}
    assert not status_validator.is_valid(status_doc)


def test_rejects_more_than_50_transitions(status_validator, status_doc):
    item = status_doc["recent_transitions"][0]
    status_doc["recent_transitions"] = [copy.deepcopy(item) for _ in range(51)]
    assert not status_validator.is_valid(status_doc)


def test_transition_from_may_be_null(status_validator, status_doc):
    status_doc["recent_transitions"][0]["from"] = None
    status_validator.validate(status_doc)


def test_status_before_first_evaluation_is_valid(status_validator):
    doc = load(FIXTURES / "status_before_first_evaluation.json")
    assert doc["evaluated_at"] is None
    assert doc["nodes"] == {}
    assert doc["recent_transitions"] == []
    status_validator.validate(doc)


def test_rejects_null_evaluated_at_with_nodes(status_validator, status_doc):
    status_doc["evaluated_at"] = None
    assert not status_validator.is_valid(status_doc)


def test_rejects_null_evaluated_at_with_transitions(status_validator):
    doc = load(FIXTURES / "status_before_first_evaluation.json")
    doc["recent_transitions"] = [
        {"node": "a", "from": None, "to": "ok", "reason": None, "at": "2026-11-05T10:00:00+08:00"}
    ]
    assert not status_validator.is_valid(doc)


@pytest.mark.parametrize("bad", ["Edge", "1edge", "", "edge name", "_edge"])
def test_rejects_bad_service_id(status_validator, topology_validator, status_doc, topology_doc, bad):
    status_doc["service"] = bad
    topology_doc["service"] = bad
    assert not status_validator.is_valid(status_doc)
    assert not topology_validator.is_valid(topology_doc)


def test_rejects_bad_lane_node_or_dependency_id(
    status_validator, topology_validator, status_doc, topology_doc
):
    bad_lane = copy.deepcopy(topology_doc)
    bad_lane["lanes"][0]["id"] = "Main"
    assert not topology_validator.is_valid(bad_lane)

    bad_lane_node = copy.deepcopy(topology_doc)
    bad_lane_node["lanes"][0]["nodes"][0] = "Bad Node"
    assert not topology_validator.is_valid(bad_lane_node)

    bad_node = copy.deepcopy(topology_doc)
    bad_node["nodes"][0]["id"] = "Bad_Node"
    assert not topology_validator.is_valid(bad_node)

    bad_upstream = copy.deepcopy(topology_doc)
    bad_upstream["nodes"][0]["upstream"] = ["Up"]
    assert not topology_validator.is_valid(bad_upstream)

    bad_dep = copy.deepcopy(topology_doc)
    bad_dep["nodes"][-1]["dependencies"] = ["MESSAGING"]
    assert not topology_validator.is_valid(bad_dep)

    bad_status_key = copy.deepcopy(status_doc)
    bad_status_key["nodes"]["Bad Key"] = bad_status_key["nodes"].pop("ingest-worker")
    assert not status_validator.is_valid(bad_status_key)

    bad_transition_node = copy.deepcopy(status_doc)
    bad_transition_node["recent_transitions"][0]["node"] = "Bad Node"
    assert not status_validator.is_valid(bad_transition_node)


@pytest.mark.parametrize("bad", ["Bad Reason", "1reason", "", "camera-down", "_x"])
def test_rejects_bad_transition_reason(status_validator, status_doc, bad):
    status_doc["recent_transitions"][0]["reason"] = bad
    assert not status_validator.is_valid(status_doc)


@pytest.mark.parametrize("bad", ["Ingest", "1ingest", "", "bad node", "_ingest"])
def test_rejects_bad_lane_parent(topology_validator, topology_doc, bad):
    lane = next(ln for ln in topology_doc["lanes"] if ln["parent"] is not None)
    lane["parent"] = bad
    assert not topology_validator.is_valid(topology_doc)


def test_instance_accepts_uppercase(status_validator, topology_validator, status_doc, topology_doc):
    status_doc["instance"] = "CamA-northbound-1"
    topology_doc["instance"] = "CamA-northbound-1"
    status_validator.validate(status_doc)
    topology_validator.validate(topology_doc)


def test_rejects_empty_instance(status_validator, topology_validator, status_doc, topology_doc):
    status_doc["instance"] = ""
    topology_doc["instance"] = ""
    assert not status_validator.is_valid(status_doc)
    assert not topology_validator.is_valid(topology_doc)


# ---------------------------------------------------------------- ready_at（SPEC 1.5）

@pytest.mark.parametrize("name", STATUS_FIXTURES)
def test_status_fixtures_include_ready_at(name):
    assert "ready_at" in load(FIXTURES / name)


def test_before_first_evaluation_ready_at_uses_library_format():
    doc = load(FIXTURES / "status_before_first_evaluation.json")
    assert doc["ready_at"] == "2026-11-05T10:00:00.000+08:00"


def test_accepts_v14_status_without_ready_at(status_validator, status_doc):
    status_doc.pop("ready_at", None)
    status_validator.validate(status_doc)


def test_accepts_null_ready_at(status_validator, status_doc):
    status_doc["ready_at"] = None
    status_validator.validate(status_doc)


@pytest.mark.parametrize("bad", ["2026-11-05T10:00:00", "", 0, True, {"at": "x"}])
def test_rejects_invalid_ready_at(status_validator, status_doc, bad):
    status_doc["ready_at"] = bad
    assert not status_validator.is_valid(status_doc)


# ---------------------------------------------------------------- externals（SPEC 1.9）

@pytest.fixture
def relay_topology_doc():
    return load(FIXTURES / RELAY_TOPOLOGY)


@pytest.fixture
def relay_status_doc():
    return load(FIXTURES / RELAY_STATUS)


def test_relay_fixtures_valid(topology_validator, status_validator):
    topology_validator.validate(load(FIXTURES / RELAY_TOPOLOGY))
    status_validator.validate(load(FIXTURES / RELAY_STATUS))


def test_old_fixtures_still_valid(topology_validator, status_validator):
    for name in TOPOLOGY_FIXTURES:
        doc = load(FIXTURES / name)
        assert "externals" not in doc
        topology_validator.validate(doc)
    for name in STATUS_FIXTURES:
        doc = load(FIXTURES / name)
        assert "externals" not in doc
        status_validator.validate(doc)


def test_relay_status_matches_topology(relay_status_doc, relay_topology_doc):
    assert relay_status_doc["topology_version"] == relay_topology_doc["topology_version"]
    assert set(relay_status_doc["nodes"]) == {n["id"] for n in relay_topology_doc["nodes"]}
    assert set(relay_status_doc["externals"]) == {e["id"] for e in relay_topology_doc["externals"]}


def test_relay_status_mqtt_down_content(relay_status_doc):
    nodes, externals = relay_status_doc["nodes"], relay_status_doc["externals"]
    assert nodes["publish"]["state"] == "waiting"
    assert nodes["publish"]["reason"] == "external_unavailable"
    assert nodes["publish"]["message"] == "外部 mqtt 無法使用"
    assert externals["mqtt"]["state"] == "unavailable"
    assert externals["mqtt"]["reason"] == "disconnected"
    assert {"reconnects", "disconnected_for_s"} <= set(externals["mqtt"]["metrics"])
    assert externals["event-api"]["state"] == "ok"
    assert externals["event-api"]["metrics"]["consecutive_failures"] == 0
    assert "last_success_age_s" in externals["event-api"]["metrics"]
    assert all(t["scope"] in ("node", "external") for t in relay_status_doc["recent_transitions"])
    assert any(t["scope"] == "external" for t in relay_status_doc["recent_transitions"])
    assert relay_status_doc["ready_at"] is not None


@pytest.mark.parametrize("bad", ["Mqtt", "1mqtt", "", "mq tt", "_mqtt"])
def test_rejects_bad_external_kind(topology_validator, relay_topology_doc, bad):
    relay_topology_doc["externals"][0]["kind"] = bad
    assert not topology_validator.is_valid(relay_topology_doc)


def test_rejects_external_without_kind(topology_validator, relay_topology_doc):
    del relay_topology_doc["externals"][0]["kind"]
    assert not topology_validator.is_valid(relay_topology_doc)


def test_rejects_bad_external_id_or_node_external_ref(topology_validator, relay_topology_doc):
    bad_id = copy.deepcopy(relay_topology_doc)
    bad_id["externals"][0]["id"] = "Event API"
    assert not topology_validator.is_valid(bad_id)

    bad_ref = copy.deepcopy(relay_topology_doc)
    bad_ref["nodes"][1]["externals"] = ["Mqtt"]
    assert not topology_validator.is_valid(bad_ref)


@pytest.mark.parametrize("bad", ["lane", "", None, 1])
def test_rejects_bad_transition_scope(status_validator, relay_status_doc, bad):
    relay_status_doc["recent_transitions"][0]["scope"] = bad
    assert not status_validator.is_valid(relay_status_doc)


def test_rejects_null_evaluated_at_with_externals(status_validator):
    doc = load(FIXTURES / "status_before_first_evaluation.json")
    doc["externals"] = {}
    status_validator.validate(doc)
    doc["externals"] = {
        "mqtt": {
            "state": "ok", "reason": None, "message": None,
            "since": "2026-11-05T10:00:00+08:00", "metrics": {},
        }
    }
    assert not status_validator.is_valid(doc)


def test_rejects_bad_external_status(status_validator, relay_status_doc):
    bad_key = copy.deepcopy(relay_status_doc)
    bad_key["externals"]["Bad Key"] = bad_key["externals"].pop("mqtt")
    assert not status_validator.is_valid(bad_key)

    bad_state = copy.deepcopy(relay_status_doc)
    bad_state["externals"]["mqtt"]["state"] = "broken"
    assert not status_validator.is_valid(bad_state)
