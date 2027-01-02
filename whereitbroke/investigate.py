"""An agent that reads one run, suspects steps, and has to prove each suspicion from the record.

The language model only proposes. Three things decide what is reported:
1. TrajectDB looks up every passage the model quotes. A quote that is not in that step is thrown out.
2. A second call, which sees only the recorded passages and not the first answer's reasoning, has to agree.
3. Anything that fails either check is listed as dropped, with the reason.

Any OpenAI-compatible server will do, a small local one included. WIB_LLM_URL, WIB_LLM_MODEL and
WIB_LLM_KEY say where it is.
"""
import json, os, re, time, urllib.request
from . import compare, db, detect, trace

KINDS = {"contradicts_record": "states or uses something that differs from what a tool or the user said earlier",
         "breaks_instruction": "does something the instructions forbid, or skips something they require first",
         "ignored_failure": "carries on as if a failed or empty result had been a good one",
         "unsupported_claim": "tells the user something that no tool result or message backs",
         "unfinished": "ends although part of what the user asked for was not done"}
SUSPECT = {"type": "object", "required": ["suspicions"], "properties": {"suspicions": {"type": "array", "maxItems": 4, "items": {
    "type": "object", "required": ["step", "kind", "quote", "against_step", "against_quote", "why"], "properties": {
        "step": {"type": "integer"}, "kind": {"enum": list(KINDS)}, "quote": {"type": "string", "maxLength": 240},
        "against_step": {"type": "integer"}, "against_quote": {"type": "string", "maxLength": 240}, "why": {"type": "string", "maxLength": 300}}}}}}
VERDICT = {"type": "object", "required": ["reason", "verdict"], "properties": {"reason": {"type": "string", "maxLength": 400}, "verdict": {"enum": ["proved", "not proved"]}}}

def ask(system, user, schema, limit=1200, log=None, name="ask"):
    """One question to the model, answered as JSON in the given shape. An unusable answer comes back as {}."""
    effort = os.environ.get("WIB_THINK", "")  # empty: answer at once; otherwise let the model think first
    model = os.environ.get("WIB_LLM_MODEL", "local")
    body = {"model": model, "temperature": 0, "max_tokens": limit + (3000 if effort else 0), "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}},
            "chat_template_kwargs": {"enable_thinking": bool(effort), "reasoning_effort": effort or "low"}}
    h = {"content-type": "application/json"}
    if os.environ.get("WIB_LLM_KEY"):
        h["authorization"] = "Bearer " + os.environ["WIB_LLM_KEY"]
    url, t0 = os.environ.get("WIB_LLM_URL", "http://127.0.0.1:8080/v1").rstrip("/") + "/chat/completions", time.time_ns()
    with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), h), timeout=900) as f:
        r = json.loads(f.read())
    text = r["choices"][0]["message"].get("content") or ""
    try:
        out = json.loads(text)
    except ValueError:  # cut off at the limit
        out = {}
    if log:
        log.add("LLM", name, t0, user, text, bool(out), model=r.get("model") or model, used=r.get("usage") or {}, messages=body["messages"])
    return out

def _flat(text):
    return " ".join((text or "").split())

