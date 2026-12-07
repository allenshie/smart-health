"""狀態變化追蹤器（規格書 2.1、4.3）：只保存 since 與變化紀錄。

只在評估鎖內使用。reason、message 改變不更新 since、不算一筆變化。
"""
import logging
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

from .safelog import LogBuffer

_NODE_FMT = "node %s: %s -> %s (reason=%s)"
_EXTERNAL_FMT = "external %s: %s -> %s (reason=%s)"


class TransitionTracker:
    def __init__(self, max_transitions: int) -> None:
        self._current: Dict[str, Tuple[str, str]] = {}  # node -> (state, since)
        self._transitions: Deque[dict] = deque(maxlen=max_transitions)

    def update(self, node: str, state: str, reason: Optional[str], at: str,
               logs: LogBuffer, scope: Optional[str] = None) -> str:
        """回傳該節點目前的 since。

        scope（``node``／``external``）只在服務有外部節點時傳入；為 None 時紀錄不含 scope，
        與 0.1.1 逐字相同。內部與外部節點的 id 共用命名空間，所以共用同一份狀態。
        """
        prev = self._current.get(node)
        if prev is not None and prev[0] == state:
            return prev[1]
        self._current[node] = (state, at)
        entry: dict = {"node": node}
        if scope is not None:
            entry["scope"] = scope
        entry.update({"from": prev[0] if prev else None, "to": state, "reason": reason, "at": at})
        self._transitions.append(entry)
        level = logging.WARNING if state == "unavailable" else logging.INFO
        fmt = _EXTERNAL_FMT if scope == "external" else _NODE_FMT
        logs.add(level, fmt, node, prev[0] if prev else None, state, reason)
        return at

    def recent(self, limit: int = 50) -> List[dict]:
        """由新到舊，最多 limit 筆；回傳新建的 dict。"""
        items = list(self._transitions)[-limit:] if limit > 0 else []
        return [dict(t) for t in reversed(items)]
