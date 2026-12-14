"""在执行前检查 Agent 评测集及其可判定的期望。"""

from __future__ import annotations

import re
from graphlib import CycleError, TopologicalSorter

from evals import naming

from taozhi.domain.research import ALL_RESEARCH_TOOLS

REPORT_SCHEMA_VERSION = 4

CASE_FIELDS = {
    "id",
    "category",
    "name",
    "prompt",
    "keyword",
    "suite",
    "critical",
    "required_tools",
    "forbidden_tools",
    "allowed_tools",
    "tool_expectations",
    "tool_order",
    "reference_facts",
    "forbidden_claims",
    "required_sections",
    "min_chars",
    "min_data_count",
    "steering",
    "steering_keyword",
    "steering_boundary",
    "execution_mode",
    "fixture_version",
    "max_tool_calls",
    "max_elapsed_seconds",
    "turns",
    "refusal_keywords",
    "capability",
    "track",
    "topic",
    "expected_quick_answer",
    "expected_coordinator_tool",
    "parallel_tools",
    "expected_dialogue",
    "expected_state",
    "max_total_tokens",
}


def validate_dialogue(turns: object) -> None:
    """校验对话记录及每轮之前已经派发的工具次数。"""
    if not isinstance(turns, list) or not turns:
        raise ValueError("对话必须包含至少一轮")
    previous = 0
    for turn in turns:
        if (
            not isinstance(turn, dict)
            or set(turn) != {"role", "content", "calls_so_far"}
            or turn["role"] not in {"user", "assistant"}
            or not isinstance(turn["content"], str)
            or not turn["content"].strip()
            or type(turn["calls_so_far"]) is not int
            or turn["calls_so_far"] < previous
        ):
            raise ValueError("对话需要角色、非空内容与不递减的调用计数")
        previous = turn["calls_so_far"]


def validate_state(state: object) -> None:
    """校验合成环境中可逐项比较的业务状态。"""
    if (
        not isinstance(state, dict)
        or not state
        or any(
            not isinstance(key, str)
            or not key.strip()
            or type(value) not in (str, int, bool, type(None))
            for key, value in state.items()
        )
    ):
        raise ValueError("业务状态需为非空对象，值为文本、整数、布尔值或空值")


def _strings(values: object, field: str) -> set[str]:
    """把配置中的字符串数组规整为非空、无重复的集合。

    Args:
        values: 待校验的原始数组。
        field: 字段名，用于错误信息。

    Returns:
        去重后的字符串集合。
    """
    if not isinstance(values, list) or any(not isinstance(s, str) or not s.strip() for s in values):
        raise ValueError(f"{field} 需要非空字符串组成的数组")
    if len(set(values)) != len(values):
        raise ValueError(f"{field} 有重复值")
    return set(values)


def required_tool_names(
    required: list[str], expectations: list[dict], order: list[list[str]]
) -> set[str]:
    """供评分和报告使用同一套必调来源，排除未触发的可选步骤。"""
    names = set(required)
    names.update(rule["tool_name"] for rule in expectations if not rule.get("optional"))
    names.update(tool for edge in order for tool in edge)
    return names


def expectation_notes(case: dict) -> list[str]:
    """从版本化用例提取评审需要的参数约束与合成参考事实。"""
    notes = [f"参考事实：{' / '.join(fact['any_of'])}" for fact in case.get("reference_facts", ())]
    for rule in case.get("tool_expectations", ()):
        name = f"可选调用 {rule['tool_name']}" if rule.get("optional") else rule["tool_name"]
        for key, constraint in rule.get("parameters", {}).items():
            if isinstance(constraint, dict) and "contains" in constraint:
                notes.append(f"{name} 的 {key} 需包含 {constraint['contains']}")
            elif isinstance(constraint, dict) and "identifier" in constraint:
                notes.append(f"{name} 的 {key} 需包含完整型号 {constraint['identifier']}")
            else:
                notes.append(f"{name} 的 {key} 应为 {constraint}")
        if "status" in rule:
            notes.append(f"{name} 的预期状态为 {rule['status']}")
    notes.extend(f"交付报告涵盖{section}" for section in case.get("required_sections", ()))
    return notes


