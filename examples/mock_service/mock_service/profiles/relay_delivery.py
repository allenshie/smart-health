"""relay 的遞送執行緒：整合端「HTTP 遞送＋閒置探測」的真實用法（規格 8.2 閒置探測、8.8）。

- ``queue.get(timeout=event_api.next_probe_in_s())``：有事件先送事件，逾時就探測。
- 送出前後由內部節點 ``deliver`` 記錄 start／success（我方執行緒有沒有做事），
  送出的結果另外記到外部節點 ``event-api``（對方能不能用）。
- 不打真的 HTTP：結果依事件產生時的情境決定（見 scenarios.RELAY_SEND_FAILURE）。
- ``last_status`` 只反映實際送出的 HTTP 結果；探測不改它。
"""
import queue
from typing import Optional

from smart_health_record import ExternalRecorder, NodeRecorder

from ..context import SimContext
from ..scenarios import RELAY_PROBE_FAILS, RELAY_PROBE_FLAP, RELAY_SEND_FAILURE

STOP = object()  # 生產端結束時放入佇列，讓遞送執行緒離開
PROBE_FAILURE = ("api_unreachable", "probe: connection timed out")


class DeliveryWorker:
    def __init__(self, ctx: SimContext, events: "queue.Queue", deliver: NodeRecorder,
                 event_api: ExternalRecorder) -> None:
        self._ctx = ctx
        self._events = events
        self._deliver = deliver
        self._api = event_api
        self._sent = 0
        self._seen: Optional[str] = None
        self._flap_pending = False  # 進入 RELAY_PROBE_FLAP 後，下一次探測失敗

    def run(self) -> None:
        while True:
            try:
                event = self._events.get(timeout=self._api.next_probe_in_s())
            except queue.Empty:
                event = None
            if event is STOP:
                return
            self._track_scenario()
            if event is None:
                self._probe()
            else:
                self._send(event)

    def _track_scenario(self) -> None:
        scenario = self._ctx.scenario
        if scenario != self._seen:
            self._seen = scenario
            self._flap_pending = scenario == RELAY_PROBE_FLAP

    def _send(self, scenario: str) -> None:
        """送出一筆事件；scenario 是事件產生時的情境。"""
        self._deliver.record_start()
        failure = RELAY_SEND_FAILURE.get(scenario)
        if failure is None:
            self._api.record_success()
            self._api.set_metric("last_status", 200)
        else:
            reason, message, last_status = failure
            self._api.record_failure(reason, message)
            self._api.set_metric("last_status", last_status)
        self._deliver.record_success()  # 我方完成了這次遞送，不論對方的結果
        self._sent += 1
        self._deliver.set_metric("events_sent", self._sent)

    def _probe(self) -> None:
        """閒置探測：失敗和實際失敗一樣呼叫 record_failure。"""
        if self._seen in RELAY_PROBE_FAILS or self._flap_pending:
            self._flap_pending = False
            self._api.record_failure(*PROBE_FAILURE)
        else:
            self._api.record_probe_success()
