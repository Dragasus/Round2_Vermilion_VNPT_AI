"""Agent orchestration: context -> model -> guardrails -> (retry) -> template fallback.
Every call is written to the masked audit log with the prompt hash and guard result.

source: model             - the model's answer passed every check
        template          - offline mode, no model configured
        template_fallback - the model's answer failed the checks twice
        template_error    - the model API could not be used (key, network, refusal, cut-off answer)
        blocked           - even the template failed a check: the text is withheld, not shown
"""
import hashlib
import json
import re
import time

from . import guard, narrator, portfolio, ratelimit
from .. import pii
from .context import build_context, for_model
from .llm import LLMError, complete, settings
from .prompts import CONSTRAINT_PROMPT, DISCLAIMER, FEW_SHOT, FEW_SHOT_INJECTION, NOTE_PROMPT, SYSTEM_PROMPT, TASKS, wrap
from .. import prefs as PR
from ..audit import ACTOR, log
from ..evidence import note as NOTE
from ..params import eval_date

SECOND_TRY_WITHIN = 25.0  # seconds
WITH_DISCLAIMER = ("customer_message", "rm_brief", "credit_memo", "owner_explain")


def _user_prompt(task, ctx, question=None):
    """Instruction outside any tag; engine data in <context_json>; the RM's words in <rm_question> (added after masking in _generate)."""
    body = f"TASK: {task}\nINSTRUCTIONS:\n{TASKS[task]['instruction']}\n\n{wrap('context_json', json.dumps(for_model(ctx, task), ensure_ascii=False))}"
    if question:
        body += "\n\n" + wrap("rm_question", question)
    return body


def _answer_in(question):
    """Said again after the question: with the rule only in the system prompt, SmartBot answered two of three Vietnamese questions in English."""
    return "\n\nAnswer in Vietnamese." if re.search(r"[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]", question.lower()) else ""


def _issues(task, text, ctx, case):
    g = guard.check(text, ctx, case)
    if task == "owner_explain":
        r = guard.readability(text)
        g["readability"] = r
        if not r["ok"]:
            why = [f"{r['sentences']} sentences (max 5)"] if r["sentences"] > 5 else []
            why += [f"longest sentence {r['longest']} words"] if r["longest"] > 30 else []
            why += ["jargon left: " + ", ".join(r["jargon"])] if r["jargon"] else []
            g["ok"], g["issues"] = False, g["issues"] + ["The owner version is not easy enough to read: " + "; ".join(why)]
    return g


def _generate(task, ctx, case, question, fallback, sme_id=None):
    """Mask -> model -> guard -> one retry -> offline template -> blocked -> map back for the RM.

    The model sees tokens only ([KH_01], DN-SYN-SME-0370...): names, tax codes, accounts and anything a person typed
    that looks like a phone, e-mail or ID (wcf/pii.py). The guard checks the masked answer; the RM reads it with the
    real names put back. Logs keep the masked text."""
    cfg = settings()
    mk = pii.Masker(sme_id)
    q_masked = mk.mask(question) if question else None
    user = mk.mask(_user_prompt(task, ctx), patterns=False) + ("\n\n" + wrap("rm_question", q_masked) + _answer_in(q_masked) if q_masked else "")
    messages = [{"role": "user", "content": FEW_SHOT["user"]}, {"role": "assistant", "content": FEW_SHOT["assistant"]},
                {"role": "user", "content": FEW_SHOT_INJECTION["user"]}, {"role": "assistant", "content": FEW_SHOT_INJECTION["assistant"]},
                {"role": "user", "content": user}]
    phash = hashlib.sha256((SYSTEM_PROMPT + user).encode()).hexdigest()[:12]
    attempts, text, g, source, error, limited = [], None, None, "model", None, None
    if cfg["provider"] != "offline":
        limited = ratelimit.take(ACTOR.get())  # one reservation per question; the guard's retry is not counted again
    if cfg["provider"] != "offline" and not limited:
        start = time.monotonic()
        for i in range(2):
            if i and time.monotonic() - start > SECOND_TRY_WITHIN:
                break  # the page stops waiting at 90 s: use the template instead of a second slow answer
            try:
                answer = complete(SYSTEM_PROMPT, messages, cfg)
            except LLMError as e:
                error = str(e)
                attempts.append({"attempt": i + 1, "error": error})
                break
            g = _issues(task, answer, ctx, case)
            attempts.append({"attempt": i + 1, "guard": g})
            if g["ok"]:
                text = mk.unmask(answer)
                break
            messages = messages + [{"role": "assistant", "content": answer},
                                   {"role": "user", "content": "Your answer broke the rules: " + "; ".join(g["issues"])
                                    + ". Rewrite it following the rules, using only figures from <context_json> and without implying approval."}]
    if text is None:
        source = ("template" if cfg["provider"] == "offline" else "template_rate_limited" if limited
                  else "template_error" if error else "template_fallback")
        text = fallback()
        g = _issues(task, mk.mask(text, patterns=False), ctx, case)
        if not g["ok"]:  # never show a text that failed the checks
            source, text = "blocked", "The automatic draft did not pass the checks, so it is not shown. Please write it from the figures on the case page."
    if source != "blocked" and task in WITH_DISCLAIMER and DISCLAIMER not in text:
        text = text.rstrip() + "\n\n" + DISCLAIMER
    mk.save()
    sent = cfg["provider"] != "offline" and not limited
    return {"task": task, "title": TASKS[task]["title"], "text": text, "source": source, "provider": cfg["provider"],
            "model": cfg["model"], "temperature": cfg["temperature"], "guard": g, "attempts": attempts, "error": error, "prompt_hash": phash,
            "rate_limit": limited and {**limited, "message": ratelimit.message(limited)},
            "privacy": {"sent_to_model": sent, "masked": sorted(mk.found), "question_as_sent": q_masked if sent else None},
            "_masked_text": mk.mask(text, patterns=False), "_masked_question": q_masked}


