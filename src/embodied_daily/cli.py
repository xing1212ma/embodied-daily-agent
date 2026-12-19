from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .clock import SystemClock
from .config import AppConfig, ConfigError, load_config
from .export import ExportError, Exporter
from .http import HttpClient
from .models import RunRequest, to_jsonable
from .notify import Notifier
from .pipeline.runner import DailyWorkflowRunner
from .repository import Repository, ReviewConflict, VersionConflict
from .review.server import create_server
from .review.service import ReviewService
from .scheduler import Scheduler


def _add_config(command: argparse.ArgumentParser) -> None:
    command.add_argument("--config", default="config/daily.json", help="JSON 配置文件")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="embodied-daily",
        description="证据约束的具身智能日报自动化工作流",
    )
    sub = parser.add_subparsers(dest="command")

    validate = sub.add_parser("validate", help="校验配置，不联网")
    _add_config(validate)
    validate.add_argument("--json", action="store_true", help="输出机器可读结果")

    run = sub.add_parser("run", help="执行一次采集、分析和草稿生成")
    _add_config(run)
    run.add_argument("--date", help="运行日期 YYYY-MM-DD；默认使用项目时区的今天")
    run.add_argument("--mode", choices=("live", "fixture"), help="覆盖配置中的运行模式")
    run.add_argument("--fresh", help="显式刷新标识；创建可区分的新任务")
    run.add_argument("--json", action="store_true", help="输出机器可读结果")

    list_command = sub.add_parser("list", help="列出任务和稿件状态")
    _add_config(list_command)
    list_command.add_argument("--status", choices=("CREATED", "RUNNING", "CONTENT_READY", "NO_CONTENT", "FAILED"))
    list_command.add_argument("--json", action="store_true")

    show = sub.add_parser("show", help="查看任务、阶段、来源、文章与门禁详情")
    _add_config(show)
    show.add_argument("--run", required=True, help="任务 ID")
    show.add_argument("--json", action="store_true")

    save = sub.add_parser("save", help="从 UTF-8 文件保存人工编辑并创建新版本")
    _add_config(save)
    save.add_argument("--run", required=True)
    save.add_argument("--base-version", type=int, required=True)
    save.add_argument("--file", required=True, help="包含完整 Markdown 正文的 UTF-8 文件")
    save.add_argument("--title", help="省略时沿用当前版本标题")
    save.add_argument("--actor", required=True)
    save.add_argument("--note", default="")

    approve = sub.add_parser("approve", help="批准最新且通过门禁的版本")
    _add_config(approve)
    approve.add_argument("--run", required=True)
    approve.add_argument("--version", type=int, required=True)
    approve.add_argument("--actor", required=True)
    approve.add_argument("--note", default="")
    approve.add_argument("--ack-warnings", action="store_true")

    reject = sub.add_parser("reject", help="驳回最新版本并记录原因")
    _add_config(reject)
    reject.add_argument("--run", required=True)
    reject.add_argument("--version", type=int, required=True)
    reject.add_argument("--actor", required=True)
    reject.add_argument("--note", required=True)

    export = sub.add_parser("export", help="从精确批准版本导出 Markdown 与 HTML")
    _add_config(export)
    export.add_argument("--run", required=True)
    export.add_argument("--notify", action="store_true", help="导出成功后推送到邮箱和飞书")
    export.add_argument("--json", action="store_true")

    notify = sub.add_parser("notify", help="推送已批准版本的日报到邮箱和飞书")
    _add_config(notify)
    notify.add_argument("--run", required=True)
    notify.add_argument("--json", action="store_true")

    serve = sub.add_parser("serve", help="启动本地审核网页")
    _add_config(serve)
    serve.add_argument("--host", help="覆盖配置监听地址")
    serve.add_argument("--port", type=int, help="覆盖配置端口；0 表示随机端口")

    run_due = sub.add_parser("run-due", help="仅当今日计划时刻已到且任务未生成时运行")
    _add_config(run_due)
    run_due.add_argument("--json", action="store_true")

    schedule = sub.add_parser("schedule", help="以前台进程按配置时区每日运行")
    _add_config(schedule)
    return parser


def _find_project_root(config: AppConfig) -> Path:
    candidates = [config.source_path.parent, *config.source_path.parents, Path.cwd().resolve()]
    for candidate in candidates:
        if (candidate / "prompts").is_dir() and (candidate / "src" / "embodied_daily").is_dir():
            return candidate
    return Path.cwd().resolve()


