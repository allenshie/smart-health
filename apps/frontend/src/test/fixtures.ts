// 測試用資料：直接讀 contract/fixtures 的 /topology 原文，再組出後端回應的形狀。
import apiJson from "../../../../contract/fixtures/topology_api.json";
import relayJson from "../../../../contract/fixtures/topology_relay.json";
import edgeJson from "../../../../contract/fixtures/topology_edge.json";
import type {
  NodeView,
  TargetDetail,
  TargetSummary,
  TopologyView,
} from "../api/types";

// /topology 原文多了 schema_version，後端的 TopologyView 沒有這個欄位；舊服務沒有 externals，補預設值。
type RawTopology = Omit<TopologyView, "externals" | "nodes"> & {
  externals?: TopologyView["externals"];
  nodes: Array<Omit<TopologyView["nodes"][number], "externals"> & { externals?: string[] }>;
};

function toTopology(raw: RawTopology): TopologyView {
  return {
    service: raw.service,
    instance: raw.instance,
    topology_version: raw.topology_version,
    lanes: raw.lanes,
    externals: raw.externals ?? [],
    nodes: raw.nodes.map((n) => ({ ...n, externals: n.externals ?? [] })),
  };
}

export const edgeTopology: TopologyView = toTopology(edgeJson);
export const apiTopology: TopologyView = toTopology(apiJson);
export const relayTopology: TopologyView = toTopology(relayJson);

export function nodeView(overrides: Partial<NodeView> = {}): NodeView {
  return {
    state: "ok",
    reason: null,
    message: null,
    since: null,
    metrics: {},
    color: "green",
    ...overrides,
  };
}

/** 依 topology 產生每個節點都是 ok 的目標詳細資料。 */
export function targetDetail(overrides: Partial<TargetDetail> = {}): TargetDetail {
  const topology = overrides.topology === undefined ? edgeTopology : overrides.topology;
  const nodes =
    overrides.nodes ??
    Object.fromEntries((topology?.nodes ?? []).map((n) => [n.id, nodeView()]));
  const externals =
    overrides.externals ??
    Object.fromEntries((topology?.externals ?? []).map((e) => [e.id, nodeView()]));
  return {
    id: "mock-edge-a",
    name: "Mock Edge A",
    connection: "online",
    summary_color: "green",
    last_success_at: "2026-11-06T02:32:15Z",
    internal_color: "green",
    external_color: null,
    ...overrides,
    topology,
    nodes,
    externals,
  };
}

export function summaryOf(detail: TargetDetail): TargetSummary {
  return {
    id: detail.id,
    name: detail.name,
    connection: detail.connection,
    summary_color: detail.summary_color,
    internal_color: detail.internal_color,
    external_color: detail.external_color,
    last_success_at: detail.last_success_at,
  };
}
