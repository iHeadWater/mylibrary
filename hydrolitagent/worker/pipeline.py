"""Invoke the pinned PC entry points inside one private job directory."""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

from hydrolitagent.common import Problem
from hydrolitagent.storage.drive import digest
from hydrolitagent.worker import contract as api
from hydrolitagent.literature import video_notes
from hydrolitagent.literature.video_notes import (
    assemble,
    download,
    frames,
    local,
    modes,
    online,
    outline,
    proofread,
)
from hydrolitagent.literature.video_notes.naming import folder_name


def assert_node():
    if (
        sys.platform != "linux"
        or os.getenv("MYLIBRARY_DEDICATED_NODE") != "1"
        or any(k.startswith("HERMES_") for k in os.environ)
        or Path("/opt/data/profiles").exists()
    ):
        raise Problem("DEDICATED_NODE_REQUIRED")


def preflight():
    assert_node()
    pins = {
        "cloud": "518f9701be44fd2f1880b08fcca32c86d1ae01fb4a3f974bc87988d553cd1caa",
        "asr": "5b34ed617cba24132bc8b4b6775c731d5498e946fa8e317f275e5cb3dc4d168c",
        "__main__": "d660c3b51217898885d6886e3d7a3ffb0990bedb69389f5ef898f015a00b8a1d",
    }
    if any(
        api.fingerprint(Path(video_notes.__file__).with_name(name + ".py").read_bytes())
        != h
        for name, h in pins.items()
    ):
        raise Problem("PC_VERSION_MISMATCH")
    if find_spec("faster_whisper") is not None:
        raise Problem("LOCAL_MODEL_FORBIDDEN")
    if not all(shutil.which(name) for name in ("ffmpeg", "ffprobe")) or not all(
        find_spec(name) for name in ("yt_dlp", "av", "numpy", "openai")
    ):
        raise Problem("NODE_TOOLS_MISSING")
    if not all(
        os.getenv(k, "").strip() for k in ("DASHSCOPE_API_KEY", "DEEPSEEK_API_KEY")
    ):
        raise Problem("MODEL_NOT_CONFIGURED")
    if (
        os.getenv("DASHSCOPE_BASE_URL", "").rstrip("/")
        != "https://dashscope.aliyuncs.com/compatible-mode/v1"
    ):
        raise Problem("MODEL_ENDPOINT_DENIED")


