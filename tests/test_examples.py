"""python tests/test_examples.py  (no server needed)"""
import os, sys
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, R)
from whereitbroke import compare, detect, load, report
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
ok = load.read_file(os.path.join(R, "examples", "good.json"))
c = compare.split(spans, [ok])
assert c["kind"] == "missing_action" and c["call"] == "refund", c
assert compare.split(ok, [ok])["kind"] is None
def call(step, name, **a): return {"trace_id": "t", "span_id": "s%d" % step, "parent_span_id": None, "name": name, "kind": "TOOL", "status": "OK", "status_message": "", "step_index": step, "tool_name": name, "tool_args": __import__("json").dumps(a), "tool_result": "done", "output_text": "", "input_text": "", "attributes": {}}
G = [call(1, "get_user", id="u1"), call(2, "set_address", zip="20307", items=["a", "b"])]
B = [call(1, "find_user", id="u1"), call(2, "set_address", items=["b", "a"], zip="20001")]
c = compare.split(B, [G])
assert (c["kind"], c["step"], list(c["fields"])) == ("different_action", 2, ["zip"]), c
assert c["values"][0]["origin"] is None and "20001 appears nowhere" in compare.explain(c)
assert [f["failure"] for f in detect.find(B)] == ["made_up_value"] and "20001" in detect.find(B)[0]["why"], detect.find(B)
B[0]["tool_result"] = "<i>20001</i> was not found"
c = {**compare.split(B, [G]), "shared_steps": {"t": 1}}
page = report.compare_html(c, B, {"t": G}, "<b>")
assert "&lt;i&gt;<mark>20001</mark>" in page and "<i>" not in page and "<b>." not in page, page
print("ok", bad, "blamed step", b["step"])
