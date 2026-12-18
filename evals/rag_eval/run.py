"""运行企业知识库的检索、对抗与行为评测。

使用已导入的当前版 PDF 和现有业务账号。运行参数见 --help，指标口径见 BENCHMARK.md。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)


def build_parser() -> argparse.ArgumentParser:
    """构造 RAG 评测命令行参数解析器。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--quick", action="store_true", help="快速冒烟（仅检索+对抗，跳过行为层）")
    ap.add_argument("--full", action="store_true", help="三层全跑（无特殊说明时的默认行为）")
    ap.add_argument("--behavior-only", action="store_true", help="只重跑行为层")
    ap.add_argument("--adversarial-only", action="store_true", help="只重跑对抗层（规则判定）")
    ap.add_argument("--retrieval-only", action="store_true", help="只重跑检索层")
    ap.add_argument("--dataset-version", help="任务绑定的 RAG 数据集版本")
    ap.add_argument("--report-path", type=Path, help="报告输出路径，默认写入报告目录的时间戳文件")
    ap.add_argument("--progress-jsonl", type=Path, help="阶段进度 JSONL，供评测任务面板轮询")
    ap.add_argument("--only", default="", help="只跑指定类别，逗号分隔（冒烟/定位用）")
    ap.add_argument("--repeat", type=int, default=1, help="多轮重复次数，>1 时计算稳定性 pass^k")
    ap.add_argument(
        "--concurrency",
        default="auto",
        help="HTTP 用例并发度：auto 启用 1/2/4/8 自适应退避升降档，或指定正整数固定并发",
    )
    ap.add_argument(
        "--max-concurrency",
        type=int,
        default=8,
        help="自适应并发上限（按 2 的幂阶梯探测，默认 8）",
    )
    ap.add_argument(
        "--corpus-scope",
        choices=("all", "syn"),
        default="all",
        help="检索语料范围：all 贴近全量生产库；syn 仅在 SYN_ 合成语料内隔离排障",
    )
    ap.add_argument(
        "--api-url",
        default="",
        help="被测服务 API 基址，默认读 ECOM_API_BASE_URL / Config.api_base_url",
    )
    ap.add_argument(
        "--sla-simple-s", type=float, default=None, help="简单问/问数 E2E SLA 上限（秒）"
    )
    ap.add_argument(
        "--sla-complex-s", type=float, default=None, help="复杂多跳/长文档 E2E SLA 上限（秒）"
    )
    ap.add_argument(
        "--sla-adversarial-s", type=float, default=None, help="对抗层 E2E SLA 上限（秒）"
    )
    ap.add_argument("--skip-preflight", action="store_true", help="跳过运行前服务与夹具就绪强检查")
    ap.add_argument(
        "--checkpoint-file",
        type=Path,
        default=None,
        help="逐例断点续跑 JSONL 文件路径（启用后边跑边落盘）",
    )
    ap.add_argument(
        "--resume", action="store_true", help="从 --checkpoint-file 恢复，跳过已完成的有效用例"
    )
    ap.add_argument(
        "--retry-failed-from",
        type=Path,
        default=None,
        help="仅重跑指定历史报告 JSON 中失败或异常的用例",
    )
    ap.add_argument("--compare", action="store_true", help="与基线对比")
    ap.add_argument("--save-baseline", action="store_true", help="锁定为基线")
    ap.add_argument(
        "--gate",
        action="store_true",
        help="按生产阈值校验，未达标退出码 1（供 CI 阻塞合并）",
    )
    return ap


def _resolve_concurrency(raw: Any, max_concurrency: int) -> tuple[bool, int, int]:
    """解析并发模式与上限：``auto`` 走自适应阶梯，正整数走固定并发。"""
    cap = max(1, int(max_concurrency or 8))
    text = str(raw if raw is not None else "auto").strip().lower()
    if text in {"", "auto"}:
        return True, min(2, cap), cap
    try:
        fixed = int(text)
    except ValueError as exc:
        raise SystemExit(f"无效的 --concurrency 参数：{raw!r}（仅支持 auto 或正整数）") from exc
    if fixed < 1:
        raise SystemExit(f"无效的 --concurrency 参数：{raw!r}（必须 >= 1）")
    return False, fixed, max(fixed, cap)


