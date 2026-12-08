# 變更紀錄

依元件分開列出各版本對使用者與整合者有意義的改變，新版在上。函式庫與 Health App 的版本各自獨立。括號內是 [docs/SPEC.md](docs/SPEC.md) 的章節。Health App 自 0.3.0 起以 `app-vX.Y.Z` tag 發布；函式庫 0.2.0 之後的版本以 `record-vX.Y.Z` tag 發布（`docs/DEVELOPMENT.md` 2.1）。更早的版本沒有 git tag，日期是該版本內容定案的日期。

## 函式庫 `smart-health-record`

### 0.2.0（2026-12-07）

只新增 API，和 0.1.1 相容。**沒有外部節點的服務，`/topology`、`/status` 的輸出和 0.1.1 逐字相同**，`topology_version` 也不變。

**新增**

- **外部節點**（§2.3、§3.2、§5.1）：記錄跨出本程式邊界的依賴（HTTP API、MQTT broker 等）本服務能不能使用，對方不需要導入 smart_health。
  - `HealthMonitor.add_external()` 回傳 `ExternalRecorder`；`HealthMonitor.external(id)` 依 id 取得同一個物件。`__init__` 公開的名稱多了 `ExternalRecorder`。
  - 兩種模式：請求型（`record_success()`、`record_failure()`）與連線型（`set_connected()`）。
  - 請求型連續失敗 ≥ `failure_threshold` 為 `unavailable`；連線型斷線或從未連上為 `unavailable`；`error_window_s` 內有失敗為 `degraded`。
  - 不判斷 stuck、stale、上游、lane；不受 `wait_for_ready` 影響，寬限期從 `start()` 起算。
  - 自動產生 metrics：請求型 `consecutive_failures`、`last_success_age_s`，連線型 `reconnects`、`disconnected_for_s`。
  - id 和內部節點共用命名空間，重複時拋 `ValueError`；同一個節點的 `externals` 內有重複的 id 也拋 `ValueError`。
- **閒置探測**（§3.3）：請求型設定 `probe_idle_s` 後，整合端依 `next_probe_in_s()` 在閒置時探測，以 `record_probe_success()`、`record_failure()` 記錄結果。
  - 計時用最後一筆結果（實際請求或探測、成功或失敗），轉紅之後照樣探測。
  - 探測成功只在這串連續失敗全部屬於 `probe_recovers`（預設 `api_unreachable`）時恢復；含 `api_rejected` 等其他 reason 時，要等實際請求成功。
  - 函式庫不做 I/O、不開執行緒，探測由整合端執行。
- **內部節點受外部影響**（§3 規則 5a）：`add_node(externals=[...])` 宣告用到的外部節點。其中任一個為 `unavailable` 時，節點為 `waiting`，reason 為 `external_unavailable`，message 例如 `外部 mqtt 無法使用`。規則排在 dependency 之後、lane 之前，所以被擋住的節點不會另外因 stale 轉紅。
- **通用契約**（§4、`contract/`）：`schema_version` 維持 1，新增非必要欄位：`/topology` 的 `externals`、`nodes[].externals`，`/status` 的 `externals`、`recent_transitions[].scope`。只在服務有外部節點時輸出；`topology_version` 納入存在時的 `externals`。新增 fixtures `topology_relay.json`、`status_relay_mqtt_down.json`，舊 fixtures 原樣有效。
- 外部節點的狀態改變寫 log `external <id>: <from> -> <to> (reason=...)`；`bench_recorder.py` 多量測 `ExternalRecorder.record_success`（§5.3）。

**相容性**

- 要在畫面上看到外部節點，需要 Health App 0.4.0。Health App 0.3.0 讀到有外部節點的服務時忽略新欄位，看不到外部節點，但不會出錯（§4.1）。
- 已知限制：被外部節點擋住、有設定 `stale_after_s` 的節點，在外部節點恢復後、下一次成功之前，可能短暫顯示 stale（§3、[docs/INTEGRATION.md](docs/INTEGRATION.md) 5.6）。

