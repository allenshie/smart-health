"""前端靜態檔的 Cache-Control（SPEC §6.2）：index.html 等為 no-cache，assets/ 為 immutable。"""

from __future__ import annotations

import pytest
from api_support import api_client
from smart_health_backend.app import create_app
from smart_health_backend.config import load_config

pytestmark = pytest.mark.anyio

NO_CACHE = "no-cache"
IMMUTABLE = "public, max-age=31536000, immutable"
# 連線會立即被拒絕的位址：lifespan 會啟動 poller，但不連外部網路
CONFIG_TEXT = "targets:\n  - id: a\n    name: A\n    base_url: http://127.0.0.1:9\n"


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "targets.yaml"
    cfg.write_text(CONFIG_TEXT, encoding="utf-8")
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    (static / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (static / "assets" / "index-abc123.css").write_text("body{}", encoding="utf-8")
    (static / "robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    return create_app(load_config(cfg), static_dir=static)


@pytest.mark.parametrize("path", ["/", "/index.html"])
async def test_index_is_no_cache_with_etag(app, path):
    async with api_client(app) as client:
        resp = await client.get(path)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == NO_CACHE
    assert "etag" in resp.headers


@pytest.mark.parametrize("path", ["/assets/index-abc123.js", "/assets/index-abc123.css"])
async def test_assets_are_immutable(app, path):
    async with api_client(app) as client:
        resp = await client.get(path)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == IMMUTABLE


async def test_other_root_file_is_no_cache(app):
    async with api_client(app) as client:
        resp = await client.get("/robots.txt")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == NO_CACHE


@pytest.mark.parametrize(
    ("path", "expected"),
    [("/", NO_CACHE), ("/assets/index-abc123.js", IMMUTABLE)],
)
async def test_not_modified_keeps_cache_control(app, path, expected):
    async with api_client(app) as client:
        first = await client.get(path)
        second = await client.get(path, headers={"If-None-Match": first.headers["etag"]})
    assert second.status_code == 304
    assert second.headers["cache-control"] == expected


async def test_head_root_is_no_cache(app):
    async with api_client(app) as client:
        resp = await client.head("/")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == NO_CACHE


@pytest.mark.parametrize(
    ("path", "status"),
    [("/api/targets", 200), ("/api/config", 200), ("/healthz", 200), ("/api/nothing", 404), ("/nothing.js", 404)],
)
async def test_api_and_missing_have_no_cache_control(app, path, status):
    async with api_client(app) as client:
        resp = await client.get(path)
    assert resp.status_code == status
    assert "cache-control" not in resp.headers


async def test_prefix_lookalikes_of_assets_are_no_cache(app, tmp_path):
    static = tmp_path / "static"
    (static / "assetsX").mkdir()
    (static / "assetsX" / "a.js").write_text("1", encoding="utf-8")
    (static / "assets-foo.js").write_text("1", encoding="utf-8")
    async with api_client(app) as client:
        root_file = await client.get("/assets-foo.js")
        sibling = await client.get("/assetsX/a.js")
    assert root_file.status_code == sibling.status_code == 200
    assert root_file.headers["cache-control"] == NO_CACHE
    assert sibling.headers["cache-control"] == NO_CACHE


async def test_symlinked_static_dir(tmp_path):
    cfg = tmp_path / "targets.yaml"
    cfg.write_text(CONFIG_TEXT, encoding="utf-8")
    real = tmp_path / "real"
    (real / "assets").mkdir(parents=True)
    (real / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (real / "assets" / "index-abc123.js").write_text("1", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    app = create_app(load_config(cfg), static_dir=link)
    async with api_client(app) as client:
        asset = await client.get("/assets/index-abc123.js")
        index = await client.get("/")
    assert asset.headers["cache-control"] == IMMUTABLE
    assert index.headers["cache-control"] == NO_CACHE


async def test_head_asset_is_immutable(app):
    async with api_client(app) as client:
        resp = await client.head("/assets/index-abc123.js")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == IMMUTABLE


async def test_post_root_is_405_without_cache_control(app):
    async with api_client(app) as client:
        resp = await client.post("/")
    assert resp.status_code == 405
    assert "cache-control" not in resp.headers
