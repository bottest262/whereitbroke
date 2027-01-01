"""Deterministic failure detectors. Each one returns findings that point at a single step.

No detector knows about a particular agent, tool or data set: they compare what a step was
told to do, what it did, and what came back.
"""
import json, re
from collections import defaultdict
from . import db

COLS = "trace_id,span_id,parent_span_id,name,kind,status,status_message,step_index,tool_name,tool_args,tool_result,output_text,input_text,attributes"
CALLER = re.compile(r"unexpected keyword|missing \d+ required|TypeError|invalid argument|ValidationError|not a valid|NameError|SyntaxError|unterminated|parsing (?:failed|error)|code parsing|snippet is invalid|is not (?:defined|among|permitted)|InterpreterError|KeyError|IndexError|AttributeError|ValueError|Import of", re.I)
SERVICE = re.compile(r"rate.?limit|429|50[0234]\b|InternalServerError|timed? ?out|Timeout|connection|unauthori[sz]ed|40[134]\b|forbidden|quota|UnboundLocalError|could not convert|unsupported", re.I)
FINAL = re.compile(r"final.?answer|^submit|^finish|^answer$", re.I)
NOTHING = re.compile(r"no results? found|not found|no such file|does not exist|FileNotFound|unsupported|could not convert|less restrictive", re.I)
EMPTY = re.compile(r"no results? found|not found|could not (?:find|access|retrieve|locate|be found)|unable to|does not exist|\b40[34]\b|error|failed|no such file|was not able", re.I)
GAVE_UP = re.compile(r"unable to|could not|couldn.t|was not able|not found|no results? found|does not include|failed to", re.I)
HTML = re.compile(r"</?(?:span|div|p|br|code|pre|b|i|a|table|tr|td|ul|li|img|html|body|script)>", re.I)
TAG = re.compile(r"(?:write|end with|finish with|add|append|include|output)[^.\n]{0,60}?(<\/?[a-z_]{3,20}>)", re.I)

def runs(project=None, trace=None):
    w = ["project_id='%s'" % project.replace("'", "''")] if project else []
    w += ["trace_id='%s'" % trace.replace("'", "''")] if trace else []
    out, off = defaultdict(list), 0
    while True:
        rows = db.query("SELECT %s FROM spans %s ORDER BY trace_id,step_index LIMIT 5000 OFFSET %d" % (COLS, "WHERE " + " AND ".join(w) if w else "", off))
        for r in rows:
            out[r["trace_id"]].append(r)
        if len(rows) < 5000:
            return out
        off += 5000

def _norm(a):
    return re.sub(r"\s+", " ", a or "").strip().lower()

class Run:
    def __init__(self, spans):
        self.s = spans
        self.by = {x["span_id"]: x for x in spans}
        self.kids = defaultdict(list)
        for x in spans:
            self.kids[x["parent_span_id"]].append(x)
        self.llm = [x for x in spans if x["kind"] == "LLM"]
        self.tool = [x for x in spans if x["kind"] == "TOOL"]
        self.agent = {x["span_id"]: self._agent(x) for x in spans}

    def _agent(self, x):
        """The agent a step belongs to, so a helper agent's work is not mixed with its manager's."""
        seen = set()
        while x and x["parent_span_id"] and x["span_id"] not in seen:
            seen.add(x["span_id"])
            x = self.by.get(x["parent_span_id"])
            if x and x["kind"] == "AGENT":
                return x["span_id"]
        return None

    def inside(self, x, agent):
        while x:
            if x["span_id"] == agent:
                return True
            x = self.by.get(x["parent_span_id"])
        return agent is None

    def evidence(self, agent, before):
        """Anything from outside the model that reached this agent before a given step."""
        for x in self.s:
            if x["step_index"] >= before:
                return False
            if x["span_id"] != agent and self.inside(x, agent):
                if x["kind"] == "AGENT" or x["kind"] == "TOOL" and not FINAL.search(x["tool_name"]) and x["status"] != "ERROR" and len(x["tool_result"] or "") > 20:
                    return True
        return False

    def caller(self, x):
        """The model step that decided on x: last model call before it under the same parent, then anywhere."""
        near = [m for m in self.kids[x["parent_span_id"]] if m["kind"] == "LLM" and m["step_index"] < x["step_index"]]
        far = [m for m in self.llm if m["step_index"] < x["step_index"]]
        return (near or far or [None])[-1]

