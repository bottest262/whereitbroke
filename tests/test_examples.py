"""python tests/test_examples.py  (no server needed)"""
import os, sys
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, R)
from whereitbroke import detect, load
def found(n): return [(f["step"], f["failure"]) for f in detect.find(load.read_file(os.path.join(R, "examples", n)))]
good, bad = found("good.json"), found("bad.json")
assert good == [], good
assert {k for _, k in bad} == {"bad_tool_call", "repeated_failed_call", "claim_without_evidence"}, bad
print("ok", bad)
