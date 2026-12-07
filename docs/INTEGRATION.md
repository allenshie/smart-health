# 函式庫導入指南（`smart-health-record`）

本文說明如何讓一個服務使用 `smart-health-record`，輸出 Health App 能讀取的 `GET /topology` 與 `GET /status`。契約定義見 `contract/README.md` 與 `docs/SPEC.md` 第 4 節。

## 1. 安裝

函式庫只使用 Python 標準函式庫，需要 Python 3.10 以上，沒有任何第三方依賴。

套件已發布到 PyPI，名稱為 `smart-health-record`，請固定版本安裝：

```bash
pip install smart-health-record==0.2.0
```

需要使用 repo 中尚未發布的版本時，可以從原始碼建置 wheel 後安裝：

```bash
python -m pip install build
python -m build packages/health_record          # 產生 packages/health_record/dist/*.whl
python -m pip install packages/health_record/dist/smart_health_record-0.2.0-py3-none-any.whl
```

匯入名稱是 `smart_health_record`，只公開 `HealthMonitor`、`NodeRecorder`、`ExternalRecorder`、`StatusServer`、`mask_text` 與 `__version__`。`NodeRecorder` 由 `HealthMonitor.add_node` 回傳，`ExternalRecorder` 由 `HealthMonitor.add_external` 回傳（第 5 節），不需自行建立。

## 2. 最小範例

以下以一個通用的 `order-service` 示範：兩條 lane、兩個節點，其中 `receiver` 有一個依賴與一個指標。

```python
import threading
import time

from smart_health_record import HealthMonitor, StatusServer

PORT = 18090  # port 由專案指定，函式庫沒有預設值

monitor = HealthMonitor("order-service", "order-1")
monitor.add_lane("intake", "接單")
monitor.add_lane("fulfil", "出貨")

queue_ok = {"value": True}  # 範例用的假資料

receiver = monitor.add_node(
    "receiver", "訂單接收", "intake",
    dependencies={"queue": lambda: queue_ok["value"]},  # 必須立即回傳
    stale_after_s=10,    # 超過 10 秒沒有成功紀錄就是 unavailable
    stuck_after_s=30,    # 單次工作超過 30 秒就是 stuck
)
packer = monitor.add_node(
    "packer", "揀貨打包", "fulfil",
    upstream=["receiver"],
    stale_after_s=30,
)

monitor.start()                                  # 驗證架構並啟動評估執行緒
server = StatusServer(monitor, port=PORT)        # 預設只綁定 127.0.0.1
server.start()


def work() -> None:
    while True:
        with receiver.track():       # 進入記 start，離開記 success，例外記 error 後原樣往外拋
            time.sleep(0.2)
        packer.record_success()
        receiver.set_metric("queue_depth", 3)
        time.sleep(1)


threading.Thread(target=work, daemon=True).start()
```

啟動後：

```bash
curl http://127.0.0.1:18090/topology
curl http://127.0.0.1:18090/status
```

把這個服務的位址（例如 `http://order-service:18090`）加進 Health App 的 `config/targets.yaml`，見 `docs/DEPLOY.md`。

### 節點記錄方法

| 方法 | 用途 |
|---|---|
| `record_start()`、`record_success()` | 工作開始與成功；`record_success` 可在主迴圈高頻呼叫，只寫時間戳 |
| `record_skip()` | 這次執行跳過（例如沒有新畫面）：只清除進行中狀態，不算成功，見 3.6 節；可高頻呼叫 |
| `record_error(reason, message=None)` | 一次錯誤；`error_window_s`（預設 30 秒）內節點為 `degraded` |
| `set_fatal(reason, message=None)`、`clear_fatal()` | 致命故障；節點為 `unavailable`，直到清除 |
| `set_metric(name, value)` | 指標，值只接受數字、字串、布林或 `None` |
| `track()` | context manager：進入記 `record_start`，正常結束記 `record_success`，例外記 `record_error("exception", ...)` 並原樣往外拋。被取消（`asyncio.CancelledError`）或 `KeyboardInterrupt` 等非 `Exception` 的 `BaseException` 中斷時，只清除進行中狀態，不記 success 也不記 error，例外同樣原樣往外拋 |

`reason` 必須符合 `^[a-z][a-z0-9_]*$`，格式錯誤時會改用 `invalid_reason` 並記一次警告。這些方法不會讓例外進入業務執行緒。

### Health App 如何顯示指標，以及每秒次數（`rate_per_s`）

- 節點詳細面板列出節點的所有指標，**鍵名原樣顯示**（例如 `duration_ms`），不翻譯。
- 數值只在畫面上格式化：整數原樣（`7`）；非整數顯示小數 2 位並四捨五入（`3.998789` → `4.00`，`-0.001` → `0.00`，不顯示 `-0.00`）；字串、布林原樣；`None` 顯示「—」。`/status` 與後端 API 保留完整精度。
- **`rate_per_s` 是每秒次數的標準指標名稱**：smart-workflow 會為每個節點產生這個指標。節點有名為 `rate_per_s` 的**數字**指標時，Health App 把它顯示在燈號的狀態文字下方，**一律小數 2 位**，例如 `4.00/s`；整數也一樣（`0` → `0.00/s`、`4` → `4.00/s`），和詳細面板的整數原樣不同。其他整合方式只要提供同名指標，例如 `node.set_metric("rate_per_s", 4.0)`，也會顯示；Health App 不寫死任何節點名稱。
- 沒有這個指標、值不是數字、服務不是 `online`，或 Health App 前端連不到後端時，燈號下方不顯示每秒次數。
- 單位是 `/s` 而不是 `fps`：節點處理的不一定是畫面。數值怎麼算（例如最近一段時間的成功次數除以秒數）由整合方決定。