### 0.1.1（2026-11-11）

只新增 API，和 0.1.0 相容。

**新增**

- `HealthMonitor.recorder(node_id)`：依節點 id 取得 `add_node()` 回傳的同一個 `NodeRecorder`（§5.1、§5.2）。整合框架只知道節點 id 時，不必自行保存回傳值，也不必依賴私有屬性。
  - 節點不存在時拋 `KeyError`。
  - 傳入的不是字串時（包括無法雜湊的值）同樣拋 `KeyError`，不是 `TypeError`。

**變更**

- 採用 MIT 授權：套件附上 `LICENSE`，metadata 以 PEP 639 的寫法標示 `license` 與 `license-files`，並加上 `authors` 與 classifiers（§5）。
- sdist 不再包含測試與 benchmark，只放建置需要的檔案（§5）。

### 0.1.0（2026-11-10）

第一個發布到 PyPI 的版本。只使用 Python 標準函式庫，支援 Python 3.10 以上。

- **記錄事實**（§5.1、§5.2）：
  - `NodeRecorder` 提供 `record_start()`、`record_success()`、`record_error()`、`set_fatal()`、`clear_fatal()`、`set_metric()`、`track()`。
  - 這些方法不會讓例外跑進業務執行緒。
- **跳過**：`record_skip()` 用於沒有新資料等情況。它只清除進行中的狀態、不算成功，所以節點不會被誤判成卡住（§5.2）。
- **評估狀態**（§2.2、§3）：
  - 獨立的評估執行緒推導每個節點的狀態（`ok`、`degraded`、`unavailable`、`waiting`、`disabled`）與顏色。
  - 判斷依據包括：啟動寬限、太久沒有成功（`stale_after_s`）、進行中太久（`stuck_after_s`）、錯誤時間窗、依賴檢查、上游、sequential lane 的阻塞、致命故障、停用。
- **等待就緒**（§3.1）：`wait_for_ready=True` 時：
  - 呼叫 `mark_ready()` 之前只判定致命故障；
  - 時間相關的判斷從就緒時刻起算。
  - `wait_for_ready=False`（預設）時不受影響。
- **接口**（§4）：`StatusServer` 提供 `GET /topology` 與 `GET /status`（通用契約 `schema_version: 1`）。
  - `/status` 包含最近的狀態變化，以及非必要欄位 `ready_at`。
  - 第一輪評估前與 `start()` 之前的回應都有固定的內容。
- **遮蔽敏感資訊**（§4.4）：
  - 記錄時遮蔽 `message` 中的敏感內容，例如 `Authorization` 標頭保留 scheme、只遮蔽憑證；關鍵字中的 `-` 和 `_` 視為相同。
  - `mask_text()` 也可以單獨使用。已知限制見 [docs/INTEGRATION.md](docs/INTEGRATION.md)。
- **通用契約**（`contract/`）：兩個接口的 JSON Schema 與 fixtures。不使用函式庫的服務只要符合契約，也能被監控。

## Health App

後端的版本一直是 0.1.0，以下依前端的版本列出。

### 前端 0.4.1（2026-12-08）

前端程式碼不變；後端改為對前端靜態檔回 `Cache-Control`，升版後一般重新整理即可載入新版畫面。

**變更**

- **後端：** 前端靜態檔加上 `Cache-Control`（§6.2）。`assets/` 之下（檔名帶 hash）為 `public, max-age=31536000, immutable`；`index.html` 等其他檔案為 `no-cache`，每次向伺服器確認，沒變時回 304。304 與 200 的標頭相同；API、`/healthz` 與靜態檔 404 不受影響。
- **文件：** 說明升版後的重新整理（[docs/DEPLOY.md](docs/DEPLOY.md) 2.1、README 快速開始）：從 0.4.0 或更早升到 0.4.1 時，開過畫面的瀏覽器要強制重新整理（`Ctrl+Shift+R`）一次，因為瀏覽器手上的 `index.html` 是舊版送的；0.4.1 起一般重新整理或新開分頁即可。已知限制：開著、從沒重新整理的分頁仍是舊版前端。

