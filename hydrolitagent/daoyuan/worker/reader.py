"""One-use private DM passcode, no bearer secrets in URLs or active note HTML."""

import hmac
import html
import re
import secrets
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

from hydrolitagent.daoyuan.contract import fingerprint
from hydrolitagent.literature.video_notes.assemble import CSS
from scripts.hermes_video_preflight import Problem


def page(body):
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>MyLibrary · 私密预览</title><style>"
        + CSS
        + "main{overflow-wrap:anywhere} input,button{padding:.65em;font-size:1em;max-width:90%}"
        "</style><main>" + body + "</main></html>"
    ).encode()


def render(text, info):
    # Escape every untrusted line. Only verified manifest indices become images.
    images = {row["name"]: i for i, row in enumerate(info["files"][2:], 2)}
    parts = ["<h1>" + html.escape(info["title"]) + "</h1>"]
    text = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S)
    for line in text.splitlines():
        frame = re.fullmatch(r"!\[\[media/videos/[^/]+/(f\d+\.jpg)\]\]", line)
        if frame and frame[1] in images:
            parts.append(
                f'<figure><img loading="lazy" src="{images[frame[1]]}" alt="视频截图"></figure>'
            )
        elif line.startswith("## "):
            parts.append("<h2>" + html.escape(line[3:]) + "</h2>")
        elif line.startswith("*图｜"):
            parts.append(
                "<figcaption>" + html.escape(line.strip("*")) + "</figcaption>"
            )
        elif line:
            parts.append("<p>" + html.escape(line) + "</p>")
    return page("".join(parts))


def serve(service, env, start, headers):
    headers.append(
        (
            "Content-Security-Policy",
            "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
    )
    path = re.fullmatch("/read/([0-9a-f]{20})/([0-9]{1,4})?", env["PATH_INFO"])
    if not path:
        raise Problem("FORBIDDEN")
    job, index = path.groups()
    kind = "text/html; charset=utf-8"
    cookie = SimpleCookie(env.get("HTTP_COOKIE", ""))
    name = "preview"
    method = env["REQUEST_METHOD"]
    with service.db() as db:
        row = db.execute(
            "SELECT * FROM jobs WHERE job=? AND status='ready' AND expires>?",
            (job, time.time()),
        ).fetchone()
        authorized = (
            row
            and name in cookie
            and hmac.compare_digest(
                row["session"] or "", fingerprint(cookie[name].value.encode())
            )
        )
        if method == "GET" and not index and not authorized:
            start("200 OK", headers + [("Content-Type", kind)])
            return [
                page(
                    '<h1>MyLibrary 私密预览</h1><form method="post"><p>输入道元私聊中的一次性查看码</p><input name="code" type="password" autocomplete="off" required> <button>查看笔记</button></form>'
                )
            ]
        if not row:
            raise Problem("FORBIDDEN")
        if method == "POST" and not index:
            n = int(env.get("CONTENT_LENGTH") or 0)
            if not 0 < n <= 128:
                raise Problem("FORBIDDEN")
            value = parse_qs(env["wsgi.input"].read(n).decode())["code"][0]
            if not hmac.compare_digest(row["code"] or "", fingerprint(value.encode())):
                raise Problem("FORBIDDEN")
            session = secrets.token_hex(24)
            db.execute(
                "UPDATE jobs SET code=NULL,session=? WHERE job=?",
                (fingerprint(session.encode()), job),
            )
            headers.append(
                (
                    "Set-Cookie",
                    f"{name}={session}; Path=/read/{job}/; Secure; HttpOnly; SameSite=Strict; Max-Age=1800",
                )
            )
        elif method != "GET" or not authorized:
            raise Problem("FORBIDDEN")
    if index is None:
        body = render(
            service.asset(job, row["scope"], 0).decode(),
            service.call(job, row["scope"], "manifest"),
        )
    elif int(index) >= 2:
        kind = "image/jpeg"
        body = service.asset(job, row["scope"], int(index))
    else:
        raise Problem("FORBIDDEN")
    start("200 OK", headers + [("Content-Type", kind)])
    return [body]