### 依節點 id 取得 recorder（`recorder()`）

`monitor.recorder(node_id)` 回傳 `add_node()` 回傳的**同一個** `NodeRecorder`（0.1.1 新增）。整合框架只知道節點 id 時（例如任務只宣告要記錄到哪個節點），用它取得 recorder 即可，不必自行保存 `add_node()` 的回傳值，也不要依賴私有屬性。

- `add_node()` 之後的任何時候都可以呼叫：`start()` 之前、執行中、`stop()` 之後都可以；可以從任何執行緒呼叫，不會等待評估。
- 節點不存在時拋 `KeyError`，訊息以 `repr` 顯示傳入的 id。傳入的不是字串時同樣拋 `KeyError`。
- 建議在服務啟動時就取得 recorder 並保存，讓打錯的 id 在啟動時就失敗；不要在主迴圈每次查詢。

```python
>>> from smart_health_record import HealthMonitor
>>> monitor = HealthMonitor("order-service", "order-1")
>>> monitor.add_lane("main", "主流程")
>>> worker = monitor.add_node("worker", "訂單處理", "main")
>>> monitor.recorder("worker") is worker
True
>>> monitor.recorder("wroker")
Traceback (most recent call last):
    ...
KeyError: "node 'wroker' 不存在"
>>> monitor.recorder(None)
Traceback (most recent call last):
    ...
KeyError: 'node None 不存在'

```

### 啟動階段的設定錯誤

id 重複或格式錯誤、lane 或 upstream 指向不存在的項目、upstream 或 `parent` 形成循環、`start()` 之後再新增 lane 或節點、數值參數為負，都會立即拋 `ValueError`。外部節點的設定錯誤也一樣，見 5.2 節。請在服務啟動時就讓它失敗，不要吞掉。

## 3. 使用上的規則

### 3.1 callable 不能阻塞

`dependencies` 與 `enabled` 可以是 callable，它們在**評估執行緒**中呼叫：

- 專案必須提供立即回傳的 callable，例如讀取另一個執行緒維護的旗標。不要在裡面做網路請求、磁碟 I/O 或等待鎖。
- 阻塞時評估執行緒停住，`/status` 的 `evaluation_age_s` 會持續增加；Health App 在超過 `evaluation_stale_after_s`（預設 10 秒）後把該目標顯示為 `stale`，所有節點變灰色。
- callable 拋例外時，dependency 視為 `None`（無法判斷，視同通過），`enabled` 視為 `True`；同一個 callable 連續失敗只記一次警告。
- 使用 `wait_for_ready=True` 時，就緒之前不呼叫這些 callable，見 3.5 節。

### 3.2 port 由專案指定

`StatusServer` 的 `port` 為必填，沒有預設值，因為同一台主機可能有多個實體。傳入 `0` 時由系統分配，可從 `server.port` 讀取實際值。

預設只綁定 `127.0.0.1`。要讓其他主機或容器連到，必須明確指定 `host`，例如 `StatusServer(monitor, port=18090, host="0.0.0.0")`。這兩個接口**沒有驗證**，請只開放在受信任的內網。

綁定失敗時 `start()` 拋 `OSError`，由專案決定如何處理。

### 3.3 沒有 `stale_after_s` 的閒置節點

`stale_after_s`、`stuck_after_s` 為 `None`（預設）時會跳過對應檢查，讓閒置也正常的節點（例如 API server）不會誤報。但要留意啟動初期的行為（SPEC 第 3 節規則 3、8、11）：

1. 從未成功、且還在 `startup_grace_s`（預設 30 秒，從 `HealthMonitor.start()` 起算；使用 `wait_for_ready=True` 時從就緒時刻起算，見 3.5 節）內：`waiting`，reason 為 `starting`，畫面上是「啟動中」。
2. 超過 `startup_grace_s` 仍從未成功：因為沒有設定 `stale_after_s`，規則 8 不成立，直接變成 `ok`。
3. 下游節點在上游還是 `waiting` 的期間，會顯示 `waiting`，reason 為 `upstream_not_ready`。

下面用假時鐘驗證第 1、2 點（節點 `idle` 從未成功，`startup_grace_s=5`）：

```python
>>> from smart_health_record import HealthMonitor
>>> now = [0.0]
>>> monitor = HealthMonitor("order-service", "order-1", clock=lambda: now[0])
>>> monitor.add_lane("main", "主流程")
>>> _ = monitor.add_node("idle", "閒置節點", "main", startup_grace_s=5)
>>> monitor.start()
>>> monitor.stop()
>>> monitor.evaluate_once()
>>> monitor.status()["nodes"]["idle"]["state"], monitor.status()["nodes"]["idle"]["reason"]
('waiting', 'starting')
>>> now[0] = 6.0
>>> monitor.evaluate_once()
>>> monitor.status()["nodes"]["idle"]["state"], monitor.status()["nodes"]["idle"]["reason"]
('ok', None)

```

