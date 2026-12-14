"""企业数据库初始化（迁移建表）、测试夹具建库与企业账号准备。"""

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from taozhi.config import load_config, resolve_env_file, resolve_runtime_dir
from taozhi.domain.passwords import hash_password
from taozhi.infrastructure.persistence import admin_repo, maintenance_repo


def organization(c, tenant, name):
    """为公司建立部门与小组两级组织架构，并返回名称到节点的映射。

    Args:
        c: 数据库连接。
        tenant: 租户标识。
        name: 公司根节点名称。

    Returns:
        组织节点名称到标识的映射。
    """
    return maintenance_repo.ensure_organization(c, tenant, name)


def add_doc(
    c,
    tenant,
    creator,
    did,
    title,
    body,
    node,
    scope="company",
    level=1,
    state="published",
    version=1,
):
    """写入一篇文档及其版本、切片与提及索引。

    Args:
        c: 数据库连接。
        tenant: 租户标识。
        creator: 创建人标识。
        did: 文档标识。
        title: 文档标题。
        body: 文档正文。
        node: 归属组织节点。
        scope: 可见范围。
        level: 密级。
        state: 文档状态。
        version: 版本号。
    """
    maintenance_repo.insert_document(
        c, tenant, creator, did, title, body, node, scope, level, state, version
    )


def corpus():
    """读取 data/index/chunks.json 并按文档分组。

    Returns:
        文档标识到切片列表的映射。
    """
    path = ROOT / "data/index/chunks.json"
    groups = {}
    for chunk in json.loads(path.read_text()) if path.exists() else []:
        groups.setdefault(chunk["doc_id"], []).append(chunk)
    return groups


def seed_test():
    """初始化测试库：企业租户、四种身份账号与密级样文档（仅 test 模式，供在线验收使用）。"""
    if load_config().mode != "test":
        raise RuntimeError("测试初始化仅允许测试环境")
    maintenance_repo.seed_test_database(corpus())
    print("演示企业与四种现有正式账号已初始化")


def bootstrap_owner():
    """为缺少老板的租户创建 owner 账号，并把一次性口令写入运行时目录。"""

    def _credential():
        """生成一次性老板口令及其哈希。"""
        password = secrets.token_urlsafe(20)
        return password, hash_password(password, "production")

    def _write_credential(item):
        """把一次性老板凭据写入运行时私有目录，失败时随事务一起回滚。"""
        path = resolve_runtime_dir() / ("bootstrap-owner-" + item["tenant_code"] + ".json")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(
            json.dumps(
                {
                    "username": "owner",
                    "password": item["password"],
                    "user_id": item["user_id"],
                    "tenant_code": item["tenant_code"],
                },
                ensure_ascii=False,
            )
        )
        path.chmod(0o600)

    admin_repo.bootstrap_missing_owners(_credential, _write_credential)
    print("首次老板身份已初始化，凭据已写入运行时目录")


def _load_cfg_for_env(env_path: Path):
    """在临时切换 ECOM_ENV_FILE 的情况下加载配置。

    Args:
        env_path: 环境配置文件路径。

    Returns:
        解析后的配置对象。
    """
    prev = os.environ.get("ECOM_ENV_FILE")
    os.environ["ECOM_ENV_FILE"] = str(env_path)
    try:
        return load_config()
    finally:
        if prev is None:
            os.environ.pop("ECOM_ENV_FILE", None)
        else:
            os.environ["ECOM_ENV_FILE"] = prev


def provision():
    """针对已运行的 PostgreSQL（如 Docker postgres 服务）执行建库（如权限允许）与 Alembic 迁移。"""
    env_files = (
        [Path(os.environ["ECOM_ENV_FILE"])]
        if os.environ.get("ECOM_ENV_FILE")
        else [resolve_env_file(os.environ.get("ECOM_MODE", "production"))]
    )
    if not env_files[0].is_file():
        raise RuntimeError(
            f"未找到环境配置文件：{env_files[0]}（请检查 .env 或设置 ECOM_ENV_FILE）"
        )
    for env_path in env_files:
        env = {**os.environ, "ECOM_ENV_FILE": str(env_path), "PYTHONPATH": str(ROOT / "src")}
        cfg = _load_cfg_for_env(env_path)
        maintenance_repo.provision_database(cfg.dsn, os.environ.get("ECOM_PG_ADMIN_DSN"))
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
            cwd=ROOT,
            env=env,
            check=True,
        )
    print("PostgreSQL 数据库结构与迁移已就绪")


def quick_passwords():
    """内网快捷登录：把本企业全部在用账号口令统一设为 ECOM_QUICK_LOGIN_PASSWORD。

    仅在 ECOM_QUICK_LOGIN=true 且已配置 ECOM_QUICK_LOGIN_PASSWORD 时执行；该口令为弱口令，
    仅供内网演示与验收，上线公网前必须重新为每个账号设置强口令。
    """
    cfg = load_config()
    if not cfg.quick_login or not cfg.quick_login_password:
        raise SystemExit("需同时开启 ECOM_QUICK_LOGIN 并配置 ECOM_QUICK_LOGIN_PASSWORD")
    hashed = hash_password(cfg.quick_login_password, cfg.mode, allow_weak=True)
    usernames = admin_repo.reset_tenant_passwords(cfg.tenant_code, hashed)
    if usernames is None:
        raise SystemExit("未找到企业租户 code=" + cfg.tenant_code)
    for username in usernames:
        print("  已重置快捷登录口令：" + username)
    print("快捷登录默认口令已生效，共 " + str(len(usernames)) + " 个在用账号")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="企业数据库初始化与账号准备")
    parser.add_argument("command", choices=("provision", "bootstrap-owner", "quick-passwords"))
    args = parser.parse_args()
    {
        "provision": provision,
        "bootstrap-owner": bootstrap_owner,
        "quick-passwords": quick_passwords,
    }[args.command]()
