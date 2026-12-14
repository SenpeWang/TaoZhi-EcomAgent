"""文档导入仓储适配器：把 DocumentRepository 端口映射到 PostgreSQL。"""

from __future__ import annotations

from taozhi.domain.interfaces.documents import ChunkSpec, DocumentRepository, DocumentSpec
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one
from taozhi.infrastructure.persistence.document_repo import index_mentions


class DocumentImportRepository(DocumentRepository):
    """使用现有 PostgreSQL 连接实现文档导入端口。"""

    def resolve_tenant(self, tenant_code: str) -> str:
        """按租户编码解析租户编号。"""
        with database_connection() as conn:
            row = fetch_one(conn, "SELECT id FROM tenants WHERE code=%s", (tenant_code,))
        if row is None:
            raise ValueError(f"租户不存在：{tenant_code}")
        return row["id"]

    def admin_creator(self, tenant_id: str) -> str:
        """返回系统管理员账号编号。"""
        with database_connection() as conn:
            row = fetch_one(
                conn,
                "SELECT id FROM users WHERE tenant_id=%s AND active AND system_admin "
                "ORDER BY username LIMIT 1",
                (tenant_id,),
            )
        if row is None:
            raise ValueError("缺少管理员账号")
        return row["id"]

    def purge_business_documents(self, tenant_id: str) -> int:
        """清理旧业务文档及其切片/授权/版本记录。"""
        with database_connection() as conn:
            rows = fetch_all(
                conn,
                "SELECT id FROM documents WHERE tenant_id=%s AND doc_kind='business'",
                (tenant_id,),
            )
            for row in rows:
                for table in (
                    "knowledge_mentions",
                    "chunks",
                    "document_grants",
                    "document_versions",
                ):
                    conn.execute(f"DELETE FROM {table} WHERE document_id=%s", (row["id"],))
                conn.execute(
                    "DELETE FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, row["id"])
                )
        return len(rows)

    def save(
        self,
        tenant_id: str,
        creator_id: str,
        spec: DocumentSpec,
        body: str,
        content_hash: str,
        blob_name: str,
        chunks: list[ChunkSpec],
        vectors: list[list[float]],
    ) -> None:
        """保存文档当前版本、切片与向量。"""
        with database_connection() as conn:
            node = fetch_one(
                conn,
                "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind='company' "
                "AND active ORDER BY id LIMIT 1",
                (tenant_id,),
            )
            if node is None:
                raise ValueError("缺少企业根节点")
            conn.execute("DELETE FROM knowledge_mentions WHERE document_id=%s", (spec.doc_id,))
            conn.execute("DELETE FROM chunks WHERE document_id=%s", (spec.doc_id,))
            conn.execute("DELETE FROM document_versions WHERE document_id=%s", (spec.doc_id,))
            conn.execute(
                "DELETE FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, spec.doc_id)
            )
            conn.execute(
                "INSERT INTO documents(id,tenant_id,node_id,creator_id,title,category,scope,level,ai_allowed,state,"
                "current_version,doc_kind) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'published',1,'business')",
                (
                    spec.doc_id,
                    tenant_id,
                    node["id"],
                    creator_id,
                    spec.title,
                    spec.category,
                    spec.scope,
                    spec.level,
                    spec.ai_allowed,
                ),
            )
            conn.execute(
                "INSERT INTO document_versions(tenant_id,document_id,version,title,body,content_hash,"
                "blob_name,mime_type,created_by) VALUES(%s,%s,1,%s,%s,%s,%s,%s,%s)",
                (
                    tenant_id,
                    spec.doc_id,
                    spec.title,
                    body,
                    content_hash,
                    blob_name,
                    spec.mime_type,
                    creator_id,
                ),
            )
            for chunk, vector in zip(chunks, vectors):
                conn.execute(
                    "INSERT INTO chunks(id,tenant_id,document_id,version,ordinal,page,text,embedding) "
                    "VALUES(%s,%s,%s,1,%s,%s,%s,%s)",
                    (
                        chunk.chunk_id,
                        tenant_id,
                        spec.doc_id,
                        chunk.ordinal,
                        chunk.page,
                        chunk.text,
                        vector,
                    ),
                )
            index_mentions(
                conn,
                tenant_id,
                spec.doc_id,
                1,
                [
                    {"id": c.chunk_id, "ordinal": c.ordinal, "page": c.page, "text": c.text}
                    for c in chunks
                ],
            )
