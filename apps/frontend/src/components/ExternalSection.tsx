import type { NodeView, TopologyExternal } from "../api/types";
import { nodeStatus } from "../lib/status";
import { ExternalCard } from "./ExternalCard";

export interface ExternalSectionProps {
  externals: TopologyExternal[];
  statuses: Record<string, NodeView>;
  online: boolean;
  backendError?: boolean;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

/** 外部區：外部節點卡片的格線；不流動。呼叫端確認 externals 非空才渲染。 */
export function ExternalSection({ externals, statuses, online, backendError, selectedId, onSelect }: ExternalSectionProps) {
  return (
    <div className="external-section" role="group" aria-label="外部節點">
      <ul className="external-cards">
        {externals.map((e) => (
          <li key={e.id}>
            <ExternalCard
              external={e}
              node={nodeStatus(statuses, e.id)}
              online={online}
              backendError={backendError}
              selected={selectedId === e.id}
              onSelect={onSelect}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}