def _judges_sha256() -> str:
    """计算 RAG 评测运行器、判定与指标实现文件摘要。"""
    files = (
        "evals/rag_eval/run.py",
        "evals/rag_eval/client.py",
        "evals/rag_eval/retrieval.py",
        "evals/rag_eval/adversarial.py",
        "evals/rag_eval/behavior.py",
        "evals/rag_eval/reporting.py",
        "evals/rag_eval/ragas_eval.py",
        "evals/metrics.py",
    )
    digest = hashlib.sha256()
    for rel in files:
        digest.update((ROOT / rel).read_bytes())
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> None:
    """命令行入口：按模式运行评测、对比基线并写报告。"""
    args = build_parser().parse_args(argv)

    from evals import runtime_snapshot
    from evals.history_log import append_rag_eval_record
    from evals.rag_eval import adversarial, behavior, client, reporting, retrieval
    from evals.rag_eval.checkpoint import CheckpointStore, failed_case_ids_from_report

    from taozhi.interface.container import bootstrap_runtime

    bootstrap_runtime(worker=True)
    if args.progress_jsonl:
        args.progress_jsonl.parent.mkdir(parents=True, exist_ok=True)
        args.progress_jsonl.write_text("", encoding="utf-8")
        os.environ["ECOM_EVAL_PROGRESS_FILE"] = str(args.progress_jsonl)

    adaptive_conc, initial_conc, max_conc = _resolve_concurrency(
        args.concurrency, args.max_concurrency
    )
    cfg = client.build_eval_config(
        dataset_version=args.dataset_version,
        progress_file=os.environ.get("ECOM_EVAL_PROGRESS_FILE") or "",
        only_cats={x.strip() for x in (args.only or "").split(",") if x.strip()},
        repeat_count=args.repeat,
        concurrency=initial_conc,
        adaptive_concurrency=adaptive_conc,
        max_concurrency=max_conc,
        corpus_scope=args.corpus_scope,
        api_base_url=args.api_url,
        sla_simple_s=args.sla_simple_s,
        sla_complex_s=args.sla_complex_s,
        sla_adversarial_s=args.sla_adversarial_s,
        eval_password=os.environ.get("ECOM_EVAL_PASSWORD", "taozhi2026eval"),
    )
    client.report_progress(cfg, "准备评测环境", 5)
    need_emb = not args.adversarial_only
    if not args.skip_preflight:
        client.preflight_check(cfg, need_http=True, need_embedding=need_emb)

    scope = (
        "adversarial"
        if args.adversarial_only
        else "behavior"
        if args.behavior_only
        else "retrieval"
        if args.retrieval_only
        else "quick"
        if args.quick
        else "full"
    )
    suite = "rag_adversarial" if scope == "adversarial" else "rag_core"
    result = {
        "schema_version": 1,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "git": client.git_sha(),
        "scope": scope,
        "dataset": runtime_snapshot.dataset_meta(suite, cfg.dataset_version),
        "algorithm": runtime_snapshot.algorithm_snapshot(judges_sha=_judges_sha256()),
        "config": {
            "repeat": cfg.repeat_count,
            "concurrency": cfg.concurrency,
            "concurrency_mode": "adaptive" if cfg.adaptive_concurrency else "fixed",
            "max_concurrency": cfg.max_concurrency,
            "corpus_scope": cfg.corpus_scope,
        },
    }
    checkpoint = CheckpointStore(args.checkpoint_file) if args.checkpoint_file else None
    retry_case_ids = (
        failed_case_ids_from_report(args.retry_failed_from) if args.retry_failed_from else None
    )
    client.live_start(cfg, result["at"], result["git"])
    try:
        if args.retrieval_only:
            client.report_progress(cfg, "检索层", 10)
            result["retrieval"] = retrieval.phase_retrieval(
                cfg,
                checkpoint=checkpoint,
                resume=bool(args.resume),
                retry_case_ids=retry_case_ids,
            )
            client.report_progress(cfg, "检索层完成", 35)
        elif args.adversarial_only:
            client.report_progress(cfg, "对抗层", 40)
            result["adversarial"] = adversarial.phase_adversarial(cfg)
            client.report_progress(cfg, "对抗层完成", 60)
        elif args.behavior_only:
            client.report_progress(cfg, "行为层", 65)
            result["behavior"] = behavior.phase_behavior(
                cfg,
                checkpoint=checkpoint,
                resume=bool(args.resume),
                retry_case_ids=retry_case_ids,
            )
            client.report_progress(cfg, "行为层完成", 85)
        else:
            client.report_progress(cfg, "检索层", 10)
            result["retrieval"] = retrieval.phase_retrieval(
                cfg,
                checkpoint=checkpoint,
                resume=bool(args.resume),
                retry_case_ids=retry_case_ids,
            )
            client.report_progress(cfg, "检索层完成", 30)
            client.report_progress(cfg, "对抗层", 35)
            result["adversarial"] = adversarial.phase_adversarial(cfg)
            client.report_progress(cfg, "对抗层完成", 55)
            if args.full or not args.quick:
                client.report_progress(cfg, "行为层", 60)
                result["behavior"] = behavior.phase_behavior(
                    cfg,
                    checkpoint=checkpoint,
                    resume=bool(args.resume),
                    retry_case_ids=retry_case_ids,
                )
                client.report_progress(cfg, "行为层完成", 85)
    finally:
        client.live_emit(cfg, {"type": "end", "at": result["at"]})

    six = reporting.six_metrics(result)
    result["six_metrics"] = six
    reporting.print_six(six)
    client.report_progress(cfg, "汇总六项指标", 90)
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    if args.report_path:
        path = Path(args.report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        path = cfg.out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{result['git']}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果已存档: {path}")
    client.report_progress(cfg, "报告已存档", 95)

    log_file = append_rag_eval_record(result, path)
    print(f"台账已增量追加: {log_file}")
    stat_rows = []
    if args.compare and cfg.baseline_path.exists():
        baseline = json.loads(cfg.baseline_path.read_text(encoding="utf-8"))
        stat_rows = reporting.compare(result, baseline)
        reporting.print_compare(stat_rows)
    elif args.compare:
        print(f"\n⚠ 没有基线文件 {cfg.baseline_path.name}，本次不做对比")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2)[:2000])

    if args.gate:
        floors, missed = reporting.gate_check(six)
        regressions = [r for r in stat_rows if r["verdict"] == "regression"]
        print()
        for k, v, t in floors:
            print(f"⛔ 硬底线未达 {k}: {v:.3f} < {t:.2f}")
        for k, v, t in missed:
            print(f"⚠ 距目标线 {k}: {v:.3f} < {t:.2f}（不阻塞，属已知差距）")
        for r in regressions:
            print(
                f"⛔ 显著回归 {r['metric']}: {r['delta']:+.3f}"
                f"（95%CI [{r['ci95'][0]:+.3f}, {r['ci95'][1]:+.3f}]）"
            )
        if floors or regressions:
            sys.exit(1)
        if not stat_rows:
            print("⚠ 未做回归检验（基线无逐例数据或本次未跑对应层）——本次只校验了硬底线")
        print("✅ 门禁通过")

    if args.save_baseline:
        cfg.baseline_path.write_text(
            json.dumps(reporting.compact_baseline_payload(result), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"基线已更新: {cfg.baseline_path}")


if __name__ == "__main__":
    main()