如果節點應該持續有成功紀錄，請設定 `stale_after_s`，這樣從未成功的節點在寬限期後會是 `unavailable`（`never_succeeded`），而不是 `ok`。

### 3.5 啟動時間較長的服務

服務啟動時如果要載入模型或暖機，時間可能從數十秒到數分鐘都有。預設行為下，`startup_grace_s` 從 `start()` 起算，載入超過寬限期，節點就會被判成 `never_succeeded`；如果延後 `start()`，載入期間 `/status` 會回 503，Health App 顯示 `offline`，看起來和程式已經死掉一樣。

這類服務請以 `wait_for_ready=True` 建立 `HealthMonitor`，在 `start()` 後就提供 `/status`，載入完成後呼叫 `mark_ready()`：

```python
monitor = HealthMonitor("edge", "CamA-northbound-1", wait_for_ready=True)
# ... add_lane、add_node ...
monitor.start()
StatusServer(monitor, port=18090).start()   # 載入期間 /status 就能回應，節點為灰色「啟動中」
load_models()                               # 專案自己的載入與暖機
monitor.mark_ready()                        # 之後才開始一般的判定
```

就緒之前：

- 只判定 fatal：已設定 fatal 的節點是 `unavailable`，其他節點一律 `waiting`，reason 為 `starting`，message 為 `服務啟動中，尚未就緒`。所以載入失敗時請用 `set_fatal()` 回報。
- 不判定 stuck、stale、`never_succeeded`、上游、lane、錯誤視窗。
- **不呼叫 `enabled` 和 `dependencies` 的 callable**，它們可以引用載入完成後才建立的物件。
- `NodeRecorder` 的方法照常記錄，業務執行緒不需要知道目前是否已就緒。
- `/status` 的 `ready_at` 為 `null`。

就緒之後套用一般規則（SPEC 第 3 節），但時間相關的判斷從就緒時刻起算：

| 判斷 | 起算點 |
|---|---|
| `startup_grace_s` | 就緒時刻 |
| stuck | `max(record_start 的時間, 就緒時刻)` |
| stale | `max(最後一次成功的時間, 就緒時刻)`；`已 N 秒沒有成功紀錄` 的 N 也是 |
| `error_window_s` | 就緒之前的錯誤不計入；剛好在就緒時刻的錯誤要計入 |

- 「是否曾經成功」包含就緒之前的成功紀錄。
- `mark_ready()` 在 `start()` 之前呼叫會拋 `RuntimeError`（`evaluate_once()` 的隱含 start 也算已開始）。可以從任何執行緒呼叫，不會阻塞；重複呼叫不改變就緒時刻。新的狀態在下一輪評估時反映。
- 預設的 `wait_for_ready=False` 行為和之前完全相同：就緒時刻就是 `start()`，`mark_ready()` 不做任何事，`ready_at` 等於 `started_at`。

下面用假時鐘驗證（節點 `infer` 的 `startup_grace_s=5`，從未成功）：

```python
>>> import logging
>>> from smart_health_record import HealthMonitor
>>> quiet = logging.getLogger("integration-doc")  # 範例不輸出狀態變化的 log
>>> quiet.addHandler(logging.NullHandler())
>>> quiet.propagate = False
>>> now = [0.0]
>>> monitor = HealthMonitor("model-service", "model-1", clock=lambda: now[0],
...                         logger=quiet, wait_for_ready=True)
>>> monitor.add_lane("main", "主流程")
>>> infer = monitor.add_node("infer", "推論", "main", stale_after_s=10, startup_grace_s=5)
>>> monitor.start()
>>> monitor.stop()
>>> def show():
...     monitor.evaluate_once()
...     node = monitor.status()["nodes"]["infer"]
...     return node["state"], node["reason"], node["message"]
>>> now[0] = 120.0  # 載入了兩分鐘，遠超過 startup_grace_s，仍然是啟動中
>>> show()
('waiting', 'starting', '服務啟動中，尚未就緒')
>>> monitor.status()["ready_at"] is None
True
>>> infer.set_fatal("model_load_failed", "模型檔不存在")  # 就緒前設定 fatal
>>> show()
('unavailable', 'model_load_failed', '模型檔不存在')
>>> infer.clear_fatal()
>>> monitor.mark_ready()  # 載入完成；寬限期從這裡重新計算
>>> show()
('waiting', 'starting', '啟動中，尚未有成功紀錄')
>>> now[0] = 125.0  # 剛好等於寬限期，還沒超過
>>> show()
('waiting', 'starting', '啟動中，尚未有成功紀錄')
>>> now[0] = 126.0  # 就緒後超過 5 秒仍未成功
>>> show()
('unavailable', 'never_succeeded', '從未有成功紀錄')

```

### 3.6 跳過（`record_skip()`）與「成功但沒有結果」

