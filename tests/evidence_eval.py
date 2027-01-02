"""Is what the agent says about a record really in that record? Scored with Future AGI's Agent Learning Kit.

pip install agent-learning-kit
OPENAI_API_BASE=http://127.0.0.1:8080/v1 OPENAI_API_KEY=none python tests/evidence_eval.py <tau-bench file> <results of seeded_score.py --out> --model openai/local [--n 30]

Every check by `investigate` holds one sentence about a record ("record_shows"). For each action the kit's `faithfulness`
score (here with our own judge prompt) says how far the looked-up records support those sentences. As a control, the same sentences are scored against
the records of an action in another run: if that scores as high, the score says nothing.
Without --model the kit uses a small entailment model (agent-learning-kit[nli]). On records full of ids that failed the
control: 38 of 40 sentences scored the same against the wrong records. So use a language model as the judge.
"""
import json, os, random, sys
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import tau_score as T
from seeded_score import apply
from whereitbroke import compare, investigate

JUDGE = """An agent quotes what it read in some records. Score how far the quotes are supported by these records.
1.0: every value quoted for an argument is in the records, for the same order, item or user. 0.5: about half of the quotes are.
0.0: none is, or the records are about something else. Judge only what the records say, not what is likely.

Records:
{context}

Quotes:
{output}"""

def main():
    from fi.alk.evals import evaluate
    f, res = sys.argv[1], json.load(open(sys.argv[2], encoding="utf8"))
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 30
    runs, name = {(r["task_id"], r["trial"]): r for r in json.load(open(f, encoding="utf8"))}, os.path.basename(f)[:-5]
    said = []
    for x in res:
        spans = T.spans(runs[x["task"], x["trial"]], name)
        if x["fault"]:
            spans = apply(spans, x["fault"])
        facts = {t["step_index"]: investigate.sources(spans, t).split("\n") for t in compare.done(spans)}
        for c in x["calls"]:
            if c["checks"]:
                said.append((c["verdict"], "\n".join("%s: %s." % (k["argument"], k["record_shows"].rstrip(".")) for k in c["checks"]), facts[c["step"]], x["fault"], x["task"]))
    random.Random(1).shuffle(said)
    rows, judge = [], {"prompt": JUDGE, "engine": "llm", "model": sys.argv[sys.argv.index("--model") + 1]} if "--model" in sys.argv else {}
    for i, (verdict, text, facts, fault, task) in enumerate(said[:n]):
        other = next(s for s in said[i + 1:] + said[:i] if s[4] != task)[2]
        a, b = (evaluate("faithfulness", output=text, context="\n".join(c), **judge).score for c in (facts, other))
        rows.append((a, b, verdict, task, text))
        print("%d/%d  %.2f  control %.2f" % (len(rows), n, a, b), file=sys.stderr, flush=True)
    mean = lambda v: sum(v) / max(1, len(v))
    print("%d actions: own records %.2f, other records %.2f; own scores higher in %.2f, equal in %.2f" % (
        len(rows), mean([r[0] for r in rows]), mean([r[1] for r in rows]), mean([r[0] > r[1] for r in rows]), mean([r[0] == r[1] for r in rows])))
    for r in sorted(rows)[:12]:
        print("  %.2f (%.2f)  task %s, %s: %s" % (r[0], r[1], r[3], r[2], " ".join(r[4].split())[:220]))

if __name__ == "__main__":
    main()
