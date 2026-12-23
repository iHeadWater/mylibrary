"""DashScope native OSS policy and video request, no credentials or network."""

import io
import json
import pytest
from scripts.hermes_video_preflight import Problem


@pytest.mark.parametrize("failure", [None, "policy", "redirect", "evidence"])
def test_stream_without_disk_or_forwarding_auth(monkeypatch, failure):
    from hydrolitagent.daoyuan import cloud_video as cloud

    monkeypatch.setenv("VIDEO_NOTES_CLOUD", "on")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fake-only")
    monkeypatch.setenv(
        "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    monkeypatch.delenv("DASHSCOPE_API_HOST", raising=False)
    monkeypatch.setattr(
        cloud.http.client, "HTTPSConnection", lambda host, timeout: Connection(host)
    )
    content = b"0000ftypisom" * 50000
    calls = []

    class Stream(io.BytesIO):
        def read(self, n=-1):
            assert 0 < n <= 128 * 1024
            return super().read(n)

    class Connection:
        def __init__(self, host):
            self.host = host

        def request(self, method, url, body=None, headers=None):
            calls.append(self.host)
            if self.host == "test.oss-cn-beijing.aliyuncs.com":
                assert "Authorization" not in headers
                data = b"".join(body)
                assert len(data) == int(headers["Content-Length"]) and content in data
                assert b"fake-only" not in data
                self.response = {}
            else:
                assert (
                    self.host == "dashscope.aliyuncs.com"
                    and headers["Authorization"] == "Bearer fake-only"
                )
                if method == "GET":
                    self.response = {
                        "data": {
                            "upload_dir": "temp/dir",
                            "upload_host": "https://evil.invalid"
                            if failure == "policy"
                            else "https://test.oss-cn-beijing.aliyuncs.com",
                            "oss_access_key_id": "id",
                            "signature": "sig",
                            "policy": "test",
                            "x_oss_object_acl": "private",
                            "x_oss_forbid_overwrite": "true",
                        }
                    }
                else:
                    assert headers["X-DashScope-OssResourceResolve"] == "enable"
                    assert b"oss://temp/dir/" in body and b"fake-only" not in body
                    result = (
                        []
                        if failure == "evidence"
                        else [
                            {
                                "start": 1,
                                "end": 3,
                                "text": "示例画面中出现水文站点分布图",
                            }
                        ]
                    )
                    self.response = {
                        "output": {
                            "choices": [
                                {"message": {"content": [{"text": json.dumps(result)}]}}
                            ]
                        }
                    }

        def getresponse(self):
            return self

        @property
        def status(self):
            return 302 if failure == "redirect" and len(calls) == 2 else 200

        def read(self, n):
            return json.dumps(self.response).encode()[:n]

        def close(self):
            pass

    if failure:
        with pytest.raises(Problem):
            cloud.analyze(Stream(content), len(content), ".mp4")
        assert len(calls) == {"policy": 1, "redirect": 2, "evidence": 3}[failure]
    else:
        assert cloud.analyze(Stream(content), len(content), ".mp4")[0]["start"] == 1
        assert len(calls) == 3
