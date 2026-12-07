"""外部節點的評估規則（規格 8.2）：不含執行緒與 I/O 的純函式。

時間皆為 monotonic 秒數；「超過」一律使用嚴格大於，「在窗口內」使用 <=。
"""
from typing import Any, Dict, Optional, Tuple

from .external import MODE_CONNECTION, ExternalSnapshot, ExternalSpec

MSG_EXT_STARTING = "啟動中，尚未有結果"
MSG_NEVER_CONNECTED = "從未連上"


def evaluate_external(
    spec: ExternalSpec, snap: ExternalSnapshot, *, now: float, started_at: float,
) -> Tuple[str, Optional[str], Optional[str]]:
    """依規格 8.2 由上往下判斷，回傳 (state, reason, message)；不受 wait_for_ready 影響。"""
    connection = spec.mode == MODE_CONNECTION
    if not spec.enabled:  # 1
        return "disabled", "disabled", None
    if snap.last_result_at is None:
        if now - started_at <= spec.startup_grace_s:  # 2
            return "waiting", "starting", MSG_EXT_STARTING
        if connection:  # 3
            return "unavailable", "never_connected", MSG_NEVER_CONNECTED
    if not connection and snap.consecutive_failures >= spec.failure_threshold:  # 4
        n = snap.consecutive_failures
        text = f"連續 {n} 次失敗：{snap.last_failure_message}" \
            if snap.last_failure_message else f"連續 {n} 次失敗"
        return "unavailable", snap.last_failure_reason, text
    if connection and snap.connected is False:  # 5
        return "unavailable", snap.last_failure_reason, snap.last_failure_message
    if (snap.last_failure_at is not None
            and now - snap.last_failure_at <= spec.error_window_s):  # 6
        return "degraded", snap.last_failure_reason, snap.last_failure_message
    return "ok", None, None  # 7


def external_metrics(spec: ExternalSpec, snap: ExternalSnapshot, now: float) -> Dict[str, Any]:
    """使用者 metrics 合併自動 metrics；同名時以自動值為準。"""
    auto: Dict[str, Any]
    if spec.mode == MODE_CONNECTION:
        auto = {
            "reconnects": snap.reconnects,
            "disconnected_for_s": (now - snap.disconnected_since
                                   if snap.disconnected_since is not None else None),
        }
    else:
        auto = {
            "consecutive_failures": snap.consecutive_failures,
            "last_success_age_s": (now - snap.last_success_at
                                   if snap.last_success_at is not None else None),
        }
    return {**snap.metrics, **auto}
