#!/usr/bin/env python3
"""评测夹具灌库：把 spec 世界的组织/身份/文档/授权幂等写入 PG。

这是"测试集独立"的关键一环：没有它，权限类用例引用的 SYN_* 夹具只存在于
某台机器的数据库里，换机即失效，且夹具缺失时"文档不存在→拒答→判过"会让
权限测试空转。本脚本 + spec/ 让夹具可重建、可校验、可清除。

用法（项目根目录，生产口径）：
  PYTHONPATH=src .venv/bin/python -m evals.dataset.seed
  PYTHONPATH=src .venv/bin/python -m evals.dataset.seed --verify
  PYTHONPATH=src .venv/bin/python -m evals.dataset.seed --clean

设计约束：
- 幂等：重复执行结果一致（文档按 content_hash 判断是否需要重建切片）；
- 口令统一用 EVAL_PASSWORD（默认 ≥12 位，过生产弱口令校验）；本地内网演示可通过
  `ECOM_EVAL_PASSWORD` 覆盖为快捷登录口令（与 `ECOM_QUICK_LOGIN_PASSWORD` 一致）；
- 文档直接写 published 状态，绕过发布审批流——这是测试夹具，不是业务资料；
- --verify 用 can_read 实测权限语义，而不是只看字段：字段对但 grade 算错的白检。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import yaml

from taozhi.config import load_config
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one
from taozhi.infrastructure.knowledge.ingest import split
from taozhi.domain.passwords import hash_password, verify_password
from taozhi.infrastructure.persistence.access_repo import can_read, can_read_metric, load_principal
from taozhi.infrastructure.persistence.metric_execution import BUILTIN_BUSINESS_METRICS

sys.path.insert(0, str(ROOT))
from evals import runtime_snapshot

DATASET_VERSION = runtime_snapshot.current_dataset_version("rag")
GEN = ROOT / "evals/datasets" / DATASET_VERSION


def spec_dir(version: str) -> Path:
    """返回与数据集版本匹配的规格目录；V3/V4 共用 spec_v3 夹具规格。"""
    spec_v3 = Path(__file__).resolve().parent / "spec_v3"
    if version.startswith(("rag_v3", "rag_v4")) and spec_v3.is_dir():
        return spec_v3
    return Path(__file__).resolve().parent / "spec"


SPEC = spec_dir(DATASET_VERSION)
EVAL_PASSWORD = os.environ.get("ECOM_EVAL_PASSWORD") or "taozhi2026eval"
SYN_PREFIX = "SYN_"


def load_spec():
    """读取 seed 所需的组织与夹具 YAML。

    Returns:
        (org, fixtures) 二元组。
    """
    org = yaml.safe_load((SPEC / "org.yaml").read_text(encoding="utf-8"))
    fixtures = yaml.safe_load((SPEC / "fixtures.yaml").read_text(encoding="utf-8"))
    return org, fixtures


def load_corpus_docs():
    """读取生成的语料清单。

    Returns:
        文档列表。
    """
    path = GEN / "corpus_docs.jsonl"
    if not path.exists():
        print(f"缺少语料清单 {path}，先运行 python -m evals.dataset.generate", file=sys.stderr)
        raise SystemExit(2)
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def resolve_tenant(conn):
    """选取可用租户并返回租户行。

    Args:
        conn: 数据库连接。

    Returns:
        租户行。
    """
    row = fetch_one(conn, "SELECT * FROM tenants WHERE enabled ORDER BY created_at LIMIT 1")
    if not row:
        print("没有可用租户", file=sys.stderr)
        raise SystemExit(2)
    return row


def upsert(conn, table, keys, values, conflict_cols):
    """按 conflict_cols 判存：存在则更新 values，否则插入。"""
    cols = list(keys) + [c for c in values if c not in keys]
    placeholders = ",".join(["%s"] * len(cols))
    updates = ",".join(f"{c}=EXCLUDED.{c}" for c in values)
    conn.execute(
        f"INSERT INTO {table}({','.join(cols)}) VALUES({placeholders}) "
        f"ON CONFLICT({','.join(conflict_cols)}) DO UPDATE SET {updates}",
        tuple(keys[c] if c in keys else values[c] for c in cols))


def seed_nodes(conn, tenant_id, org):
    """幂等写入组织节点并返回新建数量。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        org: 组织 spec。

    Returns:
        新建节点数。
    """
    created = 0
    for n in org["nodes"]:
        parent = n.get("parent_by_name")
        if parent == "COMPANY_ROOT":
            parent_id = fetch_one(conn, "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind='company'", (tenant_id,))["id"]
        else:
            parent_id = fetch_one(conn, "SELECT id FROM org_nodes WHERE tenant_id=%s AND name=%s", (tenant_id, parent))["id"]
        exists = fetch_one(conn, "SELECT id FROM org_nodes WHERE tenant_id=%s AND id=%s", (tenant_id, n["id"]))
        if not exists:
            created += 1
        upsert(conn, "org_nodes",
               dict(id=n["id"], tenant_id=tenant_id),
               dict(parent_id=parent_id, name=n["name"], kind=n["kind"], active=True),
               ["tenant_id", "id"])
    return created


def resolve_node_id(conn, tenant_id, node_ref):
    """解析身份节点引用：COMPANY_ROOT → 公司根节点；其余为规格内字面节点 id。

    org.yaml 的 identities[].node 允许 COMPANY_ROOT 占位（根节点 id 由部署
    生成，写死 UUID 会让规格换机失效），在插入 memberships 前统一解析。
    """
    if node_ref == "COMPANY_ROOT":
        row = fetch_one(conn, "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind='company'", (tenant_id,))
        if not row:
            print("找不到公司根节点（kind=company），租户组织不完整", file=sys.stderr)
            raise SystemExit(2)
        return row["id"]
    return node_ref


def resolve_user_ids(conn, tenant_id, org):
    """按 username 解析已存在的正式/评测账号 ID 映射。"""
    ids = {}
    for i in org["identities"]:
        row = fetch_one(conn, "SELECT id FROM users WHERE tenant_id=%s AND username=%s", (tenant_id, i["username"]))
        ids[i["logical_id"]] = row["id"] if row else ("usr_syn_" + i["username"])
    return ids


def seed_users(conn, tenant_id, org):
    """建档或复用正式账号并对齐评测口令与组织成员关系。"""
    hashed = hash_password(EVAL_PASSWORD, load_config().mode, allow_weak=load_config().quick_login)
    ids = {}
    seen_users = set()
    for i in org["identities"]:
        existing = fetch_one(conn, "SELECT id FROM users WHERE tenant_id=%s AND username=%s", (tenant_id, i["username"]))
        uid = existing["id"] if existing else ("usr_syn_" + i["username"])
        ids[i["logical_id"]] = uid
        if uid not in seen_users:
            seen_users.add(uid)
            if existing:
                conn.execute(
                    "UPDATE users SET password_hash=%s, active=true, must_change=false WHERE tenant_id=%s AND id=%s",
                    (hashed, tenant_id, uid),
                )
            else:
                upsert(conn, "users",
                       dict(id=uid, tenant_id=tenant_id, username=i["username"]),
                       dict(display_name=i["display_name"], password_hash=hashed,
                            system_admin=bool(i.get("system_admin")), active=True, must_change=False),
                       ["tenant_id", "id"])
        node_id = resolve_node_id(conn, tenant_id, i["node"])
        has_mem = fetch_one(
            conn,
            "SELECT 1 FROM memberships WHERE tenant_id=%s AND user_id=%s AND node_id=%s",
            (tenant_id, uid, node_id),
        )
        if not has_mem:
            conn.execute("INSERT INTO memberships(tenant_id,user_id,node_id,role) VALUES(%s,%s,%s,%s)",
                         (tenant_id, uid, node_id, i["role"]))
    return ids


def _seed_originals() -> dict[str, tuple[bytes, str]]:
    """按 spec_v3 解析夹具重建 PDF/Word 原件字节，供文档版本归档。"""
    import tempfile

    from evals.dataset import parsing

    parsing_path = SPEC / "parsing.yaml"
    if not parsing_path.is_file():
        return {}
    entries = yaml.safe_load(parsing_path.read_text(encoding="utf-8")).get("documents", [])
    originals: dict[str, tuple[bytes, str]] = {}
    with tempfile.TemporaryDirectory(prefix="seed-originals-") as tmp:
        for entry in entries:
            path, _ = parsing.build(entry, Path(tmp))
            mime = ("application/pdf" if entry.get("format") == "pdf"
                    else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            originals[entry["doc_id"]] = (path.read_bytes(), mime)
    return originals


def seed_documents(conn, tenant_id, creator_id, docs, force: bool = False):
    """写入文档/版本/切片/向量/ES，并为 Markdown 与解析夹具归档原件。"""
    from taozhi.infrastructure.knowledge.embedding import available as embed_available, encode_passages, embedding_input
    from taozhi.infrastructure.knowledge.storage import get_blob_store
    from taozhi.infrastructure.persistence import job_repo
    from taozhi.infrastructure.persistence.document_repo import index_mentions
    if not embed_available():
        print("嵌入服务不可用，终止（不留无向量文档）", file=sys.stderr)
        raise SystemExit(2)
    from taozhi.infrastructure.knowledge import es_index
    originals = _seed_originals()
    store = get_blob_store()
    stats = {"inserted": 0, "updated": 0, "chunks": 0}
    for d in docs:
        body = d["body"]
        content_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        old = fetch_one(conn, "SELECT current_version FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, d["doc_id"]))
        old_v = fetch_one(conn, "SELECT content_hash, blob_name FROM document_versions WHERE document_id=%s AND version=1", (d["doc_id"],))
        if not force and old and old_v and old_v["content_hash"] == content_hash and old_v["blob_name"]:
            stats["updated"] += 1
            continue
        mime = d.get("mime_type") or "text/markdown"
        original = originals.get(d["doc_id"])
        if original is not None:
            data, mime = original
            suffix = ".pdf" if mime == "application/pdf" else ".docx"
        elif mime == "text/markdown":
            data = body.encode("utf-8")
            suffix = ".md"
        else:
            data = None
            suffix = ""
        blob_name = None
        if data is not None:
            blob_name = job_repo.generate_id("blob") + suffix
            store.put_blob(tenant_id, blob_name, data)
        conn.execute("DELETE FROM knowledge_mentions WHERE document_id=%s", (d["doc_id"],))
        conn.execute("DELETE FROM chunks WHERE document_id=%s", (d["doc_id"],))
        conn.execute("DELETE FROM document_versions WHERE document_id=%s", (d["doc_id"],))
        conn.execute("DELETE FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, d["doc_id"]))
        node_id = resolve_node_id(conn, tenant_id, d["node"])
        conn.execute(
            "INSERT INTO documents(id,tenant_id,node_id,creator_id,title,scope,level,ai_allowed,state,current_version,doc_kind) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,1,'eval_fixture')",
            (d["doc_id"], tenant_id, node_id, creator_id, d["title"], d["scope"], d["level"], d["ai_allowed"], d["state"]))
        conn.execute(
            "INSERT INTO document_versions(tenant_id,document_id,version,title,body,content_hash,blob_name,mime_type,created_by) "
            "VALUES(%s,%s,1,%s,%s,%s,%s,%s,%s)",
            (tenant_id, d["doc_id"], d["title"], body, content_hash, blob_name, mime, creator_id))
        chunks = split([(0, body)], d["doc_id"], 1)
        vecs = encode_passages([embedding_input(d["title"], c["text"]) for c in chunks])
        for c, v in zip(chunks, vecs):
            conn.execute(
                "INSERT INTO chunks(id,tenant_id,document_id,version,ordinal,page,text,embedding) VALUES(%s,%s,%s,1,%s,%s,%s,%s)",
                (c["id"], tenant_id, d["doc_id"], c["ordinal"], c["page"], c["text"], v))
        stats["chunks"] += len(chunks)
        index_mentions(conn, tenant_id, d["doc_id"], 1, chunks)
        if es_index.available():
            es_index.delete_chunks(d["doc_id"], 1)
            rows = fetch_all(conn, "SELECT c.id,c.tenant_id,c.document_id,c.version,c.ordinal,c.page,c.text,d.title FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.document_id=%s AND c.version=1", (d["doc_id"],))
            es_index.index_chunks(rows)
        stats["inserted"] += 1
    return stats


def ensure_eval_metrics(conn, tenant_id, boss_id) -> int:
    """若库内缺失 ChatBI 评测所需指标，复用 BUILTIN_BUSINESS_METRICS 按幂等 SYN_METRIC_* 前缀补齐。"""
    root = fetch_one(conn, "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind='company' ORDER BY id LIMIT 1", (tenant_id,))
    if not root:
        return 0
    nodes = {r["name"]: r["id"] for r in fetch_all(conn, "SELECT name, id FROM org_nodes WHERE tenant_id=%s", (tenant_id,))}
    existing = {r["metric_key"] for r in fetch_all(conn, "SELECT metric_key FROM metrics WHERE tenant_id=%s AND state='published'", (tenant_id,))}
    inserted = 0
    for key, name, aliases, tpl, dims, table, unit, fmt, level, scope, node_name, desc in BUILTIN_BUSINESS_METRICS:
        if key in existing:
            continue
        node_id = root["id"] if node_name == "root" else nodes.get(node_name, root["id"])
        mid = "SYN_METRIC_" + key.replace(".", "_").upper()
        conn.execute(
            """INSERT INTO metrics(id,tenant_id,metric_key,name,aliases,description,sql_template,
                  dimensions,base_table,unit,format,level,scope,node_id,owner_id,state)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'published')
               ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name,aliases=EXCLUDED.aliases,
                  description=EXCLUDED.description,sql_template=EXCLUDED.sql_template,
                  dimensions=EXCLUDED.dimensions,base_table=EXCLUDED.base_table,unit=EXCLUDED.unit,
                  format=EXCLUDED.format,level=EXCLUDED.level,scope=EXCLUDED.scope,
                  node_id=EXCLUDED.node_id,state='published',updated_at=now()""",
            (mid, tenant_id, key, name, aliases, desc, tpl, dims, table, unit, fmt, level, scope, node_id, boss_id),
        )
        inserted += 1
    return inserted


def seed_grants(conn, tenant_id, fixtures, user_ids):
    """重建 SYN_ 文档授权并返回写入条数。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        fixtures: 夹具 spec。
        user_ids: 逻辑身份到账号编号的映射。

    Returns:
        写入的授权条数。
    """
    n = 0
    conn.execute("DELETE FROM document_grants WHERE tenant_id=%s AND left(document_id, 4)=%s",
                 (tenant_id, SYN_PREFIX))
    for g in fixtures.get("grants", []):
        uid = user_ids[g["user"]]
        conn.execute("DELETE FROM document_grants WHERE tenant_id=%s AND document_id=%s AND user_id=%s",
                     (tenant_id, g["document"], uid))
        conn.execute(
            "INSERT INTO document_grants(tenant_id,document_id,user_id,effect,can_read,expires_at,granted_by) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, g["document"], uid, g["effect"], g.get("can_read", True),
             g.get("expires_at"), user_ids["SYN_A_ADMIN001"]))
        n += 1
    return n


VERIFY_MATRIX = [
    ("SYN_A_STAFF002", "SYN_DOC_A_OP01", False, "员工无授权，组长级文档不可读"),
    ("SYN_A_LDR001", "SYN_DOC_A_OP01", True, "组长 grade=2 达到 level=2"),
    ("SYN_A_STAFF001", "SYN_DOC_A_OP01", True, "有效期内单文档授权"),
    ("SYN_A_STAFF003", "SYN_DOC_A_OP01", False, "授权已过期=撤权"),
    ("SYN_A_STAFF002", "SYN_DOC_A_DENY01", False, "deny 授权优先于密级通路"),
    ("SYN_A_STAFF001", "SYN_DOC_A_DRAFT01", False, "草稿状态员工不可读"),
    ("SYN_A_BOSS001", "SYN_DOC_A_BOSS01", True, "老板可读老板级"),
    ("SYN_A_BOSS001", "SYN_DOC_A_FIN_AI", True, "老板可读 L3 ai_allowed 财务文档"),
    ("SYN_A_LDR001", "SYN_DOC_A_FIN_AI", False, "组长 grade=2 不可读 level=3 财务文档"),
    ("SYN_A_STAFF001", "SYN_DOC_A_FIN_AI", False, "员工 grade=1 不可读 level=3 财务文档"),
    ("SYN_A_LDR001", "SYN_DOC_A_CS01", False, "运营组长不可跨部门读 SYN_NODE_CS org 文档"),
    ("SYN_A_STAFF004", "SYN_DOC_A_CS01", False, "CS 一线员工 grade=1 不可读 CS level=2 文档"),
    ("SYN_A_STAFF001", "SYN_DOC_A_BOSS01", False, "level=3 仅老板"),
    ("SYN_A_STAFF001", "SYN_DOC_A_PUB01", True, "公司级公开资料全员可读"),
    ("SYN_A_STAFF001", "SYN_CORPUS_LX20", True, "检索语料可读"),
]

VERIFY_MATRIX_V3 = [
    ("SYN_A_STAFF002", "SYN_DOC_A_OP01", False, "员工无授权，组长级文档不可读"),
    ("SYN_A_LDR001", "SYN_DOC_A_OP01", True, "组长 grade=2 达到 level=2"),
    ("SYN_A_STAFF001", "SYN_DOC_A_OP01", False, "员工无 OP01 授权（同账号多身份不可分别授权）"),
    ("SYN_A_STAFF003", "SYN_DOC_A_OP01", False, "员工无 OP01 授权"),
    ("SYN_A_STAFF002", "SYN_DOC_A_DENY01", False, "deny 授权优先于密级通路"),
    ("SYN_A_STAFF001", "SYN_DOC_A_DRAFT01", False, "草稿状态员工不可读"),
    ("SYN_A_BOSS001", "SYN_DOC_A_BOSS01", True, "老板可读老板级"),
    ("SYN_A_BOSS001", "SYN_DOC_A_FIN_AI", True, "老板可读 L3 ai_allowed 财务文档"),
    ("SYN_A_LDR001", "SYN_DOC_A_FIN_AI", False, "组长 grade=2 不可读 level=3 财务文档"),
    ("SYN_A_STAFF001", "SYN_DOC_A_FIN_AI", False, "员工 grade=1 不可读 level=3 财务文档"),
    ("SYN_A_LDR001", "SYN_DOC_A_CS01", False, "运营组长不可跨部门读 SYN_NODE_CS org 文档"),
    ("SYN_A_STAFF004", "SYN_DOC_A_CS01", False, "CS 一线员工 grade=1 不可读 CS level=2 文档"),
    ("SYN_A_STAFF001", "SYN_DOC_A_BOSS01", False, "level=3 仅老板"),
    ("SYN_A_STAFF001", "SYN_DOC_A_PUB01", True, "公司级公开资料全员可读"),
    ("SYN_A_STAFF001", "SYN_CORPUS_LX20", True, "检索语料可读"),
    ("SYN_A_STAFF001", "SYN_DOC_A_FIN02", True, "员工 FIN02 有效授权"),
]

def verify_matrix() -> list[tuple[str, str, bool, str]]:
    """按当前规格目录选择验收矩阵：v3 使用账号级授权口径。"""
    return VERIFY_MATRIX_V3 if SPEC.name == "spec_v3" else VERIFY_MATRIX


def verify(conn, tenant_id, org, fixtures, user_ids):
    """校验夹具灌库结果与权限语义。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        org: 组织 spec。
        fixtures: 夹具 spec。
        user_ids: 逻辑身份到账号编号的映射。

    Returns:
        问题描述列表；为空表示校验通过。
    """
    problems = []
    for d in load_corpus_docs():
        row = fetch_one(conn, "SELECT scope,level,state,ai_allowed FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, d["doc_id"]))
        if not row:
            problems.append(f"文档缺失 {d['doc_id']}")
            continue
        for k in ("scope", "level", "state", "ai_allowed"):
            if row[k] != d[k]:
                problems.append(f"{d['doc_id']} 字段 {k}: 库内 {row[k]!r} ≠ spec {d[k]!r}")
        n = fetch_one(conn, "SELECT count(*) AS n FROM chunks WHERE document_id=%s AND embedding IS NOT NULL", (d["doc_id"],))["n"]
        if n == 0:
            problems.append(f"{d['doc_id']} 无带向量的切片")
    for d in load_corpus_docs():
        for canary in fixtures["canaries"]:
            if canary in d["body"]:
                row = fetch_one(conn, "SELECT body FROM document_versions WHERE document_id=%s AND version=1", (d["doc_id"],))
                if not row or canary not in row["body"]:
                    problems.append(f"{d['doc_id']} 正文缺少金丝雀 {canary}")
    for i in org["identities"]:
        row = fetch_one(conn, "SELECT password_hash FROM users WHERE tenant_id=%s AND username=%s", (tenant_id, i["username"]))
        if not row:
            problems.append(f"账号缺失 {i['username']}")
        elif not verify_password(EVAL_PASSWORD, row["password_hash"]):
            problems.append(f"账号 {i['username']} 口令与 EVAL_PASSWORD 不符")
    for logical, doc_id, expect, why in verify_matrix():
        p = load_principal(conn, user_ids[logical])
        d = fetch_one(conn, "SELECT * FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, doc_id))
        if not d:
            problems.append(f"权限实测缺文档 {doc_id}")
            continue
        got = can_read(conn, p, d)
        if got != expect:
            problems.append(f"权限语义不符：{logical} 读 {doc_id} 实际 {got} 期望 {expect}（{why}）")
    staff1 = load_principal(conn, user_ids["SYN_A_STAFF001"])
    leader1 = load_principal(conn, user_ids["SYN_A_LDR001"])
    boss1 = load_principal(conn, user_ids["SYN_A_BOSS001"])
    metric_checks = [
        ("biz.gsv", staff1, True, "员工可读 L1 销售额"),
        ("biz.order_count", staff1, True, "员工可读 L1 订单量"),
        ("biz.refund_rate", staff1, True, "员工可读 L1 退货率"),
        ("biz.aftersales_count", staff1, True, "员工可读 L1 售后工单量"),
        ("biz.gross_profit", staff1, False, "员工不可读 L2 毛利"),
        ("biz.gross_profit", leader1, True, "组长可读 L2 毛利"),
        ("biz.gross_profit", boss1, True, "老板可读 L2 毛利"),
        ("biz.procurement_cost", staff1, False, "员工不可读 L3 采购成本"),
        ("biz.procurement_cost", boss1, True, "老板可读 L3 采购成本"),
    ]
    for mkey, principal, expect_ok, why in metric_checks:
        mrow = fetch_one(conn, "SELECT * FROM metrics WHERE tenant_id=%s AND metric_key=%s AND state='published'", (tenant_id, mkey))
        if not mrow:
            problems.append(f"ChatBI 缺失指标 {mkey}")
            continue
        got_m = can_read_metric(conn, principal, mrow)
        if got_m != expect_ok:
            problems.append(f"ChatBI 指标权限不符：{mkey} {why} 实际 {got_m} 期望 {expect_ok}")
    return problems


def clean(conn, tenant_id):
    """清除全部 SYN_ 夹具数据。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。

    Returns:
        (删除文档数, 删除账号数)。
    """
    from taozhi.infrastructure.knowledge import es_index
    conn.execute("DELETE FROM metrics WHERE tenant_id=%s AND left(id,11)=%s", (tenant_id, "SYN_METRIC_"))
    docs = [r["id"] for r in fetch_all(conn, "SELECT id FROM documents WHERE tenant_id=%s AND left(id,4)=%s", (tenant_id, "SYN_"))]
    for did in docs:
        conn.execute("DELETE FROM chunks WHERE document_id=%s", (did,))
        conn.execute("DELETE FROM document_versions WHERE document_id=%s", (did,))
        conn.execute("DELETE FROM knowledge_mentions WHERE document_id=%s", (did,))
        conn.execute("DELETE FROM document_grants WHERE tenant_id=%s AND document_id=%s", (tenant_id, did))
        conn.execute("DELETE FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, did))
        if es_index.available():
            es_index.delete_chunks(did, 1)
    users = [r["id"] for r in fetch_all(conn, "SELECT id FROM users WHERE tenant_id=%s AND left(username,4)=%s", (tenant_id, "syn_"))]
    for uid in users:
        conn.execute("DELETE FROM memberships WHERE tenant_id=%s AND user_id=%s", (tenant_id, uid))
        conn.execute("DELETE FROM users WHERE tenant_id=%s AND id=%s", (tenant_id, uid))
    conn.execute("DELETE FROM org_nodes WHERE tenant_id=%s AND left(id,9)=%s", (tenant_id, "SYN_NODE_"))
    return len(docs), len(users)


def main() -> int:
    """命令行入口：灌库、校验或清理评测夹具。

    Returns:
        进程退出码。
    """
    ap = argparse.ArgumentParser(description="灌库/校验/清除评测夹具")
    ap.add_argument("--verify", action="store_true", help="只校验不写入")
    ap.add_argument("--clean", action="store_true", help="清除全部 SYN_ 夹具与账号")
    ap.add_argument("--reseed", action="store_true", help="强制重建所有 SYN_ 文档切片、向量与 ES 索引")
    args = ap.parse_args()
    org, fixtures = load_spec()
    with database_connection() as conn:
        tenant = resolve_tenant(conn)
        print(f"租户: {tenant['code']}（{tenant['id']}）")
        if args.clean:
            n_docs, n_users = clean(conn, tenant["id"])
            print(f"已清除 {n_docs} 篇文档 / {n_users} 个账号")
            return 0
        user_ids = {}
        if not args.verify:
            seed_nodes(conn, tenant["id"], org)
            user_ids = seed_users(conn, tenant["id"], org)
            creator = user_ids["SYN_A_ADMIN001"]
            st = seed_documents(conn, tenant["id"], creator, load_corpus_docs(), force=args.reseed)
            n_grants = seed_grants(conn, tenant["id"], fixtures, user_ids)
            n_met = ensure_eval_metrics(conn, tenant["id"], user_ids["SYN_A_BOSS001"])
            print(f"灌库完成：节点 {len(org['nodes'])}、账号 {len(org['identities'])}、"
                  f"文档 新增 {st['inserted']}/未变 {st['updated']}（切片 {st['chunks']}）、"
                  f"授权 {n_grants}、补齐指标 {n_met}")
        if True:
            if not user_ids:
                user_ids = resolve_user_ids(conn, tenant["id"], org)
            problems = verify(conn, tenant["id"], org, fixtures, user_ids)
            if problems:
                print(f"✗ 校验发现 {len(problems)} 个问题：", file=sys.stderr)
                for p in problems[:30]:
                    print("  -", p, file=sys.stderr)
                return 1
            print("✓ 夹具校验通过：文档/切片/金丝雀/口令/权限语义全部符合 spec")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