### 前端 0.4.0（2026-12-07）

顯示外部節點（需要服務使用函式庫 0.2.0，或自行輸出契約的外部節點欄位），並改用 compose 範本部署。沒有外部節點的服務，畫面與 API 既有欄位的值都和 0.3.0 相同。

**新增：外部節點**

- **後端**（§6）：
  - 解析 `/topology`、`/status` 的外部節點欄位；沒有這些欄位的服務照舊解析。
  - `GET /api/targets` 每個目標多了 `internal_color`（只看內部節點）與 `external_color`（只看外部節點，沒有外部節點時為 `null`）。`summary_color` 改成看內部與外部節點，算法不變。
  - `GET /api/targets/{id}` 多了 `topology.externals`、`topology.nodes[].externals` 與 `externals`（外部節點的狀態，規則和 `nodes` 相同：不是 `online` 一律灰、缺少狀態為 `status_missing`）。
  - 狀態變化多了 `scope`（`node` 或 `external`），去重改用 `(scope, node, at, to)`。
- **服務畫面**（§7.1）：架構有外部節點時分成「內部」「外部」兩區。外部區是卡片格線，顯示燈號、狀態、名稱、`kind`、`reason` 與 `last_status`；點擊後在詳細面板顯示，多一列「種類」。內部節點被外部節點擋住時，「說明」指出是哪個外部節點。
- **服務總覽**（§7.1）：有外部節點的服務，卡片多一列「內部」「外部」兩個 10px 小燈，各有 `title` 與 `aria-label`（例如「外部：異常」）。統計列仍依 `summary_color` 計數。

**變更**

- **總覽卡片的最小高度**由 132px 改為 156px，容納小燈這一列；有沒有小燈的卡片都同高（§7.1）。
- **正式部署改用 compose 範本**（§9、§10、[docs/DEPLOY.md](docs/DEPLOY.md)）：追蹤 `deploy/docker-compose.example.yml`，直接拉 Docker Hub 的映像檔（`allen70429/smart-health-app:0.4.0`），部署主機不再建置。刪除 `deploy/docker-compose.yml`、`deploy/docker-compose.host.yml`；host 網路的寫法改成 example 中的註解。
- **發布：** 發布 `app-vX.Y.Z` 時，example 的 `image` 必須是同一版本；CI 在 tag 執行時檢查，不一致時不推送（[docs/DEPLOY.md](docs/DEPLOY.md) 第 5 節）。
- **文件：** 本機測試、函式庫打包、CI、開發環境與 e2e 的說明從 README 移到 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。
- **compose 範本加上 `name: smart-health`**（[docs/DEPLOY.md](docs/DEPLOY.md) 2.4）：專案名稱固定，容器是 `smart-health-health-app-1`，不再隨目錄變成 `deploy`。開頭註解補上：用 `sudo` 執行時，shell 的變數不會傳給 compose。
- **部署文件補充**（[docs/DEPLOY.md](docs/DEPLOY.md)）：
  - 修改 `targets.yaml` 後以 `restart health-app` 套用，包括設定錯誤時的現象，以及 `sed -i` 換掉檔案時也適用（1.1）。
  - 用 SSH 通道從外部查看畫面，以及 `ExitOnForwardFailure` 的用途（3.1）。
  - `sudo` 不會帶入 `SMART_HEALTH_PORT`、`UVICORN_PORT`，建議直接修改複製出來的 compose 檔（2.1、2.2）。
  - `linux/arm64` 已在 NVIDIA Jetson Orin 實機驗證（JetPack R36.4.3、host 網路、`0.3.0`）（4.1）。
  - README 的快速開始加上前兩項的說明與連結。

**開發與測試**（§8.4、[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)）

