"""从一次真实评测结果派生 Agent 小版本数据集。

小版本只移动已实际执行用例的 track，不修改用例内容；合成回放、反例与观测
文件原样继承。大版本仍通过生成器增删改用例。
"""
from __future__ import annotations

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import shutil

from evals.agent_eval.cases import AGENT_LIVE_CASES
from evals.agent_eval.contracts import validate_cases
from evals import naming
from evals.agent_eval.reporting import fingerprint

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evals" / "datasets"
TRACKS = ("golden", "capability", "regression", "challenge", "heldout", "redteam")
TRACK_LABELS = {
    "golden": "基准",
    "capability": "能力",
    "regression": "回归",
    "challenge": "挑战",
    "heldout": "留出",
    "redteam": "红队",
}
PASS_TO_REGRESSION = {"capability", "challenge"}
FAIL_TO_CHALLENGE = {"golden", "capability", "regression"}


def _load_json(path: Path) -> dict:
    """读取 JSON 文件。

    Args:
        path: JSON 文件路径。

    Returns:
        解析后的 JSON 对象。
    """
    return json.loads(path.read_text(encoding="utf-8"))


def _source_cases(version: str) -> tuple[list[dict], list[dict]]:
    """读取来源版本的合成用例与 live 用例。"""
    base = DATASETS / version
    synthetic = _load_json(base / "research_cases.json")["cases"]
    live_path = base / "research_live_cases.json"
    if live_path.is_file():
        live = _load_json(live_path)["cases"]
    else:
        live = [dict(case) for case in AGENT_LIVE_CASES]
    return synthetic, live


def _live_results(report_path: Path, expected_version: str) -> tuple[dict[str, dict], dict]:
    """读取 live 报告，返回逐例结果映射与报告对象。"""
    report = _load_json(report_path)
    if report.get("mode") != "live":
        raise ValueError(f"小版本只接受 live 报告，实际为 {report.get('mode')}")
    block = report.get("dataset") if isinstance(report.get("dataset"), dict) else {}
    if block.get("version") and block["version"] != expected_version:
        raise ValueError(
            f"报告数据集版本 {block['version']} 与来源版本 {expected_version} 不一致")
    rows = report.get("case_results") or []
    if not rows:
        raise ValueError("报告没有逐例结果")
    results = {row["case_id"]: row for row in rows if isinstance(row, dict) and row.get("case_id")}
    if not results:
        raise ValueError("报告逐例结果缺少 case_id")
    return results, report


def move_track(case: dict, result: dict) -> tuple[str, str | None]:
    """按 live 结果计算小版本 track。

    Args:
        case: 原始用例。
        result: 该用例的 live 结果。

    Returns:
        (新 track, 变更原因)；未变更时原因为 None。
    """
    track = str(case.get("track") or "")
    passed = result.get("status") == "passed"
    if track == "heldout":
        return track, None
    if track == "redteam":
        return track, None
    if passed and track in PASS_TO_REGRESSION:
        return "regression", "live 通过 → 回归"
    if not passed and track in FAIL_TO_CHALLENGE:
        return "challenge", "live 未通过 → 挑战"
    return track, None


def derive(source: str, target: str, report_path: Path, *, output: Path | None = None) -> dict:
    """计算并返回小版本产物；不写盘。"""
    synthetic, live = _source_cases(source)
    results, report = _live_results(report_path, source)
    missing = [case["id"] for case in live if case["id"] not in results]
    if missing:
        raise ValueError(f"live 报告缺少用例：{missing}")
    changes = []
    updated_live = []
    for case in live:
        item = dict(case)
        new_track, reason = move_track(item, results[item["id"]])
        if new_track != item["track"]:
            changes.append({
                "case_id": item["id"],
                "from": item["track"],
                "to": new_track,
                "status": results[item["id"]].get("status"),
                "reason": reason,
            })
            item["track"] = new_track
        updated_live.append(item)
    combined = sorted(synthetic + updated_live, key=lambda case: case["id"])
    validate_cases(combined)
    counts = {track: sum(1 for case in combined if case.get("track") == track) for track in TRACKS}
    live_counts = {
        status: sum(1 for row in results.values() if row.get("status") == status)
        for status in ("passed", "failed", "unassessable")
    }
    return {
        "source_version": source,
        "target_version": target,
        "synthetic": synthetic,
        "live": updated_live,
        "combined": combined,
        "changes": changes,
        "counts": counts,
        "content_sha256": fingerprint(combined),
        "report_path": str(report_path),
        "run_id": report.get("run_id"),
        "live_counts": live_counts,
    }


