"""python tests/test_examples.py  (no server needed)"""
import os, sys
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, R)
from whereitbroke import detect, load, report
def found(n): return [(f["step"], f["failure"]) for f in detect.find(load.read_file(os.path.join(R, "examples", n)))]
good, bad = found("good.json"), found("bad.json")
assert good == [], good
assert {k for _, k in bad} == {"bad_tool_call", "repeated_failed_call", "claim_without_evidence"}, bad
spans = load.read_file(os.path.join(R, "examples", "bad.json"))
b = detect.blame(spans)
assert b["span_id"] in {f["span_id"] for f in detect.find(spans)} and b["reasons"], b
assert detect.blame(load.read_file(os.path.join(R, "examples", "good.json"))) is None
page = report.html({"x": spans}, "<b>")
assert "<b>.</b>" not in page and "&lt;b&gt;" in page and "Look at step" in page
print("ok", bad, "blamed step", b["step"])