- 模擬服務新增 `relay` profile（`--profile relay`，另有 `--probe-idle-s`、`--failure-threshold`）：事件經 HTTP API（`event-api`，請求型、閒置探測）與 MQTT（`mqtt`，連線型）送出，涵蓋 9 個情境。dev compose 新增 `mock-relay`，`targets.dev.yaml` 新增對應目標。
- e2e 新增 `externals.spec.ts` 與截圖 `relay.png`。dev compose 用其他專案名稱啟動時，以 `SMART_HEALTH_E2E_NETWORK`、`SMART_HEALTH_E2E_PROJECT` 指定網路與專案名稱。

**遷移**

- 已經從 example 複製出 `deploy/docker-compose.yml` 的主機：把其中的 `image` 改成 `allen70429/smart-health-app:0.4.0`，再 `docker compose -f deploy/docker-compose.yml up -d`。設定檔不需要修改。
- 從 example 複製出自己的 compose 檔，之後不需要 `--build`。原本執行中的 Health App 專案名稱是 `deploy`，要先停掉（見下一點）：

  ```bash
  docker compose -p deploy down
  cp deploy/docker-compose.example.yml deploy/docker-compose.yml
  docker compose -f deploy/docker-compose.yml up -d
  ```

- **專案名稱：** 沒有 `name:` 的 compose 檔（較早的範本，以及已刪除的 `docker-compose.yml`、`docker-compose.host.yml`）專案名稱是 `deploy`，容器是 `deploy-health-app-1`。
  - 已部署、不重新複製範本的主機維持原樣即可，不需要動作。
  - 重新從新範本複製時，先用舊檔 `docker compose -f deploy/docker-compose.yml down`，或 `docker compose -p deploy down`，再複製並 `up -d`。沒有先停掉時，舊容器仍在執行，host 網路下兩者會搶同一個 port。
  - 用 `docker ps --format '{{.Names}}'` 確認只剩 `smart-health-health-app-1`。

- 原本用 `docker-compose.host.yml` 的主機：同樣複製 example，依其中的註解改成 host 網路，再以 `UVICORN_PORT=8000 docker compose -f deploy/docker-compose.yml up -d` 啟動。
- `deploy/docker-compose.yml` 不再進版控（已列在 `.gitignore`）。本機改過舊的 `deploy/docker-compose.yml` 時，`git pull` 前先備份。
- 原本以 `smart-health-app:local` 從原始碼建置的流程，見 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) 第 6 節。

### 前端 0.3.0（2026-11-13）

**新增**

- **映像檔發布到 Docker Hub**（§10、[docs/DEPLOY.md](docs/DEPLOY.md)）：CI 的測試全部通過後才推送。每個 tag 都同時含 `linux/amd64` 與 `linux/arm64`；`linux/arm64` 由 CI 建置並以 QEMU smoke test，實機（例如 Orin）尚未驗證。
  - push 到 `main`：`sha-<commit 前 7 碼>`。
  - push `app-vX.Y.Z` tag：`X.Y.Z`，必須等於前端 `package.json` 的版本，和同一個 commit 的 `sha-` tag 指向同一個 digest。
  - 不推送 `latest`；已存在的 tag 不覆寫。

**變更**（只改外觀，判斷規則與狀態文字不變；§7.1「視覺」）

- **發光燈號：** 節點燈號、總覽卡片、服務畫面頂端的總體燈號、統計列都改成發光的號誌風格：綠、黃、紅亮燈有高光與光暈，灰色是沒亮的燈。
- **總覽卡片：** 依總體狀態使用淡色底與邊框，文字對比維持 4.5:1 以上。
- **回到總覽：** 改成 44px 的圓形圖示連結，放在服務名稱左側，`aria-label` 與 `title` 是「回到總覽」。
- **主迴圈的光點流動：** `sequential` 且有 2 個以上節點的 lane 全綠時，光點沿箭頭流動、經過的節點短暫變亮。
  - 速度固定，不代表實際的處理量。
  - 系統設定減少動態效果，或視窗寬度 640px 以下時不流動。
  - lane 元素有 `data-flowing` 屬性。

**部署注意**

