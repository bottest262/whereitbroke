"""python -m whereitbroke load <file or folder> --project NAME
python -m whereitbroke find --project NAME [--trace ID] [--json]
python -m whereitbroke report --project NAME [--trace ID] [--out report.html]
python -m whereitbroke compare --project NAME --bad ID --good ID [ID ...] [--json] [--out compare.html]
python -m whereitbroke investigate --project NAME --trace ID [--json]   (needs a language model, see README)"""
import argparse, json, sys
from . import compare, db, detect, investigate, load, report

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    p = argparse.ArgumentParser(prog="whereitbroke", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("load"); a.add_argument("path"); a.add_argument("--project", default="runs")
    a = sub.add_parser("find"); a.add_argument("--project", default="runs"); a.add_argument("--trace"); a.add_argument("--json", action="store_true")
    a = sub.add_parser("report"); a.add_argument("--project", default="runs"); a.add_argument("--trace"); a.add_argument("--out", default="report.html")
    a = sub.add_parser("compare"); a.add_argument("--project", default="runs"); a.add_argument("--bad", required=True); a.add_argument("--good", required=True, nargs="+"); a.add_argument("--json", action="store_true"); a.add_argument("--out")
    a = sub.add_parser("investigate"); a.add_argument("--project", default="runs"); a.add_argument("--trace", required=True); a.add_argument("--json", action="store_true")
    o = p.parse_args()
    if o.cmd == "load":
        n = runs = 0
        for _, spans in load.read_path(o.path):
            if spans:
                db.insert(spans, o.project); n += len(spans); runs += 1
        print("loaded %d runs, %d steps into project %s" % (runs, n, o.project))
        return
    if o.cmd == "report":
        runs = detect.runs(o.project, o.trace)
        with open(o.out, "w", encoding="utf8") as f:
            f.write(report.html(runs, o.project))
        print("wrote %s (%d runs)" % (o.out, len(runs)))
        return
    if o.cmd == "compare":
        got = {t: detect.runs(o.project, t).get(t) for t in [o.bad, *o.good]}
        lost = [t for t, s in got.items() if not s]
        if lost:
            sys.exit("no such run in project %s: %s" % (o.project, ", ".join(lost)))
        c = compare.split(got[o.bad], [got[t] for t in o.good])
        c["shared_steps"] = {t: compare.shared(o.bad, t) for t in o.good}
        if o.out:
            with open(o.out, "w", encoding="utf8") as f:
                f.write(report.compare_html(c, got[o.bad], {t: got[t] for t in o.good}, o.project))
            print("wrote %s" % o.out); return
        if o.json:
            print(json.dumps(c, indent=1, ensure_ascii=False)); return
        print("%s\n%s\nTrajectDB lines up the first %d steps with the good run that stays closest." % (o.bad, compare.explain(c), max(c["shared_steps"].values())))
        return
    if o.cmd == "investigate":
        run = detect.runs(o.project, o.trace).get(o.trace) or sys.exit("no such run in project %s: %s" % (o.project, o.trace))
        rows = investigate.check_calls(run)
        if o.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False)); return
        print(investigate.explain(rows)); return
    spans = detect.runs(o.project, o.trace)
    found = {t: detect.find(s) for t, s in spans.items()}
    if o.json:
        print(json.dumps(found, indent=1, ensure_ascii=False)); return
    for t, F in found.items():
        b = detect.blame(spans[t], F)
        print("\n%s  %s" % (t, "look at step %s first (%s)" % (b["step"], b["name"]) if b else "no failure found"))
        for f in F:
            print("  step %-4s %-27s %s" % (f["step"], f["failure"], " ".join(f["why"].split())[:170]))
    print("\n%d run(s), %d with findings" % (len(found), sum(map(bool, found.values()))))

if __name__ == "__main__":
    main()