def _log(out, sme_id, question, case=None):
    log("agent_call", sme_id, {"task": out["task"], "source": out["source"], "model": out["model"], "prompt_hash": out["prompt_hash"],
                               "guard_ok": out["guard"]["ok"], "issues": out["guard"]["issues"], "attempts": len(out["attempts"]),
                               "error": out["error"], "question": out.pop("_masked_question"), "output": out.pop("_masked_text"),
                               "masked": out["privacy"]["masked"], "rate_limited": (out.get("rate_limit") or {}).get("scope")})


def run_task(task, result, case=None, question=None):
    if task not in TASKS or task == "portfolio_qa":
        raise ValueError(f"unknown task {task}")
    ctx = build_context(result)
    out = _generate(task, ctx, case, question,
                    lambda: narrator.qa(ctx, question) if task == "qa" else narrator.TEMPLATES[task](ctx), result["sme_id"])
    _log(out, result["sme_id"], question, case)
    return out


def run_portfolio(question, result_for=None, rm=None):
    """Answer a question about the whole portfolio, from the radar figures shown on the page (wcf/agent/portfolio.py)."""
    question = (question or "").strip()[:500]
    if not question:
        raise ValueError("Question is missing")
    ctx = portfolio.portfolio_context(question, result_for, rm)
    out = _generate("portfolio_qa", ctx, None, question, lambda: portfolio.answer(ctx, question))
    out["cases"] = [{"code": c, "alias": f"DN-{c}"} for c in portfolio.asked_codes(question)]
    _log(out, "PORTFOLIO", question)
    return out


def read_constraints(text, sme_id, case=None):
    """Turn the customer's words into the fixed list of constraints in wcf/prefs.py.

    The model only chooses among those keys; prefs.clean() drops anything else, and the engine
    then recomputes everything. The offline parser always runs, so a model error loses nothing."""
    cfg = settings()
    found, source, error = PR.parse_text(text), "rules", None
    limited = ratelimit.take(ACTOR.get()) if cfg["provider"] != "offline" and (text or "").strip() else None
    if limited:
        source, error = "rules_rate_limited", ratelimit.message(limited)
    if cfg["provider"] != "offline" and (text or "").strip() and not limited:
        try:
            answer = complete(CONSTRAINT_PROMPT, [{"role": "user", "content": wrap("customer_text", pii.Masker(sme_id).mask(text))}], cfg)
            m = re.search(r"\{.*\}", answer, re.S)
            model = PR.clean(json.loads(m.group(0))) if m else {}
            if model:
                found, source = {**found, **model}, "model"
        except (LLMError, ValueError) as e:
            error = str(e)
    log("constraints_read", sme_id, {"text": pii.protect(sme_id, text), "constraints": found, "source": source, "error": error})
    return {"constraints": found, "text": PR.describe(found), "source": source, "error": error}


def read_note(text, sme_id):
    """An RM's note -> {"dates": payment-date changes, "constraints": loan wishes}. One model call for both.

    The rules always run. The model's dates replace them only when they pass NOTE.check (the days or the date must be in the
    note); its wishes go through prefs.clean. Everything stays a proposal until the RM confirms it."""
    cfg = settings()
    dates, wishes, source, error = NOTE.parse(text), PR.parse_text(text), "rules", None
    limited = ratelimit.take(ACTOR.get()) if cfg["provider"] != "offline" and (text or "").strip() else None
    if limited:
        source, error = "rules_rate_limited", ratelimit.message(limited)
    elif cfg["provider"] != "offline" and (text or "").strip():
        masked = pii.Masker(sme_id).mask(text)
        try:
            answer = complete(NOTE_PROMPT.replace("{today}", eval_date().isoformat()), [{"role": "user", "content": wrap("rm_note", masked)}], cfg)
            m = re.search(r"\{.*\}", answer, re.S)
            got = json.loads(m.group(0)) if m else {}
            found = NOTE.check(got.get("dates"), masked) if isinstance(got, dict) else []
            more = PR.clean(got.get("wishes")) if isinstance(got, dict) else {}
            if found or more:
                dates, wishes, source = found or dates, {**wishes, **more}, "model"
        except (LLMError, ValueError) as e:
            error = str(e)
    log("note_read", sme_id, {"text": pii.protect(sme_id, text), "dates": len(dates), "constraints": wishes, "source": source, "error": error})
    return {"dates": dates, "constraints": wishes, "source": source, "error": error}
