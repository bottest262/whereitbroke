"""Does `compare` find the action that made a run fail? Measured on repeated runs of tau-bench tasks.

python tests/tau_score.py <tau-bench>/historical_trajectories/gpt-4o-retail.json [more files] [--load PROJECT] [--show N]

The answer key is each task's own list of required actions. `compare` never sees it: it only gets the
runs of the same task that passed.
"""
import hashlib, json, os, sys
from collections import Counter, defaultdict
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whereitbroke import compare, db

def spans(r, name):
    tid = hashlib.md5(("%s/%s/%s" % (name, r["task_id"], r["trial"])).encode()).hexdigest()
    S, t = [], 1735689600 * 10**9 + r["task_id"] * 10**12 + r["trial"] * 10**11
    def add(kind, nm, parent, **k):
        i = len(S)
        S.append({"trace_id": tid, "span_id": tid[:8] + "%08x" % i, "parent_span_id": parent, "name": nm, "kind": kind, "status": "OK", "status_message": "", "step_index": i, "start_ns": t + i * 10**9,
                  "end_ns": t + (i + 1) * 10**9, "tool_name": "", "tool_args": "", "tool_result": "", "output_text": "", "input_text": "", "input_messages": [], "attributes": {}, **k})
        return S[-1]
    root, heard, calls = add("AGENT", name, None)["span_id"], [], {}
    for m in r["traj"]:
        c = m.get("content")
        c = c if isinstance(c, str) else "\n".join(x.get("text") or "" for x in c or [] if isinstance(x, dict))
        if m["role"] == "assistant":
            add("LLM", "decide", root, output_text=c, input_text="\n".join(heard), input_messages=[{"role": "user", "content": "\n".join(heard)}]); heard = []
            for k in m.get("tool_calls") or []:
                calls[k["id"]] = add("TOOL", k["function"]["name"], root, tool_name=k["function"]["name"], tool_args=k["function"]["arguments"] if isinstance(k["function"]["arguments"], str) else json.dumps(k["function"]["arguments"]))
        else:
            heard.append(c)
            if m["role"] == "tool" and m.get("tool_call_id") in calls:
                bad = c.lower().startswith("error")
                calls[m["tool_call_id"]].update(tool_result=c, status="ERROR" if bad else "OK", status_message=c if bad else "")
    S[0]["end_ns"] = S[-1]["end_ns"]
    return S

def answer(r, S):
    """The first action the task did not ask for, or else the first one that is missing."""
    need = [compare.key({"tool_name": a["name"], "tool_args": json.dumps(a["kwargs"])}) for a in r["info"]["task"]["actions"]]
    need = [k for k in need if not compare.looks_only(k[0]) and not k[0].startswith("transfer")]
    did = [t for t in compare.done(S) if not t["tool_name"].startswith("transfer")]
    for t in did:
        if compare.key(t) not in need:
            return "different_action", t["step_index"]
    for k in need:
        if k not in [compare.key(t) for t in did]:
            return "missing_action", k
    return "different_answer", None

def main():
    show = int(sys.argv[sys.argv.index("--show") + 1]) if "--show" in sys.argv else 0
    proj = sys.argv[sys.argv.index("--load") + 1] if "--load" in sys.argv else None
    files = [a for a in sys.argv[1:] if a.endswith(".json")]
    n, hit, base, quiet, got = Counter(), Counter(), Counter(), Counter(), Counter()
    for f in files:
        name = os.path.basename(f)[:-5]
        by = defaultdict(list)
        for r in json.load(open(f, encoding="utf8")):
            S = spans(r, name); by[r["task_id"]].append((r, S))
            if proj:
                db.insert([{k: v for k, v in s.items() if k != "input_text"} for s in S], proj)
        for runs in by.values():
            good = [S for r, S in runs if r["reward"] == 1]
            for r, S in runs:
                if r["reward"] == 1:
                    rest = [g for g in good if g is not S]
                    if rest:
                        c = compare.split(S, rest); quiet[c["kind"]] += 1
                    continue
                if not good:
                    continue
                kind, what = answer(r, S); c = compare.split(S, good); n[kind] += 1; got[kind, c["kind"]] += 1
                acts = compare.done(S)
                if kind == "different_action":
                    ok = c["kind"] == kind and c["step"] == what
                    base[kind] += bool(acts) and acts[-1]["step_index"] == what
                    if len(acts) > 1:
                        n["  with 2+ actions"] += 1; hit["  with 2+ actions"] += ok; base["  with 2+ actions"] += acts[-1]["step_index"] == what
                elif kind == "missing_action":
                    ok = c["kind"] in (kind, "different_action") and any(compare.key({"tool_name": m["call"], "tool_args": m["args"]}) == what for m in c["missing"][:1])
                else:
                    ok = c["kind"] == kind
                hit[kind] += ok
                if show and not ok:
                    show -= 1; print(name, r["task_id"], r["trial"], kind, str(what)[:200], "| said", c["kind"], c["step"], c.get("call"), str(c.get("fields"))[:300])
    total = sum(v for k, v in n.items() if k[0] != " ")
    for k in sorted(n, key=lambda k: (k.strip() != k, k)):
        print("%-17s %3d runs  found %.2f" % (k, n[k], hit[k] / n[k]) + ("  (always naming the last action: %.2f)" % (base[k] / n[k]) if k in base else ""))
    print("all failing       %3d runs  found %.2f" % (total, sum(v for k, v in hit.items() if k[0] != " ") / max(1, total)))
    print("passing runs compared with the other passing runs: %d, nothing reported in %.2f %s" % (sum(quiet.values()), quiet[None] / max(1, sum(quiet.values())), dict(quiet)))
    print("confusion", dict(got))

if __name__ == "__main__":
    main()
