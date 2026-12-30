"""JSON for page models sent from the backend to the frontend.

Plain JSON loses three things the templates rely on, so they travel tagged:
  date / datetime -> {"$d": "2026-12-21"} / {"$dt": "2026-12-21T08:00:00"}
  safe HTML       -> {"$m": "<svg ...>"}   (markupsafe.Markup: already escaped by the backend)
Pandas and NumPy values become plain numbers, strings, lists and dicts; NaN becomes null.
The same file lives in backend/api/wire.py and frontend/web/wire.py (tests/test_split.py keeps them identical).
"""
import json
import math
from datetime import date, datetime

from markupsafe import Markup

PAGE_MODEL_HEADER = "X-Page-Model"


def _plain(o):
    """Anything json cannot write by itself."""
    if isinstance(o, Markup):
        return {"$m": str(o)}
    if isinstance(o, datetime):
        return {"$dt": o.isoformat()}
    if isinstance(o, date):
        return {"$d": o.isoformat()}
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    t = type(o).__module__
    if t.startswith("numpy"):
        if hasattr(o, "tolist"):
            return o.tolist()
        return o.item()
    if t.startswith("pandas"):
        if hasattr(o, "to_dict"):
            return {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in o.to_dict().items()}
        if str(o) in ("NaT", "<NA>", "nan"):
            return None
        if hasattr(o, "isoformat"):
            return {"$dt": o.isoformat()}
    if hasattr(o, "__dict__"):
        return {k: v for k, v in vars(o).items() if not k.startswith("_")}
    raise TypeError(f"Cannot send {type(o).__name__} to the frontend")


def _clean(o):
    """NaN and infinity are not JSON; Markup must be tagged before json sees it as a str."""
    if isinstance(o, Markup):
        return {"$m": str(o)}
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else o
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set, frozenset)):
        return [_clean(v) for v in o]
    return o


class _Encoder(json.JSONEncoder):
    def default(self, o):
        return _clean(_plain(o))


def dumps(obj) -> str:
    return json.dumps(_clean(obj), cls=_Encoder, ensure_ascii=False, allow_nan=False)


def _hook(d):
    if len(d) == 1:
        if "$d" in d:
            return date.fromisoformat(d["$d"])
        if "$dt" in d:
            return datetime.fromisoformat(d["$dt"])
        if "$m" in d:
            return Markup(d["$m"])
    return d


def loads(text):
    return json.loads(text, object_hook=_hook)
