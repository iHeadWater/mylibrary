"""命令行入口：``fetch`` / ``run`` / ``setup`` / ``import``。

``run`` 接收 YouTube 单集链接、B 站 BV 号，或任意本地音视频文件。
``fetch`` 复用共享的字幕获取逻辑，不下载音视频。

    uv run --extra video-notes python -m hydrolitagent.literature.video_notes setup
    uv run --extra video-notes python -m hydrolitagent.literature.video_notes run BV1REx46NEc4
    uv run --extra video-notes python -m hydrolitagent.literature.video_notes run ~/周会.mp4
    uv run --extra video-notes python -m hydrolitagent.literature.video_notes import BV1REx46NEc4 --into-vault

``run`` 只负责生成，产物在 ``<literature_root>/video-notes/<名字>/``。**看过之后**
再 ``import --into-vault`` 才会写进 vault 的 ``sources/videos/``，这道人工门与主题的
「人工筛选门」是同一个道理：生成不等于入库。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from pathlib import Path

from hydrolitagent._config import PROJECT_ROOT
from hydrolitagent.literature._paths import resolve_literature_root

from . import (
    asr,
    assemble,
    batch,
    cloud,
    download,
    frames,
    links,
    local,
    modes,
    online,
    subs as subs_mod,
)
from .client import DeepSeek
from .naming import folder_name
from .topic_import import (
    VAULT_MEDIA,
    VAULT_SOURCES,
    ImportProblem,
    append_log,
    prepare_note,
    read_meta,
    resolve_draft,
    resolve_target,
    run_scoped_import,
)

MODELS_DIR = PROJECT_ROOT / "models"


def video_notes_root() -> Path:
    return resolve_literature_root() / "video-notes"


def existing_work(key: str) -> Path | None:
    """按素材 id 在 ``video-notes/`` 下找已有目录。

    目录名现在是标题拼出来的，算不回去，只能反过来扫一遍 ``meta.json``。顺带的
    好处是以前用 BV 号命名、现在还没迁移的旧目录照样找得到。
    """
    root = video_notes_root()
    if not root.is_dir():
        return None
    for d in sorted(root.iterdir()):
        meta_path = d / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if meta.get("id") == key:
            return d
    return None


def work_for_run(bv: str, override: str | None) -> tuple[Path, dict | None]:
    """定下这次跑哪个目录。已有就复用，没有就按标题新建。"""
    if override:
        path = Path(override).expanduser()
        meta_path = path / "meta.json"
        return path, (read_meta(path) if meta_path.is_file() else None)
    existing = existing_work(bv)
    if existing is not None:
        return existing, read_meta(existing)
    meta = download.fetch_meta(bv)
    return video_notes_root() / folder_name(meta), meta


def guard_work(work: Path, key: str) -> None:
    """目录已被别的素材占用就停下。

    不然 ``prepare()`` 会读到别人的 ``meta.json`` 并一路用下去 —— 静默产出一条
    讲错视频的笔记，比对不上名字难查得多。
    """
    meta_path = work / "meta.json"
    if not meta_path.is_file():
        return
    try:
        other = json.loads(meta_path.read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError):
        return
    if other and other != key:
        raise SystemExit(
            f"{work} 里已有另一条素材（id={other}），换 --title 或 --work-dir"
        )


def subs_for(target: Path, args) -> Path | None:
    """这次用哪份字幕：显式指定 → 同级同名 → 没有。"""
    if args.no_subs:
        return None
    if args.subs:
        path = Path(args.subs).expanduser()
        if not path.is_file():
            raise SystemExit(f"字幕文件不存在：{path}")
        return path
    return subs_mod.find_sibling(target)


def prepare_run(target: str, args, log) -> tuple[Path, dict, Path, Path | None]:
    """把「要跑什么」翻译成「产物目录 + meta + 媒体路径 + 字幕」。

    在线与本地文件只在这一处分岔，往后完全同一条链路。
    """
    kind, path = resolve_target(target)

    if kind != "file":
        target = online.identify(target)
        work, meta = work_for_run(target, args.work_dir)
        log(f"[0] 产物目录：{work}")
        meta = download.prepare(work, target, meta=meta, log=log)
        return (
            work,
            meta,
            work / "media.mp4",
            subs_for(work / "media.mp4", args) if getattr(args, "subs", None) else None,
        )

    assert path is not None
    info = local.probe(path)
    if not info["has_video"]:
        raise SystemExit(
            f"{path} 里没有视频轨。纯音频的笔记形态（说话人分离、无配图排版）"
            "等 #90，这次先只收带画面的文件。"
        )
    meta = local.meta_for(path, title=args.title, info=info)
    work = (
        Path(args.work_dir).expanduser()
        if args.work_dir
        else existing_work(meta["id"]) or video_notes_root() / folder_name(meta)
    )
    guard_work(work, meta["id"])
    log(f"[0] 产物目录：{work}")
    meta = local.prepare(work, meta, log=log)
    return work, meta, local.media_path(meta), subs_for(path, args)


def make_log(quiet: bool):
    def noop(_msg: str) -> None:
        return None

    def emit(msg: str) -> None:
        print(msg, flush=True)

    return noop if quiet else emit


# ---------------------------------------------------------------- run
def cmd_fetch(args) -> int:
    """Return timestamped evidence without running the PC media pipeline."""
    try:
        key = online.identify(args.target)
        text = None
        if args.subs:
            with Path(args.subs).expanduser().open("rb") as stream:
                raw = stream.read(online.MAX_TRACK + 1)
            if len(raw) > online.MAX_TRACK:
                raise online.SourceError("NO_TRANSCRIPT")
            text = subs_mod.decode(raw)
        video = online.capture(key, download.metadata, title=args.title, subtitles=text)
    except online.SourceError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    except (ValueError, RuntimeError, OSError):
        print(json.dumps({"ok": False, "error": "CAPTIONS_UNAVAILABLE"}))
        return 2
    print(json.dumps({"ok": True, "video": video}, ensure_ascii=False))
    return 0


def cmd_run(args) -> int:
    log = make_log(args.quiet)
    selected = modes.resolve(getattr(args, "modes", None))
    mode = (args.cloud or os.environ.get("VIDEO_NOTES_CLOUD") or "auto").strip().lower()
    config = cloud.CloudConfig.from_env()
    cloud_ready = False
    if mode != "off":
        cloud_ready = cloud.ensure_available(config, log=log)
    if mode != "off" and not cloud_ready:
        raise SystemExit(
            "--cloud on 需要 DASHSCOPE_BASE_URL / DASHSCOPE_API_KEY，且端点可访问"
        )
    if cloud_ready and config is not None:
        log(f"[cloud] ASR={config.asr_model} / vision={config.vision_model}")
    elif mode == "off":
        log("[cloud] --cloud off，使用本地 faster-whisper + DeepSeek")

    local_client = DeepSeek()
    vision = cloud.CloudVision(config, log=log) if cloud_ready else None
    client = cloud.VisionClient(local_client, vision, log=log, strict=True)
    chunk_seconds, _ = modes.settings(selected)
    cloud_asr = cloud.CloudASR(config, log=log, chunk_seconds=chunk_seconds) if cloud_ready else None
    work, meta, video, subs = prepare_run(args.target, args, log)
    summary = batch.execute(work, meta, video, subs, selected=selected, client=client,
                            cloud_asr=cloud_asr, models_dir=MODELS_DIR, log=log)
    print(json.dumps(summary, ensure_ascii=False))

    if args.clean_media:
        if video.parent == work:
            video.unlink(missing_ok=True)
            log("[1] 已删除 media.mp4（--clean-media）")
        else:
            log("[1] 本地素材留在库里，--clean-media 只清在线素材的缓存")
        chunks = work / "audio-chunks"
        if chunks.is_dir():
            shutil.rmtree(chunks, ignore_errors=True)
            log("[1] 已删除 audio-chunks/（--clean-media）")
    return 0


# ---------------------------------------------------------------- setup
def _pkg_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return ""


def cmd_setup(args) -> int:
    rows: list[tuple[bool, str]] = []

    rows.append(
        (
            find_spec("yt_dlp") is not None,
            f"yt-dlp {_pkg_version('yt-dlp') or '（未安装）'} —— 下载与取章节",
        )
    )
    rows.append(
        (
            find_spec("faster_whisper") is not None,
            f"faster-whisper {_pkg_version('faster-whisper') or '（未安装）'} —— 转写",
        )
    )
    try:
        ff = frames.ffmpeg_bin()
        rows.append((True, f"{ff} —— 抽帧"))
    except RuntimeError:
        rows.append((False, "ffmpeg 不在 PATH —— 抽帧"))

    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    rows.append((bool(key), "DEEPSEEK_API_KEY —— 校对 / 切章 / 写正文 / 看图"))
    cfg = cloud.CloudConfig.from_env()
    rows.append(
        (
            cfg is not None,
            "DASHSCOPE_BASE_URL / DASHSCOPE_API_KEY —— 云端 ASR/视觉（可选，缺失则用本地）",
        )
    )
    if key and not args.no_api_check:
        try:
            DeepSeek().ask("回复一个字：好", max_tokens=4, temperature=0)
            rows.append((True, "DeepSeek 接口连通"))
        except Exception as exc:  # noqa: BLE001
            rows.append((False, f"DeepSeek 接口不通：{exc!r}"))

    for ok, text in rows:
        print(f"{'OK  ' if ok else 'FAIL'} {text}")
    print(f"\nwhisper 模型目录：{MODELS_DIR}")
    print("首次转写会把 small（约 500MB）下到这里，之后复用。")
    if args.fetch_model:
        print("正在准备 whisper 模型…")
        asr.load_model(MODELS_DIR)
        print("模型就绪。")
    return 0 if all(ok for ok, _ in rows) else 1


# ---------------------------------------------------------------- import
def _link_existing(vault, key, uri, *, write, log):
    """Update the desktop shortcut without importing a different edition."""
    from hydrolitagent.topics.publish import atomic_write_text
    from hydrolitagent.topics.scan import parse_frontmatter, video_paths

    if not uri:
        print("缺少可用的交互式 note.html", file=sys.stderr)
        return 2
    matches = []
    for path in video_paths(vault, key):
        original = path.read_bytes().decode("utf-8")
        if parse_frontmatter(original.removeprefix("\ufeff")).get("source_id") == f"video:{key}":
            matches.append((path, original))
    if len(matches) != 1:
        print("请先核对库内视频笔记，必须恰有一份来源 ID 匹配的笔记", file=sys.stderr)
        return 2
    path, original = matches[0]
    if path.resolve().parent != (vault / "sources/videos").resolve() or path.is_symlink():
        print("请核对视频笔记路径", file=sys.stderr)
        return 2
    updated = links.attach(original, uri)
    if updated == original:
        log("交互式视频笔记入口已存在")
    elif not write:
        print(f"预演：仅在 {path} 顶部添加或更新本机播放入口，保留正文和配图")
    elif path.read_bytes() != original.encode("utf-8"):
        print("原笔记已有新编辑，请重新预演", file=sys.stderr)
        return 2
    else:
        atomic_write_text(path, updated)
        log(f"已更新 {path} 的本机播放入口")
    return 0


def note_text(work: Path) -> str:
    return (work / "note.md").read_text(encoding="utf-8")


def _legacy_import(args) -> int:
    log = make_log(args.quiet)
    try:
        draft = resolve_draft(
            args, find_existing=existing_work, fallback_root=video_notes_root
        )
    except ImportProblem as exc:
        print(str(exc), file=sys.stderr)
        return 2
    work, meta = draft.work, draft.meta
    if draft.target_key is not None and draft.target_key != meta.get("id"):
        print("指定来源与草稿不符", file=sys.stderr)
        return 2
    try:
        payload = prepare_note(
            work, meta, no_html_link=bool(getattr(args, "no_html_link", False))
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    name, images, uri = payload.name, payload.images, payload.uri
    vault = Path(args.vault).expanduser() if args.vault else resolve_literature_root()
    dest_note = vault / VAULT_SOURCES / f"{name}.md"
    media = vault / VAULT_MEDIA / name
    if getattr(args, "link_only", False):
        return _link_existing(vault, meta["id"], uri, write=args.into_vault, log=log)
    if not args.into_vault:
        print(f"预演：会写入 {dest_note}")
        print(f"        和 {len(images)} 张图 → {media}/")
        if uri:
            print("        正文顶部加入本机 HTML 文件链接，保留原工作目录以供回看。")
        print("        追加 log.md。确认无误后加 --into-vault 真正执行。")
        return 0
    if online.YOUTUBE.fullmatch(meta.get("id") or ""):
        from hydrolitagent.topics.scan import video_paths

        if any(p != dest_note for p in video_paths(vault, meta["id"])):
            print("同一 YouTube 视频已有其他文件名的笔记，请先核对", file=sys.stderr)
            return 2
    if dest_note.exists() and not args.force:
        print(f"{dest_note} 已存在，加 --force 覆盖", file=sys.stderr)
        return 2
    dest_note.parent.mkdir(parents=True, exist_ok=True)
    media.mkdir(parents=True, exist_ok=True)
    dest_note.write_text(payload.text, encoding="utf-8")
    for f in images:
        shutil.copy2(f, media / f.name)
    entry = f"- 视频笔记「{meta['title']}」→ [[{name}]]（{len(images)} 图）"
    log_path, written = append_log(vault, entry, key=name)
    log(f"已写入 {dest_note}")
    log(f"     {len(images)} 张图 → {media}/")
    log(f"     {log_path}" + ("" if written else "（已有该条记录，未重复追加）"))
    return 0


def _run_scoped_command(args) -> int:
    report = run_scoped_import(
        args, find_existing=existing_work, fallback_root=video_notes_root
    )
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False))
    elif report.get("ok"):
        label = "预演" if report.get("dry_run") else "已导入"
        print(f"{label}：{report.get('note', {}).get('path', '')}")
        print("匹配主题：" + "、".join(report.get("matched_topics", [])))
        print("选中主题：" + "、".join(report.get("selected_topics", [])))
    else:
        print(
            f"ERROR {report.get('error')}: {report.get('message', '')}",
            file=sys.stderr,
        )
    return int(report.get("exit_code", 2))


def _standalone_import_json(args) -> int:
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = _legacy_import(args)
    except (SystemExit, Exception) as exc:
        code = exc.code if isinstance(exc, SystemExit) and isinstance(exc.code, int) else 2
        err.write(str(getattr(exc, "code", None) or exc))
    report = {
        "operation": "video_import",
        "ok": code == 0,
        "dry_run": not bool(args.into_vault),
        "matched_topics": [],
        "selected_topics": [],
        "exit_code": code,
    }
    if code != 0:
        report.update(error="IMPORT_FAILED", message=err.getvalue().strip() or "导入失败")
    elif out.getvalue().strip():
        report["message"] = out.getvalue().strip()
    print(json.dumps(report, ensure_ascii=False))
    return code


def cmd_import(args) -> int:
    if getattr(args, "topic", None) or getattr(args, "match_topics", False):
        return _run_scoped_command(args)
    if getattr(args, "json", False):
        return _standalone_import_json(args)
    return _legacy_import(args)


# ---------------------------------------------------------------- migrate
def cmd_migrate(args) -> int:
    """把已生成的笔记从 BV 号命名改成「标题（BV号）」。默认只预演。

    要同时动三处：草稿目录、vault 里的笔记与图片目录、log.md 里的双链。
    任何一处目标已存在就整条跳过，不做部分迁移 —— 半迁状态比没迁更难收拾。
    """
    log = make_log(args.quiet)
    root = video_notes_root()
    vault = Path(args.vault).expanduser() if args.vault else resolve_literature_root()
    if not root.is_dir():
        print(f"{root} 不存在，没有可迁移的产物", file=sys.stderr)
        return 2

    plan: list[tuple[Path, Path, str]] = []
    for d in sorted(root.iterdir()):
        if not (d / "meta.json").is_file():
            continue
        name = folder_name(read_meta(d))
        if name != d.name:
            plan.append((d, d.with_name(name), name))

    if not plan:
        log("所有产物已经是标题命名，无需迁移。")
        return 0

    renamed: list[tuple[str, str]] = []
    for old_dir, new_dir, name in plan:
        note_old = vault / VAULT_SOURCES / f"{old_dir.name}.md"
        note_new = vault / VAULT_SOURCES / f"{name}.md"
        media_old = vault / VAULT_MEDIA / old_dir.name
        media_new = vault / VAULT_MEDIA / name
        log(f"  {old_dir.name}\n    → {name}")
        clash = next(
            (p for p in (new_dir, note_new, media_new) if p.exists()), None
        )
        if clash is not None:
            log(f"    跳过：{clash} 已存在")
            continue
        if not args.apply:
            continue

        old_dir.rename(new_dir)
        if media_old.is_dir():
            media_old.rename(media_new)
        if note_old.is_file():
            text = note_old.read_text(encoding="utf-8")
            text = text.replace(f"media/videos/{old_dir.name}/", f"media/videos/{name}/")
            note_old.rename(note_new)
            note_new.write_text(text, encoding="utf-8")
        renamed.append((old_dir.name, name))

    if not args.apply:
        log("\n以上是预演。确认无误后加 --apply 真正改名。")
        return 0

    log_path = vault / "log.md"
    if renamed and log_path.is_file():
        text = log_path.read_text(encoding="utf-8")
        for old, new in renamed:
            text = text.replace(f"[[{old}]]", f"[[{new}]]")
        log_path.write_text(text, encoding="utf-8")
        log(f"\n已迁移 {len(renamed)} 条，log.md 的双链一并更新。")
    return 0


# ---------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m hydrolitagent.literature.video_notes",
        description="YouTube、B 站视频或本地音视频文件 → 中文笔记 + 精确配图",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    fetch = sub.add_parser(
        "fetch", help="只读公开元数据和字幕，返回 JSON，不下载音视频"
    )
    fetch.add_argument("target", help="YouTube 单集链接、B 站单集链接或 BV 号")
    fetch.add_argument("--subs", help="直接使用同片 SRT/VTT 字幕")
    fetch.add_argument("--title", help="使用外部字幕时填写标题")
    fetch.set_defaults(func=cmd_fetch)

    run = sub.add_parser("run", help="从 YouTube、BV 号或本地文件跑到一份带配图的笔记")
    run.add_argument("target", help="YouTube 单集链接、BV 号或本地音视频文件路径")
    run.add_argument("--mode", dest="modes", action="append", choices=modes.NAMES,
                     help="笔记模式，可重复传入以生成多个版本")
    run.add_argument("--title", help="本地文件的标题，默认取文件名")
    run.add_argument("--subs", help="用这份字幕文件代替转写（.srt / .vtt）")
    run.add_argument("--no-subs", action="store_true", help="忽略同级字幕，强制转写")
    run.add_argument(
        "--cloud",
        choices=("auto", "on", "off"),
        help="DashScope 转写和视觉：auto=可用时优先（默认），on=必须可用，"
             "off=本地转写。off 仍调用 DeepSeek 处理文本和图像",
    )
    run.add_argument(
        "--work-dir", help="产物目录，默认 <literature_root>/video-notes/<名字>"
    )
    run.add_argument("--clean-media", action="store_true", help="跑完删掉 media.mp4")
    run.add_argument("--quiet", action="store_true", help="只打最后一行摘要")
    run.set_defaults(func=cmd_run)

    setup = sub.add_parser("setup", help="检查依赖、ffmpeg、密钥与模型目录")
    setup.add_argument("--fetch-model", action="store_true", help="顺便下载 whisper small")
    setup.add_argument("--no-api-check", action="store_true", help="跳过接口连通性检查")
    setup.set_defaults(func=cmd_setup)

    imp = sub.add_parser("import", help="把生成的笔记导入 vault（人工确认之后）")
    imp.add_argument(
        "target", nargs="?", help="视频链接、BV 号或本地文件，给了 --work-dir 可省略"
    )
    imp.add_argument("--into-vault", action="store_true", help="真正写入；不加只预演")
    imp.add_argument("--vault", help="vault 根，默认 literature_root")
    imp.add_argument("--work-dir", help="产物目录，默认按素材 id 自动找到")
    imp.add_argument("--force", action="store_true", help="覆盖 vault 里已有的同名笔记")
    imp.add_argument("--quiet", action="store_true")
    imp.add_argument("--mode", choices=modes.NAMES, help="只导入指定模式的草稿")
    imp.add_argument("--json", action="store_true", help="只输出机器可读 JSON（含错误）")
    imp.add_argument(
        "--topic",
        action="append",
        default=None,
        help="只导入指定的已有主题（slug），可重复",
    )
    imp.add_argument(
        "--match-topics",
        action="store_true",
        help="只预演匹配该视频的全部主题；写入须改为明确 --topic",
    )
    link = imp.add_mutually_exclusive_group()
    link.add_argument("--link-only", action="store_true", help="只为已有同源笔记添加或更新本机 HTML 入口")
    link.add_argument("--no-html-link", action="store_true", help="导入时不写入本机 HTML 文件链接")
    imp.set_defaults(func=cmd_import)

    migrate = sub.add_parser(
        "migrate", help="把已生成的笔记从 BV 号命名改成标题命名（默认只预演）"
    )
    migrate.add_argument("--apply", action="store_true", help="真正改名；不加只预演")
    migrate.add_argument("--vault", help="vault 根，默认 literature_root")
    migrate.add_argument("--quiet", action="store_true")
    migrate.set_defaults(func=cmd_migrate)
    return p


def _configure_stdio() -> None:
    """中文 Windows 控制台默认 GBK；图注里会出现 𝒫 这类数学字符，必须转 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    _configure_stdio()
    load_dotenv(PROJECT_ROOT / ".env")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
