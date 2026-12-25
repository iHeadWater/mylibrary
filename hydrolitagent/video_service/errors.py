"""Only diagnostic codes cross the service boundary."""

import re


class VideoError(Exception):
    def __init__(self, code: str):
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", code):
            code = "VIDEO_FAILED"
        self.code = code
        super().__init__(code)
