"""HealthMonitor：架構註冊、評估執行緒、快取（規格書 2.1、5.1、5.2；外部節點見規格 8）。

鎖的規則：
- ``_lock``：保護註冊資料（含外部節點 ``_externals``）、啟動狀態與評估結果快取；
  只短暫持有，``status()`` 只用這把鎖。
- ``_eval_lock``：只用於防止 ``evaluate_once()`` 與執行緒同時評估，``status()`` 絕不碰它。
- 使用者的 callable 不在 ``_lock`` 內呼叫（只持有 ``_eval_lock``）；
  log 於放掉所有鎖之後才寫出。
"""
import copy
import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from .evaluator import apply_rules
from .external import DEFAULT_PROBE_RECOVERS, MODE_REQUEST, ExternalRecorder, make_external_spec
from .externals_registry import ExternalRegistry, ExternalRound, check_node_externals
from .recorder import NodeRecorder
from .safelog import CallableGuard, LogBuffer, describe_exception
from .published import PublishedRound, build_published
from .readiness import clamp_to_ready, pre_ready_result
from .schema import SCHEMA_VERSION
from .tracker import TransitionTracker
from .topology import (
    LaneSpec,
    NodeSpec,
    build_topology,
    check_id,
    check_instance,
    check_label,
    check_non_negative,
    check_positive,
    check_reason_code,
    topological_order,
    validate_graph,
)


def _local_now() -> datetime:
    return datetime.now().astimezone()