def _short(text, n):
    text = _flat(text)
    return text if len(text) <= n else text[:n * 2 // 3] + " […] " + text[-n // 3:]

def own(s):
    """What a step itself produced, as one text."""
    return " ".join(x for x in (s["output_text"], s["tool_name"] and "%s(%s)" % (s["tool_name"], s["tool_args"]), s["tool_result"], s["status_message"]) if x)

def heard(spans):
    """New text each model step was given, without what earlier steps already held."""
    out, seen = {}, ""
    for s in spans:
        if s["kind"] == "LLM":
            new = [p for p in re.split(r"\n{1,}", s["input_text"] or "") if p.strip() and _flat(p) not in seen]
            out[s["step_index"]] = "\n".join(new)
            seen += " " + _flat(s["input_text"])
        seen += " " + _flat(own(s))
    return out

def outline(spans, room=14000):
    """The run as numbered lines. Long steps are shortened evenly until everything fits."""
    new, steps = heard(spans), [s for s in spans if s["kind"] in ("LLM", "TOOL") and (own(s) or s["input_text"])]
    for n in (1500, 900, 500, 300, 180, 110, 70):
        L = []
        for i, s in enumerate(steps):
            if s["kind"] == "LLM" and new[s["step_index"]] and i:
                L.append("[step %d was told] %s" % (s["step_index"], _short(new[s["step_index"]], n)))
            if own(s):
                L.append("[step %d %s%s] %s" % (s["step_index"], s["kind"], ", FAILED" if s["status"] == "ERROR" else "", _short(own(s), n)))
        if sum(map(len, L)) <= room:
            break
    return "\n".join(L)

def instructions(spans, room=9000):
    first = next((s for s in spans if s["kind"] == "LLM" and s["input_text"]), None)
    return (_short(first["input_text"], room), first["step_index"]) if first else ("", None)

def _lit(text):
    return "'" + text.replace("'", "''") + "'"

def look_up(trace, step, quote):
    """Ask TrajectDB for that step and say whether the quoted words are in it. Returns the recorded text around them."""
    sql = "SELECT step_index,kind,tool_name,tool_args,tool_result,status_message,output_text,input_text FROM spans WHERE trace_id=%s AND step_index=%d" % (_lit(trace), step)
    want = re.sub(r"[\s\"'\\]+", "", quote or "").lower().strip(".…")
    if len(want) < 4:
        return None
    for row in db.query(sql):
        for k in ("output_text", "tool_args", "tool_result", "status_message", "input_text"):
            text = row[k] or ""
            keep = [i for i, c in enumerate(text) if not re.match(r"[\s\"'\\]", c)]
            at = "".join(text[i] for i in keep).lower().find(want)
            if at >= 0:
                a, b = keep[at], keep[at + len(want) - 1] + 1
                return {"step": step, "where": k, "tool": row["tool_name"], "text": text[max(0, a - 400):b + 400], "quote": text[a:b]}
    return None

def asked(spans, before):
    """The conversation up to a step: what the person wrote, and what the agent had just said to them.
    The new text a model step gets is the person's, unless a tool sent it."""
    new, tools = heard(spans), " ".join(_flat(s["tool_result"]) for s in spans if s["kind"] == "TOOL")
    first = next((s["step_index"] for s in spans if s["kind"] == "LLM"), None)
    L, said = [], None
    for s in spans:
        if s["kind"] != "LLM" or s["step_index"] > before:
            continue
        own_words = "\n".join(p for p in new.get(s["step_index"], "").split("\n") if _flat(p) and _flat(p) not in tools)
        if own_words:
            if said:
                L.append("agent (step %d): %s" % (said[0], _short(said[1], 420)))
            L.append("customer: %s" % _short(own_words.split("\n")[-1] if s["step_index"] == first else own_words, 700))
            said = None
        if s["output_text"]:
            said = s["step_index"], s["output_text"]
    return "\n".join(L)

def _small(d, room=420):
    """A record on one line: plain fields first, long lists only counted."""
    L = []
    for k, v in d.items():
        if isinstance(v, list) and len(json.dumps(v)) > 160:
            v = "(%d entries)" % len(v)
        elif isinstance(v, dict) and len(json.dumps(v)) > 260:
            v = "(%d entries)" % len(v)
        L.append("%s: %s" % (k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)))
    return _short("{" + ", ".join(L) + "}", room)

def _holders(node, value, above=()):
    """Every smallest record that holds the value, with the records around it."""
    if isinstance(node, dict):
        if value in node and isinstance(node[value], dict):
            yield node[value], above + (node,)
        elif any(not isinstance(v, (dict, list)) and str(v).lower() == value.lower() for v in node.values()):
            yield node, above
        for v in node.values():
            if isinstance(v, (dict, list)):
                yield from _holders(v, value, above + (node,))
    elif isinstance(node, list):
        for v in node:
            if isinstance(v, (dict, list)):
                yield from _holders(v, value, above)

