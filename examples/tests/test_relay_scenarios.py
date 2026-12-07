"""relay 模擬服務：外部節點（HTTP API 與 MQTT）的情境表（規格 8.8）。

以短參數啟動真實 CLI，透過 /status 驗證內部節點與外部節點的狀態；
需要歷史的情境（例如 api_idle_recovered）先切到前置情境，等它收斂後再切換。
"""
import json
import os
import sys
import time

import pytest

from support import FIXTURES, MOCK_SERVICE_DIR, assert_holds, free_port, wait_until
from mock_service.scenarios import RELAY_SCENARIOS

NODES = ["receive", "publish", "deliver"]
EXTERNALS = ["event-api", "mqtt"]
CODE = {"G": "ok", "Y": "degraded", "R": "unavailable", "灰": "waiting"}

# 探測間隔 0.4s、失敗窗口 2s：先 Y 後 R、Y 後 G 都能在輪詢中分別觀察到
PROBE_IDLE_S = 0.4
FAST = dict(tick_interval_s=0.1, stuck_after_s=0.5, stale_after_s=2.0, startup_grace_s=30,
            error_window_s=2.0, probe_idle_s=PROBE_IDLE_S, failure_threshold=3)

# 規格 8.8 的情境表（順序：receive publish deliver event-api mqtt）。
# (列代稱, 前置情境, 情境, 最終狀態, 先觀察到的中間狀態 (外部節點, 代碼))
RELAY_TABLE = [
    ("normal", None, "normal", "G G G G G", None),
    ("api_unreachable", None, "api_unreachable", "G G 灰 R G", ("event-api", "Y")),
    ("api_idle_unreachable", None, "api_idle_unreachable", "G G 灰 R G", ("event-api", "Y")),
    ("api_idle_recovered", "api_idle_unreachable", "api_idle_recovered", "G G G G G",
     ("event-api", "Y")),
    ("api_rejected_idle", None, "api_rejected_idle", "G G 灰 R G", None),
    ("api_rejected_probe_flap", "api_rejected_idle", "api_rejected_probe_flap", "G G 灰 R G",
     None),
    ("api_rejected_to_normal", "api_rejected_idle", "normal", "G G G G G", ("event-api", "Y")),
    ("mqtt_down", None, "mqtt_down", "G 灰 G G R", None),
    ("mqtt_down_to_normal", "mqtt_down", "normal", "G G G G G", ("mqtt", "Y")),
]
ROWS = {row[0]: row for row in RELAY_TABLE}
ALL_OK = {n: "ok" for n in NODES + EXTERNALS}


def expected(row):
    return {n: CODE[c] for n, c in zip(NODES + EXTERNALS, row.split())}


def entries(status):
    """內部與外部節點合併成一個 dict（id 共用命名空間）。"""
    return {**status["nodes"], **status["externals"]}


def states(svc):
    return {n: v["state"] for n, v in entries(svc.status()).items()}


def wait_relay(svc, want, timeout=15.0):
    wait_until(lambda: states(svc) == want, timeout, what=f"狀態 {want}")


def external(svc, ext_id):
    return svc.status()["externals"][ext_id]


def start(mock_service, **opts):
    svc = mock_service("relay", instance="mock-relay", **dict(FAST, **opts))
    wait_relay(svc, ALL_OK)
    return svc


def test_table_has_all_rows_and_scenarios():
    assert len(RELAY_TABLE) == 9
    assert set(RELAY_SCENARIOS) == {row[2] for row in RELAY_TABLE}
    assert len(RELAY_SCENARIOS) == 7


@pytest.mark.parametrize("key,before,name,row,first", RELAY_TABLE,
                         ids=[r[0] for r in RELAY_TABLE])
def test_relay_scenario_states(mock_service, key, before, name, row, first):
    svc = start(mock_service)
    if before is not None:
        svc.set_scenario(before)
        wait_relay(svc, expected(ROWS[before][3]))
    svc.set_scenario(name)
    if first is not None:
        ext_id, code = first
        wait_until(lambda: external(svc, ext_id)["state"] == CODE[code], 10.0,
                   what=f"{ext_id} 先轉 {code}")
    want = expected(row)
    wait_relay(svc, want)
    assert_holds(lambda: states(svc) == want, f"{key} 維持 {want}", reads=10)


def test_api_unreachable_reason_and_last_status(mock_service):
    svc = start(mock_service)
    svc.set_scenario("api_unreachable")
    wait_relay(svc, expected("G G 灰 R G"))
    api = external(svc, "event-api")
    assert api["reason"] == "api_unreachable"
    assert api["metrics"]["last_status"] == "timeout"
    assert api["metrics"]["consecutive_failures"] >= 3
    deliver = svc.status()["nodes"]["deliver"]
    assert (deliver["reason"], deliver["message"]) == ("external_unavailable",
                                                       "外部 event-api 無法使用")


