"""数据库维护与播种仓储：建库/隔离恢复、备份快照、测试夹具与业务合成数据的 SQL 适配。"""

from __future__ import annotations

import hashlib
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from taozhi.domain.passwords import hash_password
from taozhi.infrastructure.knowledge.ingest import split
from taozhi.infrastructure.persistence import admin_repo
from taozhi.infrastructure.persistence.database import (
    as_jsonb,
    database_connection,
)
from taozhi.infrastructure.persistence.document_repo import index_mentions
from taozhi.infrastructure.persistence.job_repo import generate_id

TEMPLATE = [
    ("商品产品部", ["商品资料组", "产品适配组"]),
    ("电商运营部", ["店铺运营组", "内容营销组"]),
    ("客服售后部", ["售前客服组", "售后服务组"]),
    ("采购供应链部", ["采购组", "仓储物流组"]),
    ("财务综合部", ["财务组", "行政组"]),
]


def ensure_organization(conn: Any, tenant: str, name: str) -> dict[str, str]:
    """为公司建立部门与小组两级组织架构，并返回名称到节点的映射。

    Args:
        conn: 数据库连接。
        tenant: 租户标识。
        name: 公司根节点名称。

    Returns:
        组织节点名称到标识的映射。
    """
    root = admin_repo.node_id(tenant, "公司")
    conn.execute(
        "INSERT INTO org_nodes(id,tenant_id,name,kind) VALUES(%s,%s,%s,'company') ON CONFLICT(id) DO NOTHING",
        (root, tenant, name),
    )
    nodes = {"公司": root}
    for department, teams in TEMPLATE:
        dep = admin_repo.node_id(tenant, department)
        nodes[department] = dep
        conn.execute(
            "INSERT INTO org_nodes(id,tenant_id,parent_id,name,kind) "
            "VALUES(%s,%s,%s,%s,'department') ON CONFLICT(id) DO NOTHING",
            (dep, tenant, root, department),
        )
        for team in teams:
            nid = admin_repo.node_id(tenant, team)
            nodes[team] = nid
            conn.execute(
                "INSERT INTO org_nodes(id,tenant_id,parent_id,name,kind) "
                "VALUES(%s,%s,%s,%s,'team') ON CONFLICT(id) DO NOTHING",
                (nid, tenant, dep, team),
            )
    return nodes