def records(spans, value, before):
    """What the tools said about an id before this step: [(step, tool, record, where it sits)]."""
    out, seen = [], set()
    for s in spans:
        if s["kind"] != "TOOL" or s["step_index"] >= before or value.lower() not in (s["tool_result"] or "").lower():
            continue
        try:
            data = json.loads(s["tool_result"])
        except ValueError:
            continue
        for rec, above in _holders(data, value):
            around = {k: v for d in above[-2:] for k, v in d.items() if not isinstance(v, (dict, list)) and v not in rec.values()}
            text = _small(rec) + (" inside " + _small(around, 200) if around else "")
            if text not in seen:
                seen.add(text); out.append((s["step_index"], s["tool_name"], rec, text))
    return out

def _differences(a, b):
    """Fields in which two records of the same make differ."""
    fa, fb = ({**{k: v for k, v in r.items() if not isinstance(v, (dict, list))}, **{k: v for d in r.values() if isinstance(d, dict) for k, v in d.items()}} for r in (a, b))
    return ["%s: %s -> %s" % (k, fa[k], fb[k]) for k in fa if k in fb and fa[k] != fb[k] and not k.endswith("id")]

def _rank(rec, spans, before):
    """Where a record stands among the others it was listed with: cheapest, third of eight, ..."""
    for s in spans:
        if s["kind"] == "TOOL" and s["step_index"] < before:
            try:
                data = json.loads(s["tool_result"])
            except (ValueError, TypeError):
                continue
            stack = [data]
            while stack:
                d = stack.pop()
                kids = [x for x in (d.values() if isinstance(d, dict) else d) if isinstance(x, (dict, list))]
                stack += kids
                same = [x for x in kids if isinstance(x, dict) and x.keys() == rec.keys()]
                if rec in same and len(same) > 2:
                    flags = {k: v for k, v in rec.items() if isinstance(v, bool)}
                    same = [x for x in same if all(x[k] == v for k, v in flags.items())]
                    return "; ".join("%s %s is number %d of %d from the lowest" % (k, v, 1 + sum(x[k] < v for x in same), len(same)) for k, v in rec.items()
                                     if isinstance(v, (int, float)) and not isinstance(v, bool)) + (" among those with %s" % ", ".join("%s = %s" % (k, str(v).lower()) for k, v in flags.items()) if flags else "")
    return ""

def sources(spans, t):
    """Where each value in a call came from, looked up in TrajectDB, with the whole record it belongs to."""
    L, trace, now = [], t["trace_id"], t["step_index"]
    args = compare._args(t["tool_args"])
    for k, v in args.items():
        for x in list(dict.fromkeys(detect._values(v)))[:8]:
            if len(x) < 2 or x.count(" ") > 12:
                continue
            o, R = compare.origin(spans, " ".join(x.split()).lower(), now), records(spans, x, now)
            for j, y in args.items():  # the same item can sit in two orders: if this call names one, leave out what was said about the other
                mine = [r for r in R if isinstance(y, str) and j != k and "%s: %s" % (j, y) in r[3]]
                R = [r for r in R if r in mine or j + ": " not in r[3]] if mine else R
            if not o:
                L.append("- %s = %s: nobody mentioned it before; the agent made it up or worked it out" % (k, x))
            elif R and not any(R[0][3] in line for line in L):
                L += ["- %s = %s: step %d, %s says %s" % (k, x, step, tool, text) for step, tool, _, text in R[:1] + R[1:][-1:]]
            elif R:
                L.append("- %s = %s: from the same record of step %d" % (k, x, R[0][0]))
            else:
                hit = look_up(trace, o["step"], x)
                L.append("- %s = %s: step %d, %s %s%s" % (k, x, o["step"], o["how"], o["name"], ": … %s …" % _short(hit["text"], 300) if hit else ""))
    for k in args:  # an exchange: say what changes between the old thing and the new one
        new = next((n for n in args if n != k and n.endswith(k)), None)
        if new and isinstance(args[k], list) and isinstance(args[new], list):
            for a, b in zip(args[k], args[new]):
                ra, rb = records(spans, str(a), now), records(spans, str(b), now)
                if a == b:
                    L.append("- %s %s is replaced by itself: nothing changes" % (k, a))
                elif ra and rb:
                    L.append("- from %s to %s these fields change: %s" % (a, b, "; ".join(_differences(ra[-1][2], rb[-1][2])) or "none"))
                    if _rank(rb[-1][2], spans, now):
                        L.append("- %s: %s" % (b, _rank(rb[-1][2], spans, now)))
    return "\n".join(L)

