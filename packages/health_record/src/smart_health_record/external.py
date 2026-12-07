"""外部節點的規格與 ExternalRecorder（規格 8.1、8.2、8.5）。

設計重點與 NodeRecorder 相同：
- 公開方法絕不拋例外進業務執行緒。
- 單一 lock 保護欄位；鎖內不做 I/O、不呼叫 clock、不寫 log。
- 只使用注入的 monotonic clock。
- 不做任何 I/O、不開執行緒；探測由整合端自己執行。
"""
import logging
import math
import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable, Collection, Mapping, Optional

from .masking import mask_text
from .recorder import INVALID_REASON, _safe_message
from .schema import REASON_RE
from .topology import check_id, check_non_negative, check_positive, check_reason_code

MODE_REQUEST = "request"
MODE_CONNECTION = "connection"
_MODES = (MODE_REQUEST, MODE_CONNECTION)
DEFAULT_DISCONNECT_REASON = "disconnected"
DEFAULT_PROBE_RECOVERS = ("api_unreachable",)


@dataclass(frozen=True)
class ExternalSpec:
    id: str
    label: str
    kind: str
    mode: str = MODE_REQUEST
    enabled: bool = True
    failure_threshold: int = 3
    error_window_s: float = 30.0
    startup_grace_s: float = 30.0
    probe_idle_s: Optional[float] = None
    probe_recovers: frozenset = frozenset(DEFAULT_PROBE_RECOVERS)


def make_external_spec(
    external_id: Any, label: Any, *, kind: Any, mode: Any = MODE_REQUEST,
    enabled: Any = True, failure_threshold: Any = 3, error_window_s: Any = 30.0,
    startup_grace_s: Any = 30.0, probe_idle_s: Any = None,
    probe_recovers: Collection[str] = DEFAULT_PROBE_RECOVERS,
) -> ExternalSpec:
    """驗證參數並建立 ExternalSpec；不合法拋 ValueError。"""
    check_id(external_id, "external id")
    check_id(kind, f"external {external_id} 的 kind")
    if not isinstance(label, str):
        raise ValueError(f"external {external_id} 的 label 必須是字串")
    if mode not in _MODES:
        raise ValueError(f"external {external_id} 的 mode 必須是 request 或 connection")
    if not isinstance(enabled, bool):
        raise ValueError(f"external {external_id} 的 enabled 必須是 bool")
    if isinstance(failure_threshold, bool) or not isinstance(failure_threshold, int) \
            or failure_threshold < 1:
        raise ValueError(f"external {external_id} 的 failure_threshold 必須是 >= 1 的整數")
    check_non_negative(error_window_s, f"external {external_id} 的 error_window_s")
    check_non_negative(startup_grace_s, f"external {external_id} 的 startup_grace_s")
    if probe_idle_s is not None:
        check_positive(probe_idle_s, f"external {external_id} 的 probe_idle_s")
    if isinstance(probe_recovers, str):
        raise ValueError(f"external {external_id} 的 probe_recovers 必須是 reason 集合")
    codes = frozenset(
        check_reason_code(r, f"external {external_id} 的 probe_recovers 項目")
        for r in probe_recovers
    )
    return ExternalSpec(external_id, label, kind, mode, enabled, failure_threshold,
                        error_window_s, startup_grace_s, probe_idle_s, codes)


@dataclass(frozen=True)
class ExternalSnapshot:
    """某一時刻的事實快照；時間皆為 monotonic 秒數。last_success_at 只含實際請求的成功。"""

    last_result_at: Optional[float]
    last_success_at: Optional[float]
    last_failure_at: Optional[float]
    last_failure_reason: Optional[str]
    last_failure_message: Optional[str]
    consecutive_failures: int
    streak_recoverable: bool
    connected: Optional[bool]  # None＝從未呼叫 set_connected
    disconnected_since: Optional[float]
    reconnects: int
    metrics: Mapping[str, Any]


_EMPTY = ExternalSnapshot(None, None, None, None, None, 0, True, None, None, 0,
                          MappingProxyType({}))


