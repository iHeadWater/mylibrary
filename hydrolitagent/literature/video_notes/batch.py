"""Run all requested strategies against one verified media/transcript pair."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import asr, assemble, modes, proofread


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def bind(path: Path, identity: dict) -> None:
    if path.is_file():
        if json.loads(path.read_text(encoding="utf-8")) != identity:
            raise ValueError("incompatible checkpoint，请改用空工作目录以保护原稿")
    else:
        modes.save(path, identity)


class Progress:
    """Record counters, never prompts, credentials or upstream error messages."""

    def __init__(self, log, work, client, cloud_asr):
        self.log = log
        self.elapsed = {}
        self.stage = "inputs"
        self.start = time.monotonic()
        self.started = self.start
        self.client = client
        self.asr = cloud_asr
        self.mode = None
        self.record = work / "attempts" / f"{time.time_ns()}.json"

    def checkpoint(self, status):
        counters = self.client.summary()
        data = {
            "status": status,
            "stage": self.stage,
            "mode": self.mode,
            "elapsed_seconds": round(time.monotonic() - self.started, 3),
            "asr_calls": self.asr.calls if self.asr else 0,
            "vision_calls": self.client.cloud.calls if self.client.cloud else 0,
            **{
                key: counters.get(key, 0)
                for key in ("calls", "total_prompt", "total_completion")
            },
        }
        try:
            modes.save(self.record, data)
        except PermissionError:
            # Only this diagnostic file is optional. A failed transcript,
            # writing or frame checkpoint must still stop the run.
            self.log("用量记录暂时不可写，已保留生成断点。")

    def enter(self, stage):
        now = time.monotonic()
        self.elapsed[self.stage] = round(self.elapsed.get(self.stage, 0) + now - self.start, 3)
        self.start, self.stage = now, stage

    def __call__(self, message):
        if message[:3] in ("[4]", "[5]", "[6]", "[7]", "[8]"):
            self.enter(
                {"4": "outline", "5": "writing", "6": "vision", "7": "layout", "8": "assembly"}[
                    message[1]
                ]
            )
        self.checkpoint("running")
        self.log(message)


def execute(work, meta, video, subs, *, selected, client, cloud_asr, models_dir, log):
    """Keep old lecture paths. New strategies have independent writable directories."""
    progress = Progress(log, work, client, cloud_asr)
    try:
        result = _run(
            work, meta, video, subs, selected, client, cloud_asr, models_dir, progress
        )
    except (Exception, KeyboardInterrupt):
        progress.checkpoint("paused")
        log(f"已暂停，检查 {progress.stage} 后使用相同参数续跑。")
        raise
    progress.checkpoint("complete")
    return result


def _run(work, meta, video, subs, selected, client, cloud_asr, models_dir, progress):
    log = progress.log
    duration = meta["duration"]
    chunk, group = modes.settings(selected)
    text_model = getattr(client.local, "model", "custom")
    vision = client.cloud
    cached = (work / "transcript.json").exists()
    input_file = work / "inputs.json"
    prior = json.loads(input_file.read_text(encoding="utf8")) if input_file.exists() else {}
    # A service may already have obtained official captions. Never attribute those
    # or an unlabelled legacy transcript to a newly selected speech model.
    if subs is not None:
        source = "subtitles"
    elif cached and not prior:
        source = "existing"
    elif prior.get("source") == "existing" and cached:
        source = "existing"
    else:
        source = cloud_asr.config.asr_model if cloud_asr else "faster-whisper"
    inputs = dict(
        id=meta["id"],
        duration=duration,
        source=source,
        text=text_model,
        subtitles=digest(subs) if subs else None,
    )
    bind(input_file, inputs)
    estimate = modes.estimate(
        selected, duration, subtitles=bool(cached or subs), local_audio=cloud_asr is None
    )
    log(
        "模型处理可能计费，共用转写及校对。预估（不含补帧和重试）"
        + json.dumps(estimate, ensure_ascii=False)
    )
    providers = {
        "asr": source,
        "text": text_model,
        "vision": vision.config.vision_model if vision else text_model,
    }
    progress.enter("transcript")
    segments = asr.ensure_transcript(
        work,
        video,
        models_dir,
        subs=subs,
        cloud_asr=cloud_asr,
        duration=duration,
        strict=True,
        log=progress,
    )
    bind(work / "transcript-source.json", {"sha256": digest(work / "transcript.json")})
    progress.enter("correction")
    polished = proofread.ensure_polished(
        work, segments, client, group=group, log=progress, context=meta["title"]
    )
    blocks = proofread.merge_blocks(polished)
    if not blocks or len(polished) != len(segments):
        raise ValueError("invalid transcript checkpoint")
    log(f"[3] 合并成 {len(blocks)} 段讲解")
    progress.enter("outline")
    common_time = dict(progress.elapsed)
    shared_usage = client.summary()
    results = {}
    for name in selected:
        dest = modes.draft_dir(work, name)
        progress.mode = name
        progress.elapsed = {}
        progress.enter("outline")
        if dest != work:
            for file in ("meta.json", "transcript.json", "polished.json"):
                bind(dest / file, json.loads((work / file).read_text(encoding="utf8")))
        for sub in ("frames", "images"):
            (dest / sub).mkdir(parents=True, exist_ok=True)
        bind(
            dest / "generation.json",
            dict(
                mode=name,
                version=1,
                source=meta["id"],
                polished=digest(work / "polished.json"),
                text=text_model,
                vision=providers["vision"],
            ),
        )
        before = client.summary()
        prior_vision = vision.calls if vision else 0
        draft = modes.generate(name, dest, video, meta, blocks, client, log=progress)
        progress.enter("assembly")
        # Aggregate provider counters once per request. Do not rebill a shared
        # correction pass in each mode when reporting the batch total.
        usage = {
            key: count - before.get(key, 0)
            for key, count in client.summary().items()
            if isinstance(count, (float, int))
        }
        usage.update(
            providers=providers,
            transcript_reused=cached or name != selected[0],
            asr_calls=cloud_asr.calls if cloud_asr and name == selected[0] else 0,
            vision_calls=vision.calls - prior_vision if vision else 0,
            audio_seconds=chunk,
            correction_group=group,
        )
        if name == selected[0]:
            for key, count in shared_usage.items():
                if key in usage:
                    usage[key] += count
        result = assemble.write_note(
            dest,
            meta,
            draft.sections,
            draft.bodies,
            draft.layout,
            draft.full,
            usage=usage,
            shots=draft.shots,
            blocks=len(blocks),
            log=progress,
            mode=name,
            video=video,
            clips=draft.clips,
            seconds=[int(blocks[s["from"] - 1]["start"]) for s in draft.sections],
        )
        progress.enter("done")
        result["elapsed_seconds"] = {
            **(common_time if name == selected[0] else {}),
            **progress.elapsed,
        }
        modes.save(dest / "run.json", result)
        results[name] = result
    if len(results) == 1:
        return results[selected[0]]
    return {
        "video": meta["title"],
        "modes": results,
        "estimate": estimate,
        "totals": {
            key: sum(report.get(key, 0) for report in results.values())
            for key in (
                "asr_calls",
                "vision_calls",
                "calls",
                "total_prompt",
                "total_completion",
            )
        },
    }
