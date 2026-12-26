"""云端语音识别和画面理解。生产任务使用严格模式并保留成功分块。

语音使用原生 DashScope 的 MP3 输入，视觉使用兼容接口。连接检查仅请求
模型目录。已选端点不可用时将错误交给上层，不跨服务商重放输入。
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ._youtube import child_env
from .frames import ffmpeg_bin
from .modes import save

COMPAT_SUFFIX = "/compatible-mode/v1"
DEFAULT_ASR_MODEL = "fun-asr-flash-2026-06-15"
DEFAULT_VISION_MODEL = "qwen3-vl-plus"
CHUNK_SECONDS = 300  # 官方同步 ASR 单次上限 5 分钟
CHUNK_SLEEP = 2.0  # 块间节流，避免 BurstRate
RETRY_DELAYS = (5.0, 15.0)
STRONG_PUNCT = "。！？；!?;"
MAX_BASE64_BYTES = 10 * 1024 * 1024

_AVAILABLE: dict[tuple[str, str], bool] = {}


class CloudRequestError(RuntimeError):
    """云端请求失败（网络/HTTP/JSON）。"""


class CloudUnavailable(RuntimeError):
    """云端配置缺失或健康检查失败。"""


class CloudASRError(CloudRequestError):
    """云端 ASR 分块/请求失败；调用方应整段回退本地。"""


class CloudVisionError(CloudRequestError):
    """云端视觉单次调用失败。"""


@dataclass(frozen=True)
class CloudConfig:
    base_url: str  # .../compatible-mode/v1
    host: str  # ...（原生 DashScope 接口的根）
    api_key: str
    asr_model: str = DEFAULT_ASR_MODEL
    vision_model: str = DEFAULT_VISION_MODEL

    @classmethod
    def from_env(cls, env=None) -> "CloudConfig | None":
        values = os.environ if env is None else env
        base = (values.get("DASHSCOPE_BASE_URL") or "").strip().rstrip("/")
        key = (values.get("DASHSCOPE_API_KEY") or "").strip()
        if not base or not key:
            return None
        host = (values.get("DASHSCOPE_API_HOST") or "").strip().rstrip("/")
        if not host:
            host = base[: -len(COMPAT_SUFFIX)] if base.endswith(COMPAT_SUFFIX) else base
        asr_model = (values.get("DASHSCOPE_ASR_MODEL") or "").strip() or DEFAULT_ASR_MODEL
        vision_model = (
            values.get("DASHSCOPE_VISION_MODEL") or ""
        ).strip() or DEFAULT_VISION_MODEL
        return cls(
            base_url=base,
            host=host,
            api_key=key,
            asr_model=asr_model,
            vision_model=vision_model,
        )


def reset_availability_cache() -> None:
    _AVAILABLE.clear()


def ensure_available(
    config: CloudConfig | None, *, timeout: float = 5.0, log=print
) -> bool:
    """配置存在且 ``GET /models`` 成功；结果按 (base, key) 缓存。"""
    if config is None:
        return False
    cache_key = (config.base_url, config.api_key)
    if cache_key in _AVAILABLE:
        return _AVAILABLE[cache_key]
    request = urllib.request.Request(
        config.base_url + "/models",
        headers={"Authorization": f"Bearer {config.api_key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            ok = 200 <= response.status < 300
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        log(f"[cloud] 健康检查失败：{type(exc).__name__}")
        ok = False
    _AVAILABLE[cache_key] = ok
    return ok


def _request_json(
    url: str,
    *,
    api_key: str,
    body: dict | None = None,
    timeout: float = 180,
    retries: int = 2,
    log=print,
) -> dict:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    headers = {"Authorization": f"Bearer {api_key}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["X-DashScope-SSE"] = "disable"
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
                log(f"[cloud] HTTP {exc.code}，{delay:.0f}s 后重试")
                time.sleep(delay)
                continue
            raise CloudRequestError(f"HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if attempt < retries:
                delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
                log(f"[cloud] 网络错误，{delay:.0f}s 后重试")
                time.sleep(delay)
                continue
            raise CloudRequestError(f"网络错误：{type(exc).__name__}") from exc
        except json.JSONDecodeError as exc:
            raise CloudRequestError("云端返回不是 JSON") from exc
    raise CloudRequestError("重试耗尽")


def _emit_words(
    words: list[dict], offset: float, out: list[dict]
) -> None:
    buffer: list[str] = []
    start_ms: float | None = None
    end_ms: float | None = None
    for word in words:
        text = str(word.get("text") or "")
        punctuation = str(word.get("punctuation") or "")
        if start_ms is None and word.get("begin_time") is not None:
            start_ms = float(word["begin_time"])
        if word.get("end_time") is not None:
            end_ms = float(word["end_time"])
        buffer.append(text + punctuation)
        if punctuation and punctuation[-1] in STRONG_PUNCT:
            sentence = "".join(buffer).strip()
            if sentence:
                out.append(
                    {
                        "start": round(offset + (start_ms or 0) / 1000, 2),
                        "end": round(offset + (end_ms or 0) / 1000, 2),
                        "text": sentence,
                    }
                )
            buffer, start_ms, end_ms = [], None, None
    sentence = "".join(buffer).strip()
    if sentence:
        out.append(
            {
                "start": round(offset + (start_ms or 0) / 1000, 2),
                "end": round(offset + (end_ms or 0) / 1000, 2),
                "text": sentence,
            }
        )


def words_to_segments(words: list[dict], *, offset: float = 0.0) -> list[dict]:
    """把 ``sentence.words[]`` 按强标点收句，并加上分块偏移。"""
    segments: list[dict] = []
    _emit_words(words, offset, segments)
    return segments


def text_to_segments(
    text: str, *, begin_ms: float, end_ms: float, offset: float = 0.0
) -> list[dict]:
    """没有 words 时的退化路径：按标点切句，按字数比例分配时间。"""
    parts = [part for part in re.split(r"(?<=[。！？；!?;])", text) if part.strip()]
    if not parts:
        return []
    total = sum(len(part) for part in parts) or 1
    begin = offset + begin_ms / 1000
    end = offset + end_ms / 1000
    span = max(end - begin, 0.0)
    cursor = begin
    segments: list[dict] = []
    for part in parts:
        duration = span * len(part) / total
        segments.append(
            {
                "start": round(cursor, 2),
                "end": round(cursor + duration, 2),
                "text": part.strip(),
            }
        )
        cursor += duration
    return segments


def _run_ffmpeg(video: Path, start: float, duration: float, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    subprocess.run(
        [
            ffmpeg_bin(),
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            str(video),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "64k",
            "-f",
            "mp3",
            str(part),
        ],
        check=True,
        env=child_env(),
    )
    os.replace(part, dest)


def _probe_duration(video: Path) -> float:
    ffmpeg = Path(ffmpeg_bin())
    ffprobe = ffmpeg.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    result = subprocess.run(
        [
            str(ffprobe),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nk=1:nw=1",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
        env=child_env(),
    )
    return float(result.stdout.strip())


class CloudASR:
    """``fun-asr-flash`` 分块转写；失败抛 ``CloudASRError``。"""

    def __init__(self, config: CloudConfig, *, post=None, run_ffmpeg=None, log=print,
                 chunk_seconds=CHUNK_SECONDS):
        self.chunk_seconds = chunk_seconds
        self.calls = 0
        self.config = config
        self._post = post or _request_json
        self._run_ffmpeg = run_ffmpeg or _run_ffmpeg
        self.log = log

    def transcribe(
        self,
        video: Path,
        work: Path,
        duration: float | None = None,
        *,
        log=None,
    ) -> list[dict]:
        log = log or self.log
        total = float(duration if duration is not None else _probe_duration(video))
        if total <= 0:
            raise CloudASRError("视频时长为 0")
        chunks_dir = work / "audio-chunks"
        segments: list[dict] = []
        start = 0.0
        index = 0
        while start < total:
            length = min(self.chunk_seconds, total - start)
            stem = f"chunk_{self.chunk_seconds}_{index:03d}"
            saved = work / "asr-parts" / (stem + ".json")
            identity = [self.config.asr_model, start, length]
            if saved.exists():
                part = json.loads(saved.read_text(encoding="utf8"))
                if part["part"] == identity:
                    segments.extend(part["segments"])
                    index += 1
                    start += self.chunk_seconds
                    continue
            chunk = chunks_dir / (stem + ".mp3")
            first = len(segments)
            if not chunk.is_file() or chunk.stat().st_size < 1024:
                chunk.unlink(missing_ok=True)
                self._run_ffmpeg(video, start, length, chunk)
            data_uri = "data:audio/mp3;base64," + base64.b64encode(
                chunk.read_bytes()
            ).decode()
            if len(data_uri) > MAX_BASE64_BYTES:
                raise CloudASRError(f"分块过大（{len(data_uri)} bytes）：{chunk.name}")
            body = {
                "model": self.config.asr_model,
                "input": {
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_audio",
                                    "input_audio": {"data": data_uri},
                                }
                            ],
                        }
                    ]
                },
                "parameters": {"format": "mp3", "sample_rate": "16000"},
            }
            self.calls += 1
            response = self._post(
                self.config.host
                + "/api/v1/services/aigc/multimodal-generation/generation",
                body=body,
                api_key=self.config.api_key,
                log=log,
            )
            sentence = response.get("sentence")
            if not isinstance(sentence, dict) or not sentence:
                output = response.get("output")
                if isinstance(output, dict):
                    sentence = output.get("sentence")
            sentence = sentence if isinstance(sentence, dict) else {}
            if not sentence:
                log(f"[cloud] ASR 返回缺少 sentence（keys={sorted(response)}）")
            words = sentence.get("words") or []
            if words:
                segments.extend(words_to_segments(words, offset=start))
            else:
                segments.extend(
                    text_to_segments(
                        str(sentence.get("text") or response.get("text") or ""),
                        begin_ms=float(sentence.get("begin_time") or 0),
                        end_ms=float(sentence.get("end_time") or length * 1000),
                        offset=start,
                    )
                )
            if not sentence and not response.get("text"):
                raise CloudASRError("云端缺少转写内容")
            save(saved, {"part": identity, "segments": segments[first:]})
            index += 1
            start += self.chunk_seconds
            log(f"  音频分块 {index} · {min(start, total):.0f}/{total:.0f}s")
            if start < total:
                time.sleep(CHUNK_SLEEP)
        if not segments:
            raise CloudASRError("云端没有返回转写")
        log(f"[cloud] ASR 完成：{len(segments)} 句 / {total:.0f}s")
        return segments


class CloudVision:
    """``qwen3-vl-plus`` 的 OpenAI 兼容视觉调用。"""

    def __init__(self, config: CloudConfig, *, post=None, log=print):
        self.calls = 0
        self.config = config
        self._post = post or _request_json
        self.log = log

    def ask_vision(
        self, parts: list, *, max_tokens: int = 1800, temperature: float = 0.0
    ) -> str:
        body = {
            "model": self.config.vision_model,
            "messages": [{"role": "user", "content": parts}],
            "max_tokens": max_tokens,
            "temperature": temperature,
            # frames.py 按 JSON 解析；不要求 JSON 时模型会返回 ```json 围栏或散文，
            # 解析失败会被静默当成“没有可用画面”，所以这里强制 JSON 并校验。
            "response_format": {"type": "json_object"},
        }
        self.calls += 1
        response = self._post(
            self.config.base_url + "/chat/completions",
            body=body,
            api_key=self.config.api_key,
            retries=1,
            log=self.log,
        )
        try:
            content = str(response["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise CloudVisionError("云端视觉返回结构异常") from exc
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content).strip()
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise CloudVisionError(f"云端视觉不是合法 JSON：{content[:80]}") from exc
        return content


class VisionClient:
    """文本走本地；视觉云端优先、首次失败后本进程内回退本地。"""

    def __init__(self, local, cloud: CloudVision | None = None, *, log=print, strict=False):
        self.strict = strict
        self.local = local
        self.cloud = cloud
        self.log = log

    def ask(self, *args, **kwargs) -> str:
        return self.local.ask(*args, **kwargs)

    def summary(self):
        return self.local.summary()

    def ask_vision(self, parts: list, **kwargs) -> str:
        if self.cloud is not None:
            try:
                return self.cloud.ask_vision(parts, **kwargs)
            except Exception as exc:  # noqa: BLE001 - 回退是契约
                if self.strict:
                    raise
                self.log(f"[cloud] 视觉调用失败，后续回退本地：{exc}")
                self.cloud = None
        return self.local.ask_vision(parts, **kwargs)
