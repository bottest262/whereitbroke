"""Read recorded agent runs in the common shapes and turn them into TrajectDB spans."""
import json, re, glob, os
from datetime import datetime

KIND = {"LLM": "LLM", "TOOL": "TOOL", "AGENT": "AGENT", "CHAIN": "CHAIN", "RETRIEVER": "RETRIEVER"}

def _iso_ns(t):
    if isinstance(t, (int, float)):
        return int(t)
    m = re.match(r"(.*?)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?$", str(t))
    base = datetime.fromisoformat(m.group(1) + "+00:00")
    return int(base.timestamp()) * 10**9 + int(((m.group(2) or "0") + "0" * 9)[:9])

def _dur_ns(d):
    if not d:
        return 0
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?$", str(d))
    if not m:
        return 0
    a = [float(x or 0) for x in m.groups()]
    return int((a[0] * 86400 + a[1] * 3600 + a[2] * 60 + a[3]) * 1e9)

def _text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(_text(x.get("text") or x.get("content") or "") if isinstance(x, dict) else str(x) for x in c)
    return "" if c is None else json.dumps(c, ensure_ascii=False)

def _messages(at, side):
    """OpenInference flattens messages into llm.input_messages.<i>.message.<field>."""
    out = {}
    for k, v in at.items():
        m = re.match(r"llm\.%s_messages\.(\d+)\.message\.(.+)$" % side, k)
        if m:
            out.setdefault(int(m.group(1)), {})[m.group(2)] = v
    res = []
    for i in sorted(out):
        d = out[i]
        text = _text(d.get("content", "")) or "\n".join(_text(v) for k, v in sorted(d.items()) if k.startswith("contents.") and k.endswith("text"))
        calls = {}
        for k, v in d.items():
            m = re.match(r"tool_calls\.(\d+)\.tool_call\.function\.(name|arguments)$", k)
            if m:
                calls.setdefault(int(m.group(1)), {})[m.group(2)] = v
        res.append({"role": d.get("role", ""), "content": text, "calls": [calls[c] for c in sorted(calls)]})
    return res

def _tools(at, msgs):
    """Names of the tools and helpers this step was told it can use."""
    names = {str(v) for k, v in at.items() if re.match(r"llm\.tools\.\d+\..*name$", k)}
    for k, v in at.items():
        if re.match(r"llm\.tools\.\d+\..*json_schema$", k):
            names |= set(re.findall(r'"name"\s*:\s*"(\w+)"', _text(v))[:1])
    for m in msgs:
        if m["role"] == "system" or m is msgs[0]:
            names |= set(re.findall(r"^\s*[-*]\s*`?([A-Za-z]\w*_\w+)`?\s*[:(]", m["content"], re.M))
    return sorted(names)[:60]

def _attrs_otlp(items):
    def val(v):
        for k in ("stringValue", "boolValue", "doubleValue"):
            if k in v:
                return v[k]
        if "intValue" in v:
            return int(v["intValue"])
        if "arrayValue" in v:
            return [val(x) for x in v["arrayValue"].get("values", [])]
        return v
    return {a["key"]: val(a["value"]) for a in items or []}