- `deploy/Dockerfile` 的前端階段改在建置主機的原生平台執行。沒有 buildx 時的 `docker build`（legacy builder）會用 `linux/amd64`，所以 arm64 主機請拉 Docker Hub 的映像檔，或用 buildx 建置。
- 前端使用 inline `<style>` 與 `style` 屬性。反向代理若加上 CSP，`style-src` 需要允許 inline（[docs/DEPLOY.md](docs/DEPLOY.md)）。

### 前端 0.2.0（2026-11-12）

**新增**

- **兩層畫面：** 「服務總覽」與「服務畫面」以網址的 hash 區分（`#/`、`#/?page=N`、`#/targets/<id>`），上一頁、下一頁、重新整理和書籤都能用（§7.1）。
- **服務總覽：**
  - 統計列依全部目標的總體狀態計數；
  - 每個目標一張卡片，卡片本身是連結；
  - 每頁 24 個，超過時分頁；
  - 只輪詢 `/api/targets`。
- **服務畫面：**
  - 「回到總覽」回到最後看過的總覽頁；
  - 找不到服務時顯示訊息並繼續輪詢，目標加回設定後自動恢復；
  - 只輪詢 `/api/targets/{id}`。
- **每秒次數：** 節點的 `rate_per_s` 指標顯示在燈號下方，一律小數 2 位，單位 `/s`。服務不是 `online` 或後端請求失敗時不顯示。

**變更**

- 指標值統一格式：整數照原樣顯示，非整數顯示小數 2 位（不顯示 `-0.00`），`null` 顯示「—」（§7.1「數值格式」）。
- 移除目標下拉選單，以及「預設顯示第一個目標」和「目標消失時改選第一個」的行為。

### 前端 0.1.0、後端 0.1.0（2026-11-11）

第一個版本。

**後端**（§6）

- **設定：**
  - 監控目標寫在 `targets.yaml`，路徑由 `SMART_HEALTH_CONFIG` 指定；
  - 包含拉取間隔、逾時、評估過舊的門檻、狀態變化的保留筆數與回應大小上限；
  - 設定無效時啟動失敗，並指出是哪個欄位。
- **拉取：**
  - 每個目標各自拉取，慢或掛掉的目標不影響其他目標；
  - `topology_version` 或 `started_at` 改變時重新取架構；
  - 不跟隨重新導向（§6.1）。
- **連線狀態：** `unknown`、`online`、`offline`、`stale`、`incompatible`、`invalid_response`。不是 `online` 時，所有節點一律回傳灰色，不保留舊狀態（§6.1）。
- **回應大小上限：** 回應本文超過 `max_response_bytes`（預設 1 MiB）時停止讀取，判為 `invalid_response`（§6.1）。
- **API：** `/api/config`、`/api/targets`、`/api/targets/{id}`、`/api/targets/{id}/transitions`、`/healthz`。回應不包含 `base_url` 和原始錯誤字串（§6.2）。

**前端**（§7）

- 由 `/topology` 動態產生架構圖，支援任意數量的 lane 與巢狀 lane，不寫死節點名稱。
- 燈號加上狀態文字。點擊節點顯示狀態、原因、說明、開始時間與指標。
- 服務不是 `online` 時，顯示橫幅與最後成功的時間；後端連線失敗時顯示錯誤並自動重試。
- 寬度 360px 時頁面不水平捲動。

**部署與開發**（§8、§10、[docs/DEPLOY.md](docs/DEPLOY.md)）

- **映像檔：** `linux/amd64` 已驗證，`linux/arm64` 尚未驗證。
- **compose 檔：** `docker-compose.yml`，以及給無法使用 bridge 網路的主機用的 `docker-compose.host.yml`。
- **開發用的 compose（`docker-compose.dev.yml`）：** Health App 加上模擬服務：
  - 使用函式庫的 `mock_service`，有 `edge` 與 `api` 兩種架構；情境以角色命名，例如 `messaging_down`、`stream_sink_down`，另有 `loading`、`loading_fatal`。
  - `raw_mock`：7 種不符合契約的模式。
