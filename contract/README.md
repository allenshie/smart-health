# smart_health 通用契約（schema_version: 1）

完整定義見 `docs/SPEC.md` 第 4 節。函式庫和後端都必須用這裡的 schema 與 fixtures 做測試。

## 內容

| 檔案 | 說明 |
|---|---|
| `topology.schema.json` | `GET /topology` 的 JSON Schema（draft 2020-12） |
| `status.schema.json` | `GET /status` 的 JSON Schema（draft 2020-12） |
| `fixtures/topology_edge.json` | `edge` 架構，6 個節點（SPEC 8.1） |
| `fixtures/status_edge_camera_down.json` | `edge` 在 `camera_down` 情境的狀態（SPEC 8.2） |
| `fixtures/status_before_first_evaluation.json` | 第一輪評估完成前的狀態 |
| `fixtures/topology_api.json` | `api` 架構：非 Edge 命名、2 個依賴、多上游、巢狀 lane（SPEC 8.3） |
| `fixtures/topology_relay.json` | `relay` 架構：2 個外部節點（`event-api`、`mqtt`）、節點宣告 `externals`（SPEC 1.9） |
| `fixtures/status_relay_mqtt_down.json` | `relay` 在 `mqtt_down` 情境的狀態：`mqtt` 斷線、`publish` 因外部而 `waiting`（SPEC 1.9） |
| `tests/test_contract.py` | 契約測試 |

## 規則摘要

- 所有物件接受未知欄位，解析端應忽略。
- `schema_version` 目前固定為 `1`。
- `service`、lane、node、dependency 的 id：`^[a-z][a-z0-9_-]*$`；`instance` 只要求非空字串。
- `reason`：`^[a-z][a-z0-9_]*$`；`message` 最長 200 字元，可為 `null`。
- 時間字串為含時區的 ISO 8601。
- `evaluated_at` 為 `null` 時，`nodes` 必須為 `{}`、`recent_transitions` 必須為 `[]`。
- `recent_transitions` 最多 50 筆，`from` 可為 `null`。
- 外部節點（SPEC 1.9 新增，皆為非必要欄位）：`/topology` 頂層 `externals`（`{id, label, kind}`，`kind` 同 id 格式）與 `nodes[].externals`（id 陣列）；`/status` 頂層 `externals`（與 `nodes` 同結構的 map）。沒有外部節點的服務不輸出這些欄位，舊 fixtures 原樣有效。
- 外部節點的 `id` 不可和 `nodes` 的 `id` 相同。JSON Schema 無法表達這條規則，解析端必須自行檢查並拒絕。
- `recent_transitions[].scope`（非必要）：`node` 或 `external`；沒有 `scope` 視為 `node`。內部與外部的變化共用同一個清單（最多 50 筆）。
- `evaluated_at` 為 `null` 時，`externals`（若有）必須為 `{}`。
- `/status` 的 `ready_at`（SPEC 1.5 新增，非必要欄位）：時間字串或 `null`，`null` 代表還沒就緒；`wait_for_ready=False` 時等於 `started_at`。沒有這個欄位的 1.4 輸出仍然有效，`schema_version` 維持 `1`。

## topology_version 算法

文件中**有的**欄位，即 `lanes`、`nodes`，加上存在時的 `externals`，其正規化 JSON 取 UTF-8 SHA-256，取前 16 個十六進位字元。沒有外部節點的文件不含 `externals`，版本值和 SPEC 1.8 以前相同：

```python
import hashlib, json

def topology_version(doc):
    keys = {"lanes", "nodes"} | ({"externals"} if "externals" in doc else set())
    text = json.dumps({k: doc[k] for k in keys},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
```

fixtures 內的版本值是依此算出的真實值，並由測試驗證。

## 執行測試

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r contract/requirements-dev.txt
.venv/bin/python -m pytest contract/tests -v --import-mode=importlib -W error
```
