"""提供前端靜態檔，並依檔案位置加上 Cache-Control（SPEC §6.2）。"""

from __future__ import annotations

import os
from os import PathLike

from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

NO_CACHE = "no-cache"
IMMUTABLE = "public, max-age=31536000, immutable"
ASSETS_DIR = "assets"


class CachedStaticFiles(StaticFiles):
    """`assets/` 之下（Vite 的檔名帶 hash）長期快取，其餘（含 index.html）每次向伺服器確認。"""

    def file_response(
        self,
        full_path: PathLike,
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        # 200 與 304 都套用；不看原始 URL，只看實際送出的檔案位置
        response.headers["Cache-Control"] = IMMUTABLE if self._in_assets(full_path) else NO_CACHE
        return response

    def _in_assets(self, full_path: PathLike) -> bool:
        target = os.path.realpath(full_path)
        for directory in self.all_directories:
            assets = os.path.join(os.path.realpath(directory), ASSETS_DIR)
            if os.path.commonpath([target, assets]) == assets:
                return True
        return False
