"""The frontend / backend split: what crosses the line, who may call the backend, and what the frontend may import."""
import ast
import math
from datetime import date, datetime
from pathlib import Path

import pytest
from markupsafe import Markup

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend" / "web"


def test_wire_format_is_the_same_file_on_both_sides():
    assert (ROOT / "backend" / "api" / "wire.py").read_text(encoding="utf-8") == (FRONT / "wire.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["fmt.py", "labels.py"])
def test_display_helpers_are_the_same_on_both_sides(name):
    """The frontend formats figures with the same code the engine uses in its sentences."""
    assert (ROOT / "backend" / "wcf" / name).read_text(encoding="utf-8") == (FRONT / name).read_text(encoding="utf-8")


def test_frontend_never_imports_the_engine():
    for f in FRONT.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for m in mods:
                assert not m.startswith("wcf"), f"{f.name} imports {m}"
                if m.startswith("api"):  # only the in-process fallback for local runs without BACKEND_URL
                    assert f.name == "client.py", f"{f.name} imports {m}"


def test_wire_round_trip_keeps_dates_safe_html_and_drops_nan():
    import numpy as np
    import pandas as pd
    from web import wire
    obj = {"d": date(2026, 12, 21), "t": datetime(2026, 12, 21, 8, 30), "m": Markup("<svg></svg>"), "nan": float("nan"),
           "np": np.float64(1.5), "i": np.int64(3), "s": pd.Series({"a": 1, "b": float("nan")}), "set": {1}, "tup": (1, 2)}
    back = wire.loads(wire.dumps(obj))
    assert back["d"] == date(2026, 12, 21) and back["t"] == datetime(2026, 12, 21, 8, 30)
    assert isinstance(back["m"], Markup) and str(back["m"]) == "<svg></svg>"
    assert back["nan"] is None and back["np"] == 1.5 and back["i"] == 3 and back["s"] == {"a": 1, "b": None}
    assert back["set"] == [1] and back["tup"] == [1, 2]
    assert not any(isinstance(v, float) and math.isnan(v) for v in back.values())


def test_backend_answers_page_models_never_html(agreed):
    import stack
    b = stack.backend.app.test_client()
    r = b.get("/case/SYN-SME-0040", headers={"X-RM": "RM001"})
    assert r.status_code == 200 and r.mimetype == "application/json" and r.headers.get("X-Page-Model") == "1"
    m = r.get_json()
    assert m["template"] == "case.html" and "r" in m["context"] and "_meta" in m["context"]
    assert b.get("/", headers={"X-RM": "RM001"}).mimetype == "application/json"


def test_backend_needs_the_rm_from_the_frontend():
    import stack
    b = stack.backend.app.test_client()
    assert b.get("/api/cases").status_code == 401                        # nobody named
    assert b.get("/api/cases", headers={"X-RM": "not a code"}).status_code == 401
    assert b.get("/api/cases", headers={"X-RM": "RM001"}).status_code == 200
    assert b.get("/healthz").status_code == 200                           # Render's health check needs no RM


def test_service_token_closes_the_backend_to_everyone_but_the_frontend(monkeypatch):
    import stack
    monkeypatch.setattr(stack.backend, "SERVICE_TOKEN", "s3cret-token")
    b = stack.backend.app.test_client()
    assert b.get("/api/cases", headers={"X-RM": "RM001"}).status_code == 401
    assert b.get("/api/cases", headers={"X-RM": "RM001", "X-Service-Token": "wrong"}).status_code == 401
    assert b.get("/api/cases", headers={"X-RM": "RM001", "X-Service-Token": "s3cret-token"}).status_code == 200
    assert b.get("/healthz").status_code == 200


def test_frontend_sends_the_token_it_was_given(monkeypatch, client):
    import stack
    from web.client import LocalBackend
    monkeypatch.setattr(stack.backend, "SERVICE_TOKEN", "s3cret-token")
    monkeypatch.setattr(stack.frontend, "backend", LocalBackend(stack.backend.app, "s3cret-token"))
    assert client.get("/").status_code == 200
    monkeypatch.setattr(stack.frontend, "backend", LocalBackend(stack.backend.app, None))
    assert client.get("/api/cases").status_code == 401


def test_backend_down_shows_a_page_not_a_stack_trace(monkeypatch, client):
    import stack
    from web.client import BackendDown

    class Down:
        def call(self, *a, **k):
            raise BackendDown("ConnectionError")
    monkeypatch.setattr(stack.frontend, "backend", Down())
    r = client.get("/case/SYN-SME-0040")
    assert r.status_code == 503 and "not answering" in r.get_data(as_text=True)
    assert client.get("/api/cases").status_code == 503


@pytest.mark.parametrize("loc,want", [("/case/X#top", "/case/X#top"), ("http://backend.internal/case/X?a=1", "/case/X?a=1"),
                                      ("//evil.com/x", "/x"), ("https://evil.com", "/")])
def test_redirects_from_the_backend_stay_on_this_site(loc, want):
    import stack
    with stack.app.test_request_context("/"):
        assert stack.frontend._path_only(loc) == want


def test_frontend_sets_the_security_headers(client):
    r = client.get("/")
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"] and r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"


def test_a_new_browser_while_the_backend_is_down_gets_a_page(monkeypatch):
    import stack
    from web.client import BackendDown

    class Down:
        def call(self, *a, **k):
            raise BackendDown("ConnectionError")
    monkeypatch.setattr(stack.frontend, "backend", Down())
    r = stack.app.test_client().get("/")  # no cookie: the frontend must ask the backend for an RM code
    assert r.status_code == 503 and "not answering" in r.get_data(as_text=True)


def test_lowercase_proxy_headers_still_render_page_models(client, monkeypatch):
    import stack
    from web.client import Answer

    real = stack.frontend.get_backend()

    class LowercaseProxy:
        def call(self, *a, **k):
            ans = real.call(*a, **k)
            return Answer(ans.status, {k.lower(): v for k, v in ans.headers.items()}, ans.body, ans.content_type)

    monkeypatch.setattr(stack.frontend, "backend", LowercaseProxy())
    r = client.get("/")
    assert r.status_code == 200 and r.mimetype == "text/html"
    assert "Customer portfolio" in r.get_data(as_text=True)
