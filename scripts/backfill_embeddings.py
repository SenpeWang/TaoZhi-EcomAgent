#!/usr/bin/env python
"""全量重算 chunks.embedding：嵌入口径变更后的一次性回填。

口径与入库（worker）、检索侧惰性补算（retriever._semantic_matrix）一致，
三者共用 embedding.embedding_input；向量经 index_cache 缓存，重跑同一批
语料不会重复消耗嵌入算力。

用法（项目根目录，生产口径）：
  PYTHONPATH=src .venv/bin/python scripts/backfill_embeddings.py --dry-run
  PYTHONPATH=src .venv/bin/python scripts/backfill_embeddings.py

- 嵌入服务不可用时直接失败退出（不留半成品向量），修复后重跑即可；
- 单事务写入：中途失败整体回滚，可安全重跑；只更新 embedding 列；
- 含历史版本切片（检索只认 current_version，多算无害，保持全库口径一致）。
"""

import argparse
import sys
from collections import defaultdict

from taozhi.config import load_config
from taozhi.domain.interfaces.ports import get_document_store, get_services_store
from taozhi.interface.container import bootstrap_runtime

DIM = 512


def main() -> int:
    """按“文档标题+正文”口径全量重算切片向量，支持预演与分批写入。

    Returns:
        0 表示成功；2/3 表示嵌入服务不可用或维度不一致。
    """
    ap = argparse.ArgumentParser(description="按'文档标题+正文'口径全量重算 chunks.embedding")
    ap.add_argument(
        "--batch", type=int, default=64, help="每批送嵌入服务的切片数（服务端内部再按 32 条分批）"
    )
    ap.add_argument("--dry-run", action="store_true", help="只统计规模，不写库")
    args = ap.parse_args()

    cfg = load_config()
    bootstrap_runtime()
    store = get_document_store()
    if not get_services_store().embedding.available():
        print(
            f"嵌入服务不可用（{cfg.embed_service_url} 探测失败），终止；不写半成品向量",
            file=sys.stderr,
        )
        return 2

    with store.connection() as conn:
        rows = store.document_repo.list_chunks_for_embedding_backfill(conn)
    total = len(rows)
    print(f"待重算切片 {total} 条（含历史版本；检索只认 current_version，多算无害）")
    if args.dry_run or total == 0:
        return 0

    by_tenant = defaultdict(list)
    for r in rows:
        by_tenant[r["tenant_id"]].append(r)

    done = 0
    with store.connection() as conn:
        for tenant_id, items in by_tenant.items():
            for start in range(0, len(items), args.batch):
                batch = items[start : start + args.batch]
                vecs = store.index_cache.encode_index(
                    conn, tenant_id, [(r["title"], r["text"]) for r in batch]
                )
                if vecs is None:
                    print(f"批次 {tenant_id}/{start} 嵌入服务不可用，终止", file=sys.stderr)
                    return 3
                if vecs.shape[1] != DIM:
                    print(
                        f"嵌入维度 {vecs.shape[1]} 与 PG 列 vector({DIM}) 不一致，终止",
                        file=sys.stderr,
                    )
                    return 3
                for r, v in zip(batch, vecs):
                    store.document_repo.update_chunk_embedding(conn, r["id"], v)
                done += len(batch)
                print(f"已重算 {done}/{total}", flush=True)
    print(f"完成：{done} 条切片已按'标题+正文'口径重算")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