def test_api_idle_unreachable_sends_one_event_then_probes(mock_service):
    svc = start(mock_service)
    svc.set_scenario("api_idle_unreachable")
    # 送出的 1 筆失敗後、第一次探測前：連續失敗 1 次，黃燈
    wait_until(lambda: (external(svc, "event-api")["state"] == "degraded"
                        and external(svc, "event-api")["metrics"]["consecutive_failures"] == 1),
               10.0, what="1 筆送出失敗後黃燈")
    wait_relay(svc, expected("G G 灰 R G"))
    status = svc.status()
    assert status["externals"]["event-api"]["reason"] == "api_unreachable"
    assert status["externals"]["event-api"]["metrics"]["last_status"] == "timeout"
    sent = status["nodes"]["deliver"]["metrics"]["events_sent"]
    # 之後沒有流量：送出筆數不變，連續失敗靠探測持續增加
    failures = status["externals"]["event-api"]["metrics"]["consecutive_failures"]
    assert_holds(lambda: svc.status()["nodes"]["deliver"]["metrics"]["events_sent"] == sent,
                 "沒有流量", reads=10)
    wait_until(lambda: external(svc, "event-api")["metrics"]["consecutive_failures"] > failures,
               5.0, what="探測失敗也計入連續失敗")


def test_api_rejected_idle_sends_three_and_probe_does_not_recover(mock_service):
    svc = start(mock_service)
    svc.set_scenario("api_rejected_idle")
    wait_relay(svc, expected("G G 灰 R G"))
    sent = svc.status()["nodes"]["deliver"]["metrics"]["events_sent"]

    def rejected():
        api = external(svc, "event-api")
        return (api["state"], api["reason"], api["message"], api["metrics"]["last_status"],
                api["metrics"]["consecutive_failures"])

    want = ("unavailable", "api_rejected", "連續 3 次失敗：HTTP 404", 404, 3)
    assert rejected() == want
    # 探測每 0.4 秒成功一次，跨過多次探測仍是紅燈、連續失敗仍是 3（剛好 3 筆、之後沒有流量）
    assert_holds(lambda: rejected() == want, "探測成功不恢復", reads=15)
    assert svc.status()["nodes"]["deliver"]["metrics"]["events_sent"] == sent


def test_api_rejected_probe_flap_stays_red_with_unreachable_reason(mock_service):
    svc = start(mock_service)
    svc.set_scenario("api_rejected_idle")
    wait_relay(svc, expected("G G 灰 R G"))
    svc.set_scenario("api_rejected_probe_flap")

    def flapped():
        api = external(svc, "event-api")
        return (api["state"], api["reason"], api["metrics"]["consecutive_failures"])

    want = ("unavailable", "api_unreachable", 4)
    wait_until(lambda: flapped() == want, 10.0, what="下一次探測連不上")
    # 之後探測都成功，但這串失敗含 api_rejected：不恢復
    assert_holds(lambda: flapped() == want, "探測成功仍不恢復", reads=15)
    assert external(svc, "event-api")["metrics"]["last_status"] == 404


def test_api_rejected_recovers_only_by_real_send(mock_service):
    svc = start(mock_service)
    svc.set_scenario("api_rejected_idle")
    wait_relay(svc, expected("G G 灰 R G"))
    svc.set_scenario("normal")
    wait_until(lambda: external(svc, "event-api")["state"] == "degraded", 10.0,
               what="實際送出成功後黃燈")
    api = external(svc, "event-api")
    assert api["metrics"]["consecutive_failures"] == 0
    assert api["metrics"]["last_status"] == 200
    assert api["metrics"]["last_success_age_s"] is not None


def test_mqtt_down_blocks_publish_and_reconnect_counts(mock_service):
    svc = start(mock_service)
    svc.set_scenario("mqtt_down")
    wait_relay(svc, expected("G 灰 G G R"))
    status = svc.status()
    mqtt = status["externals"]["mqtt"]
    assert (mqtt["reason"], mqtt["message"]) == ("disconnected", None)
    assert mqtt["metrics"]["disconnected_for_s"] is not None
    publish = status["nodes"]["publish"]
    assert (publish["reason"], publish["message"]) == ("external_unavailable",
                                                       "外部 mqtt 無法使用")
    svc.set_scenario("normal")
    wait_relay(svc, ALL_OK)
    assert external(svc, "mqtt")["metrics"] == {"reconnects": 1, "disconnected_for_s": None}


def test_relay_topology_matches_fixture(mock_service):
    svc = mock_service("relay", instance="mock-relay", **FAST)
    fixture = json.loads((FIXTURES / "topology_relay.json").read_text(encoding="utf-8"))
    topo = svc.topology()
    assert {k: v for k, v in topo.items() if k != "schema_version"} == \
        {k: v for k, v in fixture.items() if k != "schema_version"}
    assert svc.status()["topology_version"] == fixture["topology_version"]


@pytest.mark.parametrize("flag,value", [("--probe-idle-s", "0"), ("--failure-threshold", "0")])
def test_relay_cli_rejects_invalid_thresholds(procs, flag, value):
    proc = procs([sys.executable, "-m", "mock_service", "--profile", "relay",
                  "--instance", "x", "--host", "127.0.0.1", "--port", free_port(),
                  "--control-port", free_port(), flag, value], "badrelay",
                 dict(os.environ, PYTHONPATH=str(MOCK_SERVICE_DIR)))
    assert proc.popen.wait(10) != 0
    assert flag in proc.output()


def test_relay_exits_promptly_on_sigterm(mock_service):
    # 遞送執行緒可能正阻塞在 queue.get(timeout=...)：生產端結束時放入 STOP，不必等到逾時
    svc = mock_service("relay", instance="mock-relay", **dict(FAST, probe_idle_s=30))
    wait_relay(svc, ALL_OK)
    began = time.monotonic()
    svc.proc.popen.terminate()
    assert svc.proc.popen.wait(10) == 0
    assert time.monotonic() - began < 3.0