def insert_document(
    conn: Any,
    tenant: str,
    creator: str,
    did: str,
    title: str,
    body: str,
    node: str,
    scope: str = "company",
    level: int = 1,
    state: str = "published",
    version: int = 1,
) -> None:
    """写入一篇文档及其版本、切片与提及索引。

    Args:
        conn: 数据库连接。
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
    conn.execute(
        "INSERT INTO documents(id,tenant_id,node_id,creator_id,title,scope,level,ai_allowed,"
        "download_allowed,state,current_version) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT(id) DO NOTHING",
        (did, tenant, node, creator, title, scope, level, level < 3, level == 1, state, version),
    )
    conn.execute(
        "INSERT INTO document_versions(tenant_id,document_id,version,title,body,content_hash,"
        "created_by,policy) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (
            tenant,
            did,
            version,
            title,
            body,
            hashlib.sha256(body.encode()).hexdigest(),
            creator,
            as_jsonb({"node_id": node, "scope": scope, "level": level}),
        ),
    )
    chunks = split([(0, body)], did, version)
    for chunk in chunks:
        conn.execute(
            "INSERT INTO chunks(id,tenant_id,document_id,version,ordinal,page,text) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (chunk["id"], tenant, did, version, chunk["ordinal"], chunk["page"], chunk["text"]),
        )
    index_mentions(conn, tenant, did, version, chunks)


def seed_test_database(corpus: dict[str, list[dict]]) -> None:
    """初始化测试库：企业租户、四种现有身份账号与密级样文档。

    Args:
        corpus: 文档标识到切片列表的映射，供样本文档正文使用。
    """
    with database_connection() as conn:
        tenant = "tenant_test"
        conn.execute(
            "INSERT INTO tenants(id,code,name,mode) VALUES(%s,'mofa','手机配件电商 · 演示企业','test') "
            "ON CONFLICT(id) DO NOTHING",
            (tenant,),
        )
        nodes = ensure_organization(conn, tenant, "手机配件电商 · 演示企业")
        users: dict[str, str] = {}
        hashed = hash_password("123456", "test")
        for username, display, admin in [
            ("admin", "系统管理员", True),
            ("staff", "运营员工", False),
            ("leader", "运营组长", False),
            ("boss", "公司老板", False),
        ]:
            existing = admin_repo.find_user_by_username(conn, tenant, username)
            user = existing["id"] if existing else generate_id("user")
            users[username] = user
            conn.execute(
                "INSERT INTO users(id,tenant_id,username,display_name,password_hash,system_admin,"
                "must_change) VALUES(%s,%s,%s,%s,%s,%s,false) ON CONFLICT(tenant_id,username) DO NOTHING",
                (user, tenant, username, display, hashed, admin),
            )
        for user, node, role in [
            (users["staff"], nodes["店铺运营组"], "employee"),
            (users["leader"], nodes["店铺运营组"], "leader"),
            (users["boss"], nodes["公司"], "boss"),
        ]:
            conn.execute(
                "INSERT INTO memberships(tenant_id,user_id,node_id,role) VALUES(%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (tenant, user, node, role),
            )
        for did, chunks in corpus.items():
            insert_document(
                conn,
                tenant,
                users["boss"],
                "test_" + did,
                chunks[0].get("doc_name", "商品资料"),
                "\n".join(x["text"] for x in chunks),
                nodes["公司"],
            )
        samples = [
            (
                "company",
                "企业数据安全与文档密级分级规范",
                "全员遵守企业信息安全准则。员工依岗位授权读取已获准商品资料；组长负责本部门业务审核与文档初审；"
                "老板审批跨部门及三级机密授权；管理员负责系统底层与账号运维。",
                "公司",
                "company",
                1,
            ),
            (
                "team",
                "店铺运营组日常业务作业指导书",
                "店铺运营组负责电商各渠道商品详情维护、上架参数核验与客户售前咨询支持。"
                "日常作业必须严格引用官方核准规格，杜绝臆测适配型号或夸大售后承诺。",
                "店铺运营组",
                "org",
                1,
            ),
            (
                "leader",
                "电商运营组工作职责与内容发布审核规范",
                "运营组长全面负责本组日常运营内容与上架文档的二级合规复核。"
                "遇跨部门供应链或涉保修例外事项，应发起跨部门协同审批。",
                "店铺运营组",
                "org",
                2,
            ),
            (
                "procurement",
                "供应链采购协同与供应商日常管理指引",
                "采购组负责品牌官方配件及核心耗材供应商对接、准入资质审核与出厂批次抽检。"
                "非本组经办人员查阅进货明细及供应商底价需单独授权。",
                "采购组",
                "org",
                2,
            ),
            (
                "boss",
                "企业经营战略与核心商业秘密保护规定",
                "公司核心经营指标、战略采购底价协议及关键供应商股权合作事宜归属三级核心商业秘密，"
                "由企业法定代表人统一管理，严格禁止向未经审核的第三方外部模型出境传输。",
                "公司",
                "company",
                3,
            ),
        ]
        for tag, title, body, node, scope, level in samples:
            insert_document(
                conn,
                tenant,
                users["boss"],
                "test_doc_" + tag,
                title,
                body,
                nodes[node],
                scope,
                level,
            )


def provision_database(dsn: str, admin_dsn: str | None = None) -> None:
    """确保目标库存在、撤销 PUBLIC 连接权限并安装 pgvector 扩展。

    Args:
        dsn: 目标库连接串。
        admin_dsn: 管理库连接串；缺省时基于目标 DSN 改连 postgres 库。
    """
    parts = conninfo_to_dict(dsn)
    dbname = parts.get("dbname", "")
    admin_dsn = admin_dsn or make_conninfo(**{**parts, "dbname": "postgres"})
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            if dbname and not database_exists(admin, dbname):
                create_database(admin, dbname, parts.get("user", "postgres"))
                revoke_public_connect(admin, dbname)
    except psycopg.Error:
        pass
    with psycopg.connect(dsn, autocommit=True) as target:
        ensure_vector_extension(target)


def database_exists(conn: Any, name: str) -> bool:
    """判断数据库是否已存在。"""
    return bool(conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone())


def create_database(conn: Any, name: str, owner: str) -> None:
    """创建数据库并指定所有者。"""
    conn.execute(
        sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(name), sql.Identifier(owner))
    )


def revoke_public_connect(conn: Any, name: str) -> None:
    """撤销 PUBLIC 对新数据库的连接权限。"""
    conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))


def drop_database(conn: Any, name: str) -> None:
    """删除指定数据库。"""
    conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def ensure_vector_extension(conn: Any) -> None:
    """确保 pgvector 扩展已安装。"""
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")


def export_snapshot(conn: Any) -> str:
    """在 REPEATABLE READ 只读事务内导出快照标识，供 pg_dump 与签名查询共享。

    Args:
        conn: 已处于备份事务中的数据库连接。

    Returns:
        快照标识字符串。
    """
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    (snapshot,) = conn.execute("SELECT pg_export_snapshot()").fetchone()
    return snapshot


def prepare_signature_session(conn: Any) -> None:
    """把会话级输出格式固定为 UTC/ISO，保证表签名可跨环境复现。"""
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
    conn.execute("SET LOCAL IntervalStyle TO 'iso_8601'")
    conn.execute("SET LOCAL extra_float_digits TO 3")
    conn.execute("SET LOCAL bytea_output TO 'hex'")


def list_signature_tables(conn: Any) -> list[tuple[str, str]]:
    """按 schema、表名排序列出参与签名校验的普通表。

    Args:
        conn: 数据库连接。

    Returns:
        (schema 名, 表名) 元组列表，排除系统表与扩展表。
    """
    return conn.execute("""
        SELECT n.nspname, c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE c.relkind='r' AND n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
          AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass
                          AND d.objid=c.oid AND d.deptype='e')
        ORDER BY n.nspname, c.relname
    """).fetchall()