呼叫 `record_start()` 之後，進行中狀態只有 `record_success()`、`record_error()`、`record_skip()` 會清除。如果某次執行既不是成功也不是錯誤，卻什麼都不呼叫，節點會一直停在進行中，超過 `stuck_after_s` 就被判成 `stuck`。

請依結果選擇：

| 結果 | 呼叫 | 效果 |
|---|---|---|
| 有處理到資料，只是沒有結果，例如畫面中沒有偵測到物件 | `record_success()` | 算成功，stale 重新計時 |
| 沒有可處理的資料，這次跳過，例如沒有新畫面 | `record_skip()` | 只清除進行中狀態；最後一次成功時間、錯誤、fatal、metrics 都不變 |

跳過不算成功，所以持續跳過的節點超過 `stale_after_s` 後仍會是 `unavailable`（前提是上游正常）。這是刻意的：上游斷線、一直沒有新畫面時，下游不應該因為「有在執行」而顯示綠燈。

```python
def run_once(frame):
    detect.record_start()
    if frame is None:              # 沒有新畫面：跳過，不算成功
        detect.record_skip()
        return
    objects = detector(frame)      # 沒有偵測到物件也是成功
    detect.record_success()
```

下面用假時鐘比較兩個節點，每秒執行一次（`stuck_after_s=2`、`stale_after_s=5`）。`detect` 每次都有畫面但沒有物件，`track` 每次都沒有新畫面：

```python
>>> import logging
>>> from smart_health_record import HealthMonitor
>>> quiet = logging.getLogger("integration-doc-skip")  # 範例不輸出狀態變化的 log
>>> quiet.addHandler(logging.NullHandler())
>>> quiet.propagate = False
>>> now = [0.0]
>>> monitor = HealthMonitor("vision", "cam-1", clock=lambda: now[0], logger=quiet)
>>> monitor.add_lane("main", "主流程")
>>> rules = dict(stale_after_s=5, stuck_after_s=2, startup_grace_s=0)
>>> detect = monitor.add_node("detect", "偵測", "main", **rules)
>>> track = monitor.add_node("track", "追蹤", "main", **rules)
>>> detect.record_success()
>>> track.record_success()
>>> def run_until(t):
...     while now[0] < t:
...         now[0] += 1
...         detect.record_start()
...         detect.record_success()  # 有畫面，沒有物件：成功
...         track.record_start()
...         track.record_skip()      # 沒有新畫面：跳過
...     monitor.evaluate_once()
...     nodes = monitor.status()["nodes"]
...     return {n: (nodes[n]["state"], nodes[n]["reason"]) for n in ("detect", "track")}
>>> run_until(3)  # 已超過 stuck_after_s，但跳過不會被判成 stuck
{'detect': ('ok', None), 'track': ('ok', None)}
>>> run_until(6)  # 持續跳過：超過 stale_after_s 後 track 是 unavailable
{'detect': ('ok', None), 'track': ('unavailable', 'stale_success')}

```

### 3.4 `message` 會被遮蔽，且後端不會重新遮蔽

寫入節點的 `message`（`record_error`、`set_fatal`；外部節點的 `record_failure`、`set_connected`）與字串型指標值，都會經過 `mask_text` 自動遮蔽並截斷到 200 字元。遮蔽在**函式庫端**完成：

- **Health App 後端只驗證、不重新遮蔽 `message`**，並原樣轉給前端。
- 因此，**不使用本函式庫、自行實作 `/topology` 與 `/status` 的服務，必須自己遮蔽帳密**，否則帳密會原樣出現在 Health App 畫面上。
- `/status` 沒有驗證，請把遮蔽當作最後一道防線，而不是把敏感資料交給它處理。不要主動把密碼、token 放進 `message`。

遮蔽規則（SPEC 第 4.4 節）：

```python
>>> from smart_health_record import mask_text
>>> mask_text("rtsp://admin:secret@10.0.0.1/live")
'rtsp://***@10.0.0.1/live'
>>> mask_text("password=secret")
'password=***'
>>> mask_text("token: abc")
'token: ***'
>>> mask_text("Authorization: Bearer abc")
'Authorization: Bearer ***'
>>> mask_text("Authorization: Basic dXNlcjpwYXNz")
'Authorization: Basic ***'
>>> mask_text("x-api-key: abc")
'x-api-key: ***'
>>> mask_text("db_password=abc")
'db_password=***'

```

關鍵字至少涵蓋 `password`、`passwd`、`pwd`、`secret`、`token`、`api_key`、`apikey`、`authorization`，不分大小寫，鍵名含關鍵字就遮蔽；鍵名中的 `-` 與 `_` 視為相同。

## 4. 遮蔽的已知限制

遮蔽採規則比對，不是萬能的。下列情況**不會**（或不完全）遮蔽，寫 `message` 時請避開。每個例子都是實際執行 `mask_text` 的輸出。

### 4.1 未加引號且含空白的值，只遮蔽到第一個空白

```python
>>> mask_text("Password: it's fine")
'Password: *** fine'

```

空白之後的內容不遮蔽。值含空白時請不要放進 `message`；加了引號的值會整段遮蔽（`password="it's fine"` 輸出 `password="***"`）。

### 4.2 沒有 scheme 的 `user:pass@host` 不遮蔽

