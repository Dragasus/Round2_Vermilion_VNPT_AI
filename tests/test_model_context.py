"""What is sent to the model per task (wcf/agent/context.py for_model): small enough for SmartBot, and nothing the answer needs is lost."""
import json

import pytest

from wcf.agent.agent import _answer_in, _user_prompt
from wcf.agent.context import build_context, for_model
from wcf.agent.prompts import TASKS
from wcf.pipeline import run_case

CASES = ("SYN-SME-0040", "SYN-SME-0014", "SYN-SME-0104")


@pytest.mark.parametrize("sme", CASES)
def test_the_prompt_fits_and_keeps_the_decision(sme):
    ctx = build_context(run_case(sme))
    before = json.dumps(ctx, ensure_ascii=False)
    for task in (t for t in TASKS if t != "portfolio_qa"):
        got = for_model(ctx, task)
        assert len(_user_prompt(task, ctx)) < 17000, task
        assert got["quyet_dinh"] == ctx["quyet_dinh"] and got["moc_thoi_gian"]
        assert got["so_lieu"]["need"]["hien_thi"] == ctx["so_lieu"]["need"]["hien_thi"]
        assert "value" not in got["so_lieu"]["need"]
    assert json.dumps(ctx, ensure_ascii=False) == before  # the guard checks against the whole context


def test_the_question_keeps_every_figure():
    ctx = build_context(run_case("SYN-SME-0040"))
    assert set(for_model(ctx, "qa")["so_lieu"]) == set(ctx["so_lieu"])


def test_language_of_the_answer():
    assert "Vietnamese" in _answer_in("Lãi suất bao nhiêu?") and _answer_in("What is the rate?") == ""
