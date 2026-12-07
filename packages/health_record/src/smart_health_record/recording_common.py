"""NodeRecorder 與 ExternalRecorder 共用的記錄工具。

設計重點（兩者一致）：鎖內不做 I/O、不呼叫 clock、不寫 log；log 不含呼叫端傳入的值。
"""
import logging
import math
import threading
from typing import Any, Optional

from .masking import mask_text
from .schema import REASON_RE

INVALID_REASON = "invalid_reason"


def safe_message(message: Any) -> Optional[str]:
    """遮蔽並截斷訊息；任何失敗都回傳 None。"""
    if message is None:
        return None
    try:
        text = message if isinstance(message, str) else str(message)
        return mask_text(text)
    except Exception:
        return None


class RecorderBase:
    """提供 warn-once、reason 檢查與 set_metric；子類需設定 _kind 並在 __init__ 建立欄位。"""

    _kind = "node"  # log 前綴：node／external

    _id: str
    _logger: logging.Logger
    _lock: threading.Lock
    _warned: set
    _metrics: dict

    def _warn_once(self, category: str, text: str) -> None:
        """同一 recorder 同類問題只記一次；在鎖外寫入。"""
        try:
            with self._lock:
                if category in self._warned:
                    return
                self._warned.add(category)
            self._logger.warning("%s %s: %s", self._kind, self._id, text)
        except Exception:
            pass

    def _valid_reason(self, reason: Any) -> str:
        if isinstance(reason, str) and REASON_RE.fullmatch(reason):
            return reason
        self._warn_once("reason", "invalid reason code replaced by invalid_reason")
        return INVALID_REASON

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