```python
>>> mask_text("connect admin:pass@10.0.0.1 failed")
'connect admin:pass@10.0.0.1 failed'

```

只有 `scheme://user:pass@host` 形式的 URL 帳密會被遮蔽。

### 4.3 全形冒號不視為分隔符

```python
>>> mask_text("token：abc")
'token：abc'
>>> mask_text("token: abc")
'token: ***'

```

分隔符只認半形的 `:` 與 `=`。**中文訊息很容易出現全形冒號**（例如「密碼：xxx」「token：xxx」），這種寫法完全不會遮蔽，寫中文 `message` 時務必注意。

### 4.4 `instance`、`label`、metric 名稱不遮蔽

遮蔽只作用在 `message` 與字串型指標**值**。`HealthMonitor` 的 `service`、`instance`，lane、節點與外部節點的 `label`，以及 metric 的名稱，原樣輸出。不要把帳密放在這些欄位：

這些欄位不會經過 `mask_text`，所以不論內容是什麼都不會被遮蔽。

### 4.5 `Authorization` 只遮蔽 scheme 後的第一段

```python
>>> mask_text('Authorization: Digest username="u", response="r"')
'Authorization: Digest ***, response="r"'

```

Digest 等多參數格式，第一個參數之後的其他參數（例如 `response`）不遮蔽。

### 4.6 `Authorization` 的 scheme 與憑證之間只認同一行的空白

scheme 與憑證之間只認空格、tab、NBSP、全形空白。憑證放在下一行，或用其他 Unicode 空白（例如 EM SPACE `U+2003`）分隔時，只會遮蔽第一段（scheme），憑證**不遮蔽**：

```python
>>> mask_text("Authorization: Bearer\nabc123")
'Authorization: ***\nabc123'
>>> mask_text("Authorization: Bearer\u2003abc123")
'Authorization: ***\u2003abc123'

```

### 4.7 已修正：關鍵字比對一律使用 `re.IGNORECASE`

這條原本是限制，現已修正，保留在此供對照。Authorization 的辨識原本使用 `str.lower()`，而土耳其文帶點的 `İ` 的小寫是兩個字元，scheme 辨識失敗，憑證不會被遮蔽（舊輸出為 `AUTHORİZATİON: *** abc`）。現在 `authorization` 與 `_SENSITIVE` 一樣，以 `re.IGNORECASE` 編譯的 regex 比對，`AUTHORİZATİON` 能保留 scheme、正確遮蔽憑證：

```python
>>> mask_text("AUTHORİZATİON: Bearer abc")
'AUTHORİZATİON: Bearer ***'

```

## 5. 外部節點（0.2.0 新增）

服務常常要呼叫外部 server：HTTP API、MQTT broker、相機串流、資料庫等。這些 server 大多不是我們維護的，不能要求對方導入 smart_health。外部節點從**呼叫端**記錄「本服務能不能使用它」，Health App 在服務畫面的「外部」區顯示，和服務本身的問題分開。規則見 SPEC 第 2.3、3.2、3.3 節。

需要 Health App 0.4.0 以上才會顯示外部節點。較舊的 Health App 會忽略這些欄位，只看不到外部節點，不會出錯。沒有外部節點的服務，0.2.0 的輸出和 0.1.1 相同。

### 5.1 導入模式：內部工作節點＋外部節點

- 外部節點只呈現**連不連得上**，不判斷 stuck、stale、上游、lane。
- 我方執行緒卡住或死掉，由**內部節點**呈現：卡住用 `stuck_after_s`，死掉用 `set_fatal()`。
- 所以呼叫外部 server 的工作，通常寫成一個內部節點加一個外部節點。

以模擬服務 `relay` 的遞送為例（`examples/mock_service/mock_service/profiles/relay.py`、`relay_delivery.py`）：

| 節點 | 種類 | 記錄什麼 |
|---|---|---|
| `deliver` | 內部節點，lane `delivery` | 我方有沒有在做事：送出前 `record_start()`，送完 `record_success()`，不論對方的結果 |
| `event-api` | 外部節點，`kind="http"`，請求型 | 對方能不能用：送出成功 `record_success()`，失敗 `record_failure(reason, message)` |

- `deliver` 以 `externals=["event-api"]` 宣告用到 `event-api`。`event-api` 為 `unavailable` 時，`deliver` 是 `waiting`，reason 為 `external_unavailable`，說明為 `外部 event-api 無法使用`，不會另外轉紅。
- 遞送執行緒卡在某次送出時，`deliver` 依 `stuck_after_s` 轉紅。`event-api` 只看對方回來的結果，不會因為我方卡住而轉紅。
- 遞送執行緒因為例外結束時，用 `deliver.set_fatal()` 回報（5.4 節的範例）。
- MQTT 這類長連線用**連線型**（5.5 節），例如 `relay` 的 `publish` 以 `externals=["mqtt"]` 宣告用到 `mqtt`。

### 5.2 註冊

外部節點和 lane、節點一樣在 `start()` 之前註冊。節點的 `externals` 指向的外部節點要先註冊，或至少在 `start()` 之前註冊（`start()` 時檢查）。

