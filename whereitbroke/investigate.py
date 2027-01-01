"""An agent that reads one run, suspects steps, and has to prove each suspicion from the record.

The language model only proposes. Three things decide what is reported:
1. TrajectDB looks up every passage the model quotes. A quote that is not in that step is thrown out.
2. A second call, which sees only the recorded passages and not the first answer's reasoning, has to agree.
3. Anything that fails either check is listed as dropped, with the reason.

Any OpenAI-compatible server will do, a small local one included. WIB_LLM_URL, WIB_LLM_MODEL and
WIB_LLM_KEY say where it is.
"""
import json, os, re, urllib.request
from . import compare, db, detect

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

def ask(system, user, schema, limit=1200):
    body = {"model": os.environ.get("WIB_LLM_MODEL", "local"), "temperature": 0, "max_tokens": limit, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}, "chat_template_kwargs": {"enable_thinking": False}}
    h = {"content-type": "application/json"}
    if os.environ.get("WIB_LLM_KEY"):
        h["authorization"] = "Bearer " + os.environ["WIB_LLM_KEY"]
    url = os.environ.get("WIB_LLM_URL", "http://127.0.0.1:8080/v1").rstrip("/") + "/chat/completions"
    with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), h), timeout=600) as f:
        text = json.loads(f.read())["choices"][0]["message"]["content"]
    try:
        return json.loads(text)
    except ValueError:  # cut off at the limit
        return {}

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
    """What the person wrote, step by step. In recorded chats the new text a model step gets is the person's, unless a tool sent it."""
    new, tools = heard(spans), " ".join(_flat(s["tool_result"]) for s in spans if s["kind"] == "TOOL")
    first = next((s["step_index"] for s in spans if s["kind"] == "LLM"), None)
    L = []
    for step, text in new.items():
        if step <= before and text:
            own_words = "\n".join(p for p in text.split("\n") if _flat(p) and _flat(p) not in tools)
            if own_words:
                L.append("[step %d] %s" % (step, _short(own_words.split("\n")[-1] if step == first else own_words, 700)))
    return "\n".join(L)

def sources(spans, t):
    """Where each value in a call came from, found by asking TrajectDB for the first step that holds it."""
    L, trace = [], t["trace_id"]
    args = compare._args(t["tool_args"])
    for k, v in args.items():
        for x in list(dict.fromkeys(detect._values(v)))[:8]:
            if len(x) < 2 or x.count(" ") > 12:
                continue
            o = compare.origin(spans, " ".join(x.split()).lower(), t["step_index"])
            if not o:
                L.append("- %s = %s: nobody mentioned it before; the agent made it up or worked it out" % (k, x)); continue
            hit = look_up(trace, o["step"], x)
            around = _flat(hit["text"])[:520] if hit else ""
            L.append("- %s = %s: first seen at step %d (%s %s)%s" % (k, x, o["step"], o["how"], o["name"], ", in: … %s …" % around if around and o["how"] != "was given" else ""))
    return "\n".join(L)

JUDGE = """You check what an AI agent did for a customer. You see the instructions it works under, what the customer wrote, one call the agent made, and where every value in that call came from. The sources were looked up in the record, so trust them.
Decide whether this call is what the customer asked for and what the instructions allow. Compare each value with its source: does it belong to the same order, person, address or item that the customer meant? A value taken from the wrong record, or made up, is a mistake.
If there is a mistake, name the argument and copy the passage that shows it word for word into "proof", with the step it is in. If the call is fine, say so; most calls are."""
CALL = {"type": "object", "required": ["thinking", "verdict"], "properties": {"thinking": {"type": "string", "maxLength": 700}, "verdict": {"enum": ["fine", "mistake"]},
        "argument": {"type": "string", "maxLength": 60}, "proof": {"type": "string", "maxLength": 240}, "proof_step": {"type": "integer"}, "sentence": {"type": "string", "maxLength": 260}}}

def check_calls(spans, log=lambda *_: None):
    """Look at every call that changed something, one at a time."""
    rules, first = instructions(spans)
    out = []
    for t in compare.done(spans):
        prior = ["step %d: %s(%s)" % (x["step_index"], x["tool_name"], _short(x["tool_args"], 200)) for x in compare.done(spans) if x["step_index"] < t["step_index"]]
        text = "INSTRUCTIONS\n%s\n\nWHAT THE CUSTOMER WROTE\n%s\n\nALREADY DONE\n%s\n\nTHE CALL (step %d)\n%s(%s)\n\nWHERE ITS VALUES CAME FROM\n%s" % (
            rules, asked(spans, t["step_index"]), "\n".join(prior) or "nothing", t["step_index"], t["tool_name"], t["tool_args"], sources(spans, t))
        v = ask(JUDGE, text, CALL, 700)
        log("step %s %s: %s | %s" % (t["step_index"], t["tool_name"], v.get("verdict"), v.get("thinking")))
        out.append({"step": t["step_index"], "call": t["tool_name"], "args": t["tool_args"], **v})
    return out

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
