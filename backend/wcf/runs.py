"""UC2, the background calculation: when it ran, under which rules, and who moved.

The rules and parameters are fixed: they change only when the bank changes a version (review.rules_version).
The figures are not: every run recalculates the whole portfolio from the data of that day and the papers confirmed so far.
A run starts each night (scripts/nightly_run.py), when an RM asks for it, after each confirmed or removed paper,
and when a withdrawn consent takes papers out.
No language model takes part."""
import json
import os
import time

from . import audit, radar
from .params import eval_date
from .review import rules_version

KEEP = 30


def _path():
    return audit.RUNTIME / "runs.json"


def _load():
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"runs": [], "last": {}}


def history():
    return _load()["runs"][::-1]


def ensure():
    """A first run to compare the next ones with, when none was recorded yet."""
    if not _load()["last"]:
        run("start")


def run(trigger, sme_id=None):
    """Recalculate, compare with the run before, keep the result. trigger: "nightly" | "rm" | "paper" | "consent" | "start"."""
    t = time.perf_counter()
    rows = radar.scan()["rows"]
    now = {r["sme_id"]: [r["group"], round(r["need"]), r["first_week"]] for r in rows}
    with audit._lock:
        d = _load()
        before = d["last"]
        moved = [{"sme_id": s, "from": before[s][0], "to": v[0], "need": v[1]} for s, v in now.items() if s in before and before[s][0] != v[0]]
        rec = {"ts": audit._now(), "trigger": trigger, "sme_id": sme_id, "by": audit.who() if trigger != "nightly" else "system", "as_of": eval_date().isoformat(),
               "rules": rules_version(), "customers": len(rows), "changed": sum(s in before and before[s] != v for s, v in now.items()),
               "moved": moved[:50], "first": not before, "ms": round(1000 * (time.perf_counter() - t))}
        d = {"runs": (d["runs"] + [rec])[-KEEP:], "last": now}
        audit.RUNTIME.mkdir(parents=True, exist_ok=True)
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, _path())
    return rec
