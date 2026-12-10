"""评测任务执行：运行器进度回报、入库终态、超时与取消。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import sys
import threading
import time

from fastapi.testclient import TestClient

from taozhi.application.evaluation import execution
from taozhi.domain.interfaces.ports import get_evaluation_store
from taozhi.infrastructure.persistence import evaluation_repo, job_repo
from taozhi.infrastructure.persistence.database import database_connection
from taozhi.interface.api import app

PROJECT = Path(__file__).resolve().parents[1]
DATASET_ID = "agent_research-v1_20261123"


def _truncate_eval() -> None:
    """只清空评测中心写入，保留租户夹具供其它测试文件复用。"""
    with database_connection() as conn:
        conn.execute(
            "TRUNCATE eval_audit_logs, eval_baselines, eval_run_reports, eval_case_results, "
            "eval_runs, eval_datasets, eval_profiles CASCADE"
        )


def _truncate_all() -> None:
    """清空租户与评测中心写入，供本文件用例重新初始化夹具。"""
    with database_connection() as conn:
        conn.execute(
            "TRUNCATE eval_audit_logs, eval_baselines, eval_run_reports, eval_case_results, "
            "eval_runs, eval_datasets, eval_profiles, tenants CASCADE"
        )
        conn.execute("TRUNCATE login_attempts")


@pytest.fixture(autouse=True)
def _clean_eval_center():
    """每个用例结束后只清理评测中心数据，避免全局数据集资产影响其它测试。"""
    yield
    _truncate_eval()


def _setup() -> None:
    """动态加载数据库初始化脚本模块。"""
    spec = importlib.util.spec_from_file_location("worker_setup", PROJECT / "scripts/manage_database.py")
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    _truncate_all()
    setup.seed_test()


def _register_dataset() -> None:
    """向评测中心登记测试数据集。"""
    with database_connection() as conn:
        evaluation_repo.upsert_dataset(conn, {
            "dataset_id": DATASET_ID, "name": "agent_research", "eval_kind": "agent",
            "version": "v1_20261123", "description": "Agent 调研基准 V1",
            "source": "live", "suite": "agent_research",
            "content_sha256": "c" * 64, "case_count": 22,
            "cases": [{"id": "AGENT-001", "execution_mode": "live"}],
            "metadata": {"modes": ["live"], "scopes": ["full"]},
        })


def _admin() -> TestClient:
    """以管理员登录并返回测试客户端。"""
    client = TestClient(app)
    response = client.post("/api/auth/login", json={"username": "admin", "password": "123456"})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def _fake_materialize_cases(repo, conn, job, work_dir):
    """替身快照物化：写入最小用例文件。

    Args:
        conn: 数据库连接。
        job: 任务记录。
        work_dir: 工作目录。

    Returns:
        用例文件路径。
    """
    path = work_dir / "cases.json"
    path.write_text(json.dumps({"cases": [{"id": "FAKE-001", "execution_mode": "live"}]}),
                    encoding="utf-8")
    return path


def test_materialize_cases_requires_snapshot(monkeypatch, tmp_path) -> None:
    """没有数据集快照时直接失败，不退回运行器默认数据集。"""
    store = SimpleNamespace(dataset_snapshot_row=lambda *args: None)
    job = {"tenant_id": "tenant", "payload": {"dataset_snapshot_id": "", "dataset_version": "v1"}}
    with pytest.raises(execution.EvaluationFailed, match="缺少数据集快照"):
        execution._materialize_cases(store, object(), job, tmp_path)


def test_validate_report_binding_rejects_other_dataset(tmp_path) -> None:
    """报告数据集版本与任务绑定不一致时在入库前拒绝。"""
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"dataset": {"version": "agent_v1_20261203", "content_sha256": "b" * 64},
                                  "dataset_sha256": "b" * 64}), encoding="utf-8")
    job = {"payload": {"dataset_version": "agent_v3"}}
    with pytest.raises(execution.EvaluationFailed, match="错误的数据集版本"):
        execution._validate_report_binding(object(), report, job, {"content_sha256": "a" * 64})


def test_materialize_cases_writes_snapshot_payloads(monkeypatch, tmp_path) -> None:
    """任务快照用例被完整写入运行器 cases 文件。"""
    store = SimpleNamespace(
        dataset_snapshot_row=lambda *args: {"dataset_version": "agent_v3"},
        dataset_snapshot_cases=lambda *args: [
            {"case_payload": {"id": "A", "execution_mode": "live"}},
            {"case_payload": {"id": "B", "execution_mode": "live"}},
        ],
    )
    job = {"tenant_id": "tenant",
           "payload": {"dataset_snapshot_id": "snap_1", "dataset_version": "agent_v3"}}
    path = execution._materialize_cases(store, object(), job, tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [case["id"] for case in payload["cases"]] == ["A", "B"]


def test_runner_command_binds_cases_file_and_dataset_version(tmp_path) -> None:
    """Agent 运行器命令显式携带快照用例与数据集版本。"""
    job = {"payload": {"eval_kind": "agent", "mode": "live", "scope": "full",
                       "dataset_version": "agent_v3"}}
    dataset = {"version": "agent_v3", "metadata": {"files": {}}}
    cases_file = tmp_path / "cases.json"
    command = execution._runner_command(object(), job, dataset, tmp_path / "report",
                                        tmp_path / "progress.jsonl", cases_file)
    assert "--cases-file" in command
    assert str(cases_file) in command
    assert "--dataset-version" in command
    assert "agent_v3" in command


def test_publish_failure_reason_skips_json_summary() -> None:
    """publish 失败原因取真实错误行，而不是 JSON 汇总。"""
    import subprocess

    publish = subprocess.CompletedProcess(
        args=[], returncode=1,
        stdout='失败 report.json（报告内嵌数据集摘要与登记版本不一致）\n{"total":1,"failed":1}',
        stderr="",
    )
    assert "报告内嵌数据集摘要与登记版本不一致" in execution._publish_failure_reason(object(), publish)


def _queue_job(client: TestClient) -> dict:
    """触发一次评测运行并返回任务响应。

    Args:
        client: 测试客户端。
    """
    response = client.post("/api/evaluations/runs/trigger", json={
        "eval_kind": "agent", "dataset_id": DATASET_ID, "scope": "full",
        "mode": "live", "note": "worker 任务测试",
    })
    assert response.status_code == 202, response.text
    return job_repo.claim_next_job("worker_test")


def _job_state(job_id: str) -> dict:
    """读取任务当前状态。

    Args:
        job_id: 任务标识。
    """
    with database_connection() as conn:
        return job_repo.get_job_by_id(conn, job_id)


def test_process_evaluation_job_reports_progress_and_publishes(monkeypatch) -> None:
    """运行器成功时任务进入 completed，并带回入库批次结果。"""
    _setup()
    _register_dataset()
    job = _queue_job(_admin())

    def fake_runner(repo, job, dataset, report_dir, progress_file, cases_file):
        """替身评测执行器，写出包含数据集归属的报告与进度文件。

        Args:
            job: 任务记录。
            dataset: 数据集描述。
            report_dir: 报告输出目录。
            progress_file: 进度文件路径。
            cases_file: 任务快照物化用例文件。
        """
        report = {
            "dataset": {"version": dataset["version"], "content_sha256": dataset["content_sha256"]},
            "dataset_sha256": dataset["content_sha256"],
            "gate": {"passed": True},
        }
        script = (
            "import json, pathlib, sys\n"
            "report_dir = pathlib.Path(sys.argv[1]); progress = pathlib.Path(sys.argv[2])\n"
            "payload = json.loads(sys.argv[3])\n"
            "report_dir.mkdir(parents=True, exist_ok=True)\n"
            "(report_dir / 'result.json').write_text(json.dumps(payload), encoding='utf-8')\n"
            "progress.write_text(json.dumps({'stage': '执行用例 1/1', 'progress': 60}) + '\\n', encoding='utf-8')\n"
        )
        return [sys.executable, "-c", script, str(report_dir), str(progress_file), json.dumps(report)]

    def fake_publish(repo, job, report_path):
        """替身报告归档入口，返回固定回执。

        Args:
            job: 任务记录。
            report_path: 报告文件路径。
        """
        receipt = {"run_id": "run_fake_001", "created": True, "gate_passed": True, "dataset_id": DATASET_ID,
                   "eval_kind": "agent", "dataset_version": "v1_20261123", "scope": "full",
                   "mode": "live"}
        return [sys.executable, "-c", f"import json;print(json.dumps({receipt!r}))"]

    monkeypatch.setattr(execution, "_materialize_cases", _fake_materialize_cases)
    monkeypatch.setattr(execution, "_runner_command", fake_runner)
    monkeypatch.setattr(execution, "_publish_command", fake_publish)
    execution.process_evaluation_job(get_evaluation_store(), job)

    state = _job_state(job["id"])
    assert state["state"] == "completed", (state["stage"], state["result"])
    assert state["progress"] == 100
    assert state["result"]["run_id"] == "run_fake_001"
    assert state["result"]["gate_passed"] is True


def test_process_evaluation_job_times_out(monkeypatch) -> None:
    """运行器超过配置超时会被终止并标记失败。"""
    _setup()
    _register_dataset()
    job = _queue_job(_admin())
    monkeypatch.setenv("ECOM_EVAL_TIMEOUT_SECONDS", "2")
    monkeypatch.setattr(execution, "_materialize_cases", _fake_materialize_cases)
    monkeypatch.setattr(execution, "_runner_command",
                        lambda *args: [sys.executable, "-c", "import time; time.sleep(30)"])
    execution.process_evaluation_job(get_evaluation_store(), job)

    state = _job_state(job["id"])
    assert state["state"] == "failed", (state["stage"], state["result"])
    assert "未完成" in state["stage"]


def test_process_evaluation_job_cancel(monkeypatch) -> None:
    """运行中被取消时终止子进程并标记任务已取消。"""
    _setup()
    _register_dataset()
    job = _queue_job(_admin())
    monkeypatch.setattr(execution, "_materialize_cases", _fake_materialize_cases)
    monkeypatch.setattr(execution, "_runner_command",
                        lambda *args: [sys.executable, "-c", "import time; time.sleep(30)"])
    monkeypatch.setenv("ECOM_EVAL_TIMEOUT_SECONDS", "120")

    worker = threading.Thread(target=execution.process_evaluation_job, args=(get_evaluation_store(), job), daemon=True)
    worker.start()
    for _ in range(30):
        if _job_state(job["id"])["state"] == "running":
            break
        time.sleep(0.2)
    with database_connection() as conn:
        job_repo.mark_job_cancelled(conn, job["id"])
    worker.join(timeout=30)
    assert not worker.is_alive()
    state = _job_state(job["id"])
    assert state["state"] == "cancelled"


def _repeat_job(eval_kind: str, repeat: int, mode: str = "live") -> dict:
    """构造最小评测任务载荷，用于断言运行器命令组装。"""
    return {"payload": {"eval_kind": eval_kind, "dataset_version": "v1", "scope": "full",
                        "mode": mode, "repeat": repeat}}


def _repeat_command(tmp_path: Path, eval_kind: str, repeat: int, mode: str = "live") -> list[str]:
    """调用命令组装函数并返回命令参数列表。"""
    return execution._runner_command(
        object(), _repeat_job(eval_kind, repeat, mode), {"version": "v1"}, tmp_path,
        tmp_path / "progress.jsonl", tmp_path / "cases.json")


def test_runner_command_repeat_defaults_to_single_pass(tmp_path: Path) -> None:
    """重复次数缺省为 1 时命令与现状一致，不追加重复参数。"""
    agent = _repeat_command(tmp_path, "agent", 1)
    rag = _repeat_command(tmp_path, "rag", 1)
    assert "--trials" not in agent
    assert "--repeat" not in rag


def test_runner_command_maps_repeat_to_trials_and_rounds(tmp_path: Path) -> None:
    """Agent 映射为 --trials，RAG 映射为 --repeat。"""
    agent = _repeat_command(tmp_path, "agent", 3)
    rag = _repeat_command(tmp_path, "rag", 2)
    assert agent[agent.index("--trials") + 1] == "3"
    assert rag[rag.index("--repeat") + 1] == "2"


def test_runner_command_rejects_replay_repeat(tmp_path: Path) -> None:
    """合成回放已固定观测，重复次数大于 1 时明确失败。"""
    with pytest.raises(execution.EvaluationFailed):
        _repeat_command(tmp_path, "agent", 2, mode="synthetic_trace_regrade")
