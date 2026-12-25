import http.client
import json
import os
import re
import ssl
from contextlib import closing
from urllib.parse import urlsplit

from hydrolitagent.common import Problem
from hydrolitagent.worker import contract as api

MINI_ORIGIN = "https://mylibrary-api:8765"


class Client:
    video = True

    def __init__(self, state, job, scope):
        config = state.parent / "worker.json"
        if not config.exists():
            raise Problem("NODE_NOT_CONFIGURED")
        try:
            if os.name != "posix":
                raise ValueError
            if (
                config.resolve() != config
                or not config.is_file()
                or config.stat().st_size > 2048
                or config.stat().st_mode & 0o077
                or config.stat().st_uid not in (0, os.getuid())
            ):
                raise ValueError
            data = json.loads(config.read_bytes())
            self.origin = data["origin"]
            self.token = data["token"]
            if not (
                re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", self.origin)
                and re.fullmatch("[A-Za-z0-9_-]{40,128}", self.token)
            ):
                raise ValueError
            self.context = None
            if self.origin == MINI_ORIGIN:
                self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                self.context.load_verify_locations(cadata=data["ca_pem"])
            elif "ca_pem" in data:
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise Problem("INVALID_NODE_CONFIG") from None
        self.path = "/v1/" + job + "/"
        self.scope = scope

    def request(self, op, body, *, binary=False, size=None):
        headers = {
            "Authorization": "Bearer " + self.token,
            "X-Scope": self.scope,
            "Content-Length": str(size if size is not None else len(body)),
        }
        limit = api.MAX_ASSET if binary else api.MAX_JSON
        try:
            with closing(
                http.client.HTTPSConnection(
                    urlsplit(self.origin).netloc,
                    timeout=120 if size else 30,
                    context=self.context,
                )
            ) as conn:
                conn.request("POST", self.path + op, body, headers)
                reply = conn.getresponse()
                data = reply.read(limit + 1)
                if len(data) > limit:
                    raise Problem("NODE_REPLY_TOO_LARGE")
                if reply.status == 200 and binary:
                    return data
                result = json.loads(data)
                if not isinstance(result, dict):
                    raise ValueError
                if reply.status != 200:
                    error = result.get("error")
                    if isinstance(error, str) and re.fullmatch("[A-Z_]{2,64}", error):
                        raise Problem(error)
                    raise ValueError
                return result
        except (OSError, ValueError, http.client.HTTPException):
            raise Problem("NODE_UNAVAILABLE") from None

    def check(self, video):
        info = self.request("doctor", b"{}")
        if info.get("status") != "online":
            raise Problem("NODE_OFFLINE")
        if info.get("version") != api.VERSION:
            raise Problem("PC_VERSION_MISMATCH")
        if video and info.get("video_configured") is not True:
            raise Problem("NODE_VIDEO_UNAVAILABLE")

    def call(self, action, data=None):
        if action == "submit":
            self.check(data["kind"] != "brief")
        if action == "retry":
            self.check(self.video)
        return self.request(action, json.dumps(data or {}, ensure_ascii=False).encode())

    def upload(self, stream, size):
        self.check(True)
        return self.request("upload", stream, size=size)

    def asset(self, index):
        return self.request("asset/" + str(index), b"", binary=True)