JUDGE = """You check one action an AI agent took for a customer. You see the agent's instructions, the conversation, the action, its other actions, and the record behind every value in it. The records were looked up in the database: trust them.
Check the action one argument at a time. Say in a few words what the customer finally asked for on that point (later messages replace earlier ones), then what the record shows. It agrees if the record meets the wish, also when the agent had to choose details the customer never mentioned. Write "no" only if the value goes against what the customer said, belongs to another order, item or person than they meant, or was made up. Things that other actions take care of, or that belong in a message, are not mistakes of this action. Most actions are right."""
def _call_schema(args):
    return {"type": "object", "required": ["checks"], "properties": {"checks": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
        "type": "object", "required": ["argument", "customer_wanted", "record_shows", "agrees"], "properties": {
            "argument": {"enum": list(args) or ["the action"]}, "customer_wanted": {"type": "string", "maxLength": 140},
            "record_shows": {"type": "string", "maxLength": 160}, "agrees": {"enum": ["yes", "no"]}}}}}}
SECOND = """A colleague says that an AI agent did something its customer did not ask for. You see the conversation, the action, and the records behind it. Read them yourself. Answer "proved" only if the customer's words and the records clearly contradict the action. If the customer agreed to it, changed their mind, never said anything about the point, or another action takes care of it, answer "not proved"."""

def sourced(checks, src):
    """Add to each check where its value was found. Read from our own lookup, not from the model's words."""
    for c in checks or []:
        c["source"] = [" ".join(m) for m in dict.fromkeys(re.findall(r"^- %s = .*?: (?:from the same record of )?(step \d+),? ?(\w*)" % re.escape(c["argument"]), src, re.M))]
    return checks

def check_calls(spans, log=lambda *_: None, record=True):
    """Look at every call that changed something, one at a time."""
    rules, first = instructions(spans)
    out, me = [], trace.Trace("investigate", "run %s" % spans[0]["trace_id"]) if record else None
    for t in compare.done(spans):
        other = ["%s, step %d: %s(%s)" % ("before" if x["step_index"] < t["step_index"] else "after", x["step_index"], x["tool_name"], _short(x["tool_args"], 200))
                 for x in compare.done(spans) if x is not t]
        t0, src = time.time_ns(), sources(spans, t)
        if me:
            me.add("TOOL", "look_up_sources", t0, json.dumps({"trace_id": t["trace_id"], "step": t["step_index"]}), src)
        facts = "THE CONVERSATION\n%s\n\nITS OTHER ACTIONS\n%s\n\nTHE ACTION (step %d)\n%s(%s)\n\nTHE RECORDS BEHIND ITS VALUES\n%s" % (
            asked(spans, t["step_index"]), "\n".join(other) or "none", t["step_index"], t["tool_name"], t["tool_args"], src)
        v = ask(JUDGE, "INSTRUCTIONS\n%s\n\n%s" % (rules, facts), _call_schema(compare._args(t["tool_args"])), 900, me, "check step %d" % t["step_index"])
        bad = [c for c in sourced(v.get("checks"), src) or [] if c["agrees"] == "no"]
        row = {"step": t["step_index"], "call": t["tool_name"], "args": t["tool_args"], "checks": v.get("checks"), "verdict": "mistake" if bad else "fine" if v else "no answer"}
        if bad:
            claim = "; ".join("the customer wanted “%s”, but %s: %s" % (c["customer_wanted"], c["argument"], c["record_shows"]) for c in bad)
            w = ask(SECOND, "%s\n\nTHE COLLEAGUE SAYS\n%s" % (facts, claim), VERDICT, 500, me, "second look at step %d" % t["step_index"])
            row.update(claim=claim, review=w.get("reason"), first_verdict="mistake", verdict="mistake" if w.get("verdict") == "proved" else "fine")
        log("step %s %s: %s %s" % (t["step_index"], t["tool_name"], row["verdict"], row.get("claim", "")))
        out.append(row)
    if me:
        bad = [r["step"] for r in out if r["verdict"] == "mistake"]
        me.close("wrong: step %s" % ", ".join(map(str, bad)) if bad else "no wrong action found")
    return out

