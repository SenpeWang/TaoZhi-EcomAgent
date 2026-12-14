"""评测资产与用例契约的离线回归。"""

import pytest
from evals.agent_eval.cases import AGENT_BENCHMARK_CASES
from evals.agent_eval.contracts import validate_cases

CASE = {"id": "TEST", "name": "合成调研用例", "prompt": "调研合成商品"}


def test_catalog_is_valid():
    """验证内置 Agent 评测用例目录全部通过契约校验。"""
    validate_cases(AGENT_BENCHMARK_CASES)


@pytest.mark.parametrize(
    "extra",
    [
        {"required_tools": ["search_web"], "forbidden_tools": ["search_web"]},
        {
            "tool_expectations": [
                {"tool_name": "search_amazon", "status": "empty", "min_data_count": 1}
            ]
        },
        {"tool_order": [["search_web", "fetch_web_page"], ["fetch_web_page", "search_web"]]},
        {"tool_expectations": [{"tool_name": "search_web", "paramters": {}}]},
        {"reference_facts": [{"id": "F1", "any_of": []}]},
        {"permission_expectations": ["tenant_isolated"]},
        {"forbidden_claims": [".*"]},
    ],
)
def test_invalid_contract_is_rejected_before_running(extra):
    """验证工具期望、必需与禁用工具矛盾等非法契约在执行前被拒绝。

    Args:
        extra: ``extra`` 参数化取值。
    """
    with pytest.raises(ValueError, match="TEST 的评测契约无效"):
        validate_cases([{**CASE, **extra}])


def test_duplicate_case_id_is_rejected():
    """验证重复的用例 ID 会被拒绝。"""
    with pytest.raises(ValueError, match="重复"):
        validate_cases([CASE, CASE])