def _runtime(config: AppConfig):
    clock = SystemClock()
    repository = Repository(config.storage.database_path, clock=clock)
    project_root = _find_project_root(config)
    http = HttpClient(timeout=60, clock=clock)
    runner = DailyWorkflowRunner(
        config,
        repository,
        http=http,
        clock=clock,
        project_root=project_root,
    )
    service = ReviewService(repository, config, project_root)
    exporter = Exporter(repository, config, project_root)
    notifier = Notifier(config, exporter, http)
    return runner, repository, service, exporter, project_root, clock, notifier


def _print_json(value: Any) -> None:
    print(json.dumps(to_jsonable(value), ensure_ascii=False, indent=2, sort_keys=True))


def _validate_command(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        if args.json:
            print(json.dumps({"ok": False, "errors": list(exc.errors)}, ensure_ascii=False))
        else:
            for error in exc.errors:
                print(f"配置错误: {error}", file=sys.stderr)
        return 2
    payload = {
        "ok": True,
        "config_hash": config.config_hash,
        "mode": config.run.mode,
        "enabled_sources": [source.id for source in config.sources if source.enabled],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(f"配置有效；哈希={config.config_hash}")
        print(f"运行模式={config.run.mode}；启用来源={', '.join(payload['enabled_sources'])}")
    return 0


def _run_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    runner, _, _, _, _, clock, _ = _runtime(config)
    run_date = args.date or clock.now_local(config.project.timezone).date().isoformat()
    if len(run_date) != 10 or run_date[4:5] != "-" or run_date[7:8] != "-":
        print("日期必须为 YYYY-MM-DD", file=sys.stderr)
        return 2
    outcome = runner.run(
        RunRequest(
            run_date=run_date,
            mode=args.mode or config.run.mode,
            fresh_id=args.fresh or "",
        )
    )
    if args.json:
        _print_json(outcome)
    else:
        print(f"任务：{outcome.run_id}")
        print(f"状态：{outcome.status}；稿件：{outcome.content_state or '无'}；版本：{outcome.article_version or '—'}")
        print(f"结果：{outcome.message}")
        if outcome.blocking_count:
            print(f"阻断问题：{outcome.blocking_count}")
    return 1 if outcome.status == "FAILED" else 0
def _run_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    runner, _, _, _, _, clock, _ = _runtime(config)
    run_date = args.date or clock.now_local(config.project.timezone).date().isoformat()
    if len(run_date) != 10 or run_date[4:5] != "-" or run_date[7:8] != "-":
        print("日期必须为 YYYY-MM-DD", file=sys.stderr)
        return 2
    outcome = runner.run(
        RunRequest(
            run_date=run_date,
            mode=args.mode or config.run.mode,
            fresh_id=args.fresh or "",
        )
    )

    # ===== 新增：保存运行结果 =====
    output_dir = Path("outputs")
    output_dir.mkdir(parents=True, exist_ok=True)
    result_file = output_dir / f"{run_date}-{outcome.run_id}.json"
    result_file.write_text(
        json.dumps(
            {
                "run_id": outcome.run_id,
                "run_date": outcome.run_date,
                "status": outcome.status,
                "content_state": outcome.content_state,
                "article_version": outcome.article_version,
                "message": outcome.message,
                "blocking_count": outcome.blocking_count,
                "warning_count": outcome.warning_count,
                "stats": outcome.stats,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    # ==============================

    if args.json:
        _print_json(outcome)
    else:
        print(f"任务：{outcome.run_id}")
        print(f"状态：{outcome.status}；稿件：{outcome.content_state or '无'}；版本：{outcome.article_version or '—'}")
        print(f"结果：{outcome.message}")
        if outcome.blocking_count:
            print(f"阻断问题：{outcome.blocking_count}")
    return 1 if outcome.status == "FAILED" else 0

def _list_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _, _, service, _, _, _, _ = _runtime(config)
    rows = service.list_runs(status=args.status)
    if args.json:
        _print_json(rows)
        return 0
    if not rows:
        print("暂无任务")
        return 0
    for row in rows:
        print(
            f"{row['run_id']}  {row['run_date']}  {row['mode']}  {row['status']}  "
            f"{row.get('content_state') or '无稿件'}  V{row.get('article_version') or '—'}"
        )
    return 0


def _show_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _, _, service, _, _, _, _ = _runtime(config)
    try:
        detail = service.run_detail(args.run)
    except ReviewConflict as exc:
        print(str(exc), file=sys.stderr)
        return 3
    if args.json:
        _print_json(detail)
        return 0
    run = detail["run"]
    article = detail["article"]
    print(f"任务：{run['run_id']}；状态：{run['status']}；模式：{run['mode']}")
    print(f"来源尝试：{len(detail['source_attempts'])}；事件：{len(detail['events'])}")
    if article:
        audit = detail["audit"]
        print(f"最新稿件：V{article.version}；状态：{article.state}")
        print(f"门禁：{'通过' if audit and audit.passed else '阻断/未执行'}；警告：{len(audit.warnings) if audit else 0}")
        print(f"标题：{article.title}")
    else:
        print("没有生成文章")
    return 0


def _save_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _, repository, service, _, _, _, _ = _runtime(config)
    latest = repository.latest_article(args.run)
    if latest is None:
        print("任务没有可编辑文章", file=sys.stderr)
        return 3
    try:
        markdown = Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"无法读取正文文件：{exc}", file=sys.stderr)
        return 2
    try:
        article = service.save_draft(
            run_id=args.run,
            base_version=args.base_version,
            title=args.title or latest.title,
            markdown=markdown,
            actor=args.actor,
            note=args.note,
        )
    except (ReviewConflict, VersionConflict) as exc:
        print(str(exc), file=sys.stderr)
        return 3
    print(f"已保存 V{article.version}；状态={article.state}；摘要={article.content_hash[:12]}")
    return 0


def _decision_command(args: argparse.Namespace, action: str) -> int:
    config = load_config(args.config)
    _, _, service, _, _, _, _ = _runtime(config)
    try:
        if action == "approve":
            outcome = service.approve(
                run_id=args.run,
                version=args.version,
                actor=args.actor,
                note=args.note,
                acknowledge_warnings=args.ack_warnings,
            )
        else:
            outcome = service.reject(
                run_id=args.run,
                version=args.version,
                actor=args.actor,
                note=args.note,
            )
    except (ReviewConflict, VersionConflict) as exc:
        print(str(exc), file=sys.stderr)
        return 3
    print(f"{outcome.message}；版本=V{outcome.version}；状态={outcome.state}")
    return 0


def _export_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _, _, _, exporter, _, _, notifier = _runtime(config)
    try:
        result = exporter.export_approved(args.run)
    except ExportError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    notify_results: list[str] = []
    if getattr(args, "notify", False):
        notify_results = notifier.notify_export(args.run)
    if args.json:
        _print_json({"export": result, "notify": notify_results})
    else:
        print(f"已导出 V{result.version}")
        print(f"Markdown：{result.markdown_path}")
        print(f"HTML：{result.html_path}")
        if notify_results:
            print("推送结果：" + "；".join(notify_results))
    return 0


def _notify_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _, _, _, _, _, _, notifier = _runtime(config)
    try:
        results = notifier.notify_export(args.run)
    except ExportError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    if args.json:
        _print_json({"run_id": args.run, "notify": results})
    else:
        print("推送结果：" + ("；".join(results) if results else "未启用推送"))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            return _validate_command(args)
        if args.command == "run":
            return _run_command(args)
        if args.command == "list":
            return _list_command(args)
        if args.command == "show":
            return _show_command(args)
        if args.command == "save":
            return _save_command(args)
        if args.command == "approve":
            return _decision_command(args, "approve")
        if args.command == "reject":
            return _decision_command(args, "reject")
        if args.command == "export":
            return _export_command(args)
        if args.command == "notify":
            return _notify_command(args)
        if args.command == "serve":
            config = load_config(args.config)
            runner, _, service, exporter, root, _, notifier = _runtime(config)
            server = create_server(
                service=service,
                exporter=exporter,
                runner=runner,
                project_root=root,
                host=args.host,
                port=args.port,
                notifier=notifier,
            )
            host, port = server.server_address[:2]
            print(f"审核服务：http://{host}:{port}/")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
            return 0
        if args.command in {"run-due", "schedule"}:
            config = load_config(args.config)
            runner, _, _, _, _, clock, notifier = _runtime(config)
            scheduler = Scheduler(config, runner, clock, notifier)
            if args.command == "run-due":
                outcome = scheduler.run_due()
                if outcome is None:
                    if args.json:
                        _print_json({"due": False, "message": "今日计划时刻尚未到达"})
                    else:
                        print("今日计划时刻尚未到达")
                    return 0
                if args.json:
                    _print_json(outcome)
                else:
                    print(outcome.message)
                return 1 if outcome.status == "FAILED" else 0
            print(f"常驻调度已启动，时区={config.project.timezone}，每日={config.schedule.daily_at}")
            try:
                scheduler.run_forever()
            except KeyboardInterrupt:
                print("调度已停止")
            return 0
        parser.print_help()
        return 0
    except ConfigError as exc:
        for error in exc.errors:
            print(f"配置错误: {error}", file=sys.stderr)
        return 2