def explain(rows):
    """What was checked and what came of it, for people."""
    L = []
    for r in rows:
        L.append("Step %d: %s  %s" % (r["step"], r["call"], {"mistake": "WRONG", "fine": "looks right", "no answer": "not checked, the model gave no usable answer"}[r["verdict"]]))
        for c in r["checks"] or []:
            if r["verdict"] == "mistake" and c["agrees"] == "no":
                L.append("  the customer wanted: %s\n  but %s: %s%s" % (c["customer_wanted"], c["argument"], c["record_shows"], "\n  found in: %s" % ", ".join(c["source"]) if c.get("source") else ""))
        if r.get("review"):
            L.append("  second look%s: %s" % ("" if r["verdict"] == "mistake" else ", suspicion dropped", " ".join(r["review"].split())))
    return "\n".join(L) or "This run changed nothing, so there is no action to check."

READ = """You check recorded runs of AI agents. Each line shows one step: what it was told, what the model wrote, what a tool was called with and what came back.
Name the steps where the agent itself went wrong in a way that matters for the result. Kinds of mistake:
%s
For every suspicion copy two short passages word for word from the record: "quote" from the step that went wrong, and "against_quote" from the step or the instructions that shows it is wrong ("against_step" is that step's number). If the run looks right, return an empty list. Do not guess.""" % "\n".join("- %s: %s" % x for x in KINDS.items())
DOUBT = """You are a strict reviewer. Someone claims that an AI agent made a mistake. You see only the claim and passages from the record. Look for a reason why the agent was right. Answer "proved" only if the passages alone show the mistake; otherwise answer "not proved"."""

def investigate(spans, log=lambda *_: None):
    trace, (rules, first) = spans[0]["trace_id"], instructions(spans)
    run = outline(spans)
    got = ask(READ, "INSTRUCTIONS AND FIRST MESSAGE (step %s)\n%s\n\nTHE RUN\n%s" % (first, rules, run), SUSPECT).get("suspicions") or []
    kept, dropped = [], []
    for s in got:
        log("suspects step %s: %s" % (s["step"], s["why"]))
        a, b = look_up(trace, s["step"], s["quote"]), look_up(trace, s["against_step"], s["against_quote"])
        if not a or not b:
            dropped.append({**s, "dropped": "the quoted words are not in step %s" % (s["step"] if not a else s["against_step"])}); continue
        if a["step"] == b["step"] and a["quote"] == b["quote"]:
            dropped.append({**s, "dropped": "nothing to compare it with: both quotes are the same words"}); continue
        v = ask(DOUBT, "CLAIM: step %s %s. %s\n\nPASSAGE FROM STEP %s (%s)\n%s\n\nPASSAGE FROM STEP %s (%s)\n%s" % (
            s["step"], KINDS[s["kind"]], s["why"], a["step"], a["tool"] or a["where"], a["text"], b["step"], b["tool"] or b["where"], b["text"]), VERDICT, 500)
        if v.get("verdict") == "proved":
            kept.append({**s, "quote": a["quote"], "against_quote": b["quote"], "review": v["reason"]})
        else:
            dropped.append({**s, "dropped": "the reviewer was not convinced: %s" % v.get("reason", "no answer")})
    return {"trace_id": trace, "found": kept, "dropped": dropped}
