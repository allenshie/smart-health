"""情境名稱與模擬用常數（只含常數，測試也會 import）。"""

# 假帳密：帶進錯誤訊息，模擬真實的錯誤字串；任何輸出都不應出現 FAKE_SECRET。
FAKE_SECRET = "mock-s3cret"
FAKE_RTSP_URL = f"rtsp://admin:{FAKE_SECRET}@10.0.0.1/live"
FAKE_PASSWORD_TEXT = f"password={FAKE_SECRET}"

STARTING = "starting"
LOADING = "loading"
LOADING_FATAL = "loading_fatal"

# 以 wait_for_ready=True 重建、期間不呼叫 mark_ready() 的情境（規格書 8.2）
WAIT_FOR_READY_SCENARIOS = frozenset({LOADING, LOADING_FATAL})
# 切換時重建 monitor 與 server 的情境；其他情境只改 context
REBUILD_SCENARIOS = frozenset({STARTING}) | WAIT_FOR_READY_SCENARIOS

# 規格書 8.2 的 14 個情境
EDGE_SCENARIOS = (
    "normal", "starting", "camera_down", "messaging_down", "stream_sink_down",
    "infer_stuck", "infer_exception", "camera_and_messaging_down", "read_errors",
    "publish_errors", "worker_fatal", "stream_disabled", LOADING, LOADING_FATAL,
)

# 無畫面（相機中斷或 worker 失效）的情境
EDGE_NO_FRAME = frozenset({"starting", "camera_down", "camera_and_messaging_down", "worker_fatal",
                           LOADING_FATAL})
# ingest-worker 設定 fatal 的情境
EDGE_WORKER_FATAL = frozenset({"worker_fatal", LOADING_FATAL})
EDGE_MESSAGING_DOWN = frozenset({"messaging_down", "camera_and_messaging_down"})

# api 情境：依賴失效，以及讓單一上游失效的 fatal
API_SCENARIOS = (
    "normal", "database_down", "cache_down",
    "gateway_fatal", "cache_warmer_fatal", "job_runner_fatal",
)
API_FATAL_NODE = {
    "gateway_fatal": "gateway",
    "cache_warmer_fatal": "cache-warmer",
    "job_runner_fatal": "job-runner",
}
API_DEPENDENCY_DOWN = {"database_down": "database", "cache_down": "cache"}

# relay 情境（規格 8.8）：外部節點 event-api（HTTP，請求型）與 mqtt（連線型）
RELAY_SCENARIOS = (
    "normal", "api_unreachable", "api_idle_unreachable", "api_idle_recovered",
    "api_rejected_idle", "api_rejected_probe_flap", "mqtt_down",
)
# 持續有事件要遞送的情境
RELAY_TRAFFIC = frozenset({"normal", "api_unreachable", "mqtt_down"})
# 進入情境時一次送出的事件數，之後沒有流量
RELAY_BURST = {"api_idle_unreachable": 1, "api_rejected_idle": 3}
# 事件送出失敗：情境 -> (reason, message, last_status)；不在表內的送出都成功（last_status 200）
RELAY_SEND_FAILURE = {
    "api_unreachable": ("api_unreachable", "connection timed out", "timeout"),
    "api_idle_unreachable": ("api_unreachable", "connection timed out", "timeout"),
    "api_rejected_idle": ("api_rejected", "HTTP 404", 404),
}
# 閒置探測一律失敗（api_unreachable）的情境；其他情境探測成功
RELAY_PROBE_FAILS = frozenset({"api_unreachable", "api_idle_unreachable"})
# 進入後只有下一次探測失敗、之後探測都成功的情境（補充 A）
RELAY_PROBE_FLAP = "api_rejected_probe_flap"
RELAY_MQTT_DOWN = frozenset({"mqtt_down"})
