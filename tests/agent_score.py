"""How often is the agent right about single calls? Measured on tau-bench runs already loaded with tau_score.py --load.

python tests/agent_score.py <tau-bench>/historical_trajectories/gpt-4o-retail.json [--n 30] [--out results.json]

Half of the runs failed because of a call the task did not ask for, half passed. The answer key (the task's
own list of required actions) is only used for scoring.
"""
import json, os, random, sys, time
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import tau_score as T
from whereitbroke import compare, investigate

def main():
    opt = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
    f, n, out = sys.argv[1], int(opt("--n", 30)), opt("--out", "")
    name, R = os.path.basename(f)[:-5], json.load(open(f, encoding="utf8"))
    random.Random(7).shuffle(R)
    bad, good = [], []
    for r in R:
        S = T.spans(r, name)
        if not [t for t in compare.done(S) if not t["tool_name"].startswith("transfer")]:
            continue
        if r["reward"] == 1:
            good.append((r, S, None))
        elif T.answer(r, S)[0] == "different_action":
            bad.append((r, S, T.answer(r, S)[1]))
    rows, t0 = [], time.time()
    for pair in zip(bad[:n], good[:n]):
        for r, S, want in pair:
            C = investigate.check_calls(S)
            first = next((c["step"] for c in C if c.get("verdict") == "mistake"), None)
            rows.append({"task": r["task_id"], "trial": r["trial"], "want": want, "said": first, "calls": C})
            B = [x for x in rows if x["want"] is not None]; G = [x for x in rows if x["want"] is None]
            print("task %s %s: said %s | failing runs: right step %d, other step %d, silent %d | passing runs: silent %d of %d | %.0fs" % (r["task_id"], "want %s" % want if want is not None else "passed", first,
                sum(x["said"] == x["want"] for x in B), sum(x["said"] not in (None, x["want"]) for x in B), sum(x["said"] is None for x in B), sum(x["said"] is None for x in G), len(G), time.time() - t0), flush=True)
            if out:
                json.dump(rows, open(out, "w", encoding="utf8"), indent=1, ensure_ascii=False)

if __name__ == "__main__":
    main()
