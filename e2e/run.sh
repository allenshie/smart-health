#!/usr/bin/env bash
# 在官方 Playwright 映像檔內執行 e2e（只用於本機）。先啟動 dev compose：
#   docker compose -f deploy/docker-compose.dev.yml up --build --wait
#   e2e/run.sh [playwright test 的參數...]
# 以其他專案名稱啟動 compose（docker compose -p <名稱>）時，設定網路與專案名稱：
#   SMART_HEALTH_E2E_NETWORK=<名稱>_default SMART_HEALTH_E2E_PROJECT=<名稱> e2e/run.sh
#
# - 映像檔 tag 由 e2e/package.json 的 @playwright/test 確切版本組出，兩者一定一致。
# - 容器加入 dev compose 網路，對真實後端 http://health-app:8000 測試。
# - 只掛載 e2e/ 與 docs/screenshots/，容器內讀不到 .env、config/targets.yaml 等其他檔案；
#   截圖目錄以 E2E_SCREENSHOT_DIR 傳入。
# - 以目前使用者的 uid/gid 執行，避免產生 root 擁有的檔案；HOME 與 npm cache 放在 /tmp。
# - 掛載 Docker socket 並加入 socket 的群組，只為了停止與恢復 mock-edge-a；只用於本機與用完即丟的 CI runner。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(sed -n 's/^ *"@playwright\/test": *"\([0-9][0-9.]*\)".*/\1/p' "$ROOT/e2e/package.json")"
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "無法從 e2e/package.json 讀出 @playwright/test 的確切版本（讀到：'$VERSION'）" >&2
  exit 1
fi
IMAGE="mcr.microsoft.com/playwright:v${VERSION}-noble"
NETWORK="${SMART_HEALTH_E2E_NETWORK:-smart-health-dev_default}"
SOCKET=/var/run/docker.sock

if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
  echo "找不到 Docker 網路 $NETWORK，請先執行：docker compose -f deploy/docker-compose.dev.yml up --build --wait" >&2
  exit 1
fi

if [[ ! -S "$SOCKET" ]]; then
  echo "找不到 Docker socket $SOCKET：e2e 需要它停止與恢復 mock-edge-a" >&2
  exit 1
fi
SOCKET_GID="$(stat -c %g "$SOCKET")"

# 只有設定時才傳入容器；未設定時測試使用預設專案名稱 smart-health-dev
PROJECT_ENV=()
if [[ -n "${SMART_HEALTH_E2E_PROJECT:-}" ]]; then
  PROJECT_ENV=(-e "SMART_HEALTH_E2E_PROJECT=$SMART_HEALTH_E2E_PROJECT")
fi

SHOTS="$ROOT/docs/screenshots"
mkdir -p "$SHOTS"
echo "使用映像檔 $IMAGE，網路 $NETWORK"
exec docker run --rm --init --ipc=host \
  --network "$NETWORK" \
  --user "$(id -u):$(id -g)" \
  --group-add "$SOCKET_GID" \
  -v "$SOCKET:$SOCKET" \
  -v "$ROOT/e2e:/work/e2e" \
  -v "$SHOTS:/work/screenshots" \
  -w /work/e2e \
  -e E2E_SCREENSHOT_DIR=/work/screenshots \
  -e HOME=/tmp/e2e-home \
  -e npm_config_cache=/tmp/e2e-home/.npm \
  -e CI=1 \
  ${PROJECT_ENV[@]+"${PROJECT_ENV[@]}"} \
  "$IMAGE" \
  bash -c 'npm ci --no-audit --no-fund && npx playwright test "$@"' playwright "$@"
