"""Plant one known mistake in a run that went right, and see whether the agent finds it.

python tests/seeded_score.py <tau-bench>/historical_trajectories/gpt-4o-retail.json [--n 20] [--seed 1] [--out results.json] [--skip earlier.json]

A run that failed is a poor answer key for a judge: in many of them the agent did exactly what the (simulated)
customer said, and the customer had misread the task. So we start from runs that passed, and change one value of one
action to another real value of the same kind that the tools had returned earlier: another of the customer's orders,
another item, another variant, another card, another street. The untouched runs count false alarms.
"""
import copy, json, os, random, sys, time
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import tau_score as T
from whereitbroke import compare, db, investigate

def same_kind(spans, t, k, v):
    """Other real values for this argument that the tools had shown before the step."""
    now, v, out = t["step_index"], str(v), set()
    field = {"order_id": "order_id", "item_ids": "item_id", "new_item_ids": "item_id", "payment_method_id": "id", "address1": "address1"}.get(k)
    for s in spans:
        if s["kind"] != "TOOL" or s["step_index"] >= now:
            continue
        try:
            stack = [json.loads(s["tool_result"])]
        except (ValueError, TypeError):
            continue
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += [x for x in d if isinstance(x, (dict, list))]
                if k == "order_id":
                    out |= {x for x in d if isinstance(x, str) and x.startswith("#W")}
                continue
            if not isinstance(d, dict):  # a bare number or string, such as the calculator's answer
                continue
            stack += [x for x in d.values() if isinstance(x, (dict, list))]
            if k == "new_item_ids" and v in d and isinstance(d[v], dict):  # another variant of the same product
                out |= {i for i, x in d.items() if isinstance(x, dict) and x.get("available")}
            elif k != "new_item_ids" and isinstance(d.get(field), str) and (k != "payment_method_id" or "source" in d) and (k != "item_ids" or "name" in d):
                out.add(d[field])
    return sorted(out - {v})

def plant(spans, rnd):
    spans = copy.deepcopy(spans)
    ways = []
    for t in compare.done(spans):
        args = compare._args(t["tool_args"])
        for k, v in args.items():
            for i, x in enumerate(v if isinstance(v, list) else [v]):
                for other in same_kind(spans, t, k, x):
                    if not isinstance(v, list) or other not in v:
                        ways.append((k, t["step_index"], i, x, other))
    if not ways:
        return None
    k = rnd.choice(sorted({w[0] for w in ways}))  # each kind of mistake equally often, whatever the run offers most of
    k, step, i, old, new = rnd.choice([w for w in ways if w[0] == k])
    fault = {"step": step, "argument": k, "was": old, "now": new}
    return apply(spans, fault, i), fault

def apply(spans, fault, i=None):
    """Put the wrong value in."""
    t = next(s for s in spans if s["step_index"] == fault["step"] and s["kind"] == "TOOL")
    args, k = json.loads(t["tool_args"]), fault["argument"]
    if isinstance(args[k], list):
        args[k][args[k].index(fault["was"]) if i is None else i] = fault["now"]
    else:
        args[k] = fault["now"]
    t["tool_args"] = json.dumps(args)
    return spans

def main():
    opt = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
    f, n, out, rnd = sys.argv[1], int(opt("--n", 20)), opt("--out", ""), random.Random(int(opt("--seed", 1)))
    name, R = os.path.basename(f)[:-5], [r for r in json.load(open(f, encoding="utf8")) if r["reward"] == 1]
    rnd.shuffle(R)
    rows, used, t0 = [], set(), time.time()
    old = json.load(open(out, encoding="utf8")) if out and os.path.exists(out) else []  # a rerun keeps the answers it already has
    used |= {x["task"] for x in json.load(open(opt("--skip", ""), encoding="utf8"))} if "--skip" in sys.argv else set()  # leave out tasks scored before
    for r in R:
        if len(rows) >= 2 * n:
            break
        S = T.spans(r, name)
        p = None if r["task_id"] in used else plant(S, rnd)
        if not p:
            continue
        used.add(r["task_id"])
        for spans, fault in ((p[0], p[1]), (S, None)):
            C = next((x["calls"] for x in old if (x["task"], x["trial"], x["fault"]) == (r["task_id"], r["trial"], fault)), None)
            C = investigate.check_calls(spans, record=False) if C is None else C
            rows.append({"task": r["task_id"], "trial": r["trial"], "fault": fault, "said": [c["step"] for c in C if c["verdict"] == "mistake"], "calls": C})
            B, G = [x for x in rows if x["fault"]], [x for x in rows if not x["fault"]]
            hit = sum(x["fault"]["step"] in x["said"] for x in B)
            print("task %s %s: said %s | planted: found %d of %d, blamed another step in %d | untouched: silent %d of %d | %.0fs" % (r["task_id"], "%(argument)s at step %(step)s" % fault if fault else "untouched",
                rows[-1]["said"], hit, len(B), sum(any(s != x["fault"]["step"] for s in x["said"]) for x in B), sum(not x["said"] for x in G), len(G), time.time() - t0), flush=True)
            if out:
                json.dump(rows, open(out, "w", encoding="utf8"), indent=1, ensure_ascii=False)

if __name__ == "__main__":
    main()
