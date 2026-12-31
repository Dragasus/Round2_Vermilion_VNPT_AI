import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "backend", ROOT / "frontend", Path(__file__).resolve().parent):
    sys.path.insert(0, str(_p))
# set before wcf is imported: tests never touch runtime/ and never call a language model
os.environ["WCF_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="wcf-test-")
os.environ["WCF_LLM_PROVIDER"] = "offline"
os.environ.pop("WCF_ACCESS_CODE", None)
os.environ.pop("BACKEND_URL", None)  # the frontend runs the backend in the same process (tests/stack.py)
os.environ.pop("BACKEND_SERVICE_TOKEN", None)
os.environ["VNPT_MODE"] = "live"  # not removed: wcf loads backend/.env on import and would put its own value back
for _s in ("VNPT", "EKYC", "SMARTREADER", "SMARTVOICE", "SMARTBOT"):  # empty, not removed (same reason): no test can use, or print, a real key
    for _k in ("TOKEN_ID", "TOKEN_KEY", "ACCESS_TOKEN", "USERNAME", "PASSWORD"):
        os.environ[f"{_s}_{_k}"] = ""
os.environ["SMARTBOT_BOT_ID"] = ""


def pytest_configure(config):
    """Every test client behaves like a browser on the app's own pages: it sends the form token with each form."""
    import stack as server
    from webutil import RMClient
    server.app.test_client_class = RMClient


from webutil import sign_in  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Frontend test client (backend in the same process) with its own empty consent, review and audit files."""
    import stack as server
    from wcf import audit
    monkeypatch.setattr(audit, "RUNTIME", tmp_path)
    c = server.app.test_client()
    sign_in(c, "RM001")  # this browser is RM001 (demo sign-in, signed cookie)
    return c


@pytest.fixture
def agreed(client):
    """Client whose customers have already agreed to the analysis."""
    for sme in ("SYN-SME-0040", "SYN-SME-0104", "SYN-SME-0014", "SYN-SME-0036", "SYN-SME-0130"):
        client.post(f"/api/cases/{sme}/consent", json={"cic": True, "data_sharing": True})
    return client


@pytest.fixture
def market():
    """run_case under advice_scope "market": each customer's own scope from the data, with every lender's products.
    The product default is Bank A only (config/parameters.json), so the neutral comparison is tested through this."""
    import stack as server
    from wcf.data import repo
    from wcf.pipeline import run_case
    r = repo()
    kept = r.cases["pham_vi_tu_van"].copy()
    r.cases["pham_vi_tu_van"] = r.t["working_capital_cases"].set_index("sme_id")["pham_vi_tu_van"]
    server._cached.cache_clear()
    yield run_case
    r.cases["pham_vi_tu_van"] = kept
    server._cached.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    """Each test starts with empty model-call counters (wcf/agent/ratelimit.py keeps them in memory)."""
    from wcf.agent import ratelimit
    ratelimit.reset()
    yield
    ratelimit.reset()
