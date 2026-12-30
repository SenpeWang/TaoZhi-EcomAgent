"""Compose 启动韧性契约：入口闸门、健康检查宽限期与重启策略不得被回退。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

PROJECT = Path(__file__).resolve().parents[1]
GATE = ["python", "scripts/wait_for_startup.py", "--"]


def merged(service: dict[str, Any]) -> dict[str, Any]:
    """展开 YAML 合并键（PyYAML 不解析 `<<`），得到服务最终生效的配置。"""
    result: dict[str, Any] = {}
    for key, value in service.items():
        if key != "<<":
            result[key] = value
            continue
        bases = value if isinstance(value, list) else [value]
        for base in bases:
            result = {**result, **base}
    return result


RAW = yaml.safe_load((PROJECT / "docker-compose.yml").read_text(encoding="utf-8"))
SERVICES = {name: merged(service) for name, service in RAW["services"].items()}


API_GATE = ["python", "scripts/wait_for_startup.py", "--role", "api", "--"]


def test_api_and_worker_start_through_dependency_gate() -> None:
    """API 仅等待数据库，Worker 保持全量依赖闸门。"""
    assert SERVICES["api"]["command"][: len(API_GATE)] == API_GATE
    assert SERVICES["api"]["command"][len(API_GATE) :] == [
        "uvicorn",
        "taozhi.interface.api:app",
        "--host",
        "127.0.0.1",
        "--port",
        "18080",
        "--timeout-graceful-shutdown",
        "25",
        "--no-access-log",
    ]
    assert SERVICES["worker"]["command"][: len(GATE)] == GATE
    assert SERVICES["worker"]["command"][len(GATE) :] == [
        "python",
        "-m",
        "taozhi.interface.worker",
    ]


def test_healthcheck_startup_grace_covers_recovery_windows() -> None:
    """健康检查宽限期覆盖数据库恢复、GPU 等待与闸门整体等待。"""
    graces = {
        name: service["healthcheck"]["start_period"]
        for name, service in SERVICES.items()
        if "healthcheck" in service
    }
    assert graces == {
        "postgres": "300s",
        "minio": "60s",
        "kafka": "120s",
        "elasticsearch": "180s",
        "embedding": "300s",
        "parser": "300s",
        "api": "600s",
        "worker": "600s",
    }


def test_restart_policy_keeps_single_container_self_healing() -> None:
    """除一次性迁移外，全部服务保持 unless-stopped，单容器崩溃仍能自愈。"""
    assert {name: service.get("restart") for name, service in SERVICES.items()} == {
        "postgres": "unless-stopped",
        "minio": "unless-stopped",
        "kafka": "unless-stopped",
        "elasticsearch": "unless-stopped",
        "embedding": "unless-stopped",
        "parser": "unless-stopped",
        "migrate": "no",
        "api": "unless-stopped",
        "worker": "unless-stopped",
    }


def test_compose_up_keeps_migration_and_middleware_conditions() -> None:
    """API 仅依赖迁移完成，Worker 依赖迁移及全部中间件健康。"""
    assert list(SERVICES["api"]["depends_on"]) == ["migrate"]
    assert SERVICES["api"]["depends_on"]["migrate"]["condition"] == (
        "service_completed_successfully"
    )
    worker_depends = SERVICES["worker"]["depends_on"]
    assert worker_depends["migrate"]["condition"] == "service_completed_successfully"
    for middleware in ("minio", "kafka", "elasticsearch", "embedding", "parser"):
        assert worker_depends[middleware]["condition"] == "service_healthy"


class _ProdComposeLoader(yaml.SafeLoader):
    """支持解析 docker-compose.prod.yml 中 `!reset` 标签的安全 YAML 加载器。"""


def _construct_reset(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    """将 Compose `!reset` 标签节点解析为对应 Python 值。"""
    if isinstance(node, yaml.ScalarNode):
        val = loader.construct_scalar(node)
        return None if val in ("null", "~", "") else val
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return None


_ProdComposeLoader.add_constructor("!reset", _construct_reset)


def test_production_hardening_limits_and_security_options() -> None:
    """校验单一镜像构建、全容器日志轮转、内存限制、安全选项与容器资源边界。"""
    assert SERVICES["migrate"]["build"]["target"] == "app"
    assert SERVICES["embedding"]["build"]["target"] == "embedding"
    assert SERVICES["parser"]["build"]["target"] == "parser"
    assert SERVICES["elasticsearch"]["build"]["dockerfile"] == "Dockerfile.elasticsearch"
    assert "build" not in SERVICES["api"] and "build" not in SERVICES["worker"]
    for name, service in SERVICES.items():
        log_cfg = service["logging"]
        assert log_cfg["driver"] == "json-file", name
        assert log_cfg["options"] == {"max-size": "50m", "max-file": "5"}, name
        assert "mem_limit" in service, name
        assert "stop_grace_period" in service, name
        assert "no-new-privileges:true" in service.get("security_opt", []), name
    for name in ("migrate", "api", "worker", "embedding", "parser"):
        service = SERVICES[name]
        assert service.get("init") is True, name
        assert service.get("cap_drop") == ["ALL"], name
        assert int(service.get("pids_limit", 0)) >= 128, name
        assert service.get("tmpfs"), name


def test_prod_override_isolates_network_and_binds_api_for_bridge_proxy() -> None:
    """生产隔离覆盖必须收敛中间件端口、清空代理并让 API 监听 0.0.0.0 以接通端口映射。"""
    prod = yaml.load(
        (PROJECT / "docker-compose.prod.yml").read_text(encoding="utf-8"), Loader=_ProdComposeLoader
    )
    services = prod["services"]
    for middleware in ("postgres", "minio", "kafka", "elasticsearch", "embedding", "parser"):
        assert services[middleware]["ports"] == [], middleware
    for app_svc in ("migrate", "api", "worker"):
        assert services[app_svc]["network_mode"] is None, app_svc
        assert "ecom-net" in services[app_svc]["networks"], app_svc
        env = services[app_svc]["environment"]
        assert env["HTTP_PROXY"] == "" and env["HTTPS_PROXY"] == "" and env["NO_PROXY"] == "", (
            app_svc
        )
    assert services["api"]["ports"] == ["127.0.0.1:18080:18080"]
    api_cmd = services["api"]["command"]
    assert api_cmd[api_cmd.index("--host") + 1] == "0.0.0.0"
    assert "--proxy-headers" in api_cmd
    assert "--timeout-graceful-shutdown" in api_cmd
    assert "replicas" in services["worker"]["deploy"]


def test_wsl_compose_uses_host_network_and_loopback_middleware() -> None:
    """基础 WSL2 Compose 必须保持应用容器宿主机网络与中间件仅回环绑定。"""
    for app_svc in ("migrate", "api", "worker"):
        assert SERVICES[app_svc].get("network_mode") == "host", app_svc
    for middleware in ("postgres", "minio", "kafka", "elasticsearch", "embedding", "parser"):
        ports = SERVICES[middleware].get("ports", [])
        assert ports, middleware
        for mapping in ports:
            assert str(mapping).startswith("127.0.0.1:"), (middleware, mapping)


def test_dockerignore_excludes_local_tests_docs_and_secrets() -> None:
    """生产构建上下文必须排除本地测试、文档、私有数据与环境密钥。"""
    entries = {
        line.strip()
        for line in (PROJECT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    required = {"tests", "docs", "evals/tests", ".env", ".env.*", "data"}
    missing = required - entries
    assert not missing, f".dockerignore 缺少必要排除项：{sorted(missing)}"
