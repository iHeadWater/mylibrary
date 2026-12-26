"""Direct PC operations, local consent, and video service entry points."""

import argparse
import json
import secrets
import sys

from hydrolitagent.literature.video_notes import download, modes, online

from ._api import error, safe_code
from .auth import LOCAL, AuthConfigError

LEGACY = {"fetch": "获取字幕", "run": "生成视频笔记", "import": "人工导入笔记"}


def _parser():
    parser = argparse.ArgumentParser(prog="hydrolitagent video")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name, help_text in LEGACY.items():
        commands.add_parser(name, help=help_text)
    config = commands.add_parser("config", help="查看或保存默认笔记模式")
    actions = config.add_subparsers(dest="action", required=True)
    actions.add_parser("show").add_argument("--json", action="store_true")
    choose = actions.add_parser("set-default-mode")
    choose.add_argument("mode", choices=modes.NAMES)
    choose.add_argument("--json", action="store_true")
    setup = commands.add_parser("setup", help="离线检查下载环境，不调用模型")
    setup.add_argument("--json", action="store_true")
    media = commands.add_parser("download", help="只下载媒体到本地")
    media.add_argument("url")
    media.add_argument("--work-dir")
    media.add_argument("--max-height", type=int, default=720)
    media.add_argument("--json", action="store_true")
    media.add_argument("--quiet", action="store_true")

    serve = commands.add_parser("serve", help="启动 HTTP 和 MCP 服务")
    serve.add_argument(
        "--host",
        choices=("127.0.0.1", "localhost", "::1", "0.0.0.0"),
        default="127.0.0.1",
    )
    serve.add_argument("--port", type=int, default=8767)
    mcp = commands.add_parser("mcp", help="启动本地 MCP stdio 服务")
    for command in (serve, mcp):
        command.add_argument(
            "--external-worker", action="store_true", help="由独立进程消费队列"
        )

    for name, title in (
        ("status", "任务状态"),
        ("preview", "笔记预览"),
        ("cancel", "取消任务"),
        ("approve", "人工确认模型费用"),
    ):
        command = commands.add_parser(name, help=title)
        command.add_argument("job")
        command.add_argument(
            "--client", default=LOCAL.name, help="任务所属客户端，默认 local"
        )
        command.add_argument("--json", action="store_true")
        if name == "preview":
            command.add_argument("--offset", type=int, default=0)
            command.add_argument("--mode", choices=modes.NAMES)
    return parser


def _jobs():
    from .contract import state_root
    from .jobs import VideoJobs

    return VideoJobs(state_root())


def _download(args):
    from hydrolitagent.literature.video_notes.__main__ import make_log, work_for_run

    if args.max_height <= 0:
        return error("INVALID_HEIGHT")
    key = online.identify(args.url)
    work, meta = work_for_run(key, args.work_dir)
    meta = download.prepare(
        work,
        key,
        meta=meta,
        log=make_log(args.quiet or args.json),
        max_height=args.max_height,
        max_seconds=None,
    )
    return {
        "ok": True,
        "work_dir": str(work),
        "media": str(work / "media.mp4"),
        "meta": meta,
    }


def _approve(jobs, client, job):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return error("TTY_REQUIRED")
    data = jobs.get(client=client, job=job)
    confirmation = data.get("confirmation")
    if data["status"] not in ("needs_consent", "failed") or not confirmation:
        return error("CONSENT_NOT_REQUIRED")
    summary = {
        key: data[key]
        for key in (
            "source",
            "url",
            "job",
            "may_incur_cost",
            "max_seconds",
            "confirmation",
            "modes",
            "estimated_max",
        )
        if key in data
    }
    summary.update(client=client, status=data["status"], attempt=data.get("attempt", 1))
    print(json.dumps(summary, ensure_ascii=True, indent=2), file=sys.stderr)
    print(
        "模型处理可能计费。请输入 confirmation 的最后 6 位以批准（仍需另行授权运行）：",
        end="",
        flush=True,
        file=sys.stderr,
    )
    try:
        response = input().strip()
    except (EOFError, KeyboardInterrupt):
        return error("APPROVAL_CANCELLED")
    if response != confirmation[-6:]:
        return error("CONFIRMATION_MISMATCH")
    return jobs.approve(
        client=client,
        job=job,
        confirmation=confirmation,
        event_id=secrets.token_hex(16),
        via="local",
    )


def _execute(args):
    if args.cmd == "config":
        return modes.config(args)
    if args.cmd == "setup":
        return download.diagnostics()
    if args.cmd == "download":
        return _download(args)
    jobs = _jobs()
    if args.cmd in ("serve", "mcp"):
        from ._api_worker import managed_worker

        if args.cmd == "serve":
            from .server import create_app, serve

            app = create_app(jobs)
            with managed_worker(args.external_worker):
                serve(app, args.host, args.port)
        else:
            import anyio

            from .mcp import run_stdio

            with managed_worker(args.external_worker):
                anyio.run(run_stdio, jobs)
        return None
    if args.cmd == "approve":
        return _approve(jobs, args.client, args.job)
    if args.cmd == "status":
        return jobs.get(client=args.client, job=args.job)
    if args.cmd == "preview":
        return jobs.preview(client=args.client, job=args.job, offset=args.offset,
                            **({"mode": args.mode} if args.mode else {}))
    return jobs.cancel(client=args.client, job=args.job)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in LEGACY:
        from hydrolitagent.literature.video_notes.__main__ import main as legacy_main

        try:
            return legacy_main(argv)
        except online.SourceError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    args = _parser().parse_args(argv)
    try:
        data = _execute(args)
    except AuthConfigError:
        data = error("INVALID_AUTH_CONFIG")
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - never echo SDK or process errors
        data = error(safe_code(exc))
    if data is None:
        return 0
    success = data.get("ok", True)
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False))
    elif success and args.cmd == "download":
        print(data["media"])
    else:
        print(
            json.dumps(data, ensure_ascii=False, indent=2),
            file=sys.stdout if success else sys.stderr,
        )
    return 0 if success else 1