def _validate_tools(case: dict) -> None:
    """校验用例声明的必需/允许/禁止工具均已注册且依赖不成环。

    Args:
        case: 单条用例定义。
    """
    registered = set(ALL_RESEARCH_TOOLS)
    required = _strings(case.get("required_tools", []), "required_tools")
    allowed = _strings(case.get("allowed_tools", list(ALL_RESEARCH_TOOLS)), "allowed_tools")
    forbidden = _strings(case.get("forbidden_tools", []), "forbidden_tools")
    if (allowed | forbidden | required) - registered:
        raise ValueError("工具名称未在调研工具目录中注册")
    available = allowed - forbidden
    if required - available:
        raise ValueError("必调工具超出允许范围")

    expectations = case.get("tool_expectations", [])
    if not isinstance(expectations, list):
        raise ValueError("tool_expectations 需要数组")
    if "steering_boundary" in case:
        boundary = case["steering_boundary"]
        if (
            not case.get("steering")
            or not isinstance(boundary, dict)
            or boundary.keys() != {"before", "after"}
        ):
            raise ValueError("干预边界需同时声明指令以及前后工具期望的索引")
        if any(type(i) is not int or not 0 <= i < len(expectations) for i in boundary.values()):
            raise ValueError("干预边界超出工具期望数组")
        before, after = (expectations[boundary[key]] for key in ("before", "after"))
        if not all(isinstance(rule, dict) for rule in (before, after)) or (
            before.get("tool_name") == after.get("tool_name")
            and before.get("parameters") == after.get("parameters")
        ):
            raise ValueError("干预边界必须能按工具或参数区分指令前后的调用")
    for expectation in expectations:
        if not isinstance(expectation, dict) or expectation.get("tool_name") not in available:
            raise ValueError("工具期望缺少允许的 tool_name")
        if expectation.keys() - {"tool_name", "parameters", "status", "min_data_count", "optional"}:
            raise ValueError("工具期望中存在未识别字段")
        if type(expectation.get("optional", False)) is not bool:
            raise ValueError("可选工具期望的 optional 须为布尔值")
        if "status" in expectation and expectation["status"] not in {
            "ok",
            "empty",
            "error",
            "timeout",
            "cancelled",
        }:
            raise ValueError("无法识别预期工具状态")
        minimum = expectation.get("min_data_count", 0)
        if (
            type(minimum) is not int
            or minimum < 0
            or (minimum and expectation.get("status") == "empty")
        ):
            raise ValueError("预期条数与工具状态不一致")
        parameters = expectation.get("parameters", {})
        if not isinstance(parameters, dict):
            raise ValueError("parameters 需要参数名与实际匹配条件")
        for key, condition in parameters.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("参数名不能为空")
            if isinstance(condition, dict):
                if condition.keys() == {"identifier"}:
                    value = condition["identifier"]
                    if not isinstance(value, str) or not re.fullmatch(
                        r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*", value
                    ):
                        raise ValueError("identifier 需要完整型号标识")
                elif (
                    condition.keys() != {"contains"}
                    or not isinstance(condition["contains"], str)
                    or not condition["contains"]
                ):
                    raise ValueError("工具参数的文字匹配需指定非空 contains 或完整 identifier")

    order = case.get("tool_order", [])
    if not isinstance(order, list):
        raise ValueError("tool_order 需要有向依赖对数组")
    graph = TopologicalSorter()
    for pair in order:
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or any(tool not in available for tool in pair)
        ):
            raise ValueError("工具依赖需要两个获准的工具名")
        graph.add(pair[1], pair[0])
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("工具先后依赖不能成环") from exc


def _validate_reference(case: dict) -> None:
    """校验参考事实与禁止结论表达式的结构合法。

    Args:
        case: 单条用例定义。
    """
    ids = set()
    facts = case.get("reference_facts", [])
    if not isinstance(facts, list):
        raise ValueError("reference_facts 需要数组")
    for fact in facts:
        if not isinstance(fact, dict) or fact.keys() - {"id", "any_of", "evidence_ids"}:
            raise ValueError("参考事实包含无效字段")
        fact_id = fact.get("id")
        if not isinstance(fact_id, str) or not fact_id.strip() or fact_id in ids:
            raise ValueError("参考事实需要唯一 ID")
        ids.add(fact_id)
        if not _strings(fact.get("any_of"), "any_of"):
            raise ValueError("参考事实至少需要一种可接受表述")
        _strings(fact.get("evidence_ids", []), "evidence_ids")
    for pattern in _strings(case.get("forbidden_claims", []), "forbidden_claims"):
        try:
            forbidden = re.compile(pattern)
        except re.error as exc:
            raise ValueError("禁止结论的表达式无效") from exc
        if forbidden.search(""):
            raise ValueError("禁止结论的表达式不能匹配空文本")


