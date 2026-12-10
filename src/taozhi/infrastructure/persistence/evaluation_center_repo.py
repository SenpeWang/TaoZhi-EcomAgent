"""评测中心持久化适配器：承接评测层的数据集、批次、基线、审计、清理与检索操作。

原评测层内联的 SQL 与对 :mod:`taozhi.infrastructure.persistence.evaluation_repo`
的调用在此原样落地，语义与事务边界保持不变；评测层只依赖领域端口。
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from psycopg.types.json import Jsonb

from taozhi.infrastructure.persistence import evaluation_repo
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one


class EvaluationCenterRepository:
    """评测中心持久化端口的基础设施实现。"""

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """开启一次评测中心数据库事务并返回事务句柄。"""
        with database_connection() as conn:
            yield conn

    @staticmethod
    def _conn(tx: Any) -> Any:
        """取出事务句柄内的数据库连接（句柄由本适配器定义）。"""
        return tx

    def find_tenant_by_code(self, tx: Any, tenant_code: str) -> dict | None:
        """按企业租户编码读取租户行。"""
        return fetch_one(self._conn(tx), "SELECT id FROM tenants WHERE code=%s", (tenant_code,))

    def find_user_by_username(self, tx: Any, tenant_id: str,
                              username: str) -> dict | None:
        """按租户与登录名读取账号行。"""
        return fetch_one(self._conn(tx), "SELECT id FROM users WHERE tenant_id=%s AND username=%s",
                         (tenant_id, username))

    def enabled_tenant_id(self, tx: Any) -> str | None:
        """返回首个启用租户的编号。"""
        row = fetch_one(self._conn(tx), "SELECT id FROM tenants WHERE enabled ORDER BY created_at LIMIT 1")
        return row["id"] if row else None

    def company_node_id(self, tx: Any, tenant_id: str) -> str | None:
        """返回租户的公司根组织节点编号。"""
        row = fetch_one(
            self._conn(tx),
            "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind='company' ORDER BY id LIMIT 1",
            (tenant_id,),
        )
        return row["id"] if row else None

    def user_id_by_username(self, tx: Any, username: str) -> str | None:
        """按登录名读取账号编号。"""
        row = fetch_one(self._conn(tx), "SELECT id FROM users WHERE username=%s", (username,))
        return row["id"] if row else None

    def load_principal(self, tx: Any, user_id: str) -> Any:
        """加载账号运行期主体（组织树与角色任职）。"""
        from taozhi.infrastructure.persistence.access_repo import load_principal

        return load_principal(self._conn(tx), user_id)

    def dataset_row(self, tx: Any, dataset_id: str) -> dict | None:
        """按主键读取数据集登记行（不含用例正文）。"""
        return evaluation_repo.dataset_row(self._conn(tx), dataset_id)

    def dataset_row_lock(self, tx: Any, dataset_id: str) -> None:
        """锁定数据集登记行，串行化同一数据集的运行序号分配。"""
        evaluation_repo.dataset_row_lock(self._conn(tx), dataset_id)

    def dataset_cases(self, tx: Any, dataset_id: str, *, suite: str | None = None) -> list[dict]:
        """按数据集编号读取规范化用例明细。"""
        return evaluation_repo.dataset_cases(self._conn(tx), dataset_id, suite=suite)

    def replace_dataset_cases(self, tx: Any, dataset_id: str, suite: str, cases: list[dict]) -> int:
        """替换指定数据集与套件的规范化用例明细。"""
        return evaluation_repo.replace_dataset_cases(self._conn(tx), dataset_id, suite, cases)

    def upsert_dataset(self, tx: Any, dataset: dict) -> dict:
        """幂等登记数据集版本并返回登记行。"""
        return evaluation_repo.upsert_dataset(self._conn(tx), dataset)

    def refresh_dataset_metadata(self, tx: Any, fields: dict) -> None:
        """用仓库原始元数据覆盖已登记数据集的元数据与状态。"""
        self._conn(tx).execute(
            "UPDATE eval_datasets SET case_count=%s, metadata=%s, "
            "content_sha256=%s, source_corpus_sha256=%s, suite=%s, status=%s, updated_at=now() "
            "WHERE dataset_id=%s",
            (fields["case_count"], Jsonb(fields["metadata"]),
             fields["content_sha256"], fields.get("source_corpus_sha256") or "",
             fields["suite"], fields.get("status") or "frozen", fields["dataset_id"]),
        )

    def dataset_ids_matching(self, tx: Any,
                             patterns: tuple[str, ...]) -> list[str]:
        """返回数据集编号命中 SQL LIKE 模式的登记行编号。"""
        rows = fetch_all(
            self._conn(tx),
            "SELECT dataset_id FROM eval_datasets WHERE dataset_id LIKE %s OR dataset_id LIKE %s "
            "ORDER BY dataset_id",
            patterns,
        )
        return [row["dataset_id"] for row in rows]

    def count_runs_for_dataset(self, tx: Any, dataset_id: str,
                               eval_kind: str, version: str) -> int:
        """统计引用指定数据集或其版本的批次数量。"""
        row = fetch_one(self._conn(tx), """
            SELECT count(*) AS n FROM eval_runs
            WHERE dataset_id=%s OR (eval_kind=%s AND dataset_version=%s)
        """, (dataset_id, eval_kind, version))
        return int((row or {}).get("n") or 0)

    def center_stats(self, tx: Any, tenant_id: str) -> dict:
        """统计评测中心数据集、批次、用例、报告、算法版本与 active 基线数量。"""
        conn = self._conn(tx)
        return {
            "datasets": fetch_one(conn, "SELECT count(*) AS n FROM eval_datasets")["n"],
            "datasets_active": fetch_one(
                conn, "SELECT count(*) AS n FROM eval_datasets WHERE status <> 'archived'")["n"],
            "legacy_datasets": fetch_one(
                conn, "SELECT count(*) AS n FROM eval_datasets WHERE status = 'archived'")["n"],
            "runs": fetch_one(conn, "SELECT count(*) AS n FROM eval_runs")["n"],
            "cases": fetch_one(conn, "SELECT count(*) AS n FROM eval_case_results")["n"],
            "reports": fetch_one(conn, "SELECT count(*) AS n FROM eval_run_reports")["n"],
            "profiles": fetch_one(conn, "SELECT count(*) AS n FROM eval_profiles")["n"],
            "active_baselines": fetch_one(
                conn, "SELECT count(*) AS n FROM eval_baselines WHERE tenant_id=%s AND active",
                (tenant_id,))["n"],
        }

    def dataset_rows_for_version_suite(self, tx: Any, version: str,
                                       suite: str) -> list[dict]:
        """读取指定版本与套件的数据集登记行。"""
        return fetch_all(
            self._conn(tx),
            "SELECT dataset_id, suite, version, status, case_count "
            "FROM eval_datasets WHERE version=%s AND suite=%s ORDER BY dataset_id",
            (version, suite),
        )

    def dataset_ids(self, tx: Any) -> list[str]:
        """返回全部数据集编号。"""
        return [row["dataset_id"] for row in fetch_all(
            self._conn(tx), "SELECT dataset_id FROM eval_datasets ORDER BY dataset_id")]

    def archived_dataset_ids(self, tx: Any) -> list[str]:
        """返回全部归档数据集编号。"""
        return [row["dataset_id"] for row in fetch_all(
            self._conn(tx), "SELECT dataset_id FROM eval_datasets WHERE status='archived' ORDER BY dataset_id")]

    def tenant_run_ids(self, tx: Any, tenant_id: str) -> list[str]:
        """返回租户全部批次编号。"""
        return [row["run_id"] for row in fetch_all(
            self._conn(tx), "SELECT run_id FROM eval_runs WHERE tenant_id=%s ORDER BY run_id", (tenant_id,))]

    def archived_run_ids(self, tx: Any, tenant_id: str) -> list[str]:
        """返回租户挂在归档数据集下的批次编号。"""
        return [row["run_id"] for row in fetch_all(
            self._conn(tx),
            "SELECT r.run_id FROM eval_runs r JOIN eval_datasets d ON d.dataset_id=r.dataset_id "
            "WHERE r.tenant_id=%s AND d.status='archived' ORDER BY r.run_id", (tenant_id,))]

    def run_by_id(self, tx: Any, tenant_id: str, run_id: str) -> dict | None:
        """按批次编号读取租户内批次。"""
        return evaluation_repo.run_by_id(self._conn(tx), tenant_id, run_id)

    def run_report(self, tx: Any, tenant_id: str, run_id: str) -> dict | None:
        """读取批次原始报告的对象位置与摘要。"""
        return evaluation_repo.run_report(self._conn(tx), tenant_id, run_id)

    def insert_report(self, tx: Any, tenant_id: str, owner_id: str,
                      report: dict, rows: list[dict]) -> bool:
        """在事务内导入批次、逐例判定与数据集登记。"""
        return evaluation_repo.insert_report(self._conn(tx), tenant_id, owner_id, report, rows)

    def report_objects(self, tx: Any, tenant_id: str,
                       run_ids: list[str]) -> list[dict]:
        """读取指定批次关联的原始报告对象位置。"""
        return fetch_all(
            self._conn(tx),
            "SELECT tenant_id, object_key FROM eval_run_reports WHERE tenant_id=%s AND run_id=ANY(%s)",
            (tenant_id, run_ids),
        )

    def report_records(self, tx: Any) -> list[dict]:
        """读取全部原始报告登记行（跨租户，供入库自检）。"""
        return fetch_all(
            self._conn(tx),
            "SELECT tenant_id, run_id, object_key, sha256 FROM eval_run_reports ORDER BY run_id",
        )

    def open_report_object(self, tenant_id: str, object_key: str) -> bytes:
        """读取原始报告对象字节。"""
        from taozhi.infrastructure.knowledge.storage import get_blob_store

        return get_blob_store().open_blob(tenant_id, object_key)

    def remove_report_object(self, tenant_id: str, object_key: str) -> None:
        """删除原始报告对象。"""
        from taozhi.infrastructure.knowledge.storage import get_blob_store

        get_blob_store().remove_blob(tenant_id, object_key)

    def profile_by_id(self, tx: Any, tenant_id: str,
                      profile_id: str) -> dict | None:
        """按主键读取租户内算法版本。"""
        return evaluation_repo.profile_by_id(self._conn(tx), tenant_id, profile_id)

    def insert_profile(self, tx: Any, tenant_id: str, actor_id: str,
                       payload: dict) -> dict:
        """登记或复用算法版本。"""
        return evaluation_repo.insert_profile(self._conn(tx), tenant_id, actor_id, payload)

    def set_baseline(self, tx: Any, tenant_id: str, actor_id: str, *,
                     run: dict, note: str) -> dict:
        """把批次设为 active 基线并保留历史基线。"""
        return evaluation_repo.set_baseline(self._conn(tx), tenant_id, actor_id, run=run, note=note)

    def baseline_for_run(self, tx: Any, tenant_id: str,
                         run_id: str) -> dict | None:
        """读取批次已登记的基线行（active 或历史）。"""
        return fetch_one(
            self._conn(tx),
            "SELECT baseline_id, eval_kind, dataset_id, dataset_version, scope, mode, run_id, note, "
            "active, created_at FROM eval_baselines WHERE tenant_id=%s AND run_id=%s "
            "ORDER BY created_at DESC, baseline_id DESC LIMIT 1",
            (tenant_id, run_id),
        )

    def insert_audit_log(self, tx: Any, tenant_id: str, actor_id: str,
                         action: str, target_id: str, summary: dict, *,
                         git_sha: str | None = None) -> str:
        """写入受控写入操作的审计留痕。"""
        return evaluation_repo.insert_audit_log(
            self._conn(tx), tenant_id, actor_id, action, target_id, summary, git_sha=git_sha)

    def audit_log_count(self, tx: Any, tenant_id: str) -> int:
        """统计租户审计留痕数量。"""
        row = fetch_one(self._conn(tx),
                        "SELECT count(*) AS n FROM eval_audit_logs WHERE tenant_id=%s", (tenant_id,))
        return int(row["n"])

    def delete_audit_logs(self, tx: Any, tenant_id: str) -> None:
        """删除租户全部审计留痕。"""
        self._conn(tx).execute("DELETE FROM eval_audit_logs WHERE tenant_id=%s", (tenant_id,))

    def baseline_count(self, tx: Any, tenant_id: str, *,
                       run_ids: list[str] | None = None,
                       dataset_ids: list[str] | None = None) -> int:
        """统计租户基线数量；给定批次或数据集时只统计其相关基线。"""
        sql = "SELECT count(*) AS n FROM eval_baselines WHERE tenant_id=%s"
        params: list[Any] = [tenant_id]
        if run_ids is not None or dataset_ids is not None:
            sql += " AND (run_id=ANY(%s) OR dataset_id=ANY(%s))"
            params.extend([run_ids or [""], dataset_ids or [""]])
        return int(fetch_one(self._conn(tx), sql, tuple(params))["n"])

    def profile_count(self, tx: Any, tenant_id: str) -> int:
        """统计租户算法版本数量。"""
        row = fetch_one(self._conn(tx), "SELECT count(*) AS n FROM eval_profiles WHERE tenant_id=%s",
                        (tenant_id,))
        return int(row["n"])

    def case_result_count(self, tx: Any, tenant_id: str,
                          run_ids: list[str]) -> int:
        """统计指定批次的逐例判定数量。"""
        row = fetch_one(
            self._conn(tx),
            "SELECT count(*) AS n FROM eval_case_results WHERE tenant_id=%s AND run_id=ANY(%s)",
            (tenant_id, run_ids),
        )
        return int(row["n"])

    def count_runs(self, tx: Any, tenant_id: str) -> int:
        """统计租户批次数量。"""
        row = fetch_one(self._conn(tx), "SELECT count(*) AS n FROM eval_runs WHERE tenant_id=%s",
                        (tenant_id,))
        return int(row["n"])

    def count_case_results(self, tx: Any, tenant_id: str) -> int:
        """统计租户逐例判定数量。"""
        row = fetch_one(self._conn(tx),
                        "SELECT count(*) AS n FROM eval_case_results WHERE tenant_id=%s", (tenant_id,))
        return int(row["n"])

    def count_active_baselines(self, tx: Any, tenant_id: str) -> int:
        """统计租户 active 基线数量。"""
        row = fetch_one(self._conn(tx),
                        "SELECT count(*) AS n FROM eval_baselines WHERE tenant_id=%s AND active",
                        (tenant_id,))
        return int(row["n"])

    def delete_baselines(self, tx: Any, tenant_id: str, *,
                         run_ids: list[str] | None = None,
                         dataset_ids: list[str] | None = None) -> None:
        """删除租户基线；给定批次或数据集时只删除其相关基线。"""
        if run_ids is None and dataset_ids is None:
            self._conn(tx).execute("DELETE FROM eval_baselines WHERE tenant_id=%s", (tenant_id,))
            return
        self._conn(tx).execute(
            "DELETE FROM eval_baselines WHERE tenant_id=%s AND (run_id=ANY(%s) OR dataset_id=ANY(%s))",
            (tenant_id, run_ids or [""], dataset_ids or [""]),
        )

    def delete_runs(self, tx: Any, tenant_id: str, run_ids: list[str]) -> None:
        """删除指定批次。"""
        self._conn(tx).execute("DELETE FROM eval_runs WHERE tenant_id=%s AND run_id=ANY(%s)",
                               (tenant_id, run_ids))

    def delete_profiles(self, tx: Any, tenant_id: str) -> None:
        """删除租户全部算法版本。"""
        self._conn(tx).execute("DELETE FROM eval_profiles WHERE tenant_id=%s", (tenant_id,))

    def delete_datasets(self, tx: Any, dataset_ids: list[str]) -> None:
        """删除指定数据集登记行。"""
        self._conn(tx).execute("DELETE FROM eval_datasets WHERE dataset_id=ANY(%s)", (dataset_ids,))

    def reset_center_tables(self, tx: Any) -> None:
        """清空评测中心写入表（数据集、用例、批次、逐例、报告、基线与审计）。"""
        self._conn(tx).execute(
            "TRUNCATE TABLE eval_case_results, eval_run_reports, eval_baselines, "
            "eval_runs, eval_dataset_cases, eval_datasets, eval_audit_logs"
        )

    def retire_dataset(self, tx: Any, dataset_id: str) -> None:
        """把数据集标记为归档。"""
        evaluation_repo.retire_dataset(self._conn(tx), dataset_id)

    def move_runs_to_dataset(self, tx: Any, old_dataset_id: str,
                             new_dataset_id: str, dataset_version: str) -> int:
        """把旧数据集下的批次迁移到新数据集并返回迁移数量。"""
        return evaluation_repo.move_runs_to_dataset(
            self._conn(tx), old_dataset_id, new_dataset_id, dataset_version)

    def migration_old_datasets(self, tx: Any) -> list[dict]:
        """列出缺少 rag_/agent_ 版本前缀的存量数据集行。"""
        return fetch_all(self._conn(tx), """
            SELECT * FROM eval_datasets
            WHERE LEFT(version, 4) <> 'rag_' AND LEFT(version, 6) <> 'agent_'
            ORDER BY eval_kind, version, suite
        """)

    def dataset_reference_counts(self, tx: Any, dataset_id: str) -> dict:
        """统计数据集下的批次与基线引用数。"""
        conn = self._conn(tx)
        runs = fetch_one(conn, "SELECT count(*) AS n FROM eval_runs WHERE dataset_id=%s", (dataset_id,))
        baselines = fetch_one(conn, "SELECT count(*) AS n FROM eval_baselines WHERE dataset_id=%s",
                              (dataset_id,))
        return {"runs": int(runs["n"]) if runs else 0,
                "baselines": int(baselines["n"]) if baselines else 0}

    def update_baseline_dataset(self, tx: Any, old_dataset_id: str,
                                new_dataset_id: str, dataset_version: str) -> int:
        """重挂基线到新数据集并返回受影响行数。"""
        cursor = self._conn(tx).execute(
            "UPDATE eval_baselines SET dataset_id=%s, dataset_version=%s WHERE dataset_id=%s",
            (new_dataset_id, dataset_version, old_dataset_id),
        )
        return cursor.rowcount

    def delete_dataset(self, tx: Any, dataset_id: str) -> None:
        """删除数据集登记行。"""
        self._conn(tx).execute("DELETE FROM eval_datasets WHERE dataset_id=%s", (dataset_id,))

    def dataset_run_owners(self, tx: Any, dataset_id: str) -> list[dict]:
        """读取数据集下批次的去重租户与发起人。"""
        return fetch_all(
            self._conn(tx),
            "SELECT DISTINCT tenant_id, owner_id FROM eval_runs WHERE dataset_id=%s",
            (dataset_id,),
        )

    def migration_old_profiles(self, tx: Any) -> list[dict]:
        """按类型与版本统计缺少版本前缀的算法版本。"""
        return fetch_all(self._conn(tx), """
            SELECT eval_kind, dataset_version, count(*) AS n
            FROM eval_profiles
            WHERE LEFT(dataset_version, 4) <> 'rag_' AND LEFT(dataset_version, 6) <> 'agent_'
            GROUP BY eval_kind, dataset_version ORDER BY eval_kind, dataset_version
        """)

    def prefix_profile_dataset_versions(self, tx: Any) -> int:
        """为算法版本的数据集版本补体系前缀并返回受影响行数。"""
        cursor = self._conn(tx).execute("""
            UPDATE eval_profiles
            SET dataset_version = CASE eval_kind
                WHEN 'rag' THEN 'rag_' || dataset_version
                WHEN 'agent' THEN 'agent_' || dataset_version
                ELSE dataset_version END
            WHERE LEFT(dataset_version, 4) <> 'rag_' AND LEFT(dataset_version, 6) <> 'agent_'
        """)
        return cursor.rowcount

    def snapshot_integrity_rows(self, tx: Any, tenant_id: str) -> list[dict]:
        """读取批次与数据集内容快照的关联校验行。"""
        return fetch_all(self._conn(tx), """
            SELECT r.run_id, r.dataset_id, r.dataset_version, r.eval_kind, r.scope, r.mode,
                   r.dataset_snapshot_id, r.run_seq,
                   s.snapshot_id AS joined_snapshot_id, s.case_count AS snapshot_case_count,
                   COALESCE(d.status, 'frozen') AS dataset_status
            FROM eval_runs r
            LEFT JOIN eval_dataset_snapshots s ON s.snapshot_id = r.dataset_snapshot_id
            LEFT JOIN eval_datasets d ON d.dataset_id = r.dataset_id
            WHERE r.tenant_id=%s
            ORDER BY r.run_id
        """, (tenant_id,))

    def duplicate_active_baselines(self, tx: Any, tenant_id: str) -> list[dict]:
        """读取同一基线键下多条 active 基线的分组。"""
        return fetch_all(
            self._conn(tx),
            "SELECT eval_kind, dataset_version, scope, mode, count(*) AS n FROM eval_baselines "
            "WHERE tenant_id=%s AND active GROUP BY eval_kind, dataset_version, scope, mode "
            "HAVING count(*)>1", (tenant_id,),
        )

    def baselines_missing_runs(self, tx: Any, tenant_id: str) -> list[dict]:
        """读取关联批次已不存在的基线。"""
        return fetch_all(
            self._conn(tx),
            "SELECT b.baseline_id FROM eval_baselines b LEFT JOIN eval_runs r "
            "ON (r.tenant_id, r.run_id)=(b.tenant_id, b.run_id) "
            "WHERE b.tenant_id=%s AND r.run_id IS NULL", (tenant_id,),
        )

    def orphan_runs(self, tx: Any, tenant_id: str) -> list[dict]:
        """读取缺少原始报告对象的批次。"""
        return fetch_all(
            self._conn(tx),
            "SELECT r.run_id FROM eval_runs r LEFT JOIN eval_run_reports p "
            "ON (p.tenant_id, p.run_id)=(r.tenant_id, r.run_id) "
            "WHERE r.tenant_id=%s AND p.run_id IS NULL ORDER BY r.run_id", (tenant_id,),
        )

    def dataset_snapshot_row(self, tx: Any, tenant_id: str,
                             snapshot_id: str) -> dict | None:
        """按主键读取租户内数据集内容快照元信息。"""
        return evaluation_repo.dataset_snapshot_row(self._conn(tx), tenant_id, snapshot_id)

    def dataset_snapshot_cases(self, tx: Any, tenant_id: str,
                               snapshot_id: str) -> list[dict]:
        """读取快照下全部原始用例。"""
        return evaluation_repo.dataset_snapshot_cases(self._conn(tx), tenant_id, snapshot_id)

    def dataset_version_rows(self, tx: Any, eval_kind: str,
                             dataset_version: str) -> list[dict]:
        """读取某类型与版本下全部已登记数据集套件行。"""
        return evaluation_repo.dataset_version_rows(self._conn(tx), eval_kind, dataset_version)

    def dataset_snapshot_by_bundle(self, tx: Any, tenant_id: str,
                                   eval_kind: str, dataset_version: str,
                                   bundle_sha256: str) -> dict | None:
        """按内容摘要读取已存在的快照。"""
        return evaluation_repo.dataset_snapshot_by_bundle(
            self._conn(tx), tenant_id, eval_kind, dataset_version, bundle_sha256)

    def insert_dataset_snapshot(self, tx: Any, *, snapshot_id: str,
                                tenant_id: str, eval_kind: str, dataset_version: str,
                                primary_dataset_id: str, bundle_sha256: str, case_count: int,
                                files: dict, metadata: dict, actor_id: str) -> None:
        """写入数据集内容快照元信息。"""
        evaluation_repo.insert_dataset_snapshot(
            self._conn(tx), snapshot_id=snapshot_id, tenant_id=tenant_id, eval_kind=eval_kind,
            dataset_version=dataset_version, primary_dataset_id=primary_dataset_id,
            bundle_sha256=bundle_sha256, case_count=case_count, files=files, metadata=metadata,
            actor_id=actor_id)

    def insert_dataset_snapshot_cases(self, tx: Any, items: list[dict]) -> None:
        """批量写入快照用例明细。"""
        evaluation_repo.insert_dataset_snapshot_cases(self._conn(tx), items)

    def runs_missing_snapshot(self, tx: Any, tenant_id: str) -> list[dict]:
        """读取尚未关联数据集内容快照的存量批次。"""
        return evaluation_repo.runs_missing_snapshot(self._conn(tx), tenant_id)

    def set_run_snapshot(self, tx: Any, tenant_id: str, run_id: str,
                         snapshot_id: str, run_seq: int) -> None:
        """把批次关联到数据集内容快照并写入运行序号。"""
        evaluation_repo.set_run_snapshot(self._conn(tx), tenant_id, run_id, snapshot_id, run_seq)

    def next_run_seq(self, tx: Any, tenant_id: str, dataset_id: str,
                     eval_kind: str, scope: str, mode: str) -> int:
        """读取同一分组内的下一个运行序号。"""
        return evaluation_repo.next_run_seq(
            self._conn(tx), tenant_id, dataset_id, eval_kind, scope, mode)

    def active_worker_heartbeat_count(self, tx: Any) -> int:
        """统计近 120 秒内的 Worker 心跳数量。"""
        row = fetch_one(
            self._conn(tx),
            "SELECT count(*) AS n FROM worker_heartbeats "
            "WHERE updated_at > now() - interval '120 seconds'",
        )
        return int((row or {}).get("n") or 0)

    def job_and_model_calls(self, tx: Any,
                            job_id: str) -> tuple[dict | None, list[dict]]:
        """读取单次任务的执行行与模型调用明细。"""
        conn = self._conn(tx)
        job = fetch_one(
            conn,
            "SELECT state,error,created_at,started_at,finished_at FROM jobs WHERE id=%s",
            (job_id,),
        )
        calls = fetch_all(
            conn,
            "SELECT role,elapsed_ms,prompt_tokens,completion_tokens,outcome "
            "FROM model_calls WHERE job_id=%s ORDER BY id",
            (job_id,),
        )
        return job, calls

    def known_document_ids(self, tx: Any, tenant_id: str) -> set[str]:
        """读取租户已入库文档编号集合。"""
        rows = fetch_all(self._conn(tx), "SELECT id FROM documents WHERE tenant_id=%s", (tenant_id,))
        return {row["id"] for row in rows}

    def search_documents(self, principal: Any, query: str, *, limit: int = 8,
                         hyde_vector: Any = None, trace_out: dict | None = None,
                         doc_id_prefix: str | None = None) -> list[dict]:
        """以指定主体在授权文档集内执行检索并返回排序结果。"""
        from taozhi.infrastructure.knowledge.retriever import search_documents

        with database_connection() as conn:
            return search_documents(
                conn, principal, query, limit=limit, hyde_vector=hyde_vector,
                trace_out=trace_out, doc_id_prefix=doc_id_prefix)