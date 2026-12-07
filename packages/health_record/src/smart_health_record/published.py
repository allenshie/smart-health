"""一輪評估的發布結果：發布後不再修改（規格書 4.3、規格 8.4）。"""
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .safelog import LogBuffer
from .schema import MAX_MESSAGE_LENGTH
from .tracker import TransitionTracker

MAX_REPORTED_TRANSITIONS = 50

Result = Tuple[str, Optional[str], Optional[str]]


class PublishedRound:
    __slots__ = ("evaluated_at", "published_mono", "nodes", "transitions", "externals")

    def __init__(self, evaluated_at: str, published_mono: float, nodes: dict,
                 transitions: list, externals: Optional[dict] = None) -> None:
        self.evaluated_at = evaluated_at
        self.published_mono = published_mono
        self.nodes = nodes
        self.transitions = transitions
        self.externals = externals  # 沒有外部節點的服務為 None


def _entry(result: Result, since: str, metrics: Mapping[str, Any]) -> dict:
    state, reason, message = result
    if isinstance(message, str):
        message = message[:MAX_MESSAGE_LENGTH]
    return {"state": state, "reason": reason, "message": message, "since": since,
            "metrics": dict(metrics)}


def build_published(
    node_ids: Sequence[str],
    results: Mapping[str, Result],
    snapshots: Mapping[str, Any],
    tracker: TransitionTracker,
    at: str,
    published_mono: float,
    logs: LogBuffer,
    *,
    external_results: Optional[Mapping[str, Result]] = None,
    external_metrics: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> PublishedRound:
    """更新追蹤器並組出全新的結果物件（不共用任何可變內部狀態）。

    external_results 不是 None（服務有外部節點）時：先記外部節點的變化，再記內部節點，
    每筆變化都帶 scope；為 None 時輸出與 0.1.1 逐字相同。
    """
    has_externals = external_results is not None
    externals_out: Optional[Dict[str, dict]] = None
    if external_results is not None:
        metrics = external_metrics or {}
        externals_out = {}
        for ext_id, result in external_results.items():
            since = tracker.update(ext_id, result[0], result[1], at, logs, scope="external")
            externals_out[ext_id] = _entry(result, since, metrics.get(ext_id, {}))
    nodes_out: Dict[str, dict] = {}
    for node_id in node_ids:
        result = results[node_id]
        since = tracker.update(node_id, result[0], result[1], at, logs,
                               scope="node" if has_externals else None)
        nodes_out[node_id] = _entry(result, since, snapshots[node_id].metrics)
    return PublishedRound(at, published_mono, nodes_out,
                          tracker.recent(MAX_REPORTED_TRANSITIONS), externals_out)
