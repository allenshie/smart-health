import type { NodeView, TopologyExternal } from "../api/types";
import { formatMetric } from "../lib/format";
import { lampColor, stateText } from "../lib/status";

export interface ExternalCardProps {
  external: TopologyExternal;
  /** 沒有該外部節點的狀態時為 undefined。 */
  node: NodeView | undefined;
  /** 目標不是 online 時一律顯示灰色。 */
  online: boolean;
  /** 後端請求失敗：顏色與文字都不可信，狀態文字顯示「未知」。 */
  backendError?: boolean;
  selected: boolean;
  onSelect: (id: string) => void;
}

/** 外部節點卡片：燈號、狀態文字、名稱與種類，有 reason 與 last_status 時一併顯示。所有文字以純文字呈現。 */
export function ExternalCard({ external, node, online, backendError = false, selected, onSelect }: ExternalCardProps) {
  const trusted = online && !backendError;
  const color = lampColor(node, trusted);
  const reason = node?.reason ?? null;
  const lastStatus =
    node !== undefined && Object.prototype.hasOwnProperty.call(node.metrics, "last_status")
      ? node.metrics.last_status
      : undefined;
  return (
    <button
      type="button"
      className={`external-card lamp-${color}`}
      data-color={color}
      data-external-id={external.id}
      aria-pressed={selected}
      onClick={() => onSelect(external.id)}
    >
      <span className="external-head">
        <span className="lamp-dot" aria-hidden="true" />
        <span className="external-state">{trusted ? stateText(node) : stateText(undefined)}</span>
      </span>
      <span className="external-label" title={external.label}>
        {external.label}
      </span>
      <span className="external-kind">{external.kind}</span>
      {reason !== null && <span className="external-reason">{reason}</span>}
      {lastStatus !== undefined && (
        <span className="external-last-status">{`last_status = ${formatMetric(lastStatus)}`}</span>
      )}
    </button>
  );
}