```python
event_api = monitor.add_external(
    "event-api", "Event API", kind="http",
    probe_idle_s=60,   # 閒置 60 秒沒有任何結果就探測；None（預設）不探測
)
mqtt = monitor.add_external("mqtt", "MQTT broker", kind="mqtt", mode="connection")

deliver = monitor.add_node("deliver", "遞送", "delivery", upstream=["receive"],
                           externals=["event-api"], stuck_after_s=30)
publish = monitor.add_node("publish", "發布", "main", upstream=["receive"],
                           externals=["mqtt"], stale_after_s=10)
```

| 參數 | 預設 | 說明 |
|---|---|---|
| `kind` | 必填 | 只用來顯示，格式同 id；建議 `http`、`mqtt`、`rtsp`、`db` |
| `mode` | `"request"` | `"request"`（請求型）或 `"connection"`（連線型） |
| `enabled` | `True` | 只接受 bool，不接受 callable |
| `failure_threshold` | `3` | 請求型：連續失敗幾次轉 `unavailable`，≥ 1 |
| `error_window_s` | `30.0` | 最近一次失敗後幾秒內為 `degraded`；連線型從重新連上的時刻起算 |
| `startup_grace_s` | `30.0` | 還沒有任何結果時，`start()` 後幾秒內為 `waiting`。不受 `wait_for_ready` 影響 |
| `probe_idle_s` | `None` | 請求型：閒置多久要探測，> 0；`None` 不探測（5.4 節） |
| `probe_recovers` | `("api_unreachable",)` | 請求型：探測成功可以恢復的 reason（5.4 節） |

- 外部節點和內部節點的 id 共用命名空間，重複時拋 `ValueError`。`kind`、`mode`、數值不合法，或節點的 `externals` 指向不存在的外部節點時，也拋 `ValueError`。
- `monitor.external(id)` 回傳 `add_external()` 回傳的同一個 `ExternalRecorder`，規則同 `recorder()`。

| 方法 | 模式 | 用途 |
|---|---|---|
| `record_success()` | 請求型 | 實際請求成功，連續失敗歸 0；可高頻呼叫，只寫時間戳 |
| `record_failure(reason, message=None)` | 請求型 | 實際請求或探測失敗 |
| `record_probe_success()` | 請求型 | 探測成功（5.4 節） |
| `next_probe_in_s()` | 請求型 | 距離下一次探測的秒數；`None` 表示不探測 |
| `set_connected(connected, reason="disconnected", message=None)` | 連線型 | 連上或斷線；`reason`、`message` 只在斷線時使用 |
| `set_metric(name, value)` | 共用 | 指標，規則同 `NodeRecorder` |

- 在錯的模式呼叫時（例如連線型呼叫 `record_failure`）忽略並記一次警告。和 `NodeRecorder` 一樣，這些方法不會讓例外進入業務執行緒，`message` 會被遮蔽。
- 函式庫自動產生 metrics：請求型有 `consecutive_failures`、`last_success_age_s`（只算實際請求的成功），連線型有 `reconnects`、`disconnected_for_s`。用 `set_metric` 設同名的值時，以自動值為準。
- 狀態的判斷（SPEC 第 3.2 節）：
  - 請求型：連續失敗 ≥ `failure_threshold` 為 `unavailable`；`error_window_s` 內有失敗為 `degraded`；閒置沒有結果仍是 `ok`。
  - 連線型：斷線為 `unavailable`；超過 `startup_grace_s` 仍沒有連上過為 `unavailable`（`never_connected`）；重新連上後 `error_window_s` 內為 `degraded`。

### 5.3 建議的 reason 與指標

函式庫不強制，但建議使用以下 reason，畫面和探測的恢復規則（5.4 節）才會一致：

| reason | 用途 | 探測成功時 |
|---|---|---|
| `api_unreachable` | 連不上、逾時 | 恢復 |
| `api_rejected` | 對方拒絕請求（HTTP 4xx） | 不恢復，等實際請求成功 |
| `api_server_error` | 對方錯誤（HTTP 5xx） | 不恢復：健康檢查正常，不代表寫入功能正常 |
| `delivery_error` | 本方的問題，例如資料無法序列化 | 不恢復 |
| `disconnected` | 連線型斷線（`set_connected(False)` 的預設值） | 不適用 |

另外建議設 `last_status`（例如 `404`、`"timeout"`）與 `elapsed_ms`。Health App 的外部卡片會顯示 `last_status`。

### 5.4 HTTP 遞送執行緒與閒置探測

只靠實際請求的結果判斷時，沒有流量就看不到變化：對方掛了但幾個小時沒有事件，燈號仍是綠的；轉紅後不再有流量，就一直紅到下一個請求。設定 `probe_idle_s` 後，由整合端在閒置時探測對方：

- **計時**用「最後一筆結果」，不是「最後一次成功」。實際請求與探測的成功、失敗都會重新計時，所以一直有流量時不會探測；轉紅之後照樣會探測。
- **函式庫不做 I/O、不開執行緒。** 探測由整合端在遞送執行緒做，和實際請求共用同一個執行緒：`queue.get(timeout=event_api.next_probe_in_s())`，有事件先送事件，逾時才探測。
- **探測失敗**呼叫 `record_failure`，和實際失敗相同。
- **探測成功**呼叫 `record_probe_success`。只有目前這串連續失敗**全部**屬於 `probe_recovers`（預設只有 `api_unreachable`）時才歸 0。這樣 POST 一直被拒絕、健康檢查卻是 200 時，燈號不會在紅綠之間來回跳。

