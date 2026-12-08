# 開發說明

本文說明本機測試、函式庫打包、CI、開發環境、端對端測試（e2e），以及從原始碼建置正式映像檔。正式部署見 `docs/DEPLOY.md`，規格見 `docs/SPEC.md`。

## 1. 本機測試

下列指令都從 repo 根目錄執行。需要 [uv](https://docs.astral.sh/uv/)、Node.js 22 與 Docker。

### 1.1 Python

```bash
# 主要環境（Python 3.11）：契約、函式庫、後端、examples 與 lint
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r apps/backend/requirements.lock \
  pytest==9.2.0 anyio==4.16.0 jsonschema==4.26.0 ruff==0.8.4
uv pip install --python .venv/bin/python --no-deps -e apps/backend -e packages/health_record

.venv/bin/ruff check packages contract examples apps
.venv/bin/python -m pytest contract/tests -v --import-mode=importlib -W error
.venv/bin/python -m pytest packages/health_record/tests -v --import-mode=importlib -W error
.venv/bin/python -m pytest apps/backend/tests -q --import-mode=importlib -W error
.venv/bin/python -m pytest examples/tests -q --import-mode=importlib -W error   # 約 1 分鐘

# 函式庫相容性（Python 3.10）
uv venv --python 3.10 .venv-3.10
uv pip install --python .venv-3.10/bin/python -r contract/requirements-dev.txt -e packages/health_record
.venv-3.10/bin/python -m pytest contract/tests packages/health_record/tests -q --import-mode=importlib -W error

# 效能（不進 CI 判定）：record_success 單次平均必須低於 20 微秒
.venv/bin/python packages/health_record/benchmarks/bench_recorder.py
```

### 1.2 前端

```bash
cd apps/frontend
npm ci
npm run lint && npm run typecheck && npm test && npm run build
```

前端測試會讀取 `contract/fixtures`，所以必須在完整的 repo 內執行。

## 2. 函式庫打包

```bash
uv venv --python 3.11 .venv-build
uv pip install --python .venv-build/bin/python build==1.2.2 twine==6.1.0
.venv-build/bin/python -m build packages/health_record
.venv-build/bin/twine check --strict packages/health_record/dist/*
```

`ci.yml` 不做打包檢查；發布時 `publish-record.yml` 會建置、檢查並跑 wheel smoke test（2.1）。修改打包設定後，可以在本機跑同一個 smoke test，用只有 wheel 的 Python 3.10 環境，在 repo 以外的目錄執行：

```bash
uv venv --python 3.10 /tmp/smoke-venv   # 任何 repo 以外的路徑都可以
uv pip install --python /tmp/smoke-venv/bin/python packages/health_record/dist/smart_health_record-X.Y.Z-py3-none-any.whl
cp packages/health_record/scripts/wheel_smoke.py /tmp/smoke-venv/
(cd /tmp/smoke-venv && bin/python -I wheel_smoke.py X.Y.Z)
rm -rf /tmp/smoke-venv packages/health_record/dist
```

兩個 `pyproject.toml` 的 build-system 鎖定 `hatchling==1.27.0`，因為較新版本產生的 Metadata 2.5 會被 `twine` 6.1.0 拒絕（`'2.5' is not a valid metadata version`）。升級 hatchling 時要一併確認 twine 是否支援新的 Metadata 版本。

### 2.1 發布函式庫

推 `record-vX.Y.Z` tag 才會發布；只改文件或程式的 commit 不會發布，也不用升版本。`publish-record.yml` 依序執行：

1. 檢查：tag 指向的 commit 必須已在 `main` 上；tag 的 `X.Y.Z` 必須等於 `packages/health_record/pyproject.toml` 的 `version`，而且 `CHANGELOG.md` 有 `### X.Y.Z（` 的段落；接著執行 ruff。
2. 測試：Python 3.10 與 3.11 的契約與函式庫測試。
3. 建置：wheel 與 sdist，`twine check --strict`，再用只安裝 wheel 的 Python 3.10 執行 `packages/health_record/scripts/wheel_smoke.py`。
4. 發布：上面全部通過才執行，用 PyPI Trusted Publishing 上傳第 3 步建出、檢查過的檔案（不重新建置），repo 不存 PyPI token。

發布步驟：

1. 改版本號：`packages/health_record/pyproject.toml` 的 `version`、`src/smart_health_record/__init__.py` 的 `__version__`，以及 `tests/test_version.py` 的預期值。
2. 更新 `CHANGELOG.md`：在函式庫段落加上 `### X.Y.Z（YYYY-MM-DD）`。
3. 合併到 `main`，確認 `ci` 通過。
4. 在同一個 commit 打 tag 並 push：

   ```bash
   git tag record-vX.Y.Z <commit>
   git push origin record-vX.Y.Z
   ```

5. 確認 GitHub Actions 的 `publish-record` 通過，`https://pypi.org/project/smart-health-record/X.Y.Z/` 可以開啟。

- tag 不在 `main` 上、格式不符、版本不一致或缺少 CHANGELOG 段落時，在第 1 步失敗、不發布。要修正時先刪除遠端的 tag（`git push origin :refs/tags/record-vX.Y.Z`），改好再重新打 tag。
- PyPI 不允許重新上傳同一個版本：已發布的版本再推 tag，會在發布步驟失敗。發布後發現問題只能發新版本；上傳中途失敗（例如 wheel 已上傳、sdist 沒有）時，同樣不能用原版本補傳，要升版重發。
- 要試跑 workflow 而不發布：在 GitHub 的 Actions → `publish-record` → Run workflow（`workflow_dispatch`），只執行第 1～3 步，版本取 `pyproject.toml` 的 `version`。
- 0.2.0 與更早的版本是手動上傳，沒有 `record-v` tag；不要補打，會觸發重新上傳而失敗。

第一次使用前的設定（只需做一次）：

| 位置 | 設定 |
|---|---|
| PyPI → `smart-health-record` → Manage → Publishing → Add a new publisher（GitHub） | Owner `allenshie`、Repository `smart-health`、Workflow `publish-record.yml`、Environment `pypi` |
| GitHub repo → Settings → Environments → New environment | 名稱 `pypi`；Deployment branches and tags 選 Selected branches and tags，只加 tag 規則 `record-v*`；建議加 Required reviewers（你自己），發布前要按核准 |

## 3. CI

`.github/workflows/` 有三個 workflow：`ci.yml` 是測試與 Health App 映像檔的入口，測試全部通過後才呼叫 `docker.yml`（reusable workflow）；`publish-record.yml` 只負責發布函式庫（2.1）。

| Workflow | 觸發 | Jobs（GitHub 上的名稱） |
|---|---|---|
| `ci.yml` | push 到 `main`、push `app-vX.Y.Z` tag、pull request、手動（`workflow_dispatch`）；只改 `**/*.md`、`docs/**` 時跳過（tag 不套用路徑過濾） | `ruff`、`record`（Python 3.10 與 3.11：契約與函式庫測試）、`backend`、`examples`、`frontend`（lint、typecheck、test、build），以及 `docker`（呼叫 `docker.yml`） |
| `docker.yml` | 只由 `ci.yml` 的 `docker` job 呼叫（`workflow_call`），`needs` 上面 5 個測試 job | `docker / image`：建置 `linux/amd64`、`linux/arm64`，兩個平台都 smoke test，通過後推到 Docker Hub |
| `publish-record.yml` | push `record-vX.Y.Z` tag、手動（`workflow_dispatch`，不發布） | `check`（版本、CHANGELOG、ruff）、`test`（Python 3.10 與 3.11：契約與函式庫測試）、`build`（建置、`twine check --strict`、wheel smoke test）、`publish`（只在 push tag 時執行，Trusted Publishing 上傳到 PyPI） |

- 任一測試 job 失敗時，`docker / image` 不執行，不會推送映像檔。push 版本 tag 時也會重跑全部測試。
- 測試 job 不使用 secrets；只有 `docker` job 明確傳入 `DOCKERHUB_TOKEN`（不用 `secrets: inherit`）。`publish-record.yml` 不使用任何 secret，只有 `publish` job 有 `id-token: write`。pytest 一律加 `--import-mode=importlib -W error`。
- concurrency 只設在 `ci.yml`：pull request 以 ref 分組並取消舊執行；push 與手動執行以 commit 分組、不取消，同一個 commit 的 `main` 與 tag 執行會排隊。
- `docker / image`：
  - pull request（包括 fork）只建置與 smoke test，不登入、不推送，也不使用 secrets；
  - push 到 `main` 與手動執行推送 `sha-<commit 前 7 碼>`；
  - push `app-vX.Y.Z` tag 時推送 `X.Y.Z`，版本必須等於 `apps/frontend/package.json` 的 `version`，`deploy/docker-compose.example.yml` 的 `image` 也必須是 `<DOCKERHUB_REPO>:X.Y.Z`；
  - 不推送 `latest`，已存在的 tag 不覆寫。
  - 需要的 GitHub 設定、tag 規則與發布步驟見 `docs/DEPLOY.md` 第 4、5 節。
- 所有 action 都以完整的 commit SHA 固定，後面註解版本。
- 下列檢查**不在 CI 執行**，修改相關部分或發布前在本機執行：
  - e2e（見第 5 節）：

    ```bash
    docker compose -f deploy/docker-compose.dev.yml up --build --wait
    e2e/run.sh
    docker compose -f deploy/docker-compose.dev.yml down
    ```

### 3.1 檢查 GitHub Actions workflow

修改 workflow 後用固定版本的 actionlint 檢查，輸出必須為空：

```bash
docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:1.7.7 -color
```

## 4. 開發環境（Health App + 所有模擬服務）

```bash
docker compose -f deploy/docker-compose.dev.yml up --build --wait
# 瀏覽 http://127.0.0.1:18000（服務總覽）
docker compose -f deploy/docker-compose.dev.yml down
```

- 畫面以網址的 hash 區分：`#/` 是服務總覽（第 N 頁為 `#/?page=N`），`#/targets/<id>` 是服務畫面，例如 `http://127.0.0.1:18000/#/targets/mock-edge-b`。上一頁、下一頁、重新整理和書籤都能用。畫面的規格見 `docs/SPEC.md` §7.1。
- 專案名稱固定為 `smart-health-dev`，網路為 `smart-health-dev_default`。
- 包含 `health-app`、`mock-edge-a`、`mock-edge-b`、`mock-api`、`mock-relay` 與 7 個 `raw-*`（每個 raw_mock 模式一個）。每個 service 都有 healthcheck，`--wait` 會等到全部 healthy。
- `mock-relay` 是有外部節點的 `relay` 架構（`docs/SPEC.md` §8.4），門檻調短：stale 3 秒、`error_window_s` 3 秒、閒置探測每 1 秒，情境切換後數秒內收斂。
- 只有 `health-app` 發布 `127.0.0.1:18000`；模擬服務只在 compose 網路內可見。
- 目標設定為 `config/targets.dev.yaml`（只含模擬服務位址，拉取間隔 1 秒、請求逾時 3 秒）。
- 切換 edge 情境：`docker compose -f deploy/docker-compose.dev.yml exec mock-edge-b python -c "import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:19081/scenario', data=b'{\"name\": \"camera_down\"}', method='POST')).read())"`。
- 切換 relay 情境（例如 `mqtt_down`，回到 `normal` 同樣做法）：`docker compose -f deploy/docker-compose.dev.yml exec mock-relay python -c "import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:19081/scenario', data=b'{\"name\": \"mqtt_down\"}', method='POST')).read())"`。
- 本機 docker 沒有 buildx 時，compose v2.24.5 仍可用 Docker Engine 內建的 BuildKit 建置；`docker build` 則會使用 legacy builder 並顯示棄用警告，兩者都能建置成功。legacy builder 沒有 `BUILDPLATFORM`，前端階段固定用 `linux/amd64`，所以 arm64 主機不能用 legacy builder 建置（見 `docs/DEPLOY.md` 4.2）。

## 5. 端對端測試（e2e）

e2e 在官方 Playwright Docker 映像檔內執行，對 dev compose 中的**真實後端**測試，本機不需安裝瀏覽器或系統套件：

```bash
docker compose -f deploy/docker-compose.dev.yml up --build --wait
e2e/run.sh                      # 可附加 playwright test 參數，例如 e2e/run.sh --grep starting
docker compose -f deploy/docker-compose.dev.yml down
```

`e2e/run.sh` 的做法：

- 從 `e2e/package.json` 讀出 `@playwright/test` 的確切版本，組出 `mcr.microsoft.com/playwright:v<版本>-noble`，兩者一定一致。
- 用 `docker run --rm` 加入 `smart-health-dev_default` 網路，在容器內 `npm ci && npx playwright test`，`baseURL` 為 `http://health-app:8000`。
- 以目前使用者的 uid/gid 執行，`HOME` 與 npm cache 放在容器的 `/tmp`，不產生 root 擁有的檔案。
- 停止與恢復 `mock-edge-a` 時，以 compose 專案名稱 `smart-health-dev` 找到它的容器。dev compose 用其他專案名稱啟動（`docker compose -p <名稱>`）時，網路與專案名稱都不同，要設定兩個環境變數：

  ```bash
  SMART_HEALTH_E2E_NETWORK=<名稱>_default SMART_HEALTH_E2E_PROJECT=<名稱> e2e/run.sh
  ```

- 掛載 `/var/run/docker.sock` 並加入 socket 的群組，讓測試透過 Docker Engine API 停止與恢復 `mock-edge-a`。**只在本機或用完即丟的測試環境執行；共用主機與自架 runner 不要掛載 Docker socket。** e2e 不在 CI 執行。
- 只掛載 `e2e/` 與 `docs/screenshots/`（以 `E2E_SCREENSHOT_DIR` 傳入），容器內讀不到 `.env`、`config/targets.yaml` 等其他檔案。
- 情境切換透過 mock 的控制接口（`POST /scenario`）；情境測試用 `mock-edge-b`，外部節點用 `mock-relay`，停止與恢復用 `mock-edge-a`。
- 截圖輸出到 `docs/screenshots/`（`overview`、`normal`、`camera_down`、`offline`、`mock-api`、`relay`、`mobile`、`mobile_overview`），以 `animations: "disabled"` 截取靜態畫面，光點流動不會出現在截圖中。

測試內容：

| 檔案 | 內容 |
|---|---|
| `scenarios.spec.ts` | SPEC §8.2 的 14 個情境，驗證每個節點的狀態文字與顏色 |
| `robustness.spec.ts` | raw_mock 7 個模式、`mock-edge-a` 停止與恢復、hang 不影響其他目標 |
| `generic.spec.ts` | `mock-api` 的巢狀 lane |
| `navigation.spec.ts` | 總覽 → 卡片 → 服務 → 回到總覽、直接開啟服務網址、找不到服務 |
| `responsive.spec.ts` | 寬度 360px 時總覽與服務畫面都不水平捲動 |
| `visual.spec.ts` | 發光燈號、卡片淡色底、回到總覽圖示、光點流動的條件，以及 reduced motion 與 640px 以下不流動 |
| `externals.spec.ts` | `mock-relay` 的外部節點：SPEC §8.4 的 9 個情境、內部／外部兩區、跨區選取與詳細面板、總覽小燈的實際顏色、總覽卡片同高、寬度 360px 不水平捲動；沒有外部節點的服務畫面不變 |

## 6. 從原始碼建置正式映像檔

正式部署使用 Docker Hub 的映像檔（`docs/DEPLOY.md` 第 2、4 節）。要測試尚未發布的修改時，從 repo 根目錄建置 `app` 階段：

```bash
docker build -f deploy/Dockerfile --target app -t smart-health-app:local .
```

再把由 example 複製出來的 `deploy/docker-compose.yml` 中的 `image` 改成 `smart-health-app:local`，照常 `docker compose -f deploy/docker-compose.yml up -d`。

沒有 buildx 時 `docker build` 會使用 legacy builder，前端階段退回 `linux/amd64`，**在 arm64 主機上建置會失敗**；arm64 主機請用 buildx 建置，或直接使用 Docker Hub 的映像檔（見 `docs/DEPLOY.md` 4.2）。
