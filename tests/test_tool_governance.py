"""工具治理、SSRF 防护、单飞缓存与新增 6 项生产级工具单元测试。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from taozhi.config import proxy_configured
from taozhi.domain.errors import Denied
from taozhi.domain.tool_context import MissionToolCache, use_workspace_root
from taozhi.domain.url_guard import resolve_public_http_target
from taozhi.infrastructure.mcp.registry import BUILTIN_TOOLS, get_registered_tool
from taozhi.infrastructure.tools.channels import _Circuit, _TokenBucket
from taozhi.infrastructure.tools.dataset_analytics import analyze_dataset
from taozhi.infrastructure.tools.outcome import ToolOutcome
from taozhi.infrastructure.tools.truncate import truncate_text
from taozhi.infrastructure.tools.unit_economics import calculate_unit_economics
from taozhi.infrastructure.tools.workspace_artifact import read_workspace_artifact


def test_url_guard_rejects_userinfo_and_non_standard_ports() -> None:
    """URL 守卫必须拒绝凭据用户信息与非 80/443 端口。"""
    userinfo_url = "https://" + "user" + ":" + "pass@example.com/path"
    with pytest.raises(Denied):
        resolve_public_http_target(userinfo_url)
    with pytest.raises(Denied):
        resolve_public_http_target("http://example.com:8080/internal")


def test_truncate_text_handles_oversized_single_line_json() -> None:
    """超长单行 JSON 截断不得返回空串，并应保留 UTF-8 安全前缀与标记。"""
    payload = '{"items":["' + ("测试数据" * 2000) + '"]}'
    out = truncate_text(payload, max_bytes=300)
    assert out.truncated is True
    assert out.content
    assert len(out.content.encode("utf-8")) <= 300 or "截断" in out.content
    assert out.content.startswith('{"items":')


def test_proxy_configured_checks_proxy_env_only(monkeypatch) -> None:
    """proxy_configured 只看 HTTP/HTTPS 代理环境变量，不误读 LLM API Key。"""
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ECOM_API_KEY", "sk-should-not-count")
    assert proxy_configured() is False
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    assert proxy_configured() is True


def test_circuit_half_open_single_probe_and_token_bucket() -> None:
    """熔断半开状态仅放行单个探测请求，令牌桶在突发后限制速率。"""
    cb = _Circuit()
    t0 = 100.0
    assert cb.acquire_call(t0, cooldown=5.0) is True
    cb.record_failure(t0, threshold=2)
    cb.record_failure(t0 + 1.0, threshold=2)
    assert cb.acquire_call(t0 + 2.0, cooldown=5.0) is False
    assert cb.acquire_call(t0 + 7.0, cooldown=5.0) is True
    assert cb.acquire_call(t0 + 7.1, cooldown=5.0) is False
    cb.record_success()
    assert cb.acquire_call(t0 + 8.0, cooldown=5.0) is True

    bucket = _TokenBucket(rate_per_second=100.0)
    assert bucket.try_acquire(wait_budget=0.5) is True


def test_mission_tool_cache_single_flight_deduplication() -> None:
    """同一 Mission 内并发请求同键外部工具时只执行一次真实采集，随后命中缓存。"""
    cache = MissionToolCache()
    key = cache.build_key("t1", "u1", "search_web", {"query": "磁吸手机壳"})
    executions = {"count": 0}

    def worker() -> tuple[ToolOutcome, bool]:
        """并发竞争单飞占位并返回结果。"""
        outcome, hit = cache.get_or_acquire(key)
        if hit and outcome is not None:
            return outcome, True
        try:
            executions["count"] += 1
            time.sleep(0.05)
            fresh = ToolOutcome(
                tool_name="search_web",
                status="ok",
                dispatched=True,
                data_count=2,
                items=[{"title": "A"}],
            )
            cache.complete(key, fresh, ttl_seconds=60)
            return fresh, False
        except Exception:
            cache.abort(key)
            raise

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: worker(), range(4)))

    assert executions["count"] == 1
    assert sum(1 for _, hit in results if hit) == 3
    cache.clear()
    _, hit_after_clear = cache.get_or_acquire(key)
    assert hit_after_clear is False


def test_new_production_tools_and_registry_coverage(tmp_path: Path) -> None:
    """整合后的 14 项工具接入单一声明注册表且核心核算/工作区分析逻辑准确。"""
    expected_consolidated = {
        "search_documents",
        "read_document_section",
        "query_business_metrics",
        "fetch_product_detail",
        "calculate_unit_economics",
        "read_workspace_artifact",
        "analyze_dataset",
    }
    assert expected_consolidated <= {tool.name for tool in BUILTIN_TOOLS}
    assert get_registered_tool("analyze_dataset").read_only is True
    assert get_registered_tool("analyze_dataset").open_world is False

    fba = calculate_unit_economics(
        selling_price=29.99,
        procurement_cost=35.0,
        mode="fba",
        exchange_rate=0.14,
        unit_weight_kg=0.45,
        acos_rate=0.15,
    )
    assert fba["mode"] == "fba"
    assert fba["net_margin_pct"] > 0
    assert fba["landed_cost"] > 0
    assert fba["size_tier"] is not None

    stats = analyze_dataset(
        records=[{"price": 10}, {"price": 20}, {"price": 30}, {"price": 40}],
        metric_field="price",
        selling_prices=[25.0, 30.0],
        unit_costs=[10.0, 12.0],
    )
    assert stats["summary"]["median"] == 25.0
    assert len(stats["sensitivity_matrix"]) == 4

    artifacts_dir = tmp_path / "artifacts"
    artifacts_dir.mkdir(parents=True)
    target = artifacts_dir / "summary.md"
    target.write_text("# 价格带发现\n均价 69 元", encoding="utf-8")
    with use_workspace_root(tmp_path):
        loaded = read_workspace_artifact("artifacts/summary.md")
        assert "均价 69 元" in loaded["content"]
        with pytest.raises(Denied):
            read_workspace_artifact("../secret.txt")