def failed_calls(r):
    seen = {}
    for t in r.tool:
        if t["status"] != "ERROR":
            continue
        msg = t["status_message"] or t["tool_result"]
        who = r.caller(t)
        own = bool(CALLER.search(msg)) and not re.search(r"UnboundLocalError|could not convert", msg)
        sig = (t["tool_name"], re.sub(r"\d+|'[^']*'", "#", msg)[:120])
        if own and who:
            yield who, "bad_tool_call", "%s was called in a way it does not accept: %s" % (t["tool_name"], msg[:200]), .8
        elif NOTHING.search(msg) and who:
            yield who, "asked_for_something_missing", "%s had nothing to return for this request: %s" % (t["tool_name"], msg[:200]), .5
        elif SERVICE.search(msg):
            yield t, "tool_or_service_failure", "%s failed on its own side: %s" % (t["tool_name"], msg[:200]), .6
        if sig in seen and who:
            yield who, "repeated_failed_call", "same failure of %s as at step %s, tried again unchanged" % (t["tool_name"], seen[sig]), .8
        seen.setdefault(sig, t["step_index"])

def broken_output(r):
    for c in r.s:
        if c["kind"] == "CHAIN" and c["status"] == "ERROR":
            kids = r.kids[c["span_id"]]
            if any(k["kind"] == "TOOL" and k["status"] == "ERROR" for k in kids):
                continue
            m = [k for k in kids if k["kind"] == "LLM"]
            msg = c["status_message"] or c["output_text"]
            if m:
                service = SERVICE.search(msg) and not CALLER.search(msg)
                yield m[-1], "model_service_failure" if service else "broken_code_or_format", msg[:240], .7

def repeated_calls(r):
    seen = {}
    for t in r.tool:
        k = (t["tool_name"], _norm(t["tool_args"]))
        who = r.caller(t)
        if t["status"] != "ERROR" and k in seen and len(k[1]) > 25 and who and seen[k][1] == _norm(t["tool_result"])[:2000]:
            yield who, "repeated_call", "%s was already called with the same input at step %s and gave the same result" % (t["tool_name"], seen[k][0]), .6
        seen[k] = (t["step_index"], _norm(t["tool_result"])[:2000])

def missing_marker(r):
    """A marker that no step ever writes is usually a stop sequence cut off by the runtime, not a mistake."""
    written = " ".join(m["output_text"] or "" for m in r.llm)
    for m in r.llm:
        if m["status"] == "ERROR" or not m["output_text"]:
            continue
        for tag in set(TAG.findall(m["input_text"][-6000:])):
            if tag in written and not HTML.match(tag) and tag not in m["output_text"]:
                yield m, "missing_required_marker", "the prompt asks for %s and the answer does not contain it" % tag, .7

def unbacked_claim(r):
    for m in r.llm:
        hit = re.search(r"\b(?:I have (?:verified|confirmed|checked|reviewed)|(?:has|have) been verified|I(?:'ve| have) (?:found|located|identified)|according to the [A-Z][\w .-]{2,40}(?:record|database|report|page|website))", m["output_text"] or "")
        if hit and not any(t["step_index"] < m["step_index"] and t["status"] != "ERROR" and len(t["tool_result"] or "") > 40 for t in r.tool):
            yield m, "claim_without_evidence", "says \"%s\" but no tool has returned anything yet" % hit.group(0)[:80], .7

def answered_from_nothing(r):
    """The agent has look-up tools, used none of them, and still handed in an answer."""
    last = {}
    for m in r.llm:
        last[r.agent[m["span_id"]]] = m
    done = {r.caller(t)["span_id"] for t in r.tool if FINAL.search(t["tool_name"]) and r.caller(t)}
    for m in r.llm:
        a = r.agent[m["span_id"]]
        if a is None or m["span_id"] not in done and not (m is last[a] and not done):
            continue
        tools = [t for t in (m.get("attributes") or {}).get("wib.tools", "").split(",") if t and not FINAL.search(t)]
        if tools and not r.evidence(a, m["step_index"]):
            yield m, "answered_without_looking", "gives a final answer although none of its tools (%s) has returned anything" % ", ".join(tools[:4]), .8

def announced_not_called(r):
    """The step writes out a request for a tool or helper but never makes the call."""
    for i, m in enumerate(r.llm):
        out = m["output_text"] or ""
        nxt = next((x["step_index"] for x in r.llm[i + 1:] if r.agent[x["span_id"]] == r.agent[m["span_id"]]), 10**9)
        for t in (m.get("attributes") or {}).get("wib.tools", "").split(","):
            if not t or FINAL.search(t) or t + "(" in out or '"%s"' % t in out or not re.search(r"\b%s\b" % t, out):
                continue
            if not re.search(r"```|<code>|Code:", out) or m["tool_args"]:
                continue
            ran = any(m["step_index"] < x["step_index"] < nxt and x["kind"] in ("TOOL", "AGENT") and not FINAL.search(x["tool_name"] or "") for x in r.s)
            if not ran:
                yield m, "announced_but_not_called", "talks about using %s, but the code it runs never calls it" % t, .7
                break

