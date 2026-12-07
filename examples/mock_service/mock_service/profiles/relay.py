"""relay 架構（規格 8.8、9.0）：接收事件，經 HTTP API（event-api）與 MQTT（mqtt）送出。

三條模擬執行緒以整合端的真實用法操作函式庫：
- 主迴圈：receive 接收事件；publish 經 MQTT 發布（斷線時 record_skip）；把事件放進遞送佇列。
- 遞送執行緒（relay_delivery）：送事件或閒置探測，結果記到 event-api。
- MQTT 執行緒：模擬 client 的連線 callback，依情境呼叫 set_connected()。
"""
import queue
import threading
import time

from smart_health_record import HealthMonitor

from ..context import SimContext
from ..scenarios import RELAY_BURST, RELAY_MQTT_DOWN, RELAY_SCENARIOS, RELAY_TRAFFIC
from ..settings import Settings
from . import Built
from .relay_delivery import STOP, DeliveryWorker

SCENARIOS = RELAY_SCENARIOS
MAIN_PERIOD_S = 1 / 15
EVENT_PERIOD_S = 0.5  # 有流量時每 0.5 秒一筆要遞送的事件
MQTT_PERIOD_S = 0.2


def build(settings: Settings, ctx: SimContext) -> Built:
    monitor = HealthMonitor("relay", settings.instance, tick_interval_s=settings.tick_interval_s)
    # 註冊順序：lane -> external -> node（9.0）
    monitor.add_lane("main", "Main", sequential=True)
    monitor.add_lane("delivery", "Delivery", parent="receive")

    windows = dict(startup_grace_s=settings.startup_grace_s, error_window_s=settings.error_window_s)
    event_api = monitor.add_external(
        "event-api", "Event API", kind="http", failure_threshold=settings.failure_threshold,
        probe_idle_s=settings.probe_idle_s, **windows)
    mqtt = monitor.add_external("mqtt", "MQTT broker", kind="mqtt", mode="connection", **windows)

    timing = dict(stale_after_s=settings.stale_after_s, stuck_after_s=settings.stuck_after_s,
                  **windows)
    receive = monitor.add_node("receive", "Receive", "main", **timing)
    publish = monitor.add_node("publish", "Publish", "main", upstream=["receive"],
                               externals=["mqtt"], **timing)
    deliver = monitor.add_node("deliver", "Deliver", "delivery", upstream=["receive"],
                               externals=["event-api"], stale_after_s=None, **windows)

    events: "queue.Queue" = queue.Queue()
    link = threading.Event()  # 相當於 MQTT client 的 is_connected()
    worker = DeliveryWorker(ctx, events, deliver, event_api)

    def main_loop() -> None:
        seen = None
        next_event_at = 0.0
        try:
            while not ctx.stopped:
                scenario = ctx.scenario
                if scenario != seen:  # 剛進入情境：送出固定筆數後就沒有流量
                    seen = scenario
                    for _ in range(RELAY_BURST.get(scenario, 0)):
                        events.put(scenario)
                with receive.track():
                    pass
                publish.record_start()
                if link.is_set():
                    publish.record_success()
                else:
                    publish.record_skip()  # 斷線：這次沒有發布，也不算成功
                now = time.monotonic()
                if scenario in RELAY_TRAFFIC and now >= next_event_at:
                    events.put(scenario)
                    next_event_at = now + EVENT_PERIOD_S
                ctx.wait(MAIN_PERIOD_S)
        finally:
            events.put(STOP)

    def mqtt_loop() -> None:
        connected = None
        while not ctx.stopped:
            up = ctx.scenario not in RELAY_MQTT_DOWN
            if up != connected:  # 模擬 on_connect／on_disconnect callback
                if up:
                    link.set()
                    mqtt.set_connected(True)
                else:
                    link.clear()
                    mqtt.set_connected(False, "disconnected")
                connected = up
            ctx.wait(MQTT_PERIOD_S)

    return Built(monitor, [mqtt_loop, main_loop, worker.run])
