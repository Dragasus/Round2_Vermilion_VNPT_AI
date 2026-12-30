"""The whole system, for tests: the frontend app, with the backend app answering in the same process
(frontend/web/client.py LocalBackend: same requests and answers as over HTTP, no network).

Names are looked up in the frontend first (app, rm_cookie, csrf_token, _signer, _login_fails...), then in the
backend (result_for, _cached, bulk_review...)."""
import api.app as backend
import web.app as frontend

app = frontend.app


def __getattr__(name):
    for m in (frontend, backend):
        if hasattr(m, name):
            return getattr(m, name)
    raise AttributeError(name)