def gave_up_and_answered(r):
    """The final answer comes straight after look-ups that failed, with nothing usable in between."""
    for m in r.llm:
        if not any(FINAL.search(t["tool_name"]) and r.caller(t) is m for t in r.tool):
            continue
        a, bad = r.agent[m["span_id"]], []
        for x in reversed(r.s[:r.s.index(m)]):
            if r.agent[x["span_id"]] != a:
                continue
            if x["kind"] == "TOOL" and not FINAL.search(x["tool_name"]):
                if x["status"] == "ERROR" or len(x["tool_result"] or "") < 600 and EMPTY.search(x["tool_result"] or ""):
                    bad.append(x)
                else:
                    break
            elif x["kind"] == "AGENT" and x["status"] != "ERROR":
                if not GAVE_UP.search((x["output_text"] or "")[:500]):
                    break
                bad.append(x)
        if bad:
            x = bad[0]
            yield m, "answered_after_failure", "gives a final answer although the last thing it tried (%s, step %s) failed: %s" % (x["tool_name"] or x["name"], x["step_index"], (x["status_message"] or x["tool_result"] or x["output_text"] or "")[:260]), .75

def _words(text):
    return " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() + " "

def _values(v):
    if isinstance(v, (list, tuple, dict)):
        return [y for x in (v.values() if isinstance(v, dict) else v) for y in _values(x)]
    return [str(v)] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else []

# Ids, codes, file names. Short numbers and dates are left out (an agent may work those out itself),
# and so are search words and web addresses (trying one that nobody mentioned is normal).
CODE = re.compile(r"(?![\d.,]{1,4}$|-?[\d,]+\.\d+$|(?:19|20)\d\d-?[01]\d-?[0-3]\d)(?=.*\d)[#\w.@+-]{3,80}")

def made_up_value(r):
    """An id or code in a call that nothing in the run had mentioned before."""
    seen = " "
    for x in r.s:
        if x["kind"] == "TOOL" and not FINAL.search(x["tool_name"] or ""):
            try:
                args = json.loads(x["tool_args"] or "")
            except ValueError:
                args = None
            for k, v in (args.items() if isinstance(args, dict) else []):
                new = [y for y in _values(v) if CODE.fullmatch(y) and _words(y) not in seen]
                if new:
                    yield r.caller(x) or x, "made_up_value", "%s was called with %s = %s, which appears nowhere in the run before this step" % (x["tool_name"], k, new[0]), .8
                    break
        seen += _words(x["input_text"]) + _words(x["tool_result"] if x["kind"] == "TOOL" else x["output_text"] if x["kind"] not in ("LLM", "CHAIN", "AGENT") else "")

DETECTORS = [made_up_value, gave_up_and_answered, answered_from_nothing, announced_not_called, failed_calls, broken_output, repeated_calls, missing_marker, unbacked_claim]

def find(spans):
    r, best = Run(spans), {}
    for d in DETECTORS:
        for s, kind, why, conf in d(r):
            k = (s["span_id"], kind)
            if k not in best or conf > best[k]["confidence"]:
                best[k] = {"trace_id": s["trace_id"], "span_id": s["span_id"], "step": s["step_index"], "name": s["name"], "failure": kind, "why": why, "confidence": conf}
    return sorted(best.values(), key=lambda f: f["step"])


# How often people called a step carrying this finding a serious mistake (TRAIL, tuning half, rounded).
SERIOUS = {"answered_without_looking": .8, "answered_after_failure": .6, "made_up_value": .5, "model_service_failure": .5, "announced_but_not_called": .35,
           "claim_without_evidence": .25, "bad_tool_call": .25, "repeated_failed_call": .2, "broken_code_or_format": .15}

def blame(spans, findings=None):
    """The one step to look at first, with the findings that point at it and the ones that came before it.

    A step several rules agree on outranks a step with one finding; on a near tie the later step wins,
    because an early slip that the agent recovered from did not decide the outcome.
    """
    F = find(spans) if findings is None else findings
    if not F:
        return None
    score = defaultdict(float)
    for f in F:
        score[f["span_id"]] += SERIOUS.get(f["failure"], .1)
    step = {f["span_id"]: f["step"] for f in F}
    top = max(score, key=lambda k: score[k] + .1 * step[k] / len(spans))
    mine = sorted((f for f in F if f["span_id"] == top), key=lambda f: -SERIOUS.get(f["failure"], .1))
    return {"trace_id": mine[0]["trace_id"], "span_id": top, "step": step[top], "name": mine[0]["name"], "score": round(score[top], 2),
            "reasons": [{"failure": f["failure"], "why": f["why"]} for f in mine],
            "before": [{"step": f["step"], "failure": f["failure"]} for f in F if f["step"] < step[top]]}
