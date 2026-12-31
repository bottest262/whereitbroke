"""Where did a bad run part from the good runs of the same task?

Two runs of the same task never read the same, so wording and extra look-ups are ignored. What is
compared is what each run did: calls that change something, and the facts it handed back.
"""
import json, re
from collections import Counter
from . import db
from .detect import FINAL, Run

LOOK = re.compile(r"^(get|find|list|search|look|lookup|read|fetch|query|calc|calculate|think|check|view|show|describe|count|open|visit|browse|inspect|load|page|web|wiki|python|execute|run|print|transcribe|convert)(_|$)", re.I)
FAILED = re.compile(r"^\W*(error|exception|traceback|failed)\b", re.I)
FACT = re.compile(r"\$?\d[\d,]*\.?\d*")

def looks_only(name):
    return bool(LOOK.search(re.sub(r"(?<=[a-z])(?=[A-Z])|[.\-/ ]", "_", name or "")))

def _args(text):
    try:
        v = json.loads(text)
    except (ValueError, TypeError):
        return {"input": " ".join((text or "").split()).lower()}
    return v if isinstance(v, dict) else {"input": v}

def _plain(v):
    if isinstance(v, bool) or v is None:
        return str(v).lower()
    if isinstance(v, (int, float)):
        return "%g" % v
    if isinstance(v, str):
        v = " ".join(v.split()).lower()
        return "(free text)" if v.count(" ") > 7 else v  # two people never write the same summary
    if isinstance(v, dict):
        return tuple(sorted((k, _plain(x)) for k, x in v.items()))
    return tuple(_plain(x) for x in v)

def key(t):
    """Name and arguments, not caring about key order or the order of items in parallel lists."""
    a = {k: _plain(v) for k, v in _args(t["tool_args"]).items()}
    lists = [k for k in sorted(a) if isinstance(a[k], tuple) and isinstance(_args(t["tool_args"])[k], list)]
    for n in {len(a[k]) for k in lists}:
        same = [k for k in lists if len(a[k]) == n]
        rows = sorted(zip(*(a[k] for k in same)), key=repr)
        a.update({k: tuple(r[i] for r in rows) for i, k in enumerate(same)})
    return t["tool_name"], tuple(sorted(a.items()))

def done(spans):
    """The calls that changed something, in order."""
    return [s for s in spans if s["kind"] == "TOOL" and not looks_only(s["tool_name"]) and not FINAL.search(s["tool_name"])
            and s["status"] != "ERROR" and not FAILED.search(s["tool_result"] or "")]

def _fields(bad, good):
    b, g = dict(key(bad)[1]), dict(key(good)[1])
    return {k: (b.get(k), g.get(k)) for k in sorted(set(b) | set(g)) if b.get(k) != g.get(k)}

def _show(v):
    return "nothing" if v is None else ", ".join(_show(x) for x in v) if isinstance(v, tuple) else str(v)

def _leaves(v):
    return [y for x in v for y in _leaves(x)] if isinstance(v, tuple) else [v] if isinstance(v, str) and len(v) > 2 else []

def origin(spans, value, before):
    """The first step in which a value appears before it is used, so an invented value has no origin."""
    for s in spans:
        if s["step_index"] >= before:
            return None
        for part, text in (("was given", s["input_text"]), ("came back from", s["tool_result"]), ("was first written by the model in", s["output_text"] if s["kind"] == "LLM" else "")):
            if value in " ".join((text or "").split()).lower():
                return {"step": s["step_index"], "how": part, "name": s["tool_name"] or s["name"]}
    return None

def _facts(spans):
    """Prices, totals and codes the model stated, leaving out small numbers and ids used in calls."""
    used = " ".join(t["tool_args"] or "" for t in spans if t["kind"] == "TOOL")
    said = {f.strip("$").replace(",", "").rstrip(".") for m in spans if m["kind"] == "LLM" for f in FACT.findall(m["output_text"] or "")}
    return {f for f in said if len(f) > 3}, used

