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

/** 外部節點卡片：燈號、狀態文字、名稱與種類，有 reason 與 last_status 時一併顯示（後端請求失敗時兩者都不顯示）。所有文字以純文字呈現。 */
export function ExternalCard({ external, node, online, backendError = false, selected, onSelect }: ExternalCardProps) {
  const trusted = online && !backendError;
  const color = lampColor(node, trusted);
  // 後端請求失敗時 node 可能是舊資料，reason 與 last_status 都不顯示；只是目標不在線時 reason 是後端給的連線代碼，照常顯示。
  const reason = backendError ? null : (node?.reason ?? null);
  const lastStatus =
    !backendError &&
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