下面的寫法對照 `relay` 的遞送執行緒（`relay_delivery.py`），只是把模擬的結果換成真的 HTTP 請求：

```python
import queue
import urllib.error
import urllib.request

API = "http://event-api:8080"          # 範例位址
events: queue.Queue = queue.Queue()   # 其他執行緒放入要遞送的事件（bytes）


def http_status(url: str, data: bytes | None = None, timeout: float = 5.0) -> int:
    """回傳 HTTP 狀態碼；連不上或逾時拋 OSError。"""
    request = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:   # 4xx、5xx 也有狀態碼
        return exc.code


def send(body: bytes) -> None:
    deliver.record_start()                  # 內部節點：我方開始做事
    try:
        status = http_status(f"{API}/events", data=body)
    except OSError as exc:                  # 連不上、逾時
        event_api.record_failure("api_unreachable", str(exc))
        event_api.set_metric("last_status", "timeout")
    else:
        event_api.set_metric("last_status", status)
        if 200 <= status < 300:
            event_api.record_success()
        elif status >= 500:
            event_api.record_failure("api_server_error", f"HTTP {status}")
        else:
            event_api.record_failure("api_rejected", f"HTTP {status}")
    deliver.record_success()                # 我方完成了這次遞送，不論對方的結果


def probe() -> None:
    """閒置探測：路徑要和對方確認；逾時要短。不改 last_status。"""
    try:
        status = http_status(f"{API}/healthz", timeout=2.0)
    except OSError as exc:
        event_api.record_failure("api_unreachable", f"probe: {exc}")
        return
    if 200 <= status < 300:
        event_api.record_probe_success()
    else:                                   # 健康檢查不正常：視同無法使用，之後探測成功可以恢復
        event_api.record_failure("api_unreachable", f"probe: HTTP {status}")


def delivery_loop() -> None:
    try:
        while True:
            try:
                # None（沒有設定 probe_idle_s）時一直等事件；0 時立刻探測
                body = events.get(timeout=event_api.next_probe_in_s())
            except queue.Empty:
                probe()                     # 閒置超過 probe_idle_s
                continue
            send(body)                      # 佇列有東西時先送佇列
    except Exception as exc:                # 執行緒死掉由內部節點呈現
        deliver.set_fatal("delivery_thread_died", str(exc))
        raise
```

- `delivery_loop` 在自己的執行緒執行，例如 `threading.Thread(target=delivery_loop, daemon=True).start()`。
- 啟動時還沒有任何結果，`next_probe_in_s()` 回 `0`，會立刻探測一次，所以寬限期內就會有結果。

**探測的注意事項：** 探測打在別人的 server 上。

- **間隔要長：** `probe_idle_s` 用分鐘級的值，例如 60 秒以上。一直有流量時不會探測，只有閒置時才會。
- **逾時要短：** 探測的逾時比實際請求短，例如 2 秒，避免卡住遞送執行緒；探測期間新進的事件要等探測結束才送出。
- **路徑要和對方確認：** 健康檢查的路徑（例如 `/healthz`）、方法與是否需要驗證，都要和對方確認。不要用會寫入資料的接口探測。

下面用假時鐘走一次閒置探測（`probe_idle_s=30`、`failure_threshold=3`、`error_window_s=30`）：

```python
>>> import logging
>>> from smart_health_record import HealthMonitor
>>> quiet = logging.getLogger("integration-doc-external")  # 範例不輸出狀態變化的 log
>>> quiet.addHandler(logging.NullHandler())
>>> quiet.propagate = False
>>> now = [0.0]
>>> monitor = HealthMonitor("relay", "relay-1", clock=lambda: now[0], logger=quiet)
>>> monitor.add_lane("delivery", "遞送")
>>> api = monitor.add_external("event-api", "Event API", kind="http", probe_idle_s=30)
>>> deliver = monitor.add_node("deliver", "遞送", "delivery", externals=["event-api"])
>>> monitor.start()
>>> monitor.stop()
>>> def show():
...     monitor.evaluate_once()
...     ext = monitor.status()["externals"]["event-api"]
...     return ext["state"], ext["reason"], ext["metrics"]["consecutive_failures"]
>>> api.next_probe_in_s()  # 還沒有任何結果：立刻探測
0
>>> api.record_failure("api_unreachable", "connection timed out")  # 0 s：實際送出，連不上
>>> show()
('degraded', 'api_unreachable', 1)
>>> api.next_probe_in_s()  # 下一次探測在 30 秒後
30.0
>>> now[0] = 30.0
>>> api.record_failure("api_unreachable", "probe: timed out")  # 30 s：探測失敗
>>> show()
('degraded', 'api_unreachable', 2)
>>> now[0] = 60.0
>>> api.record_failure("api_unreachable", "probe: timed out")  # 60 s：探測失敗，連續 3 次
>>> show()
('unavailable', 'api_unreachable', 3)
>>> deliver_node = monitor.status()["nodes"]["deliver"]  # 用到 event-api 的內部節點被擋住，不另外轉紅
>>> deliver_node["state"], deliver_node["reason"], deliver_node["message"]
('waiting', 'external_unavailable', '外部 event-api 無法使用')
>>> now[0] = 90.0
>>> api.record_probe_success()  # 90 s：探測成功，這串失敗都是 api_unreachable，歸 0
>>> show()
('degraded', 'api_unreachable', 0)
>>> now[0] = 91.0  # 最近一次失敗（60 s）已超過 error_window_s（30 秒）
>>> show()
('ok', None, 0)

```

