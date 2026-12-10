# 派生检索索引目录

存放文本切片元数据与对应的本地向量矩阵索引产物。

| 文件 | 用途 |
| --- | --- |
| `chunks.json` | 文本切片清单（JSON 数组，含 `id`、`doc_name`、`doc_type`、`text` 与权限控制字段） |
| `vectors.npy` | 与 `chunks.json` 切片顺序对应的 NumPy 向量矩阵 |
