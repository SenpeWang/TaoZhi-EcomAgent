"""评测中心命令行：数据集登记、报告发布、基线设置、数据清理与入库自检。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from evals.center import baselines, check as check_module, datasets, publish, purge as purge_module

from taozhi.config import DEFAULT_TENANT_CODE
from taozhi.domain.interfaces.ports import get_evaluation_store
from taozhi.interface.container import bootstrap_runtime

SCOPES = publish.SCOPE_VALUES
MODES = publish.MODE_VALUES


def _tenant_code(args: argparse.Namespace) -> str:
    """解析租户编码：命令行参数优先，其次环境变量，最后 mofa。

    Args:
        args: 命令行参数。

    Returns:
        租户编码。
    """
    return (
        getattr(args, "tenant_code", None)
        or os.environ.get("ECOM_TENANT_CODE")
        or DEFAULT_TENANT_CODE
    )


def _identity(args: argparse.Namespace) -> tuple[str, str]:
    """解析租户与账号编号：显式 ID 优先，否则按租户编码 + 登录名查询。"""
    tenant_id = getattr(args, "tenant_id", None)
    owner_id = getattr(args, "owner_id", None) or getattr(args, "actor_id", None)
    if tenant_id or owner_id:
        if not (tenant_id and owner_id):
            raise ValueError("--tenant-id 与 --owner-id/--actor-id 需要同时提供")
        return tenant_id, owner_id
    username = (
        getattr(args, "owner_username", None)
        or getattr(args, "actor_username", None)
        or os.environ.get("ECOM_OWNER_USERNAME")
        or "owner"
    )
    return publish.resolve_owner(_tenant_code(args), username)


def _print_json(payload: dict) -> None:
    """把结果以单行 JSON 打印到标准输出。

    Args:
        payload: 待输出的结果字典。
    """
    print(json.dumps(payload, ensure_ascii=False, default=str))


def _collect_reports(directory: Path, kind: str) -> list[Path]:
    """按报告类型枚举目录内可入库的报告文件，保持路径有序。"""
    root = Path(directory)
    agent_paths = sorted(root.rglob("agent_eval_report_*.json"))
    if kind == "rag":
        return sorted(root.glob("*.json"))
    if kind == "agent":
        return agent_paths
    paths = sorted(root.glob("*.json")) + agent_paths
    seen: set[Path] = set()
    ordered = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            ordered.append(path)
    return ordered


def _cmd_register(args: argparse.Namespace) -> int:
    """执行数据集登记子命令，输出登记版本与数据集编号。

    Args:
        args: 命令行参数。

    Returns:
        进程退出码 0。
    """
    versions: dict[str, str] = {}
    if args.version:
        versions["rag"] = args.version
        versions["agent"] = args.version
    if args.rag_version:
        versions["rag"] = args.rag_version
    if args.agent_version:
        versions["agent"] = args.agent_version
    tenant_id, actor_id = _identity(args)
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        rows = datasets.register(tx, versions or None, tenant_id, actor_id, refresh=args.refresh)
    resolved = {suite: datasets.current_version(suite) for suite in datasets.SUITES}
    _print_json({"versions": resolved, "datasets": [row["dataset_id"] for row in rows]})
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    """执行报告发布子命令，逐份入库并汇总失败数。

    Args:
        args: 命令行参数。

    Returns:
        有失败返回 2，否则返回 0。
    """
    tenant_id, owner_id = _identity(args)
    if args.report is None and args.reports_dir is None:
        raise ValueError("请指定 --report 或 --reports-dir")
    paths = (
        [Path(args.report)]
        if args.report is not None
        else _collect_reports(args.reports_dir, args.kind)
    )
    if not paths:
        raise ValueError(f"目录内没有可入库的报告：{args.reports_dir}")
    created = duplicated = failed = 0
    results: list[dict] = []
    for path in paths:
        try:
            result = publish.publish_report(
                path,
                tenant_id=tenant_id,
                owner_id=owner_id,
                kind=args.kind,
                profile_id=args.profile_id,
                mark_baseline=args.baseline,
                dataset_id=args.dataset_id,
                dataset_version=args.dataset_version,
                scope=args.scope,
                mode=args.mode,
                notes=args.notes,
                snapshot_id=args.snapshot_id or None,
                run_seq=args.run_seq,
                parent_run_id=args.parent_run_id or None,
                trigger_note=args.trigger_note or None,
            )
        except (OSError, ValueError) as exc:
            failed += 1
            print(f"失败 {path.name}（{exc}）")
            continue
        results.append(result)
        if result["created"]:
            created += 1
            print(f"已入库 {path.name} 批次 {result['run_id']}")
        else:
            duplicated += 1
            print(f"已存在 {path.name} 批次 {result['run_id']}")
    if args.report is not None and len(results) == 1:
        summary = results[0]
    else:
        summary = {
            "total": len(paths),
            "created": created,
            "duplicate": duplicated,
            "failed": failed,
        }
    _print_json(summary)
    return 2 if failed else 0


def _cmd_baseline(args: argparse.Namespace) -> int:
    """执行基线锁定子命令并输出基线摘要。

    Args:
        args: 命令行参数。

    Returns:
        进程退出码 0。
    """
    tenant_id, actor_id = _identity(args)
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        row = baselines.set_baseline(tx, tenant_id, actor_id, args.run_id, args.note)
    _print_json(
        {
            "baseline_id": row["baseline_id"],
            "run_id": row["run_id"],
            "dataset_id": row["dataset_id"],
            "dataset_version": row["dataset_version"],
            "scope": row["scope"],
            "mode": row["mode"],
        }
    )
    return 0


def _cmd_purge(args: argparse.Namespace) -> int:
    """按口径清理评测批次或数据集；默认只预演，确认后执行并留审计。"""
    tenant_id, actor_id = _identity(args)
    stats = purge_module.purge(
        tenant_id=tenant_id,
        actor_id=actor_id,
        mode=args.mode,
        include_audit=args.include_audit,
        dry_run=not args.yes,
    )
    _print_json(stats)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    """执行入库自检子命令，打印失败项与统计并输出 JSON 结论。

    Args:
        args: 命令行参数。

    Returns:
        自检未通过返回 1，否则返回 0。
    """
    try:
        failures, stats = check_module.run_check(_tenant_code(args))
    except (OSError, ValueError) as exc:
        print(f"自检执行失败：{exc}")
        _print_json({"ok": False, "failures": 1})
        return 1
    for failure in failures:
        print(f"FAIL {failure}")
    print(
        f"自检{'通过' if not failures else '未通过'}：数据集 {stats['checked_suites']} 个套件、"
        f"批次 {stats['runs']}、用例 {stats['cases']}、active 基线 {stats['baselines_active']}、"
        f"报告 {stats['reports_checked']}、快照 {stats['runs_with_snapshot']} 个批次"
        f"（缺失 {stats['snapshot_missing']}、未绑定 {stats['runs_without_snapshot']}、"
        f"序号重复 {stats['run_seq_duplicates']}）"
    )
    _print_json({"ok": not failures, "failures": len(failures), **stats})
    return 1 if failures else 0


def _add_identity(parser: argparse.ArgumentParser, *, actor_name: str = "owner") -> None:
    """向子命令参数解析器追加租户与账号身份参数。

    Args:
        parser: 子命令参数解析器。
        actor_name: 操作账号参数名。
    """
    parser.add_argument("--tenant-id", help="直接指定租户编号")
    parser.add_argument(f"--{actor_name}-id", help="直接指定操作账号编号")
    parser.add_argument("--tenant-code", help="按租户编码解析（默认 mofa）")
    parser.add_argument(f"--{actor_name}-username", help="按登录名解析（默认 owner）")


def build_parser() -> argparse.ArgumentParser:
    """构造评测中心命令行参数解析器。"""
    bootstrap_runtime()
    parser = argparse.ArgumentParser(prog="evals.center.cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    register = sub.add_parser("register", help="登记数据集版本")
    register.add_argument("--version", help="同时指定 RAG 与 Agent 的数据集版本")
    register.add_argument("--rag-version", help="RAG 数据集版本，默认最新 rag_v*")
    register.add_argument("--agent-version", help="Agent 数据集版本，默认最新 agent_v*")
    register.add_argument(
        "--refresh",
        action="store_true",
        help="用仓库原始用例覆盖已登记元数据与用例明细（存量数据透明化刷新）",
    )
    _add_identity(register, actor_name="actor")
    register.set_defaults(handler=_cmd_register)

    publish_cmd = sub.add_parser("publish", help="发布评测报告入库")
    publish_cmd.add_argument("--kind", choices=("auto", "agent", "rag"), default="auto")
    publish_cmd.add_argument("--report", type=Path, help="单份报告路径")
    publish_cmd.add_argument("--reports-dir", type=Path, help="批量报告目录")
    publish_cmd.add_argument("--profile-id", help="指定算法版本编号")
    publish_cmd.add_argument("--baseline", action="store_true", help="入库后锁定为基线")
    publish_cmd.add_argument("--dataset-id", help="指定数据集编号")
    publish_cmd.add_argument("--dataset-version", help="指定数据集版本")
    publish_cmd.add_argument("--scope", choices=SCOPES, help="评测口径")
    publish_cmd.add_argument("--mode", choices=MODES, help="执行方式")
    publish_cmd.add_argument("--notes", default="", help="入库与基线备注")
    publish_cmd.add_argument("--snapshot-id", default="", help="触发阶段的数据集内容快照编号")
    publish_cmd.add_argument("--run-seq", type=int, default=None, help="触发阶段分配的运行序号")
    publish_cmd.add_argument("--parent-run-id", default="", help="重跑来源批次编号")
    publish_cmd.add_argument("--trigger-note", default="", help="触发说明")
    publish_cmd.add_argument("--tenant-id")
    publish_cmd.add_argument("--owner-id")
    publish_cmd.add_argument("--tenant-code")
    publish_cmd.add_argument("--owner-username")
    publish_cmd.set_defaults(handler=_cmd_publish)

    baseline = sub.add_parser("baseline", help="把批次设为基线")
    baseline.add_argument("--run-id", required=True)
    baseline.add_argument("--note", default="")
    _add_identity(baseline, actor_name="actor")
    baseline.set_defaults(handler=_cmd_baseline)

    purge_cmd = sub.add_parser("purge", help="清理评测批次或数据集（默认预演）")
    purge_cmd.add_argument(
        "--mode",
        choices=purge_module.MODES,
        default="runs",
        help="runs=全部批次与算法版本；all=同时删数据集",
    )
    purge_cmd.add_argument("--include-audit", action="store_true", help="同时删除审计留痕")
    purge_cmd.add_argument("--yes", action="store_true", help="确认执行；缺省只预演")
    _add_identity(purge_cmd, actor_name="actor")
    purge_cmd.set_defaults(handler=_cmd_purge)

    check = sub.add_parser("check", help="校验数据集、基线与报告对象一致性")
    check.add_argument("--tenant-code")
    check.set_defaults(handler=_cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令行入口，返回进程退出码。"""
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except ValueError as exc:
        print(f"执行失败：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件读写失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
