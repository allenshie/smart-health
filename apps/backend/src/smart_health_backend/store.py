"""各目標最新狀態與狀態變化的記憶體儲存。

Poller 是唯一寫入者；所有存取都在同一個 event loop，不需要鎖。
檢視（TargetSummary、TargetDetail）在讀取時依連線狀態、架構與狀態組出，
因此「不是 online 一律灰色」只有一個實作位置。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from .colors import GRAY, color_for_state, external_color, internal_color, summary_color
from .config import AppConfig, TargetConfig
from .contract import NodeStatus, StatusDoc, TopologyDoc
from .models import NodeView, TargetDetail, TargetSummary, TopologyView, Transition

log = logging.getLogger(__name__)

TransitionKey = tuple[str, str, str, str]  # (scope, node, at, to)


@dataclass
class _TargetState:
    config: TargetConfig
    connection: str = "unknown"
    last_success_at: str | None = None
    topology: TopologyDoc | None = None
    status: StatusDoc | None = None
    transitions: list[Transition] = field(default_factory=list)  # 新到舊（依收到順序）
    stored_keys: set[TransitionKey] = field(default_factory=set)
    last_response_keys: set[TransitionKey] = field(default_factory=set)
    extra_ids: frozenset[tuple[str, str]] = frozenset()  # (scope, id)


def _now() -> datetime:
    return datetime.now().astimezone()


def _known_ids(state: _TargetState) -> tuple[set[str], set[str]]:
    """架構內的（節點 id，外部節點 id）。"""
    if state.topology is None:
        return set(), set()
    return {n.id for n in state.topology.nodes}, {e.id for e in state.topology.externals}


class TargetStore:
    def __init__(self, config: AppConfig, clock: Callable[[], datetime] | None = None) -> None:
        self._history_limit = config.history_limit
        self._clock = clock or _now
        self._targets = {t.id: _TargetState(t) for t in config.targets}

    # ---- 寫入（只有 Poller 呼叫） ----

    def set_topology(self, target_id: str, topology: TopologyDoc) -> None:
        self._targets[target_id].topology = topology

    def apply_failure(self, target_id: str, connection: str) -> None:
        """本輪失敗：只更新連線代碼，保留架構。"""
        self._targets[target_id].connection = connection

    def apply_status(self, target_id: str, status: StatusDoc, connection: str) -> None:
        """通過驗證的 /status（connection 為 online 或 stale）。"""
        state = self._targets[target_id]
        state.connection = connection
        state.status = status
        if connection == "online":
            state.last_success_at = self._clock().isoformat(timespec="milliseconds")
        self._note_extra_nodes(state, status)
        self._merge_transitions(state, status)

    def _note_extra_nodes(self, state: _TargetState, status: StatusDoc) -> None:
        known_nodes, known_externals = _known_ids(state)
        extra = frozenset(
            [("node", i) for i in status.nodes if i not in known_nodes]
            + [("external", i) for i in status.externals if i not in known_externals]
        )
        if extra != state.extra_ids and extra:
            log.info(
                "目標 %s 的狀態含架構未列的節點或外部節點，已忽略: %s",
                state.config.id,
                sorted(f"{scope}:{ident}" for scope, ident in extra),
            )
        state.extra_ids = extra

    def _merge_transitions(self, state: _TargetState, status: StatusDoc) -> None:
        known_nodes, known_externals = _known_ids(state)
        known = {"node": known_nodes, "external": known_externals}
        response_keys: set[TransitionKey] = set()
        batch: list[Transition] = []
        for item in status.recent_transitions:  # 服務給的順序：新到舊
            key = (item.scope, item.node, item.at, item.to)
            response_keys.add(key)
            if item.node not in known[item.scope]:
                continue
            if key in state.stored_keys or key in state.last_response_keys:
                continue
            state.last_response_keys.add(key)  # 同一批內重複也只收一次
            batch.append(
                Transition(
                    node=item.node,
                    scope=item.scope,
                    from_=item.from_,
                    to=item.to,
                    reason=item.reason,
                    at=item.at,
                )
            )
        merged = (batch + state.transitions)[: self._history_limit]
        state.transitions = merged
        state.stored_keys = {(t.scope, t.node, t.at, t.to) for t in merged}
        state.last_response_keys = response_keys

    # ---- 讀取 ----

    def _views(
        self, state: _TargetState, ids: list[str], current: dict[str, NodeStatus] | None
    ) -> dict[str, NodeView]:
        """節點與外部節點共用：不是 online 一律灰色、reason 為連線代碼。"""
        online = state.connection == "online" and current is not None
        views: dict[str, NodeView] = {}
        for ident in ids:
            item = current.get(ident) if online else None
            if item is not None:
                views[ident] = NodeView(
                    state=item.state,
                    reason=item.reason,
                    message=item.message,
                    since=item.since,
                    metrics=dict(item.metrics),
                    color=color_for_state(item.state),
                )
                continue
            reason = "status_missing" if online else state.connection
            views[ident] = NodeView(
                state=None, reason=reason, message=None, since=None, metrics={}, color=GRAY
            )
        return views

    def _node_views(self, state: _TargetState) -> dict[str, NodeView]:
        if state.topology is None:
            return {}
        current = state.status.nodes if state.status else None
        return self._views(state, [n.id for n in state.topology.nodes], current)

    def _external_views(self, state: _TargetState) -> dict[str, NodeView]:
        if state.topology is None:
            return {}
        current = state.status.externals if state.status else None
        return self._views(state, [e.id for e in state.topology.externals], current)

    def _summary(
        self, state: _TargetState, nodes: dict[str, NodeView], externals: dict[str, NodeView]
    ) -> TargetSummary:
        internal = [n.color for n in nodes.values()]
        external = [e.color for e in externals.values()]
        return TargetSummary(
            id=state.config.id,
            name=state.config.name,
            connection=state.connection,
            summary_color=summary_color(state.connection, internal + external),
            internal_color=internal_color(state.connection, internal),
            external_color=external_color(state.connection, external, has_externals=bool(externals)),
            last_success_at=state.last_success_at,
        )

    def list_views(self) -> list[TargetSummary]:
        return [
            self._summary(s, self._node_views(s), self._external_views(s))
            for s in self._targets.values()
        ]

    def get_view(self, target_id: str) -> TargetDetail | None:
        state = self._targets.get(target_id)
        if state is None:
            return None
        nodes = self._node_views(state)
        externals = self._external_views(state)
        topology = None
        if state.topology is not None:
            t = state.topology
            topology = TopologyView(
                service=t.service,
                instance=t.instance,
                topology_version=t.topology_version,
                lanes=t.lanes,
                nodes=t.nodes,
                externals=t.externals,
            )
        summary = self._summary(state, nodes, externals)
        return TargetDetail(
            **summary.model_dump(), topology=topology, nodes=nodes, externals=externals
        )

    def get_transitions(self, target_id: str, limit: int) -> list[Transition] | None:
        """由新到舊回傳最多 limit 筆；未知目標回 None。limit 小於 1 拋 ValueError。"""
        if limit < 1:
            raise ValueError("limit 必須 >= 1")
        state = self._targets.get(target_id)
        if state is None:
            return None
        return state.transitions[:limit]