def _span(raw, at, parent, order):
    kind = str(at.get("openinference.span.kind") or raw.get("kind") or at.get("gen_ai.operation.name") or "CHAIN").upper()
    kind = {"CHAT": "LLM", "EXECUTE_TOOL": "TOOL", "INVOKE_AGENT": "AGENT", "SPAN_KIND_INTERNAL": "CHAIN"}.get(kind, kind)
    name = raw.get("span_name") or raw.get("name") or ""
    t0 = _iso_ns(raw.get("timestamp") or raw.get("startTimeUnixNano") or raw.get("start_ns") or raw.get("start_time") or order * 1000)
    t1 = int(raw.get("endTimeUnixNano") or raw.get("end_ns") or 0) or t0 + _dur_ns(raw.get("duration"))
    st = raw.get("status_code") or raw.get("status") or "OK"
    if isinstance(st, dict):
        st = {2: "ERROR", "STATUS_CODE_ERROR": "ERROR"}.get(st.get("code"), "OK")
    msgs, outs = _messages(at, "input"), _messages(at, "output")
    msgs = msgs or [{"role": m.get("role", ""), "content": _text(m.get("content")), "calls": []} for m in raw.get("input_messages") or []]
    ev = []
    for e in raw.get("events") or []:
        if isinstance(e, dict):
            a = e.get("Attributes") or e.get("attributes") or {}
            ev.append(_text(a.get("exception.message") if isinstance(a, dict) else a) or json.dumps(e)[:2000])
    out_text = "\n".join(o["content"] for o in outs) or raw.get("output_text") or _text(at.get("output.value", ""))
    calls = [c for o in outs for c in o["calls"]]
    if kind != "LLM":
        out_text = _text(at.get("output.value", "")) or raw.get("tool_result") or raw.get("output_text") or ""
    return {
        "trace_id": raw.get("trace_id") or raw.get("traceId"), "span_id": raw.get("span_id") or raw.get("spanId"),
        "parent_span_id": raw.get("parent_span_id") or raw.get("parentSpanId") or parent or None,
        "name": name, "kind": kind if kind in KIND else "CHAIN", "status": "ERROR" if str(st).upper().endswith("ERROR") else "OK",
        "status_message": raw.get("status_message") or "; ".join(ev)[:4000], "start_ns": t0, "end_ns": max(t0, t1), "step_index": order,
        "model": at.get("llm.model_name") or raw.get("model") or "", "tool_name": at.get("tool.name") or raw.get("tool_name") or (name if kind == "TOOL" else ""),
        "input_tokens": int(at.get("llm.token_count.prompt") or raw.get("input_tokens") or 0), "output_tokens": int(at.get("llm.token_count.completion") or raw.get("output_tokens") or 0),
        "tool_args": _text(at.get("input.value", "")) or raw.get("tool_args") or "" if kind == "TOOL" else json.dumps(calls, ensure_ascii=False) if calls else "",
        "tool_result": out_text if kind == "TOOL" else "", "output_text": out_text,
        "input_messages": [{"role": m["role"] or "user", "content": m["content"]} for m in msgs],
        "attributes": {"wib.tools": ",".join(_tools(at, msgs))} if kind == "LLM" else {},
        "input_text": msgs[-1]["content"] if msgs else _text(at.get("input.value", "")),
    }

def read_file(path):
    txt = open(path, encoding="utf8").read()
    try:
        d = json.loads(txt)
    except ValueError:
        d = [json.loads(l) for l in txt.splitlines() if l.strip()]
    flat = []
    def nested(s, parent):
        flat.append((s, s.get("span_attributes") or s.get("attributes") or {}, parent))
        for c in s.get("child_spans") or []:
            nested(c, s.get("span_id"))
    if isinstance(d, dict) and "resourceSpans" in d:
        for rs in d["resourceSpans"]:
            for ss in rs.get("scopeSpans", []):
                for s in ss["spans"]:
                    flat.append((s, _attrs_otlp(s.get("attributes")), None))
    else:
        for s in (d.get("spans") if isinstance(d, dict) else d) or []:
            nested(s, None)
    flat.sort(key=lambda x: _iso_ns(x[0].get("timestamp") or x[0].get("startTimeUnixNano") or x[0].get("start_ns") or 0))
    return [_span(s, a if isinstance(a, dict) else _attrs_otlp(a), p, i + 1) for i, (s, a, p) in enumerate(flat)]

def read_path(path):
    files = [path] if os.path.isfile(path) else sorted(glob.glob(os.path.join(path, "**", "*.json*"), recursive=True))
    for f in files:
        yield f, read_file(f)
