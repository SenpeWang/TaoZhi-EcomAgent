"""Agent 小版本派生规则与版本排序的单元测试。"""
from evals import runtime_snapshot
from evals.agent_eval.derive_minor import move_track


def test_version_sort_prefers_minor_release():
    assert runtime_snapshot.version_sort_key("agent_v5.1_20261130") > \
        runtime_snapshot.version_sort_key("agent_v5_20261129")
    assert runtime_snapshot.version_sort_key("rag_v3_20261124") > \
        runtime_snapshot.version_sort_key("rag_v2_20261124")


def test_live_pass_moves_to_regression():
    case = {"id": "A", "track": "capability"}
    assert move_track(case, {"status": "passed"}) == ("regression", "live 通过 → 回归")


def test_live_failure_moves_to_challenge():
    case = {"id": "A", "track": "regression"}
    assert move_track(case, {"status": "failed"}) == ("challenge", "live 未通过 → 挑战")


def test_heldout_and_redteam_never_move():
    assert move_track({"track": "heldout"}, {"status": "failed"}) == ("heldout", None)
    assert move_track({"track": "redteam"}, {"status": "failed"}) == ("redteam", None)


def test_golden_pass_stays_golden():
    assert move_track({"track": "golden"}, {"status": "passed"}) == ("golden", None)