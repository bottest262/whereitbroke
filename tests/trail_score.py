"""Score the detectors against TRAIL (human labels). python tests/trail_score.py <trail>/benchmarking dev|test"""
import sys, os, re, json, glob, hashlib
from collections import defaultdict, Counter
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whereitbroke import detect
def doc(p):
    t = open(p, encoding="utf8").read()
    try: return json.loads(t)
    except ValueError: return json.loads(re.sub(r",(\s*[\]}])", r"\1", t), strict=False)
root, part = sys.argv[1], sys.argv[2]
side = lambda t: "dev" if int(hashlib.sha256(t.encode()).hexdigest(), 16) % 2 == 0 else "test"
lab = defaultdict(list)
for p in glob.glob(root + "/processed_annotations_*/*.json"):
    for e in doc(p)["errors"]: lab[os.path.basename(p)[:-5], e["location"]].append(e["category"].strip().lower())
P = sys.argv[3].split(",") if len(sys.argv) > 3 else ["trail_gaia", "trail_swe"]
T = {t: s for p in P for t, s in detect.runs(p).items()}
T = {t: s for t, s in T.items() if side(t) == part}
truth = {k for k in lab if k[0] in T}
F = [f for s in T.values() for f in detect.find(s)]
hit = lambda f: (f["trace_id"], f["span_id"]) in truth
flagged = {(f["trace_id"], f["span_id"]) for f in F}
tp = len(flagged & truth); P, R = tp / max(1, len(flagged)), tp / len(truth)
llm = [(s["trace_id"], s["span_id"]) for S in T.values() for s in S if s["kind"] in ("LLM", "TOOL")]
base = len(truth) / len(llm)
print(f"{part}: {len(T)} runs, {len(truth)} labelled steps, flagged {len(flagged)}, precision {P:.2f}, recall {R:.2f}, F1 {2*P*R/max(1e-9,P+R):.2f} | random step is labelled {base:.2f}")
for k, n in Counter(f["failure"] for f in F).most_common():
    G = [f for f in F if f["failure"] == k]; print(f"  {k:26} {n:4} precision {sum(map(hit, G))/n:.2f}", Counter(c for f in G for c in set(lab.get((f['trace_id'], f['span_id']), []))).most_common(3))
serious = defaultdict(set)
for p in glob.glob(root + "/processed_annotations_*/*.json"):
    for e in doc(p)["errors"]:
        if str(e.get("impact", "")).upper() == "HIGH": serious[os.path.basename(p)[:-5]].add(e["location"])
R = [(t, s) for t, s in T.items() if any(k[0] == t for k in truth)]
B = [(t, detect.blame(s)) for t, s in R]
share = lambda S: sum(sum(x["span_id"] in S(t) for x in s if x["kind"] in ("LLM", "TOOL")) / sum(x["kind"] in ("LLM", "TOOL") for x in s) for t, s in R) / len(R)
anyl = lambda t: {k[1] for k in truth if k[0] == t}
print(f"one blamed step per run ({len(R)} runs with labels): labelled {sum(bool(b) and b['span_id'] in anyl(t) for t, b in B)/len(R):.2f} (random {share(anyl):.2f}), "
      f"labelled serious {sum(bool(b) and b['span_id'] in serious[t] for t, b in B)/len(R):.2f} (random {share(lambda t: serious[t]):.2f}), nothing found in {sum(b is None for _, b in B)}")
