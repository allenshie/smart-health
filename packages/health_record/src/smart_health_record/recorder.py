"""NodeRecorder：在工作執行緒記錄事實（規格書 2.1、5.1、5.2）。

設計重點：
- 公開方法絕不拋例外進業務執行緒。
- 單一 lock 保護欄位；鎖內不做 I/O、不呼叫 clock、不寫 log。
- 只使用注入的 monotonic clock，不使用 wall clock。
"""
import logging
import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional

from .recording_common import RecorderBase, safe_message


@dataclass(frozen=True)
class RecorderSnapshot:
    """某一時刻的事實快照；時間皆為 monotonic 秒數。metrics 為唯讀複本。"""

    last_success_at: Optional[float]
    last_error_at: Optional[float]
    last_error_reason: Optional[str]
    last_error_message: Optional[str]
    in_progress_since: Optional[float]
    fatal_reason: Optional[str]
    fatal_message: Optional[str]
    metrics: Mapping[str, Any]


_EMPTY = RecorderSnapshot(None, None, None, None, None, None, None, MappingProxyType({}))


class _Tracker:
    """track() 的 context manager；不使用 generator，避免任何例外洩漏。"""

    __slots__ = ("_rec",)

    def __init__(self, rec: "NodeRecorder") -> None:
        self._rec = rec

    def __enter__(self) -> None:
        self._rec.record_start()

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self._rec.record_success()
        elif issubclass(exc_type, Exception):
            # str(exc) 失敗時以無訊息方式記錄（_safe_message 會吞掉例外）
            self._rec.record_error("exception", exc)
        else:
            # 取消（asyncio.CancelledError）或 Ctrl-C 等 BaseException：工作沒有完成也不算失敗，
            # 和跳過一樣只清除進行中狀態，避免殘留成假的 stuck
            self._rec.record_skip()
        return False  # 原例外原樣往外拋


class NodeRecorder(RecorderBase):
    _kind = "node"

    def __init__(self, node_id: str, clock: Callable[[], float], logger: logging.Logger) -> None:
        self._id = node_id
        self._clock = clock
        self._logger = logger
        self._lock = threading.Lock()
        self._warned: set = set()
        self._last_success_at: Optional[float] = None
        self._last_error_at: Optional[float] = None
        self._last_error_reason: Optional[str] = None
        self._last_error_message: Optional[str] = None
        self._in_progress_since: Optional[float] = None
        self._fatal_reason: Optional[str] = None
        self._fatal_message: Optional[str] = None
        self._metrics: dict = {}

    # ---- 公開 API ----
    def record_start(self) -> None:
        try:
            now = self._clock()
            with self._lock:
                self._in_progress_since = now
        except Exception:
            pass

    def record_success(self) -> None:
        # 高頻呼叫：只寫時間戳，無 I/O、不配置物件
        try:
            now = self._clock()
            with self._lock:
                self._last_success_at = now
                self._in_progress_since = None
        except Exception:
            pass

    def record_skip(self) -> None:
        """這次執行的結果是跳過（例如沒有新畫面）：只清除進行中狀態，不算成功（規格書 5.2）。

        高頻呼叫：不呼叫 clock、無 I/O、不配置物件。最後一次成功時間不變，所以持續跳過仍會 stale。
        """
        try:
            with self._lock:
                self._in_progress_since = None
        except Exception:
            pass

    def record_error(self, reason: str, message: Optional[str] = None) -> None:
        try:
            code = self._valid_reason(reason)
            text = safe_message(message)
            now = self._clock()
            with self._lock:
                self._last_error_at = now
                self._last_error_reason = code
                self._last_error_message = text
                self._in_progress_since = None
        except Exception:
            pass

    def set_fatal(self, reason: str, message: Optional[str] = None) -> None:
        try:
            code = self._valid_reason(reason)
            text = safe_message(message)
            with self._lock:
                self._fatal_reason = code
                self._fatal_message = text
        except Exception:
            pass

    def clear_fatal(self) -> None:
        try:
            with self._lock:
                self._fatal_reason = None
                self._fatal_message = None
        except Exception:
            pass

    def track(self) -> _Tracker:
        return _Tracker(self)

    def snapshot(self) -> RecorderSnapshot:
        try:
            with self._lock:
                return RecorderSnapshot(
                    self._last_success_at,
                    self._last_error_at,
                    self._last_error_reason,
                    self._last_error_message,
                    self._in_progress_since,
                    self._fatal_reason,
                    self._fatal_message,
                    MappingProxyType(dict(self._metrics)),
                )
        except Exception:
            return _EMPTY
