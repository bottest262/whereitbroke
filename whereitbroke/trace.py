"""The agent's own steps, recorded the same way as the runs it reads.

They go into TrajectDB (project "whereitbroke-agent"), so `find` can be pointed at the agent itself. If
FI_API_KEY and FI_SECRET_KEY are set they are also sent to Future AGI as OpenInference spans over OTLP.
"""
import json, os, secrets, time, urllib.request
from . import db

class Trace:
    def __init__(self, name, about=""):
        self.id, self.name, self.about, self.spans, self.t0 = secrets.token_hex(16), name, about, [], time.time_ns()
        self.root = secrets.token_hex(8)

    def add(self, kind, name, t0, given, got, ok=True, **more):
        self.spans.append({"trace_id": self.id, "span_id": secrets.token_hex(8), "parent_span_id": self.root, "name": name, "kind": kind, "status": "OK" if ok else "ERROR",
            "status_message": "" if ok else str(got)[:400], "start_ns": t0, "end_ns": time.time_ns(), "step_index": len(self.spans) + 2, "model": more.get("model", ""),
            "input_tokens": more.get("used", {}).get("prompt_tokens", 0), "output_tokens": more.get("used", {}).get("completion_tokens", 0),
            "tool_name": name if kind == "TOOL" else "", "tool_args": given if kind == "TOOL" else "", "tool_result": got if kind == "TOOL" else "",
            "output_text": got, "input_messages": more.get("messages", []), "attributes": {}, "input_text": given})

    def close(self, result):
        root = {"trace_id": self.id, "span_id": self.root, "parent_span_id": None, "name": self.name, "kind": "AGENT", "status": "OK", "status_message": "", "start_ns": self.t0,
            "end_ns": time.time_ns(), "step_index": 1, "model": "", "input_tokens": 0, "output_tokens": 0, "tool_name": "", "tool_args": "", "tool_result": "",
            "output_text": result, "input_messages": [], "attributes": {}, "input_text": self.about}
        db.insert([root] + self.spans, "whereitbroke-agent")
        if os.environ.get("FI_API_KEY") and os.environ.get("FI_SECRET_KEY"):
            self.send([root] + self.spans)
        return self.id

    def send(self, spans):
        def attrs(s):
            a = {"openinference.span.kind": s["kind"], "input.value": s["input_text"], "output.value": s["output_text"]}
            if s["kind"] == "LLM":
                a.update({"llm.model_name": s["model"], "llm.token_count.prompt": s["input_tokens"], "llm.token_count.completion": s["output_tokens"]})
                for i, m in enumerate(s["input_messages"]):
                    a["llm.input_messages.%d.message.role" % i], a["llm.input_messages.%d.message.content" % i] = m["role"], m["content"]
                a["llm.output_messages.0.message.role"], a["llm.output_messages.0.message.content"] = "assistant", s["output_text"]
            if s["tool_name"]:
                a["tool.name"] = s["tool_name"]
            return [{"key": k, "value": {"intValue": str(v)} if isinstance(v, int) else {"stringValue": str(v)}} for k, v in a.items()]
        body = {"resourceSpans": [{"resource": {"attributes": [{"key": k, "value": {"stringValue": v}} for k, v in (("service.name", "whereitbroke"), ("project_name", "whereitbroke"), ("project_type", "observe"))]},
            "scopeSpans": [{"scope": {"name": "whereitbroke"}, "spans": [{"traceId": s["trace_id"], "spanId": s["span_id"], **({"parentSpanId": s["parent_span_id"]} if s["parent_span_id"] else {}),
                "name": s["name"], "kind": 1, "startTimeUnixNano": str(s["start_ns"]), "endTimeUnixNano": str(s["end_ns"]), "attributes": attrs(s), "status": {"code": 1 if s["status"] == "OK" else 2}} for s in spans]}]}]}
        url = os.environ.get("FI_COLLECTOR", "https://api.futureagi.com/tracer/v1/traces")
        urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), {"content-type": "application/json", "X-Api-Key": os.environ["FI_API_KEY"], "X-Secret-Key": os.environ["FI_SECRET_KEY"]}), timeout=60).read()