class HealthMonitor:
    _STOP_JOIN_TIMEOUT_S = 5.0

    def __init__(self, service: str, instance: str, *,
                 tick_interval_s: float = 1.0,
                 max_transitions: int = 200,
                 logger: Optional[logging.Logger] = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall_clock: Callable[[], datetime] = _local_now,
                 wait_for_ready: bool = False) -> None:
        self._service = check_id(service, "service")
        self._instance = check_instance(instance)
        self._tick = check_positive(tick_interval_s, "tick_interval_s")
        if self._tick > threading.TIMEOUT_MAX:  # 否則 Event.wait 會拋 OverflowError
            raise ValueError("tick_interval_s 過大")
        if isinstance(max_transitions, bool) or not isinstance(max_transitions, int):
            raise ValueError("max_transitions 必須是整數")
        check_non_negative(max_transitions, "max_transitions")
        self._logger = logger or logging.getLogger("smart_health_record")
        self._clock = clock
        self._wall_clock = wall_clock
        self._wait_for_ready = bool(wait_for_ready)

        self._lock = threading.Lock()
        self._eval_lock = threading.Lock()

        # 註冊資料（_lock 保護；啟動後凍結）
        self._lanes: Dict[str, LaneSpec] = {}
        self._lane_nodes: Dict[str, List[str]] = {}
        self._nodes: Dict[str, NodeSpec] = {}
        self._recorders: Dict[str, NodeRecorder] = {}
        self._dep_fns: Dict[str, Dict[str, Callable[[], Optional[bool]]]] = {}
        self._enabled: Dict[str, Any] = {}
        self._externals = ExternalRegistry()

        # 啟動後才有值
        self._started = False
        self._started_mono = 0.0
        self._started_at = ""
        # 就緒時刻（_lock 保護）：wait_for_ready=False 時於開始時設為 start() 的時刻
        self._ready_mono: Optional[float] = None
        self._ready_at: Optional[str] = None
        self._topology: Dict[str, Any] = {}
        self._final_lanes: Tuple[LaneSpec, ...] = ()
        self._order: Tuple[str, ...] = ()

        self._cache: Optional[PublishedRound] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

        # 僅在 _eval_lock 內使用
        self._guard = CallableGuard()
        self._tracker: Optional[TransitionTracker] = None  # 啟動時建立
        self._max_transitions = max_transitions

        # 僅由評估執行緒的迴圈讀寫（不在 _eval_lock 內）：目前是否處於連續失敗
        self._round_failing = False

    # ------------------------------------------------------------ 註冊

    def add_lane(self, lane_id: str, label: str, *,
                 parent: Optional[str] = None, sequential: bool = False) -> None:
        check_id(lane_id, "lane id")
        check_label(label, f"lane {lane_id}")
        if parent is not None:
            check_id(parent, f"lane {lane_id} 的 parent")
        with self._lock:
            self._require_not_started()
            if lane_id in self._lanes:
                raise ValueError(f"lane {lane_id} 重複")
            self._lanes[lane_id] = LaneSpec(lane_id, label, parent, bool(sequential))
            self._lane_nodes[lane_id] = []

    def add_node(self, node_id: str, label: str, lane: str, *,
                 upstream: Sequence[str] = (),
                 dependencies: Optional[Mapping[str, Callable[[], Optional[bool]]]] = None,
                 enabled: Any = True,
                 stale_after_s: Optional[float] = None,
                 stuck_after_s: Optional[float] = None,
                 startup_grace_s: float = 30.0,
                 error_window_s: float = 30.0,
                 stale_reason: str = "stale_success",
                 externals: Sequence[str] = ()) -> NodeRecorder:
        check_id(node_id, "node id")
        check_label(label, f"node {node_id}")
        check_id(lane, f"node {node_id} 的 lane")
        if isinstance(upstream, str):
            raise ValueError("upstream 必須是 id 序列，不可為單一字串")
        ups = tuple(check_id(u, f"node {node_id} 的 upstream") for u in upstream)
        exts = check_node_externals(externals, node_id)
        deps = dict(dependencies or {})
        for name, fn in deps.items():
            check_id(name, f"node {node_id} 的 dependency")
            if not callable(fn):
                raise ValueError(f"dependency {name} 必須是 callable")
        if not isinstance(enabled, bool) and not callable(enabled):
            raise ValueError("enabled 必須是 bool 或 callable")
        spec = NodeSpec(
            id=node_id, label=label, lane=lane, upstream=ups, dependencies=tuple(deps),
            stale_after_s=check_non_negative(stale_after_s, "stale_after_s", allow_none=True),
            stuck_after_s=check_non_negative(stuck_after_s, "stuck_after_s", allow_none=True),
            startup_grace_s=check_non_negative(startup_grace_s, "startup_grace_s"),
            error_window_s=check_non_negative(error_window_s, "error_window_s"),
            stale_reason=check_reason_code(stale_reason, "stale_reason"),
            externals=exts,
        )
        recorder = NodeRecorder(node_id, self._clock, self._logger)
        with self._lock:
            self._require_not_started()
            if node_id in self._nodes:
                raise ValueError(f"node {node_id} 重複")
            if node_id in self._externals:
                raise ValueError(f"node {node_id} 和外部節點的 id 重複")
            if lane not in self._lanes:
                raise ValueError(f"lane {lane} 不存在")
            self._nodes[node_id] = spec
            self._recorders[node_id] = recorder
            self._dep_fns[node_id] = deps
            self._enabled[node_id] = enabled
            self._lane_nodes[lane].append(node_id)
        return recorder

    def add_external(self, external_id: str, label: str, *, kind: str,
                     mode: str = MODE_REQUEST,
                     enabled: bool = True,
                     failure_threshold: int = 3,
                     error_window_s: float = 30.0,
                     startup_grace_s: float = 30.0,
                     probe_idle_s: Optional[float] = None,
                     probe_recovers: Collection[str] = DEFAULT_PROBE_RECOVERS,
                     ) -> ExternalRecorder:
        """註冊外部節點（規格 8.5）；id 和內部節點共用命名空間。"""
        spec = make_external_spec(
            external_id, label, kind=kind, mode=mode, enabled=enabled,
            failure_threshold=failure_threshold, error_window_s=error_window_s,
            startup_grace_s=startup_grace_s, probe_idle_s=probe_idle_s,
            probe_recovers=probe_recovers,
        )
        recorder = ExternalRecorder(spec, self._clock, self._logger)
        with self._lock:
            self._require_not_started()
            if external_id in self._externals:
                raise ValueError(f"external {external_id} 重複")
            if external_id in self._nodes:
                raise ValueError(f"external {external_id} 和節點的 id 重複")
            self._externals.add(spec, recorder)
        return recorder

    def _require_not_started(self) -> None:
        if self._started:
            raise ValueError("已開始（start 或 evaluate_once）後不可再新增 lane、節點或外部節點")

    # ------------------------------------------------------------ 生命週期

    def _now_wall(self) -> datetime:
        wall = self._wall_clock()
        return wall if wall.tzinfo is not None else wall.astimezone()

    def _ensure_started(self) -> None:
        """驗證並凍結架構；已開始則什麼都不做（沿用原本的開始時間）。"""
        with self._lock:
            if self._started:
                return
            validate_graph(self._lanes, self._nodes, self._externals)
            lanes = tuple(
                LaneSpec(lane.id, lane.label, lane.parent, lane.sequential, tuple(self._lane_nodes[lane.id]))
                for lane in self._lanes.values()
            )
            topology = build_topology(self._service, self._instance, lanes,
                                      tuple(self._nodes.values()), self._externals.specs)
            order = tuple(topological_order(self._nodes))
            started_mono = self._clock()
            started_at = self._now_wall().isoformat(timespec="milliseconds")
            tracker = TransitionTracker(self._max_transitions)
            self._final_lanes, self._topology, self._order = lanes, topology, order
            self._started_mono, self._started_at = started_mono, started_at
            if not self._wait_for_ready:
                self._ready_mono, self._ready_at = started_mono, started_at
            self._tracker = tracker
            self._started = True

    def start(self) -> None:
        self._ensure_started()
        with self._lock:
            thread = self._thread
            if thread is not None and thread.is_alive() and not self._stop_event.is_set():
                return
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(self._stop_event,), daemon=True,
                name=f"smart-health-{self._service}-{self._instance}",
            )
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread, self._thread = self._thread, None
            self._stop_event.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(self._STOP_JOIN_TIMEOUT_S)  # 逾時就放棄，callable 卡住不能拖住 stop()

    def mark_ready(self) -> None:
        """宣告已就緒（規格書 3.1、5.2）：只短暫取用 _lock，不碰評估鎖，不做 I/O。"""
        with self._lock:
            if not self._started:
                raise RuntimeError("HealthMonitor 尚未開始")
            if not self._wait_for_ready or self._ready_mono is not None:
                return
        ready_mono = self._clock()
        ready_at = self._now_wall().isoformat(timespec="milliseconds")
        with self._lock:
            if self._ready_mono is None:  # 多個執行緒同時呼叫時以第一個為準
                self._ready_mono, self._ready_at = ready_mono, ready_at

    def recorder(self, node_id: str) -> NodeRecorder:
        """依 id 取得 add_node() 回傳的同一個物件（規格書 5.1、5.2）；不存在時拋 KeyError。

        和 add_node() 共用 _lock，只短暫持有，不碰評估鎖。非字串（含無法雜湊的值）一律視為不存在。
        """
        found = None
        if isinstance(node_id, str):
            with self._lock:
                found = self._recorders.get(node_id)
        if found is None:
            raise KeyError(f"node {node_id!r} 不存在")
        return found

    def external(self, external_id: str) -> ExternalRecorder:
        """依 id 取得 add_external() 回傳的同一個物件；規則同 recorder()，不存在時拋 KeyError。"""
        found = None
        if isinstance(external_id, str):
            with self._lock:
                found = self._externals.get(external_id)
        if found is None:
            raise KeyError(f"external {external_id!r} 不存在")
        return found

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self._guarded_round(stop)
            stop.wait(self._tick)

    def _guarded_round(self, stop: Optional[threading.Event] = None) -> None:
        """執行一輪並攔截所有例外（含 BaseException）；連續失敗只記一次，成功後重置。"""
        try:
            self._run_round(stop)
            self._round_failing = False
        except BaseException as exc:
            if self._round_failing:
                return
            self._round_failing = True
            try:
                self._logger.error("evaluation failed: %s", describe_exception(exc))
            except BaseException:
                pass  # 最後防線：log 失敗也不能讓執行緒結束

    # ------------------------------------------------------------ 評估

    def evaluate_once(self) -> None:
        self._run_round(None)

    def _run_round(self, stop: Optional[threading.Event]) -> None:
        self._ensure_started()
        logs = LogBuffer()
        try:
            with self._eval_lock:
                if stop is not None and stop.is_set():
                    return  # 等鎖期間已被 stop，不再跑這一輪
                self._evaluate(logs)
        finally:
            logs.emit(self._logger)

    def _resolve_callables(self, logs: LogBuffer):
        """在 _lock 之外呼叫使用者的 callable；失敗時 enabled 視為 True、dependency 視為 None。"""
        enabled: Dict[str, bool] = {}
        deps: Dict[str, Dict[str, Optional[bool]]] = {}
        for node_id in self._nodes:
            flag = self._enabled[node_id]
            enabled[node_id] = (
                bool(self._guard.call((node_id, "enabled"), lambda f=flag: bool(f()), True, logs))
                if callable(flag) else flag
            )
            deps[node_id] = {
                name: self._guard.call((node_id, f"dependency {name}"), fn, None, logs)
                for name, fn in self._dep_fns[node_id].items()
            }
        return enabled, deps

    def _evaluate(self, logs: LogBuffer) -> None:
        with self._lock:
            ready = self._ready_mono
        # 就緒之前（第 3.1 節）不呼叫 enabled、dependencies
        enabled, deps = self._resolve_callables(logs) if ready is not None else ({}, {})
        # callable 結束後才取快照與時間，避免阻塞造成誤判
        ext_snaps = self._externals.snapshots()
        snaps = {node_id: rec.snapshot() for node_id, rec in self._recorders.items()}
        now = self._clock()
        # 先評估外部節點（規格 8.2）：不受 wait_for_ready 影響，寬限期從 start() 起算
        ext = self._externals.evaluate(ext_snaps, now=now, started_at=self._started_mono)
        if ready is None:  # 只判定 fatal，不套用規則 5a
            results = {node_id: pre_ready_result(snaps[node_id]) for node_id in self._nodes}
        else:
            # wait_for_ready=False 時 ready 就是 start()，且不取較晚時間，與 1.4 完全相同
            rule_snaps = (
                {node_id: clamp_to_ready(snap, ready) for node_id, snap in snaps.items()}
                if self._wait_for_ready else snaps
            )
            results = apply_rules(self._nodes, self._order, self._final_lanes, rule_snaps,
                                  enabled, deps, now=now, started_at=ready,
                                  external_states=ext.states() if ext is not None else {})
        self._publish(results, snaps, ext, logs)

    def _publish(self, results: Dict[str, Tuple[str, Optional[str], Optional[str]]],
                 snaps: Dict[str, Any], ext: Optional[ExternalRound], logs: LogBuffer) -> None:
        """整輪算完才更新追蹤器，並以短暫持鎖換掉快取。"""
        at = self._now_wall().isoformat(timespec="milliseconds")
        cache = build_published(
            tuple(self._nodes), results, snaps, self._tracker, at, self._clock(), logs,
            external_results=ext.results if ext is not None else None,
            external_metrics=ext.metrics if ext is not None else None,
        )
        with self._lock:
            self._cache = cache

    # ------------------------------------------------------------ 讀取

    def topology(self) -> dict:
        with self._lock:
            if not self._started:
                raise RuntimeError("HealthMonitor 尚未開始")
            topo = self._topology
        return copy.deepcopy(topo)

    def status(self) -> dict:
        with self._lock:
            if not self._started:
                raise RuntimeError("HealthMonitor 尚未開始")
            cache = self._cache
            version = self._topology["topology_version"]
            started_at, started_mono = self._started_at, self._started_mono
            ready_at = self._ready_at
            has_externals = len(self._externals) > 0
        base = cache.published_mono if cache is not None else started_mono
        age = round(max(0.0, self._clock() - base), 3)
        doc = {
            "schema_version": SCHEMA_VERSION,
            "service": self._service,
            "instance": self._instance,
            "topology_version": version,
            "started_at": started_at,
            "ready_at": ready_at,
            "evaluated_at": cache.evaluated_at if cache is not None else None,
            "evaluation_age_s": age,
            "nodes": copy.deepcopy(cache.nodes) if cache is not None else {},
        }
        if has_externals:  # 沒有外部節點的服務不輸出（規格 8.4）
            doc["externals"] = copy.deepcopy(cache.externals) if cache is not None else {}
        doc["recent_transitions"] = copy.deepcopy(cache.transitions) if cache is not None else []
        return doc
