"""评测中心领域常量：真实执行方式与各数据集套件用例主键字段。

``REAL_EVAL_MODES`` 与 ``SUITE_CASE_ID_FIELDS`` 为评测中心唯一权威定义，
各层与 evals 必须共同引用本模块，不得各自再定义一份。
"""

REAL_EVAL_MODES: tuple[str, ...] = ("live",)

SUITE_CASE_ID_FIELDS: dict[str, str] = {
    "rag_core": "case_id",
    "rag_adversarial": "id",
    "agent_research": "id",
}
