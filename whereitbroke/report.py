"""One self-contained HTML page: for each run, the step to look at first and the recorded text behind it."""
from html import escape
from . import detect

PLAIN = {"bad_tool_call": "Called a tool in a way it does not accept", "repeated_failed_call": "Repeated a call that had already failed",
         "repeated_call": "Repeated a call and got the same result", "broken_code_or_format": "Wrote output that could not be parsed or run",
         "tool_or_service_failure": "The tool failed on its own side", "model_service_failure": "The model provider failed",
         "missing_required_marker": "Left out a marker the prompt asks for", "answered_without_looking": "Answered without looking anything up",
         "answered_after_failure": "Answered straight after a failed look-up", "announced_but_not_called": "Announced a tool but never called it",
         "asked_for_something_missing": "Asked for something that was not there", "claim_without_evidence": "Claimed a check that no tool had made"}
CSS = """:root{--bg:#f7f8f6;--card:#fff;--ink:#1c2321;--dim:#5d6864;--line:#dbe0dc;--cell:#cfd6d1;--hit:#b3261e;--near:#c98a1b;--code:#f0f3f0}
@media(prefers-color-scheme:dark){:root{--bg:#141817;--card:#1c2220;--ink:#e6ebe8;--dim:#9aa6a1;--line:#313a37;--cell:#3b4642;--hit:#ff8a7f;--near:#e3b155;--code:#141817}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}main{max-width:860px;margin:0 auto;padding:32px 16px 64px}
h1{font-size:1.6rem;line-height:1.2;margin:0 0 4px}h2{font-size:1.2rem;line-height:1.3;margin:0}p{margin:0}.dim{color:var(--dim);font-size:.9rem}
article{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px;margin-top:20px}article>*+*{margin-top:14px}
.id{font-family:ui-monospace,Consolas,monospace;font-size:.8rem;color:var(--dim);overflow-wrap:anywhere}
.strip{display:flex;flex-wrap:wrap;gap:3px;padding:0;list-style:none}.strip li{width:14px;height:22px;border-radius:3px;background:var(--cell)}
.strip .near{background:none;border:2px solid var(--near)}.strip .hit{background:var(--hit);width:22px}
.why{padding:0;margin-bottom:0;list-style:none}.why li+li{margin-top:8px}.why b{display:block}
details{border-top:1px solid var(--line);padding-top:10px}summary{cursor:pointer;font-weight:600}
pre{background:var(--code);padding:12px;border-radius:6px;font:13px/1.5 ui-monospace,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:340px;overflow:auto;margin:8px 0 0}
.key{display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center;margin-top:16px}.key span::before{content:"";display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px;background:var(--cell)}
.key .k1::before{background:var(--hit)}.key .k2::before{background:none;border:2px solid var(--near)}.clean{overflow-wrap:anywhere}"""

def _sentence(text, n=300):
    text = " ".join(text.split())
    text = text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + " […]"
    return text[:1].upper() + text[1:]

def _count(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")

def _cut(text, n, end=False):
    text = (text or "").strip()
    return text if len(text) <= n else ("[…] " + text[-n:] if end else text[:n] + " […]")

def _block(title, text, opened=False):
    return "<details%s><summary>%s</summary><pre>%s</pre></details>" % (" open" if opened else "", escape(title), escape(text)) if text else ""

def _run(spans, findings):
    b, by = detect.blame(spans, findings), {s["span_id"]: s for s in spans}
    hit, r = by[b["span_id"]], detect.Run(spans)
    marked = {f["span_id"] for f in findings}
    cells = "".join('<li%s title="step %s: %s"></li>' % (' class="hit"' if s is hit else ' class="near"' if s["span_id"] in marked else "", s["step_index"], escape(s["name"], True)) for s in spans)
    why = "".join("<li><b>%s</b>%s</li>" % (escape(PLAIN.get(x["failure"], x["failure"])), escape(_sentence(x["why"]))) for x in b["reasons"])
    back = [s for s in spans if s["kind"] == "TOOL" and r.caller(s) is hit]
    came = "\n\n".join("%s (step %s, %s)\n%s" % (s["tool_name"], s["step_index"], s["status"], _cut(s["status_message"] or s["tool_result"], 1500)) for s in back[:4] if s["status_message"] or s["tool_result"])
    earlier = "".join("<li>step %s: %s</li>" % (x["step"], escape(PLAIN.get(x["failure"], x["failure"]).lower())) for x in b["before"][:12])
    return """<article><p class="id">run %s</p><h2>Look at step %s of %s first: %s</h2><ol class="strip" role="img" aria-label="%s steps, step %s blamed">%s</ol><ul class="why">%s</ul>%s%s%s%s</article>""" % (
        escape(b["trace_id"]), b["step"], spans[-1]["step_index"], escape(b["name"]), len(spans), b["step"], cells, why,
        _block("What this step wrote", _cut(hit["output_text"] or hit["tool_args"], 3000, True), True), _block("What came back", came, True),
        _block("What it had just read", _cut(hit["input_text"], 2500, True)),
        "<details><summary>Earlier findings in this run (%d)</summary><ul>%s</ul></details>" % (len(b["before"]), earlier) if earlier else "")

def html(runs, project=""):
    found = {t: detect.find(s) for t, s in runs.items()}
    bad = [t for t in runs if found[t]]
    clean = [t for t in runs if not found[t]]
    return """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Where it broke: %s</title><style>%s</style><main>
<h1>Where it broke</h1><p class="dim">Project %s. %s read, %d with a finding. Every finding points at a recorded step and comes from a fixed rule, not from a language model.</p>
<div class="key dim"><span class="k1">look here first</span><span class="k2">also has a finding</span><span>nothing found</span></div>%s%s</main></html>""" % (
        escape(project), CSS, escape(project), _count(len(runs), "run"), len(bad), "".join(_run(runs[t], found[t]) for t in bad),
        '<article><h2>No failure found in %s</h2><p class="dim">No rule fired. That is not proof that the answer was right.</p><p class="id clean">%s</p></article>' % (_count(len(clean), "run"), "<br>".join(map(escape, clean))) if clean else "")
