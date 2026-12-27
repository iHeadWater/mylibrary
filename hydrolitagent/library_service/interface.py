"""Shared service operations. No agent-facing tool accepts identities, paths or credentials."""

import re

from mcp import types

from hydrolitagent.common import Problem
from hydrolitagent.literature.video_notes import modes

ID = "^[a-f0-9]{20}$"
REQUEST_ID = "^[a-zA-Z0-9_-]{1,96}$"
SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")
TEXT = {"type": "string", "minLength": 1}
JOB = {"type": "string", "pattern": ID}


def obj(**fields):
    return {"type": "object", "properties": fields, "additionalProperties": False}


FIELDS = {
    "mode": {"type": "string", "enum": list(modes.NAMES)},
    "modes": {"type": "array", "minItems": 1, "maxItems": 3,
              "items": {"type": "string", "enum": list(modes.NAMES)}},
    "image": {"type": "integer", "minimum": 1},
    "job": JOB,
    "attachment": JOB,
    "preserved": JOB,
    "topic": TEXT,
    "confirmation": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    "offset": {"type": "integer", "minimum": 0},
    "request_id": {
        "type": "string",
        "pattern": REQUEST_ID,
        "description": "每个新请求用不同的 ID。重发使用原 ID。",
    },
    "new_topic": obj(
        slug=TEXT, title=TEXT, goal=TEXT, steps={"type": "array", "items": TEXT}
    ),
    "link": obj(url=TEXT, title=TEXT, as_link={"type": "boolean"}),
    "note": obj(summary=TEXT, reason=TEXT, limits=TEXT),
    "additional_topics": {
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": TEXT,
    },
    "match_topics": {"type": "boolean"},
    "url": TEXT,
    "video_id": TEXT,
    "brief": obj(paper={"type": "object"}, body=TEXT),
    "web_note": obj(
        schema_version={"const": 1},
        source={"type": "object"},
        note={"type": "object"},
    ),
}
# Description, mandatory fields and optional fields. The service checks combinations.
OPERATIONS = {
    "read_image": (
        "按从 1 开始的序号获取一张已核验的 Worker 草稿配图。",
        ("job", "image"),
        ("mode",),
    ),
    "check_worker": ("检查隔离 Worker 心跳与视频配置，不调用付费模型。", (), ()),
    "preview_change": (
        "预览新建主题、添加链接、附件或网页笔记，或归档 Worker 成果。通常选 topic 或 new_topic，视频另附 note。快读卡只需 job。",
        (),
        (
            "topic", "new_topic", "link", "attachment", "job", "note", "video_id",
            "url", "web_note", "mode", "additional_topics", "match_topics",
        ),
    ),
    "commit_change": (
        "仅在用户独立批准本次预览后发布。中断可用原参数继续。",
        ("job", "confirmation"),
        (),
    ),
    "pending_change": ("查找当前会话未完成的写入。", (), ()),
    "get_receipt": ("取已经回读校验的归档结果。", ("job",), ()),
    "submit_job": (
        "申请隔离 Worker 处理 YouTube/B站 url、已备份文件 preserved 或快读卡 brief。等待独立许可。",
        (),
        ("url", "preserved", "brief", "modes"),
    ),
    "authorize_job": (
        "用户独立批准后交给 Worker 处理，可能产生费用。失败重试须重新批准。",
        ("job", "confirmation"),
        (),
    ),
    "preserve_file": (
        "用户独立批准后在库中备份并校验上传原片。",
        ("job", "confirmation"),
        (),
    ),
    "get_job": ("查询进度、预览或重试申请。", ("job",), ()),
    "read_preview": (
        "分页查看归档预览或已授权的 Worker 草稿。先读完整文稿再预览归档。",
        ("job",),
        ("offset", "mode"),
    ),
    "cancel_job": ("取消未写入的任务。保留已备份原片。", ("job",), ()),
    "release_job": ("仅在已归档回执提示清理失败时释放 Worker 保留标志。", ("job",), ()),
}
CREATE = {"submit_job", "preview_change"}
WORKER_TOOLS = {
    "check_worker", "submit_job", "authorize_job", "read_image", "release_job",
}


