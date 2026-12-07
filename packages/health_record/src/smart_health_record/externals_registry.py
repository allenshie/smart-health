"""HealthMonitor 的外部節點註冊資料與每輪評估（規格 8.2、8.5）。

- 註冊資料由 HealthMonitor 的 ``_lock`` 保護；開始後凍結，評估時只讀，不需要自己的鎖。
- 評估不受 ``wait_for_ready`` 影響：寬限期一律從 ``start()`` 起算。
"""
from typing import Any, Dict, NamedTuple, Optional, Sequence, Tuple

from .external import ExternalRecorder, ExternalSnapshot, ExternalSpec
from .external_rules import evaluate_external, external_metrics
from .topology import check_id

Result = Tuple[str, Optional[str], Optional[str]]


def check_node_externals(value: Any, node_id: str) -> Tuple[str, ...]:
    """add_node(externals=) 的格式檢查；是否存在於 start() 時檢查（同 upstream）。"""
    if isinstance(value, str):
        raise ValueError("externals 必須是 id 序列，不可為單一字串")
    refs = tuple(check_id(e, f"node {node_id} 的 external") for e in value)
    if len(set(refs)) != len(refs):
        raise ValueError(f"node {node_id} 的 externals 有重複的 id")
    return refs


class ExternalRound(NamedTuple):
    """一輪外部節點的評估結果；依註冊順序。"""

    results: Dict[str, Result]
    metrics: Dict[str, Dict[str, Any]]

    def states(self) -> Dict[str, str]:
        return {ext_id: result[0] for ext_id, result in self.results.items()}


class ExternalRegistry:
    def __init__(self) -> None:
        self._specs: Dict[str, ExternalSpec] = {}
        self._recorders: Dict[str, ExternalRecorder] = {}

    def __contains__(self, ext_id: object) -> bool:
        return ext_id in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def add(self, spec: ExternalSpec, recorder: ExternalRecorder) -> None:
        """呼叫端負責檢查 id 是否和外部節點或內部節點重複。"""
        self._specs[spec.id] = spec
        self._recorders[spec.id] = recorder

    def get(self, ext_id: str) -> Optional[ExternalRecorder]:
        return self._recorders.get(ext_id)

    @property
    def specs(self) -> Sequence[ExternalSpec]:
        return tuple(self._specs.values())

    def snapshots(self) -> Dict[str, ExternalSnapshot]:
        return {ext_id: rec.snapshot() for ext_id, rec in self._recorders.items()}

    def evaluate(self, snaps: Dict[str, ExternalSnapshot], *, now: float,
                 started_at: float) -> Optional[ExternalRound]:
        """沒有外部節點時回 None（輸出不含 externals、scope）。"""
        if not self._specs:
            return None
        results: Dict[str, Result] = {}
        metrics: Dict[str, Dict[str, Any]] = {}
        for ext_id, spec in self._specs.items():
            snap = snaps[ext_id]
            results[ext_id] = evaluate_external(spec, snap, now=now, started_at=started_at)
            metrics[ext_id] = external_metrics(spec, snap, now)
        return ExternalRound(results, metrics)
