"""檢查已安裝的 smart-health-record wheel（發布前的 smoke test）。

用法：在只安裝了 wheel 的 venv 中，於 repo 以外的目錄執行
    python -I wheel_smoke.py X.Y.Z

檢查：從 site-packages 載入、版本等於 X.Y.Z、/topology 與 /status 可用、
外部節點連續失敗後內部節點為 waiting（external_unavailable）、只 import 標準函式庫。
"""
import json
import sys
import time
import urllib.request

# venv 的 .pth（例如 setuptools 的 _distutils_hack）在這之前就載入了，只檢查之後新 import 的模組
_BEFORE = set(sys.modules)

import smart_health_record as shr  # noqa: E402
from smart_health_record import ExternalRecorder, HealthMonitor, StatusServer  # noqa: E402


def _check(cond: bool, message: str) -> None:
    if not cond:
        print(f"FAIL: {message}", file=sys.stderr)
        sys.exit(1)


def _get(port: int, path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
        return json.loads(resp.read())


def _wait_for(port: int, pred, what: str, timeout: float = 15.0) -> dict:
    end = time.monotonic() + timeout
    status = {}
    while time.monotonic() < end:
        status = _get(port, "/status")
        if pred(status):
            return status
        time.sleep(0.2)
    _check(False, f"{what} 逾時：{json.dumps(status, ensure_ascii=False)[:800]}")
    return status


def main() -> None:
    _check(len(sys.argv) == 2, "用法：python -I wheel_smoke.py X.Y.Z")
    expected = sys.argv[1]
    _check("site-packages" in shr.__file__, f"不是從 site-packages 載入：{shr.__file__}")
    _check(shr.__version__ == expected, f"版本是 {shr.__version__}，預期 {expected}")

    monitor = HealthMonitor("smoke-service", "smoke-1")
    monitor.add_lane("main", "Main")
    api = monitor.add_external("api", "API", kind="http")
    _check(isinstance(api, ExternalRecorder) and monitor.external("api") is api, "add_external／external(id)")
    worker = monitor.add_node("worker", "Worker", "main", stale_after_s=10, externals=["api"])
    monitor.start()
    server = StatusServer(monitor, port=0)
    server.start()
    try:
        topology = _get(server.port, "/topology")
        _check([e["id"] for e in topology["externals"]] == ["api"], "/topology 的 externals")

        with worker.track():
            api.record_success()
        _wait_for(server.port, lambda s: s["externals"]["api"]["state"] == "ok"
                  and s["nodes"]["worker"]["state"] == "ok", "全部 ok")

        for _ in range(3):
            with worker.track():
                api.record_failure("api_unreachable", "connection timed out")
        status = _wait_for(server.port, lambda s: s["externals"]["api"]["state"] == "unavailable",
                           "外部節點 unavailable")
        node = status["nodes"]["worker"]
        _check(node["state"] == "waiting" and node["reason"] == "external_unavailable", f"worker：{node}")
    finally:
        server.stop()
        monitor.stop()

    extra = sorted(m for m in set(sys.modules) - _BEFORE
                   if m.split(".")[0] not in sys.stdlib_module_names and m.split(".")[0] != "smart_health_record")
    _check(not extra, f"import 了標準函式庫以外的模組：{extra}")
    print(f"wheel smoke test 通過：smart-health-record {shr.__version__}（Python {sys.version.split()[0]}）")


if __name__ == "__main__":
    main()