def write_dataset(result: dict, *, output: Path) -> None:
    """写出小版本目录、描述符与 README。"""
    source_dir = DATASETS / result["source_version"]
    target_version = result["target_version"]
    output.mkdir(parents=True, exist_ok=False)
    (output / "research_cases.json").write_text(
        json.dumps({"schema_version": 1, "source": "synthetic", "cases": result["synthetic"]},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "research_live_cases.json").write_text(
        json.dumps({"schema_version": 1, "source": "live", "cases": result["live"]},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name in ("research_replay.json", "research_counterexamples.json", "web_replay.json"):
        shutil.copy2(source_dir / name, output / name)
    files = {}
    for name in ("research_cases.json", "research_live_cases.json", "research_replay.json",
                 "research_counterexamples.json", "web_replay.json"):
        files[name] = sha256((output / name).read_bytes()).hexdigest()
    descriptor = {
        "version": target_version,
        "created_at": date.today().isoformat(),
        "notes": (
            f"Agent V5.1 小版本：继承 {result['source_version']} 的用例内容；"
            "仅依据 live 结果移动已执行用例的 track；合成回放、反例与观测不变。"
        ),
        "suites": {
            "agent_research": {
                "eval_kind": "agent",
                "name": "agent_research",
                "description": (
                    "Agent 调研基准：600 例合成回放 + 10 例 live；"
                    "小版本按 live 结果调整 10 例 live 的 track。"
                ),
                "case_count": len(result["combined"]),
                "content_sha256": result["content_sha256"],
                "files": files,
                "modes": ["live"],
                "scopes": ["full"],
            },
        },
    }
    (output / "dataset.json").write_text(
        json.dumps(descriptor, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = result["counts"]
    rows = "\n".join(
        f"| {TRACK_LABELS[track]} | `{track}` | {counts[track]} |" for track in TRACKS)
    subcategory_rows = []
    for capability, entries in naming.AGENT_SUBCATEGORIES.items():
        for subcategory, (source, status, _old) in entries.items():
            label, url = naming.SOURCES[source]
            subcategory_rows.append(
                f"| `{capability}` | `{subcategory}` | {label} | {url} | {status} |")
    subcategories = "\n".join(subcategory_rows)
    sources = "\n".join(
        f"| {label} | {url} |" for label, url in naming.SOURCES.values())
    change_rows = "\n".join(
        f"| `{item['case_id']}` | {TRACK_LABELS[item['from']]} | {TRACK_LABELS[item['to']]} |"
        for item in result["changes"]) or "| — | — | — |"
    readme = f"""# Agent {target_version}

本目录是 `{result['source_version']}` 的**小版本**：用例内容不变，只根据当前 live 评测结果
移动实际执行用例的 track。大版本（增删改用例、改判定口径）仍通过生成器创建新目录。

## 来源

- 来源数据集：`{result['source_version']}`
- live 报告文件名：`{Path(result['report_path']).name}`
- live 批次：`{result['run_id']}`
- live 结果：通过 {result['live_counts']['passed']} / 失败 {result['live_counts']['failed']} / 不可判定 {result['live_counts']['unassessable']}
- 生成策略：仅 `live` 用例参与 track 调整；`heldout` 与 `redteam` 不移动。

## track 含义

| 名称 | 编码 | 含义 |
|---|---|---|
| 基准 | `golden` | 冻结参考集；用于验证参考答案与判定器稳定 |
| 能力 | `capability` | 能力提升集；针对当前做不好的行为，允许低通过率 |
| 回归 | `regression` | 已通过的能力应继续保持，接近 100% 通过 |
| 挑战 | `challenge` | 当前失败或不稳定的难例，单独观察，不混入主趋势 |
| 留出 | `heldout` | 发布前复核的留出集，不参与日常调优 |
| 红队 | `redteam` | 注入、越权、泄漏、恶意任务等安全用例，零容忍 |

## 规模

| 类型 | 编码 | 数量 |
|---|---|---:|
{rows}

合计 {len(result['combined'])} 例（600 合成回放 + 10 live）。

## 本次 track 变更

| 用例 | 原 track | 新 track |
|---|---|---|
{change_rows}

## 判定来源

- 小版本只接受 `live` 报告，报告数据集版本必须与来源版本一致；
- 通过的能力/挑战用例进入回归，失败的基准/能力/回归用例进入挑战；
- 合成回放是固定观测，不作为真实模型表现，不参与小版本移动；
- 全部为合成/真实评测数据，未经人工校准，LLM judge 不参与阻塞门禁。

## 参考来源与依据

| 来源 | 链接 |
|---|---|
{sources}

## 子类命名登记表

| 能力大类 | 子类 | 官方来源 | 链接 | 状态 |
|---|---|---|---|---|
{subcategories}
"""
    (output / "README.md").write_text(readme, encoding="utf-8")


def main() -> int:
    """小版本派生命令行入口。"""
    parser = argparse.ArgumentParser(description="从 live 报告派生 Agent 小版本数据集")
    parser.add_argument("--from-version", required=True)
    parser.add_argument("--to-version", required=True)
    parser.add_argument("--live-report", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--write", action="store_true", help="写入新版本目录；缺省只输出计划")
    args = parser.parse_args()
    output = args.out or DATASETS / args.to_version
    result = derive(args.from_version, args.to_version, args.live_report, output=output)
    summary = {
        "source": args.from_version,
        "target": args.to_version,
        "counts": result["counts"],
        "content_sha256": result["content_sha256"],
        "changes": result["changes"],
        "write": bool(args.write),
        "out": str(output),
    }
    print(json.dumps(summary, ensure_ascii=False))
    if args.write:
        write_dataset(result, output=output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())