"""A supplier agrees to wait for one bill while another falls due earlier in the same week (the demo case, 15 more days)."""
from wcf import insight
from wcf.pipeline import run_case

SME = "SYN-SME-0540"
PAPERS = [{"id": "DOC-1", "kind": "payable", "amount": 1307928600, "date": "2027-01-09", "extra": True, "stock": True, "party": "A", "source": "x"},
          {"id": "DOC-2", "kind": "payable", "amount": 1173305520, "date": "2027-01-20", "extra": True, "stock": True, "party": "B", "source": "x"}]
WAIT = {"id": "N", "kind": "move", "side": "supplier", "item": "DOC-1", "date": "2027-01-24", "source": "note"}


def test_the_deadline_follows_the_first_bill_the_account_cannot_pay():
    r = run_case(SME, {"facts": PAPERS + [WAIT]})
    assert str(r["timing"]["needed_by"]) == "2027-01-20"  # the bill nobody moved, not the 24/01 one
    p = r["recommendation"]["plan"]
    assert str(p["on_time_by"]) < "2027-01-20" and p["on_time"]


def test_without_a_move_nothing_changes():
    assert str(run_case(SME, {"facts": PAPERS})["timing"]["needed_by"]) == "2027-01-09"


def test_the_assistant_uses_the_new_date():
    text = insight.nature(run_case(SME, {"facts": PAPERS + [WAIT]}))["insight"]
    assert "09/01" not in text