def split(bad, goods):
    """bad: the spans of one run. goods: a list of runs that did the task right."""
    r, mine, theirs = Run(bad), done(bad), [done(g) for g in goods]
    keys = [{key(t) for t in g} for g in theirs]
    seen = {key(t) for t in mine}
    every = set.intersection(*keys) if keys else set()
    missing = [t for t in (theirs[0] if theirs else []) if key(t) in every and key(t) not in seen]
    missing = [{"call": t["tool_name"], "args": t["tool_args"], "good_step": t["step_index"], "good_run": t["trace_id"]} for t in missing]
    out = {"trace_id": bad[0]["trace_id"], "good_runs": len(goods), "missing": missing}
    wrong = [t for t in mine if not any(key(t) in k for k in keys)]
    if wrong:
        t = wrong[0]
        near = max((g for G in theirs for g in G if g["tool_name"] == t["tool_name"]), key=lambda g: -len(_fields(t, g)), default=None)
        who, F = r.caller(t), _fields(t, near) if near else {}
        why = []
        for k, (b, g) in F.items():
            for v in [x for x in _leaves(b) if x not in _leaves(g)][:3]:
                why.append({"field": k, "value": v, "good": _show(g), "origin": origin(bad, v, t["step_index"])})
        return {**out, "kind": "different_action", "step": t["step_index"], "decided_at": who["step_index"] if who else None, "call": t["tool_name"], "args": t["tool_args"],
                "fields": {k: [_show(b), _show(g)] for k, (b, g) in F.items()}, "values": why, "closest_good": near and {"trace_id": near["trace_id"], "step": near["step_index"]}}
    if missing:
        first = missing[0]
        tried = [t for t in bad if t["kind"] == "TOOL" and t["tool_name"] == first["call"] and t not in mine]
        stop = tried[-1] if tried else bad[-1]
        return {**out, "kind": "missing_action", "step": stop["step_index"], "call": first["call"], "args": first["args"],
                "tried": [{"step": t["step_index"], "error": (t["status_message"] or t["tool_result"] or "")[:300]} for t in tried]}
    said, used = _facts(bad)
    told = [_facts(g) for g in goods]
    used += " ".join(u for _, u in told)
    unsaid = sorted((f for f in set.intersection(*(f for f, _ in told)) - said if f not in used and (len(goods) > 1 or "." in f)), key=lambda f: -len(f)) if told else []
    if unsaid:
        return {**out, "kind": "different_answer", "step": bad[-1]["step_index"], "unsaid": unsaid[:8]}
    return {**out, "kind": None, "step": None}

def shared(bad_id, good_id):
    """How many leading steps TrajectDB lines up as the same kind of step in both runs."""
    n = 0
    for row in db.query("DIFF TRAJECTORIES '%s' VS '%s'" % (good_id, bad_id)):
        if row["op"] in ("ONLY_A", "ONLY_B") or "-> ERROR" in row["detail"]:
            break
        n += 1
    return n

def explain(c, bad_id=""):
    """The result of split() in plain sentences. Every sentence comes from a recorded call or text."""
    L = []
    if c["kind"] == "different_action":
        L.append("Step %s: %s did something no good run did." % (c["step"], c["call"]))
        if c.get("decided_at") is not None:
            L.append("The model decided on it at step %s." % c["decided_at"])
        for k, (b, g) in c["fields"].items():
            L.append("  %s: this run used %s; the closest good run used %s" % (k, b, g))
        for v in c["values"]:
            o = v["origin"]
            L.append("  %s first appears at step %s (%s %s)" % (v["value"], o["step"], o["how"], o["name"]) if o else "  %s appears nowhere in the run before that step, so the model supplied it itself" % v["value"])
    elif c["kind"] == "missing_action":
        L.append("Every good run called %s with %s. This run never did." % (c["call"], c["args"]))
        L += ["  It tried at step %s and got: %s" % (t["step"], t["error"]) for t in c["tried"][:3]] or ["  It never tried. The run ends at step %s." % c["step"]]
    elif c["kind"] == "different_answer":
        L.append("It took the same actions, but never said what the good runs said: %s" % ", ".join(c["unsaid"]))
    else:
        L.append("No difference that matters: same actions, same facts.")
    if c["kind"] == "different_action" and c["missing"]:
        L.append("It also left out: %s" % "; ".join("%s %s" % (m["call"], m["args"]) for m in c["missing"][:3]))
    L.append("Compared with %d good run%s." % (c["good_runs"], "" if c["good_runs"] == 1 else "s"))
    return "\n".join(L)