混合 reason 的失敗串：對方拒絕請求（`api_rejected`）之後，探測成功也不恢復，要等實際請求成功：

```python
>>> now[0] = 200.0
>>> for _ in range(3):
...     api.record_failure("api_rejected", "HTTP 404")
>>> show()
('unavailable', 'api_rejected', 3)
>>> now[0] = 230.0
>>> api.record_failure("api_unreachable", "probe: timed out")  # 探測連不上
>>> now[0] = 240.0
>>> api.record_probe_success()  # 探測成功：這串失敗含 api_rejected，不歸 0
>>> show()
('unavailable', 'api_unreachable', 4)
>>> now[0] = 245.0
>>> api.record_success()  # 實際送出成功才歸 0
>>> show()
('degraded', 'api_unreachable', 0)
>>> now[0] = 261.0
>>> show()
('ok', None, 0)

```

### 5.5 MQTT 等長連線（連線型）

連線型只有連上和斷線，在 client 的連線 callback 呼叫 `set_connected()`。以 paho-mqtt 2.x（`CallbackAPIVersion.VERSION2`）為例：

```python
mqtt = monitor.add_external("mqtt", "MQTT broker", kind="mqtt", mode="connection")


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        mqtt.set_connected(False, "disconnected", f"connect failed: {reason_code}")
    else:
        mqtt.set_connected(True)


def on_disconnect(client, userdata, flags, reason_code, properties):
    mqtt.set_connected(False, "disconnected", str(reason_code))


client.on_connect = on_connect
client.on_disconnect = on_disconnect
```

- callback 在 client 的網路執行緒中呼叫。`set_connected()` 不阻塞、不拋例外，可以直接呼叫。
- 連線型不探測：client 本身會重連，連線狀態就是結果。`next_probe_in_s()` 一律回 `None`。
- 用到連線的內部節點（例如 `publish`）在斷線期間沒有發布時，用 `record_skip()` 記錄，不算成功（3.6 節）；斷線期間它顯示 `waiting`（`external_unavailable`），不會另外轉紅。

下面用假時鐘驗證（`startup_grace_s=5`）：

```python
>>> import logging
>>> from smart_health_record import HealthMonitor
>>> quiet = logging.getLogger("integration-doc-mqtt")  # 範例不輸出狀態變化的 log
>>> quiet.addHandler(logging.NullHandler())
>>> quiet.propagate = False
>>> now = [0.0]
>>> monitor = HealthMonitor("relay", "relay-1", clock=lambda: now[0], logger=quiet)
>>> monitor.add_lane("main", "主流程")
>>> mqtt = monitor.add_external("mqtt", "MQTT broker", kind="mqtt", mode="connection",
...                             startup_grace_s=5)
>>> publish = monitor.add_node("publish", "發布", "main", externals=["mqtt"])
>>> monitor.start()
>>> monitor.stop()
>>> def show():
...     monitor.evaluate_once()
...     ext = monitor.status()["externals"]["mqtt"]
...     return ext["state"], ext["reason"], ext["metrics"]
>>> now[0] = 6.0  # 超過寬限期仍沒有連上過
>>> show()
('unavailable', 'never_connected', {'reconnects': 0, 'disconnected_for_s': None})
>>> mqtt.set_connected(True)  # on_connect
>>> show()
('ok', None, {'reconnects': 0, 'disconnected_for_s': None})
>>> now[0] = 10.0
>>> mqtt.set_connected(False)  # on_disconnect，reason 預設 disconnected
>>> now[0] = 12.0
>>> show()
('unavailable', 'disconnected', {'reconnects': 0, 'disconnected_for_s': 2.0})
>>> mqtt.set_connected(True)  # 重新連上：error_window_s（預設 30 秒）內是 degraded
>>> show()
('degraded', 'disconnected', {'reconnects': 1, 'disconnected_for_s': None})

```

### 5.6 已知限制：外部恢復後，下游節點可能短暫 stale

被外部節點擋住的內部節點如果有設定 `stale_after_s`，擋住期間通常沒有成功紀錄（例如斷線時 `publish` 只記 `record_skip()`）。外部節點恢復後、這個節點下一次成功之前，它會短暫依 stale 規則顯示 `unavailable`。

- 這個節點下一次成功後就轉回 `ok`。工作頻繁的節點（例如每秒數次）幾乎看不到這段紅燈；工作間隔長的節點會持續到下一次工作。
- 看到外部節點剛恢復、下游節點同時轉紅時，先確認它在下一次工作後是否轉回 `ok`，再判斷是不是真的故障。
