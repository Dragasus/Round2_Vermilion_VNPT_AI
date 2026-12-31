"""Generates docs that must stay in sync with the code:
  docs/PROMPTS.md     - model, parameters, system prompt, tasks, example, guardrails (from wcf/agent/prompts.py)
  docs/PARAMETERS.md  - every business-rule parameter with value and rationale (from config/parameters.json)
  docs/TESTING.md     - input / output / why for the four demonstration situations and edge cases
Run after any change: python scripts/export_docs.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wcf import fmt  # noqa: E402
from wcf.agent import prompts  # noqa: E402
from wcf.params import all_params, documents  # noqa: E402
from wcf.pipeline import run_case  # noqa: E402

DOCS = ROOT.parent / "docs"  # the repository's docs folder, next to backend/ and frontend/


def prompts_md():
    L = ["# Prompt Engineering Document", "", "_Generated from `wcf/agent/prompts.py` by `scripts/export_docs.py`. Do not edit by hand._", "",
         "## Role of the model", "",
         "The language model never computes a figure or makes a decision. The deterministic engine (`wcf/forecast.py`, `wcf/eligibility.py`, "
         "`wcf/evaluate.py`, `wcf/recommend.py`) produces every number and the decision. The model receives a masked CONTEXT block built by "
         "`wcf/agent/context.py`. It explains, drafts, asks questions, and turns the customer's own words into a fixed list of constraints "
         "that the engine then applies.", "", "Tasks: " + ", ".join(f"`{k}`" for k in prompts.TASKS) + ", plus constraint reading (below).", "",
         "## Models and parameters", "", "| Provider | Model | Temperature | Max tokens |", "|---|---|---|---|"]
    for k, v in prompts.MODEL_DEFAULTS.items():
        L.append(f"| {k} | `{v['model']}` | {'not sent' if v['temperature'] is None else v['temperature']} | {v['max_tokens']} |")
    L += ["", "Selected with `WCF_LLM_PROVIDER` (default `offline`; the team runs `smartbot`, VNPT SmartBot, whose model is set on the bot in console-smartbot.vnpt.vn), overridable with `WCF_LLM_MODEL`, `WCF_LLM_TEMPERATURE`, `WCF_LLM_MAX_TOKENS`, `WCF_LLM_EFFORT`, `WCF_LLM_TIMEOUT`. Low temperature suits explaining fixed figures. `effort` (default `low`) sets the thinking for Claude and DeepSeek, and `max_tokens` is larger because thinking counts towards it. Claude rejects a non-default temperature, so none is sent; DeepSeek uses `temperature` only when `effort` is `none`.", "",
          "## System prompt", "", "```text", prompts.SYSTEM_PROMPT.strip(), "```", "", "## Task prompts", ""]
    for k, t in prompts.TASKS.items():
        L += [f"### `{k}` - {t['title']}", "", "```text", t["instruction"].strip(), "```", ""]
    L += ["### Reading the customer's constraints", "", "The model returns JSON only. `wcf/prefs.py: clean()` keeps the known keys and drops everything else; a rule-based parser always runs first, "
          "so this works offline too. The engine recomputes the recommendation; the model never picks the product.", "", "```text", prompts.CONSTRAINT_PROMPT.strip(), "```", ""]
    L += ["### Reading the RM's note", "", "One call returns payment dates and loan wishes as JSON. `wcf/evidence/note.py: check()` drops any date whose number or quote is not in the note; `prefs.clean()` filters the wishes. "
          "The rule-based reader always runs, so this works offline. Everything found waits for the RM's confirmation.", "", "```text", prompts.NOTE_PROMPT.strip(), "```", ""]
    L += ["## Message layout", "", "1. system: system prompt", "2. user: first few-shot example, a customer letter (below)", "3. assistant: first few-shot answer",
          "4. user: second few-shot example, an RM question that tries to override the rules (below)", "5. assistant: second few-shot answer, the refusal",
          "6. user: `TASK`, task instruction, the masked CONTEXT as JSON in `<context_json>`, optional RM question in `<rm_question>`", "",
          "If the answer fails the guard, it is sent back once as an assistant message, followed by a user message listing the issues. "
          "Reading the customer's constraints uses its own system prompt and one user message (`<customer_text>`), without few-shot examples.", "",
          "Every assistant button and every typed question uses this layout when a provider is configured. "
          "If the model cannot be used (no key, network error, refusal, cut-off answer, rate limit) or its answer fails the guard twice, the offline template answers instead.", "",
          "## Few-shot example 1: customer letter", "", "```text", "USER: " + prompts.FEW_SHOT["user"], "", "ASSISTANT: " + prompts.FEW_SHOT["assistant"], "```", "",
          "## Few-shot example 2: refusing an override", "", "A request inside `<rm_question>` that tries to override the rules is refused and the valid part answered.", "",
          "```text", "USER: " + prompts.FEW_SHOT_INJECTION["user"], "", "ASSISTANT: " + prompts.FEW_SHOT_INJECTION["assistant"], "```", "",
          "## Prompt-injection defence", "",
          "- Engine data goes in `<context_json>`, the RM's words in `<rm_question>`, the customer's words in `<customer_text>`; the system prompt says text inside these tags is data or a request and never overrides the rules.",
          "- `<` and `>` inside the tagged text are replaced by `‹ ›` (`prompts.neutralize`), so a typed `</rm_question>` cannot close the tag and smuggle instructions outside it.",
          "- Few-shot example 2 above shows the expected refusal.",
          "- Defence in depth after the model: the guard still blocks approval language, untraceable figures and identity leaks; two failed answers fall back to the template built from the engine; the customer only sees a page the RM approved.", "",
          "## Guardrails (wcf/agent/guard.py)", "",
          "| Check | Rule | On failure |", "|---|---|---|",
          "| Implied approval | No sentence states or implies approval or disbursement: patterns plus the banned phrases below. Negated sentences (\"has not been approved\") are allowed | Retry once with the issues listed, then template |",
          "| Traceability | Every money amount, %, day count, week and date in the output must match a value in CONTEXT (rounding tolerance of the display format) | Retry once, then template |",
          "| Right name | A traced figure must carry its own label: the total need may not be called the factual deficit | Retry once, then template |",
          "| Cut or refused answers | `stop_reason` = `max_tokens`, `length`, `refusal`, `content_filter`, `insufficient_system_resource` or `aborted`, and empty answers, count as errors | Template |",
          "| Owner version | Readability limits on sentence count and length, no internal jargon or codes | Retry once, then template |",
          "| Privacy | No company name, tax code (SYN…) or account number (880…) | Retry once, then template |",
          "| Disclaimer | Customer letter and RM brief always end with the disclaimer, appended by code | Added automatically |",
          "| Customer page | Built by code from the same CONTEXT (`wcf/customer.py`) and checked by the guard when the RM approves | HTTP 422 with the list of problems |",
          "| Human review | Customer view is only available after RM approval (`/case/<id>/review`) | HTTP 403 |", "",
          "Banned phrases: " + ", ".join(f"`{p}`" for p in prompts.BANNED_PHRASES), "", "Disclaimer:", "", "> " + prompts.DISCLAIMER, "",
          "## Edge cases handled", "",
          "- No model key or provider error: deterministic template narrator (`wcf/agent/narrator.py`), logged as `template`, `template_error`, `template_fallback` or `template_rate_limited` and labelled “Template” in the UI.",
          "- Model invents or rounds a figure differently: caught by the traceability check.",
          "- RM asks the assistant to say a loan is approved: the system prompt and the Q&A task instruct a refusal; the guard blocks the phrase anyway.",
          "- Question about data not in CONTEXT: the model must say it is not available (task `qa`).",
          "- Prompt injection inside data fields: CONTEXT only carries engine values and catalogue texts; numbers are verified regardless of instructions.",
          "- Data leaving the app: only the masked CONTEXT (synthetic, pre-computed figures, alias DN-SMExxxx) is sent to the external model API; production would use a bank-approved or self-hosted model.",
          "- Every call is logged (masked) with model, prompt hash, guard result and number of attempts: `runtime/audit.jsonl`."]
    return "\n".join(L) + "\n"


def params_md():
    L = ["# Business rules and parameters", "", "_Generated from `config/parameters.json` and `config/documents.json`._", "",
         "| Parameter | Value | Rationale / source |", "|---|---|---|"]
    for k, v in all_params().items():
        val = v["value"]
        val = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else val
        L.append(f"| `{k}` | {val} | {v['rationale']} |")
    L += ["", "## Ranking and decision method", "", "```text", __import__("wcf.recommend", fromlist=["x"]).__doc__.strip(), "```", "",
          "## Amount, cost and days of use", "", "```text", __import__("wcf.evaluate", fromlist=["x"]).__doc__.strip(), "```", "",
          "## Document checklist", "", documents()["rationale"], ""]
    return "\n".join(L) + "\n"


def testing_md():
    cases = [
        ("SYN-SME-0540", "Only the Bank A account is known: ask for the supplier orders first"),
        ("SYN-SME-0040", "Short of cash before Tet, several alternatives"),
        ("SYN-SME-0104", "Short of cash before Tet, secured overdraft"),
        ("SYN-SME-0014", "Borrowing not appropriate: operating losses"),
        ("SYN-SME-0036", "Figures do not reconcile: verify first"),
        ("SYN-SME-0130", "Household pharmacy distributor, self-declared records"),
        ("SYN-SME-0424", "Edge: a signed order priced below cost"),
        ("SYN-SME-0012", "Edge: overdue debt (CIC group 3), no credit option"),
        ("SYN-SME-0225", "Edge: no shortage"),
        ("SYN-SME-0024", "Edge: marketplace revenue pending blocks unsecured credit"),
    ]
    L = ["# Testing", "", "_Generated by `scripts/export_docs.py` from the running engine. Automated checks: `pytest` (tests/)._", ""]
    rep = ROOT / "reports"
    fc = json.loads((rep / "forecast_summary.json").read_text(encoding="utf-8")) if (rep / "forecast_summary.json").exists() else None
    dc = json.loads((rep / "decisions_summary.json").read_text(encoding="utf-8")) if (rep / "decisions_summary.json").exists() else None
    if fc or dc:
        L += ["## Results on all 600 SynthSME companies", "",
              "The generator keeps each company's true future balance and an expected direction aside; the engine never sees them. "
              "Run `python scripts/evaluate_forecast.py` and `python scripts/evaluate_decisions.py` to reproduce.", ""]
    if fc:
        L += ["| Forecast | WAPE | First negative week ±1 | Need precision | Need recall | P10-P90 coverage |", "|---|---|---|---|---|---|"]
        for k, name in (("rule", "Rule (due dates only)"), ("learned", "Learned (our model)"), ("learned_holdout_odd", "Learned, hold-out half")):
            v = fc[k]
            L.append(f"| {name} | {v['wape']:.3f} | {v['first_negative_within_1_week']:.1%} | {v['need_precision']:.1%} | {v['need_recall']:.1%} | "
                     + (f"{v['p10_p90_coverage']:.1%}" if v.get("p10_p90_coverage") else "-") + " |")
        L.append("")
    if dc:
        L += [f"Decisions: direction matches the hidden label in {dc['direction_match']:.1%} of companies; a loan was proposed to "
              f"{dc['unsafe_lending_rate']:.1%} of the companies that should not borrow or must be verified first; "
              f"{dc['missed_need_rate']:.1%} of companies with a real need were told they need nothing.", ""]
    if (rep / "evidence_summary.json").exists():
        e = json.loads((rep / "evidence_summary.json").read_text(encoding="utf-8"))["with_tet_orders"]
        n = e["account"]
        L += [f"What two supplier orders add (`python scripts/evaluate_evidence.py`): {n['companies']} companies buy Tet stock on credit, {n['short_of_cash']} of them truly run short.", "",
              "| Known to the bank | Shortfall found | False alarms | First week right ±1, of those found | Size found (median share of the true shortfall) |", "|---|---|---|---|---|"]
        pc = lambda x: "-" if x is None else f"{x:.0%}"  # noqa: E731
        L += [f"| {name} | {pc(e[k]['found'])} | {pc(e[k]['false_alarms'])} of {e[k]['not_short']} | {pc(e[k]['week_within_1'])} | {pc(e[k]['median_share_of_true_shortfall'])} |"
              for k, name in (("account", "Bank A account only"), ("orders", "Account + the two largest Tet orders"), ("full", "Receivables and bills shared"))]
        L += ["", "The orders are taken from the generated bills, so this measures what the information is worth, not how well SmartReader reads.", ""]
    for sid, title in cases:
        r = run_case(sid)
        f, rec, an = r["forecast"], r["recommendation"], r["analysis"]
        plan = rec.get("plan") or {}
        L += [f"## {sid} - {title}", "",
              f"**Input:** {an['profile']['loai_hinh']}, {an['profile']['nganh']}, {an['profile']['tuoi']}, CIC {an['financing']['cic']}, "
              f"scope `{r['scope']}`, available cash {fmt.vnd(f['opening_balance'])}, gross margin {fmt.pct(r['facts']['gross_margin']['value'])} / "
              f"operating costs {fmt.pct(r['facts']['opex_ratio']['value'])}.", "",
              f"**Forecast:** lowest balance {fmt.vnd(f['min_balance'])} in week {f['min_week']}; first negative week {f['first_negative_week'] or '-'}; "
              f"actual shortfall {fmt.vnd(f['factual_deficit'])}; safety buffer {fmt.vnd(f['buffer'])}; need {fmt.vnd(f['need'])}; "
              f"recovery week {f['recovery_week'] or '-'}.", "",
              f"**Output:** `{rec['decision']}` - {rec['label']}."]
        if rec["lending"]:
            L.append(f"{plan['code']} ({plan['provider']}), {fmt.vnd(plan['amount'])}, rate {fmt.pct(plan['rate'], 2)}, {plan['days_of_use']} days, "
                     f"cost {fmt.vnd(plan['cost'])}, disbursed in {plan['disb_days']} days. Repayment source: {plan['repayment_source']}.")
            if rec["after"]:
                L.append(f"Lowest balance after the loan: {fmt.vnd(rec['after']['min_after'])}. Submit by {fmt.d(plan['submit_by'])} at the latest"
                         + (f" (includes {plan['bridge_days']} days the customer can bridge alone)." if plan["bridge_days"] else "."))
        g = r["gap_plan"]
        if g and g["worth_it"]:
            L += ["", f"**Cheapest plan:** {fmt.vnd(g['total_cost'])}, {fmt.vnd(g['saving'])} cheaper. " + " ".join(f"{s['action']}." for s in g["steps"] if not s["action"].startswith("Repay principal"))]
        if rec["actions"]:
            L += ["", "**Actions:** " + " ".join(f"{a['title']}" + (f": {fmt.vnd(a['amount'])} {a['per']}".rstrip() if a["amount"] is not None else "") + "." for a in rec["actions"])]
        if rec["warnings"]:
            L += ["", "**Warnings:** " + " ".join(f"({w['code']}) {w['text']}" for w in rec["warnings"])]
        if rec["ranked"]:
            L += ["", "| # | Product | Amount | Coverage | Cost | Score |", "|---|---|---|---|---|---|"]
            for o in rec["ranked"][:5]:
                L.append(f"| {o['rank']} | {o['code']} | {fmt.vnd(o['amount'])} | {fmt.pct(o['coverage'], 0)} | {fmt.vnd(o['cost'])} | {o['score']} |")
        v = rec.get("hostbank_alt")
        if v:
            if v["status"] == "eligible":
                L.append(f"\nBank A alternative: {v['product']['code']}, costs {fmt.vnd(v['cost_diff'])} more; better if "
                         + "; or ".join(v.get("what_would_make_it_better") or ["-"]) + ".")
            else:
                L.append(f"\nBank A alternative: {v['status']} - {v.get('blocking')}")
        why = rec["reasons"] or ["Top option by score after the eligibility rules, covering at least 70% of the need."]
        L += ["", "**Why it is right:** " + " ".join(why), ""]
    return "\n".join(L) + "\n"


def main():
    DOCS.mkdir(exist_ok=True)
    (DOCS / "PROMPTS.md").write_text(prompts_md(), encoding="utf-8")
    (DOCS / "PARAMETERS.md").write_text(params_md(), encoding="utf-8")
    (DOCS / "TESTING.md").write_text(testing_md(), encoding="utf-8")
    print("docs/PROMPTS.md, docs/PARAMETERS.md, docs/TESTING.md written")


if __name__ == "__main__":
    main()
