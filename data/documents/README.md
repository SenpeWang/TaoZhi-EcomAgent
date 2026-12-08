# 企业知识库演示 PDF

本目录有 50 份 PDF，共 1,139 页。覆盖企业治理、业务 SOP、售后与质量、产品与技术、培训与运营、标准与合规。每册 20–25 页，按固定配额包含 5–10 个正文图表，共 185 张图与 204 张表。

- `manifest.json` 登记 `DOC_001` 至 `DOC_050`、文件路径、分类、密级、页数、字节数和 SHA-256。
- `corpus-content.txt` 保存排版手稿。每册以 `@文件编号|适用读者与范围|来源编号` 开头，每行依次写主题、触发条件、操作、案例和验收结果。
- 原件包含可选中文字、页码和书签。演练案例和台账为合成输入，外部规格或法规的出处列在各册末页。

## 重建与校验

```bash
.venv/bin/python scripts/build_corpus_pdfs.py --output /tmp/taozhi-corpus --sample
.venv/bin/python scripts/build_corpus_pdfs.py --output /tmp/taozhi-corpus
PYTHONPATH=.:src .venv/bin/python -m scripts.rebuild_eval_v1 --check
```

样册模式生成六类的第一册供渲染检查。全量模式输出原件及清单。编写新版用例后，根据最终 PDF 页码和证据刷新描述符，再同步交付原件、清单和套件。在已授权的演示库按原文档编号运行 `make import-corpus` 更新文本切片、BM25 和向量，并复核命中及既有授权。历史评测按其语料指纹追溯。
