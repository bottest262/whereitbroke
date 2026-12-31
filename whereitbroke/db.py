"""Small TrajectDB HTTP client (standard library only)."""
import json, os, urllib.request
URL = os.environ.get("TRAJECTDB_URL", "http://127.0.0.1:4318")

def _post(path, body):
    h = {"content-type": "application/json"}
    if os.environ.get("TRAJECTDB_API_KEY"):
        h["authorization"] = "Bearer " + os.environ["TRAJECTDB_API_KEY"]
    r = urllib.request.Request(URL + path, json.dumps(body).encode(), h)
    try:
        with urllib.request.urlopen(r, timeout=120) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError("TrajectDB %s: %s" % (e.code, e.read().decode()[:600]))

def query(sql):
    return _post("/api/v1/query", {"sql": sql})["rows"]

def insert(spans, project):
    for i in range(0, len(spans), 500):
        _post("/api/v1/spans/batch", {"spans": [{**s, "project_id": project} for s in spans[i:i + 500]]})
