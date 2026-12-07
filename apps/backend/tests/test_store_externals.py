"""外部節點：檢視（顏色、規則）與變化紀錄（scope、去重、未知 id）。"""

from __future__ import annotations

import copy
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
from support import make_config

from smart_health_backend.contract import ExternalDef, parse_status, parse_topology
from smart_health_backend.store import TargetStore

NOW = datetime(2026, 11, 6, 12, 0, 0, 123456, tzinfo=timezone(timedelta(hours=8)))
AT = "2026-11-05T10:41:07.512+08:00"


def make_store(history: int = 200):
    return TargetStore(make_config(["t1"], history=history), clock=lambda: NOW)


def feed(store, topology, status, connection="online"):
    store.set_topology("t1", parse_topology(json.dumps(topology)))
    store.apply_status("t1", parse_status(json.dumps(status)), connection)


def tr(node, scope, to="ok", at=AT, frm="waiting", reason=None):
    item = {"node": node, "from": frm, "to": to, "reason": reason, "at": at}
    if scope is not None:
        item["scope"] = scope
    return item


def with_transitions(status, items):
    status = copy.deepcopy(status)
    status["recent_transitions"] = items
    return status


def with_ext_colors(status, **states):
    status = copy.deepcopy(status)
    for ext_id, state in states.items():
        status["externals"][ext_id]["state"] = state
    return status


def test_relay_view(topology_relay, status_relay):
    store = make_store()
    feed(store, topology_relay, status_relay)
    view = store.get_view("t1")
    assert [e.id for e in view.topology.externals] == ["event-api", "mqtt"]
    assert view.topology.externals[1].model_dump() == {"id": "mqtt", "label": "MQTT broker", "kind": "mqtt"}
    assert [n.externals for n in view.topology.nodes] == [[], ["mqtt"], ["event-api"]]
    assert list(view.externals) == ["event-api", "mqtt"]
    assert view.externals["event-api"].color == "green"
    mqtt = view.externals["mqtt"]
    assert (mqtt.state, mqtt.reason, mqtt.color) == ("unavailable", "disconnected", "red")
    assert mqtt.metrics == {"reconnects": 2, "disconnected_for_s": 12.5}
    assert view.nodes["publish"].message == "外部 mqtt 無法使用"
    assert view.internal_color == "green"
    assert view.external_color == "red"
    assert view.summary_color == "red"


def test_internal_green_external_red_summary_red(topology_relay, status_relay):
    store = make_store()
    feed(store, topology_relay, status_relay)
    (s,) = store.list_views()
    assert (s.internal_color, s.external_color, s.summary_color) == ("green", "red", "red")


def test_internal_red_external_green(topology_relay, status_relay):
    status = with_ext_colors(status_relay, mqtt="ok")
    status["nodes"]["receive"]["state"] = "unavailable"
    store = make_store()
    feed(store, topology_relay, status)
    (s,) = store.list_views()
    assert (s.internal_color, s.external_color, s.summary_color) == ("red", "green", "red")


def test_external_yellow_only(topology_relay, status_relay):
    status = with_ext_colors(status_relay, mqtt="degraded")
    store = make_store()
    feed(store, topology_relay, status)
    (s,) = store.list_views()
    assert (s.internal_color, s.external_color, s.summary_color) == ("green", "yellow", "yellow")


def test_summary_includes_externals_but_internal_does_not(topology_relay, status_relay):
    # 內部：publish 的 waiting 是灰色，receive/deliver 綠色 → 內部綠；外部紅 → 總覽紅
    store = make_store()
    feed(store, topology_relay, status_relay)
    (s,) = store.list_views()
    assert s.internal_color == "green"
    assert s.summary_color == "red"


def test_old_target_external_color_none(topology_edge, status_edge):
    store = make_store()
    feed(store, topology_edge, status_edge)
    (s,) = store.list_views()
    assert s.external_color is None
    assert s.internal_color == s.summary_color == "red"
    view = store.get_view("t1")
    assert view.externals == {}
    assert view.topology.externals == []
    assert all(n.externals == [] for n in view.topology.nodes)


def test_before_first_poll_external_color_none():
    store = make_store()
    (s,) = store.list_views()
    assert (s.internal_color, s.external_color, s.summary_color) == ("gray", None, "gray")
    assert store.get_view("t1").externals == {}


@pytest.mark.parametrize("connection", ["stale", "offline", "invalid_response", "incompatible"])
def test_not_online_everything_gray(topology_relay, status_relay, connection):
    store = make_store()
    feed(store, topology_relay, status_relay)
    if connection == "stale":
        store.apply_status("t1", parse_status(json.dumps(status_relay)), "stale")
    else:
        store.apply_failure("t1", connection)
    (s,) = store.list_views()
    assert (s.internal_color, s.external_color, s.summary_color) == ("gray", "gray", "gray")
    view = store.get_view("t1")
    for item in [*view.nodes.values(), *view.externals.values()]:
        assert (item.state, item.reason, item.color) == (None, connection, "gray")
    assert list(view.externals) == ["event-api", "mqtt"]


def test_not_online_without_externals_external_color_none(topology_edge, status_edge):
    store = make_store()
    feed(store, topology_edge, status_edge)
    store.apply_failure("t1", "offline")
    (s,) = store.list_views()
    assert (s.internal_color, s.external_color, s.summary_color) == ("gray", None, "gray")


