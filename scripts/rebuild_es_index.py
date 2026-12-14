"""存量切片重建 Elasticsearch 索引（仅 BM25 文本字段；ANN 向量检索已迁 PG pgvector）。

用法：
    .venv/bin/python scripts/rebuild_es_index.py [--drop]

行为：
- 确认 ES 可用且 es_enabled；--drop 时先删除整个索引再建；
- 分批把当前版本全部切片（文本字段）写入 chunks。
"""

from __future__ import annotations

import argparse
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))

from taozhi.domain.interfaces.ports import get_document_store
from taozhi.interface.container import bootstrap_runtime


def main() -> int:
    """把当前版本文档切片重建进 Elasticsearch，可选先删除整个索引。

    Returns:
        0 表示成功，1 表示 ES 未启用或无法连接。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--drop", action="store_true", help="重建前删除整个索引")
    args = parser.parse_args()

    from taozhi.config import load_config

    if not load_config().es_enabled:
        print('ES 未启用：请设置 ECOM_ES_ENABLED="true" 后重试')
        return 1
    bootstrap_runtime()
    store = get_document_store()
    if not store.es_index.available():
        print("ES 无法连接，终止重建")
        return 1
    if args.drop:
        deleted = store.es_index.drop_index()
        if deleted:
            print(f"已删除索引 {deleted}")
    store.es_index.ensure_index()
    total, batch = 0, 2000
    with store.connection() as c:
        for rows in store.document_repo.iter_published_chunks(c, batch):
            total += store.es_index.index_chunks(rows)
            print(f"已索引 {total}")
    print(f"完成: 共索引 {total} 个切片")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
