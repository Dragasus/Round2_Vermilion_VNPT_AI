"""UC2 from a scheduler: recalculate the whole portfolio once and keep the result (wcf/runs.py).

    python scripts/nightly_run.py

At a bank this follows the nightly load from core banking. In the sandbox the data date is fixed, so a second run changes
nobody unless a paper was confirmed or a rule was changed in between."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from wcf import runs  # noqa: E402

if __name__ == "__main__":
    r = runs.run("nightly")
    print(f"{r['ts']}  {r['customers']} customers, data {r['as_of']}, rules {r['rules']}, {r['changed']} changed, {len(r['moved'])} moved group, {r['ms']} ms")