def test_topology_without_status_yet_is_gray_with_connection_reason(topology_relay):
    store = make_store()
    store.set_topology("t1", parse_topology(json.dumps(topology_relay)))
    store.apply_failure("t1", "offline")
    view = store.get_view("t1")
    assert view.external_color == "gray"
    assert all(e.reason == "offline" for e in view.externals.values())


def test_missing_external_is_status_missing(topology_relay, status_relay):
    status = copy.deepcopy(status_relay)
    del status["externals"]["mqtt"]
    store = make_store()
    feed(store, topology_relay, status)
    mqtt = store.get_view("t1").externals["mqtt"]
    assert (mqtt.state, mqtt.message, mqtt.since, mqtt.metrics) == (None, None, None, {})
    assert (mqtt.reason, mqtt.color) == ("status_missing", "gray")
    (s,) = store.list_views()
    assert s.external_color == "green"  # 只剩 event-api 綠色；gray 不參與


def test_extra_status_external_ignored_and_logged_once(topology_relay, status_relay, caplog):
    status = copy.deepcopy(status_relay)
    status["externals"]["ghost"] = copy.deepcopy(status["externals"]["mqtt"])
    store = make_store()
    with caplog.at_level(logging.INFO, logger="smart_health_backend"):
        feed(store, topology_relay, status)
        store.apply_status("t1", parse_status(json.dumps(status)), "online")
        store.apply_status("t1", parse_status(json.dumps(status)), "online")
    view = store.get_view("t1")
    assert "ghost" not in view.externals
    assert set(view.externals) == {"event-api", "mqtt"}
    assert sum("ghost" in r.getMessage() for r in caplog.records) == 1


def test_externals_in_status_for_old_topology_ignored_and_logged(topology_edge, status_relay, caplog):
    store = make_store()
    status = copy.deepcopy(status_relay)
    status["nodes"] = {}
    with caplog.at_level(logging.INFO, logger="smart_health_backend"):
        feed(store, topology_edge, status)
    assert store.get_view("t1").externals == {}
    assert any("mqtt" in r.getMessage() for r in caplog.records)
    (s,) = store.list_views()
    assert s.external_color is None


def test_external_id_equal_to_node_id_not_mixed(topology_relay, status_relay):
    # 節點 id 出現在 status.externals 裡（不在架構 externals）→ 忽略
    status = copy.deepcopy(status_relay)
    status["externals"]["receive"] = copy.deepcopy(status["externals"]["mqtt"])
    store = make_store()
    feed(store, topology_relay, status)
    view = store.get_view("t1")
    assert "receive" not in view.externals
    assert view.nodes["receive"].color == "green"


def test_relay_transitions_carry_scope(topology_relay, status_relay):
    store = make_store()
    feed(store, topology_relay, status_relay)
    items = store.get_transitions("t1", 10)
    assert [(t.scope, t.node) for t in items] == [("node", "publish"), ("external", "mqtt")]
    data = json.loads(items[1].model_dump_json(by_alias=True))
    assert data == {
        "node": "mqtt", "scope": "external", "from": "ok", "to": "unavailable",
        "reason": "disconnected", "at": AT,
    }


def test_dedup_key_includes_scope(topology_relay, status_relay):
    # 同 id、at、to 但 scope 不同：不能互相去重。
    # 契約不再允許 id 相撞（parse_topology 會拒絕），這裡用 model_copy 繞過驗證，只測 store 的去重鍵。
    topo_doc = parse_topology(json.dumps(topology_relay))
    topo_clash = topo_doc.model_copy(
        update={"externals": [*topo_doc.externals, ExternalDef(id="receive", label="R", kind="http")]}
    )
    status = with_transitions(
        status_relay, [tr("receive", "node"), tr("receive", "external")]
    )
    store = make_store()
    store.set_topology("t1", topo_clash)
    store.apply_status("t1", parse_status(json.dumps(status)), "online")
    assert [(t.scope, t.node) for t in store.get_transitions("t1", 10)] == [
        ("node", "receive"), ("external", "receive"),
    ]
    store.apply_status("t1", parse_status(json.dumps(status)), "online")
    assert len(store.get_transitions("t1", 10)) == 2


def test_same_batch_duplicates_collapse(topology_relay, status_relay):
    status = with_transitions(status_relay, [tr("mqtt", "external"), tr("mqtt", "external")])
    store = make_store()
    feed(store, topology_relay, status)
    assert len(store.get_transitions("t1", 10)) == 1


def test_unknown_external_and_wrong_scope_skipped(topology_relay, status_relay):
    status = with_transitions(
        status_relay,
        [
            tr("ghost", "external"),  # 架構沒有的外部
            tr("mqtt", "node"),  # mqtt 是外部，不是節點
            tr("publish", "external"),  # publish 是節點，不是外部
            tr("publish", "node"),
        ],
    )
    store = make_store()
    feed(store, topology_relay, status)
    assert [(t.scope, t.node) for t in store.get_transitions("t1", 10)] == [("node", "publish")]


def test_missing_scope_means_node(topology_relay, status_relay):
    status = with_transitions(status_relay, [tr("publish", None)])
    store = make_store()
    feed(store, topology_relay, status)
    (t,) = store.get_transitions("t1", 10)
    assert t.scope == "node"


def test_externals_transitions_skipped_when_topology_has_none(topology_edge, status_relay):
    status = with_transitions(status_relay, [tr("mqtt", "external")])
    status["nodes"] = {}
    store = make_store()
    feed(store, topology_edge, status)
    assert store.get_transitions("t1", 10) == []
