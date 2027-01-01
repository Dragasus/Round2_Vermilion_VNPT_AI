"""How the frontend talks to the backend.

HttpBackend: production, over HTTP(S) to BACKEND_URL with the shared service token.
LocalBackend: tests and single-process runs, calls the backend Flask app in the same process
(no network, same requests and answers).
"""
import os
from dataclasses import dataclass, field

from werkzeug.datastructures import Headers


@dataclass
class Answer:
    status: int
    headers: Headers
    body: bytes
    content_type: str = field(default="")

    def __post_init__(self):
        if not isinstance(self.headers, Headers):
            self.headers = Headers(self.headers)


class BackendDown(RuntimeError):
    """The backend did not answer: the frontend shows a friendly page instead of a stack trace."""


class HttpBackend:
    def __init__(self, base_url, token=None, timeout=90):
        import requests
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.s = requests.Session()

    def call(self, method, path, *, query=b"", rm=None, json_body=None, form=None, files=None):
        import requests
        h = {"X-RM": rm or ""}
        if self.token:
            h["X-Service-Token"] = self.token
        url = self.base + path + (("?" + query.decode()) if query else "")
        try:
            r = self.s.request(method, url, headers=h, json=json_body, data=form, files=files,
                               timeout=self.timeout, allow_redirects=False)
        except requests.RequestException as e:
            raise BackendDown(type(e).__name__) from e
        return Answer(r.status_code, dict(r.headers), r.content, r.headers.get("content-type", ""))


class LocalBackend:
    def __init__(self, app, token=None):
        self.c = app.test_client()
        self.token = token

    def call(self, method, path, *, query=b"", rm=None, json_body=None, form=None, files=None):
        from werkzeug.datastructures import MultiDict
        h = {"X-RM": rm or ""}
        if self.token:
            h["X-Service-Token"] = self.token
        kw = {}
        if json_body is not None:
            kw["json"] = json_body
        elif form is not None or files:
            data = MultiDict(form or [])
            for name, (fname, content, ctype) in (files or {}).items():
                import io
                data.add(name, (io.BytesIO(content), fname, ctype))
            kw["data"] = data
            kw["content_type"] = "multipart/form-data" if files else "application/x-www-form-urlencoded"
        r = self.c.open(path, method=method, query_string=(query or b"").decode(), headers=h, **kw)
        return Answer(r.status_code, dict(r.headers), r.get_data(), r.headers.get("content-type", ""))


def from_env():
    url = (os.environ.get("BACKEND_URL") or "").strip()
    token = os.environ.get("BACKEND_SERVICE_TOKEN") or None
    if url:
        if "://" not in url:  # a bare host name, e.g. vermilion-api.onrender.com
            url = "https://" + url
        return HttpBackend(url, token)
    # no URL: run the backend inside this process (local demo, tests)
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "backend"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from api.app import app as backend_app
    return LocalBackend(backend_app, token)
