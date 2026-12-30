"""Build every dataset the app needs, from nothing, in about a minute (fixed seeds, same result every time).

    python scripts/setup_data.py

1. scripts/synthsme/generate.py  -> data/synthsme   (600 synthetic SMEs, hidden ground truth)
2. scripts/synthsme/documents.py -> data/synthsme/documents (sample invoice and statement PDFs)
3. scripts/build_dataset.py      -> data/engine     (the tables the engine reads, incl. our 26-week forecast)
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
DEMO = ["SYN-SME-0040", "SYN-SME-0104", "SYN-SME-0014", "SYN-SME-0036", "SYN-SME-0130"]  # the demo cases on the home page


def run(*args):
    print("+", " ".join(map(str, args)), flush=True)
    subprocess.run([PY, *map(str, args)], check=True, cwd=ROOT)


if __name__ == "__main__":
    syn = ROOT / "data" / "synthsme"
    run("scripts/synthsme/generate.py", syn, "--seed", "2026", "--n", "600")
    try:
        run("scripts/synthsme/documents.py", syn, syn / "documents", "--demo", ",".join(DEMO), "--orders", "SYN-SME-0540", "--other-bank", "SYN-SME-0036")
    except subprocess.CalledProcessError:
        print("sample PDFs skipped (reportlab or a usable font is missing); the app does not need them")
    run("scripts/build_dataset.py", syn, ROOT / "data" / "engine")