def definitions(vault, names, *, local):
    for name in names:
        description, required, optional = OPERATIONS[name]
        if local and name in CREATE:
            required = (*required, "request_id")
        props = {k: FIELDS[k] for k in required + optional}
        yield types.Tool(
            name=name,
            description=description,
            inputSchema={
                **obj(vault={"type": "string", "enum": [vault]}, **props),
                "required": ["vault", *required],
            },
            annotations=types.ToolAnnotations(
                readOnlyHint=name
                in (
                    "get_receipt",
                    "pending_change",
                    "read_preview",
                    "read_image",
                    "check_worker",
                )
            ),
        )


def valid_request_id(value):
    return isinstance(value, str) and re.fullmatch(REQUEST_ID, value) is not None


def _validate_preview(args):
    if "link" in args:
        link = args["link"]
        if (
            not isinstance(link, dict)
            or link.keys() - {"url", "title", "as_link"}
            or not isinstance(link.get("url"), str)
            or not link["url"]
            or ("title" in link and not isinstance(link["title"], str))
            or ("as_link" in link and type(link["as_link"]) is not bool)
        ):
            raise Problem("INVALID_REQUEST")
    if "match_topics" in args:
        if args["match_topics"] is not True:
            raise Problem("INVALID_REQUEST")
        keys = set(args) - {"vault", "match_topics"}
        if "job" in keys:
            if keys - {"job", "mode"}:
                raise Problem("INVALID_REQUEST")
        elif keys not in ({"url"}, {"video_id"}):
            raise Problem("INVALID_REQUEST")
    if "additional_topics" in args:
        values = args["additional_topics"]
        if (
            not isinstance(values, list)
            or not values
            or any(
                not isinstance(value, str) or SLUG.fullmatch(value) is None
                for value in values
            )
            or len(set(values)) != len(values)
            or not args.keys() & {"job", "url", "video_id"}
            or not ("topic" in args or "new_topic" in args)
        ):
            raise Problem("INVALID_REQUEST")
        primary = args.get("topic")
        if not isinstance(primary, str):
            new = args.get("new_topic")
            primary = (
                new.get("slug")
                if isinstance(new, dict) and isinstance(new.get("slug"), str)
                else None
            )
        if primary is not None and primary in values:
            raise Problem("INVALID_REQUEST")


def validate(name, args, *, local):
    _, required, optional = OPERATIONS[name]
    message = None
    if "mode" in args and (args["mode"] not in modes.NAMES or "job" not in args):
        raise Problem("INVALID_REQUEST")
    if "modes" in args:
        values = args["modes"]
        if (not isinstance(values, list) or not 1 <= len(values) <= 3
                or "brief" in args or any(v not in modes.NAMES for v in values)):
            raise Problem("INVALID_REQUEST")
    if local and name in CREATE:
        message = args.pop("request_id", None)
        if not valid_request_id(message):
            raise Problem("INVALID_REQUEST")
    if not set(required) <= args.keys() or args.keys() - {
        "vault",
        *required,
        *optional,
    }:
        raise Problem("INVALID_REQUEST")
    if name == "preview_change":
        _validate_preview(args)
    return message


def strip_ready_pdf_path(args):
    """Project a desktop paper_input record before it crosses the API boundary."""
    brief = args.get("brief")
    paper = brief.get("paper") if isinstance(brief, dict) else None
    if (
        not isinstance(paper, dict)
        or paper.get("status") != "READY"
        or paper.get("operation") != "paper_input"
        or type(paper.get("schema_version")) is not int
        or paper["schema_version"] != 1
        or paper.get("ok") is not True
    ):
        return args
    pdf = paper.get("pdf")
    if not isinstance(pdf, dict) or not isinstance(pdf.get("local_path"), str):
        return args
    public_pdf = {key: value for key, value in pdf.items() if key != "local_path"}
    return {**args, "brief": {**brief, "paper": {**paper, "pdf": public_pdf}}}