class ExternalRecorder:
    def __init__(self, spec: ExternalSpec, clock: Callable[[], float],
                 logger: logging.Logger) -> None:
        self._spec = spec
        self._clock = clock
        self._logger = logger
        self._lock = threading.Lock()
        self._warned: set = set()
        self._last_result_at: Optional[float] = None
        self._last_success_at: Optional[float] = None
        self._last_failure_at: Optional[float] = None
        self._last_failure_reason: Optional[str] = None
        self._last_failure_message: Optional[str] = None
        self._consecutive = 0
        self._recoverable = True
        self._connected: Optional[bool] = None
        self._disconnected_since: Optional[float] = None
        self._reconnects = 0
        self._metrics: dict = {}

    # ---- 內部工具 ----
    def _warn_once(self, category: str, text: str) -> None:
        """同類問題只記一次；log 不含呼叫端傳入的值，且在鎖外寫入。"""
        try:
            with self._lock:
                if category in self._warned:
                    return
                self._warned.add(category)
            self._logger.warning("external %s: %s", self._spec.id, text)
        except Exception:
            pass

    def _valid_reason(self, reason: Any) -> str:
        if isinstance(reason, str) and REASON_RE.fullmatch(reason):
            return reason
        self._warn_once("reason", "invalid reason code replaced by invalid_reason")
        return INVALID_REASON

    def _wrong_mode(self, method: str) -> None:
        self._warn_once("mode", f"{method} ignored: not supported in {self._spec.mode} mode")

    # ---- 請求型 ----
    def record_success(self) -> None:
        # 高頻呼叫：鎖內只寫欄位
        try:
            if self._spec.mode != MODE_REQUEST:
                self._wrong_mode("record_success")
                return
            now = self._clock()
            with self._lock:
                self._last_result_at = now
                self._last_success_at = now
                self._consecutive = 0
                self._recoverable = True
        except Exception:
            pass

    def record_failure(self, reason: str, message: Optional[str] = None) -> None:
        try:
            if self._spec.mode != MODE_REQUEST:
                self._wrong_mode("record_failure")
                return
            code = self._valid_reason(reason)
            text = _safe_message(message)
            now = self._clock()
            recovers = code in self._spec.probe_recovers
            with self._lock:
                self._last_result_at = now
                self._last_failure_at = now
                self._last_failure_reason = code
                self._last_failure_message = text
                # 串的旗標：第一筆依 reason 設定，之後取 AND
                self._recoverable = recovers if self._consecutive == 0 \
                    else (self._recoverable and recovers)
                self._consecutive += 1
        except Exception:
            pass

    def record_probe_success(self) -> None:
        """探測成功：重新計時；只有整串失敗都可由探測恢復時才歸 0。不更新 last_success_at。"""
        try:
            if self._spec.mode != MODE_REQUEST:
                self._wrong_mode("record_probe_success")
                return
            now = self._clock()
            with self._lock:
                self._last_result_at = now
                if self._recoverable:
                    self._consecutive = 0
        except Exception:
            pass

    def next_probe_in_s(self) -> Optional[float]:
        try:
            idle = self._spec.probe_idle_s
            if idle is None or self._spec.mode != MODE_REQUEST:
                return None
            now = self._clock()
            with self._lock:
                last = self._last_result_at
            if last is None:
                return 0
            return max(0, last + idle - now)
        except Exception:
            return None

    # ---- 連線型 ----
    def set_connected(self, connected: bool, reason: str = DEFAULT_DISCONNECT_REASON,
                      message: Optional[str] = None) -> None:
        try:
            if self._spec.mode != MODE_CONNECTION:
                self._wrong_mode("set_connected")
                return
            if connected:
                now = self._clock()
                with self._lock:
                    self._last_result_at = now
                    if self._connected is False:  # 斷線後重連：此刻起算失敗窗口
                        self._reconnects += 1
                        self._last_failure_at = now
                    self._connected = True
                    self._disconnected_since = None
            else:
                code = self._valid_reason(reason)
                text = _safe_message(message)
                now = self._clock()
                with self._lock:
                    self._last_result_at = now
                    if self._connected is not False:
                        self._disconnected_since = now
                    self._connected = False
                    self._last_failure_reason = code
                    self._last_failure_message = text
        except Exception:
            pass

    # ---- 共用 ----
    def set_metric(self, name: str, value: Any) -> None:
        try:
            if not isinstance(name, str):
                self._warn_once("metric_name", "metric ignored: name is not a string")
                return
            if isinstance(value, str):
                value = mask_text(value)
            elif value is None or isinstance(value, (bool, int)):
                pass
            elif isinstance(value, float) and math.isfinite(value):
                pass
            else:
                self._warn_once("metric_type", "metric ignored: unsupported value type")
                return
            with self._lock:
                self._metrics[name] = value
        except Exception:
            pass

    def snapshot(self) -> ExternalSnapshot:
        try:
            with self._lock:
                return ExternalSnapshot(
                    self._last_result_at, self._last_success_at, self._last_failure_at,
                    self._last_failure_reason, self._last_failure_message,
                    self._consecutive, self._recoverable, self._connected,
                    self._disconnected_since, self._reconnects,
                    MappingProxyType(dict(self._metrics)),
                )
        except Exception:
            return _EMPTY
