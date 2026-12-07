// 與後端 models.py / contract.py 對齊；後端已驗證，前端不做執行期驗證。

export type Connection =
  | "unknown"
  | "online"
  | "offline"
  | "stale"
  | "incompatible"
  | "invalid_response";

export type Color = "green" | "yellow" | "red" | "gray";

export interface ConfigResponse {
  poll_interval_s: number;
}

export interface TargetSummary {
  id: string;
  name: string;
  connection: Connection;
  summary_color: Color;
  /** 只看內部節點的顏色。 */
  internal_color: Color;
  /** 只看外部節點的顏色；架構沒有外部節點時為 null。 */
  external_color: Color | null;
  last_success_at: string | null;
}

export interface Lane {
  id: string;
  label: string;
  parent: string | null;
  sequential: boolean;
  nodes: string[];
}

export interface TopologyNode {
  id: string;
  label: string;
  upstream: string[];
  dependencies: string[];
  /** 這個節點依賴的外部節點 id；沒有時為 []。 */
  externals: string[];
}

export interface TopologyExternal {
  id: string;
  label: string;
  kind: string;
}

export interface TopologyView {
  service: string;
  instance: string;
  topology_version: string;
  lanes: Lane[];
  /** 外部節點；沒有時為 []。 */
  externals: TopologyExternal[];
  nodes: TopologyNode[];
}

export type MetricValue = number | string | boolean | null;

export interface NodeView {
  state: string | null;
  reason: string | null;
  message: string | null;
  since: string | null;
  metrics: Record<string, MetricValue>;
  color: Color;
}

export interface TargetDetail extends TargetSummary {
  topology: TopologyView | null;
  nodes: Record<string, NodeView>;
  /** 外部節點的狀態；舊服務為 {}。 */
  externals: Record<string, NodeView>;
}

export interface Transition {
  node: string;
  scope: "node" | "external";
  from: string | null;
  to: string;
  reason: string | null;
  at: string;
}
