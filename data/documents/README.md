# 企业知识库演示 PDF

本目录有 50 份 A4 PDF，共 1,139 页。覆盖企业治理、业务 SOP、售后与质量、产品与技术、培训与运营、标准与合规。每册 20–25 页，含 5–10 个正文图表。全批共 185 张图、204 张表，逐页可提取正文 590–913 字符（页眉、页脚和空白除外），中位数为 782。

- `manifest.json` 登记 `DOC_001` 至 `DOC_050`、文件路径、分类、密级、页数、字节数和 SHA-256。
- `corpus-content.txt` 保存排版手稿。每册以 `@文件编号|适用读者与范围|来源编号` 开头，每行依次写主题、触发条件、操作、案例和验收结果。
- `corpus-workflows.txt` 补充各册角色、业务凭证和取证边界，`corpus-guidance.txt` 按章节补充具体操作说明。
- 每章包含适用条件、操作、例外及应用案例，图表紧随相关案例。页面正文和图表可复制，包含连续页码和章节书签。演练案例和台账为合成输入，公开规格与法规出处列在各册末页。

## 重建与校验

```bash
.venv/bin/python scripts/build_corpus_pdfs.py --output /tmp/taozhi-corpus --sample
.venv/bin/python scripts/build_corpus_pdfs.py --output /tmp/taozhi-corpus
PYTHONPATH=.:src .venv/bin/python -m scripts.validate_eval_datasets --check
make evals-agent-replay
```

样册模式生成六类的第一册供渲染检查。全量模式输出原件及清单。换版后按最终页码定位题目证据，验证 RAG 现有默认切片能够完整包含标注事实，再刷新两个描述符。在获授权的演示环境按原文档编号更新索引后，按新语料指纹记录实测批次。