def dump(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    os.replace(tmp, path)


def read(path):
    return json.loads(path.read_bytes())


def stamp(seconds):
    millis = round(seconds * 1000)
    return f"{millis // 3600000:02}:{millis // 60000 % 60:02}:{millis // 1000 % 60:02},{millis % 1000:03}"


def prepare(root, spec):
    work = root / "work"
    work.mkdir(exist_ok=True)
    key = spec["id"]
    try:
        for cached in work.glob("*.json"):
            data = read(cached)
            if cached.name == "meta.json" and data.get("id") != key:
                raise ValueError
            if cached.name == "transcript.json" and not data:
                raise ValueError
        if (root / "track.srt").exists() and read(
            root / "track.sha.json"
        ) != api.fingerprint((root / "track.srt").read_bytes()):
            raise ValueError
    except (OSError, ValueError, AttributeError):
        raise Problem("INVALID_CHECKPOINT") from None
    # PC caches media before it can know whether a process will be interrupted.
    # Recreate audio, uncaptioned frames and output copies on an authorized retry.
    for folder in ("audio-chunks", "images"):
        if (work / folder).exists():
            shutil.rmtree(work / folder)
    for mode in api.video_modes(spec):
        folder = modes.draft_dir(work, mode)
        done = frames.load_done(folder)
        verified = {frames.frame_paths(folder, t) for t in done}
        for shot in (folder / "frames").glob("*.jpg"):
            if shot not in verified:
                shot.unlink()
        if any(not path.is_file() or path.stat().st_size == 0 for path in verified):
            raise Problem("INVALID_CHECKPOINT")
    args = ["--work-dir", str(work), "--cloud", "on"]
    for mode in api.video_modes(spec):
        args.extend(["--mode", mode])
    meta = work / "meta.json"
    if spec["kind"] == "file":
        path = root / ("input" + spec["ext"])
        info = local.probe(path)
        if (
            not info["has_video"]
            or not 0 < info["duration"] <= online.MAX_DURATION
            or not frames.frame_times(info["duration"])
        ):
            raise Problem("UNSUPPORTED_DURATION")
        data = local.meta_for(path, title=spec["title"], info=info)
        if data["id"] != key:
            raise Problem("UPLOAD_MISMATCH")
        data.update(source_path=str(path), original_path=path.name)
        dump(meta, data)
        return ["run", str(path), *args, "--no-subs"]
    subs = root / "track.srt"
    if meta.exists():
        duration = read(meta).get("duration")
        if (
            type(duration) not in (int, float)
            or not 0 < duration <= online.MAX_DURATION
            or not frames.frame_times(duration)
        ):
            raise Problem("UNSUPPORTED_DURATION")
    else:
        try:
            metadata = download.metadata(key)
            online.check_metadata(key, metadata)
            duration = metadata.get("duration")
            if (
                type(duration) not in (int, float)
                or not 0 < duration <= online.MAX_DURATION
                or not frames.frame_times(duration)
            ):
                raise Problem("UNSUPPORTED_DURATION")
            result = online.capture(key, lambda _: metadata)
        except online.SourceError as exc:
            if str(exc) != "NO_TRANSCRIPT":
                raise Problem(str(exc)) from None
        else:
            text = "\n\n".join(
                f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{c['text']}"
                for i, c in enumerate(result["cues"], 1)
            )
            staged = root / "track.partial"
            staged.write_text(text + "\n", encoding="utf8")
            dump(root / "track.sha.json", api.fingerprint(staged.read_bytes()))
            os.replace(staged, subs)
        dump(
            meta,
            dict(
                id=key,
                title=metadata["title"].strip(),
                duration=duration,
                uploader=metadata.get("uploader"),
                webpage_url=online.watch_url(key),
                platform=online.platform(key),
                description=(metadata.get("description") or "")[:500],
                chapters=[
                    dict(start=round(c["start_time"], 1), title=c.get("title") or "")
                    for c in (metadata.get("chapters") or [])
                ],
            ),
        )
    if subs.exists():
        args.extend(["--subs", str(subs)])
    return ["run", online.watch_url(key), *args]


class Progress:
    """Synchronous PC log sink. Only stage numbers cross the process boundary."""

    def __init__(self, root):
        self.root = root
        self.stage = None
        self.started = self.changed = time.monotonic()
        self.elapsed = {}
        self.phase = "source"

    def __enter__(self):
        return self

    def record(self):
        now = time.monotonic()
        self.elapsed[self.phase] = self.elapsed.get(self.phase, 0) + round(
            (now - self.changed) * 1000
        )
        self.elapsed["total"] = round((now - self.started) * 1000)
        self.changed = now
        dump(self.root / "timings.json", self.elapsed)

    def __exit__(self, *args):
        self.record()

    def write(self, text):
        if text.startswith(("[cloud] 视觉调用失败", "[2] 云端转写失败")):
            raise Problem("CLOUD_FALLBACK_BLOCKED")
        if m := re.match(r"\[([0-8])\]", text):
            if m[1] != self.stage:
                self.record()
                self.stage = m[1]
                self.phase = (
                    "source",
                    "media",
                    "transcript",
                    "correction",
                    "chapters",
                    "body",
                    "vision",
                    "layout",
                    "assembly",
                )[int(self.stage)]
                (self.root / "stage").write_text(self.stage, encoding="ascii")
        return len(text)

    def flush(self):
        pass


def publish(root, spec, title, paths, timeline, *, variants=None):
    out = root / "out"
    out.mkdir(exist_ok=True)
    rows = []
    for name, path in paths.items():
        if path.is_symlink() or not 0 < path.stat().st_size <= api.MAX_ASSET:
            raise Problem("INCOMPLETE_NOTE")
        data = path.read_bytes()
        rows.append(
            dict(
                name=name,
                bytes=len(data),
                sha256=api.fingerprint(data),
                md5=digest(data),
            )
        )
        (out / name).write_bytes(data)
    info = dict(
        version=api.VERSION,
        kind=spec["kind"],
        id=spec["id"],
        title=title,
        files=rows,
        timeline=timeline,
    )
    if variants:
        info["variants"] = variants
    elif spec["kind"] != "brief" and "modes" in spec:
        info["mode"] = api.video_modes(spec)[0]
    dump(root / "manifest.json", api.validate_manifest(spec, info))


def import_video(root, spec):
    selected = api.video_modes(spec)
    variants, paths = [], {}
    for mode in selected:
        title, assets, timeline = _collect_video(root, spec, mode)
        if len(selected) == 1:
            publish(root, spec, title, assets, timeline)
            return
        paths.update({mode + "-" + k: path for k, path in assets.items()})
        variants.append(dict(mode=mode, count=len(assets), timeline=timeline))
    publish(root, spec, title, paths, [], variants=variants)


def _collect_video(root, spec, mode):
    from PIL import Image
    from hydrolitagent.literature.video_notes import __main__ as pc

    work = modes.draft_dir(root / "work", mode)

    def load(name):
        return read(work / (name + ".json"))

    try:
        meta = load("meta")
        summary = load("run")
        sections = load("outline")["sections"]
        segs = load("transcript")
        polished = load("polished")
        blocks = proofread.merge_blocks(polished)
        bodies = load("bodies")
        full = load("full")
        layout = load("layout")
        text = (work / "note.md").read_text(encoding="utf8")
        if mode == "brief":
            clips = load("clips")
            modes.Draft(sections, bodies, full, [], layout, clips).validate(
                mode, blocks, meta["duration"]
            )
            complete = "\n## 精听片段\n" in text and assemble.FULL_HEADING not in text
        else:
            complete = bool(full) and all(p.strip() for p in full) and text.endswith(
                assemble.build_full(full)
            )
        frames = [f"f{item['t']:04d}.jpg" for sec in layout for item in sec["items"]]
        if not (
            meta["id"] == spec["id"]
            and len(segs) == len(polished) > 0
            and len(blocks) == summary["blocks"]
            and outline.covers_all(sections, len(blocks))
            and len(sections) == len(bodies) == summary["sections"] == len(layout) > 0
            and [s["section"] for s in layout] == list(range(1, len(layout) + 1))
            and all(b.strip() for b in bodies)
            and complete
            and summary.get("mode", "lecture") == mode
            and len(frames) == summary["images"] > 0
            and sorted(frames)
            == sorted(
                m[1].removeprefix("images/") for m in assemble.EMBED.finditer(text)
            )
            and text.count("*图｜") == len(frames)
            and (work / "note.html").stat().st_size > 0
            and all(
                (work / "images" / f).read_bytes() == (work / "frames" / f).read_bytes()
                for f in set(frames)
            )
        ):
            raise ValueError
        for name in set(frames):
            path = work / "images" / name
            if path.stat().st_size > api.MAX_ASSET:
                raise ValueError
            with Image.open(path, formats=("JPEG",)) as image:
                if image.width * image.height > 16_000_000:
                    raise ValueError
                image.load()
        timeline = [
            dict(title=s["title"], second=int(blocks[s["from"] - 1]["start"]))
            for s in sections
        ]
    except (ValueError, KeyError, TypeError, OSError, IndexError):
        raise Problem("INCOMPLETE_NOTE") from None
    vault = root / "staging" / mode
    if vault.exists():
        shutil.rmtree(vault)
    if pc.main(
        [
            "import",
            "--work-dir",
            str(root / "work"),
            "--mode",
            mode,
            "--vault",
            str(vault),
            "--into-vault",
            "--no-html-link",
            "--quiet",
        ]
    ):
        raise Problem("IMPORT_FAILED")
    album = folder_name(meta)
    paths = {
        "note.md": vault / "sources/videos" / (album + ".md"),
        "transcript.json": work / "transcript.json",
    }
    paths.update({f: vault / "media/videos" / album / f for f in sorted(set(frames))})
    return meta["title"], paths, timeline


def brief(root, spec):
    from hydrolitagent.cards.application.reading_layer import build_reading_layer
    from hydrolitagent.cards.brief import save_brief

    paper = root / "paper.json"
    dump(paper, spec["paper"])
    body = root / "body.md"
    body.write_text(spec["body"], encoding="utf8")
    vault = root / "staging"
    result = save_brief(paper, body, root=vault)
    if not build_reading_layer(vault, runtime_dir=root / "runtime")["ok"]:
        raise Problem("BRIEF_FAILED")
    publish(
        root,
        spec,
        spec["paper"]["item"]["title"],
        {
            "card_brief.md": vault / result["card_path"],
            "brief.json": vault / result["brief_path"],
        },
        [],
    )


def execute(root, spec):
    assert_node()
    if spec["kind"] == "brief":
        return brief(root, spec)
    preflight()
    from hydrolitagent.literature.video_notes import __main__ as pc

    with Progress(root) as progress:
        args = prepare(root, spec)
        with contextlib.redirect_stdout(progress):
            try:
                if pc.main(args):
                    raise Problem("PC_RUN_FAILED")
            except SystemExit as exc:
                if "--cloud on" in str(exc):
                    raise Problem("MODEL_UNAVAILABLE") from None
                raise Problem("PC_RUN_FAILED") from None
            except subprocess.CalledProcessError:
                raise Problem("MEDIA_UNAVAILABLE") from None
        import_video(root, spec)


if __name__ == "__main__":
    directory = Path.cwd()
    try:
        execute(directory, json.load(sys.stdin))
    except Problem as exc:
        (directory / "error").write_text(str(exc), encoding="ascii")
        sys.exit(2)