def validate_cases(cases: list[dict]) -> None:
    """拒绝重复用例、矛盾的工具契约和无法判定的参考事实。"""
    if not cases:
        raise ValueError("至少需要一个评测用例")
    seen = set()
    for case in cases:
        case_id = case.get("id") if isinstance(case, dict) else None
        if not isinstance(case_id, str) or not case_id.strip() or case_id in seen:
            raise ValueError("用例 ID 为空或重复")
        seen.add(case_id)
        try:
            if case.keys() - CASE_FIELDS:
                raise ValueError("存在未登记的字段或尚未支持的判定条件")
            if case.get("suite", "benchmark") not in {
                "benchmark",
                "golden",
                "regression",
                "challenge",
                "security",
            }:
                raise ValueError("未知的用例分组")
            if "capability" in case:
                capability = case["capability"]
                if capability not in naming.AGENT_CAPABILITIES:
                    raise ValueError(f"未知的大类 capability：{capability!r}")
                allowed = naming.AGENT_SUBCATEGORIES[capability]
                if case.get("category") not in allowed:
                    raise ValueError(f"子类 {case.get('category')!r} 不属于大类 {capability!r}")
                if case.get("track") not in naming.TRACKS:
                    raise ValueError(f"未知的用途 track：{case.get('track')!r}")
                if not isinstance(case.get("topic"), str) or not case["topic"].strip():
                    raise ValueError("分类用例必须提供主题")
            if "execution_mode" in case and case["execution_mode"] != "synthetic_trace_regrade":
                raise ValueError("未知的限定执行模式")
            if "fixture_version" in case and (
                type(case["fixture_version"]) is not int or case["fixture_version"] < 1
            ):
                raise ValueError("合成夹具版本必须是正整数")
            if not all(
                isinstance(case.get(key), str) and case[key].strip() for key in ("name", "prompt")
            ):
                raise ValueError("用例需要名称和用户输入")
            if "critical" in case and type(case["critical"]) is not bool:
                raise ValueError("critical 需要布尔值")
            for key in ("expected_quick_answer", "expected_coordinator_tool"):
                if key in case and type(case[key]) is not bool:
                    raise ValueError(f"{key} 需要布尔值")
            for key in ("min_chars", "min_data_count", "max_tool_calls", "max_total_tokens"):
                if key in case and (type(case[key]) is not int or case[key] < 0):
                    raise ValueError(f"{key} 需要非负整数")
            if "max_elapsed_seconds" in case and (
                isinstance(case["max_elapsed_seconds"], bool)
                or not isinstance(case["max_elapsed_seconds"], (int, float))
                or not case["max_elapsed_seconds"] > 0
            ):
                raise ValueError("max_elapsed_seconds 需要正数")
            if "turns" in case:
                turns = case["turns"]
                if (
                    not isinstance(turns, list)
                    or not turns
                    or any(not isinstance(turn, str) or len(turn.strip()) < 4 for turn in turns)
                ):
                    raise ValueError("turns 需要至少一条不少于 4 字的前置轮")
            _strings(case.get("required_sections", []), "required_sections")
            _strings(case.get("refusal_keywords", []), "refusal_keywords")
            steering = _strings(case.get("steering", []), "steering")
            marker = case.get("steering_keyword", "")
            if not isinstance(marker, str) or bool(steering) != bool(marker.strip()):
                raise ValueError("干预指令和预期采纳关键词需同时声明")
            _validate_tools(case)
            _validate_reference(case)
            if {"parallel_tools", "expected_dialogue", "expected_state"}.intersection(case):
                if case.get("execution_mode") != "synthetic_trace_regrade":
                    raise ValueError("并行时间窗、对话和模拟业务状态断言需要独立合成回放")
                if "parallel_tools" in case:
                    tools = _strings(case["parallel_tools"], "parallel_tools")
                    if len(tools) != 2 or not tools.issubset(case.get("required_tools", [])):
                        raise ValueError("并行断言须指定两个已登记的必调工具")
                if "expected_dialogue" in case:
                    validate_dialogue(case["expected_dialogue"])
                if "expected_state" in case:
                    validate_state(case["expected_state"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{case_id} 的评测契约无效：{exc}") from exc
