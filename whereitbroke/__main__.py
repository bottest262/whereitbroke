"""python -m whereitbroke load <file or folder> --project NAME
python -m whereitbroke find --project NAME [--trace ID] [--json]"""
import argparse, json, sys
from . import db, detect, load

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    p = argparse.ArgumentParser(prog="whereitbroke", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("load"); a.add_argument("path"); a.add_argument("--project", default="runs")
    a = sub.add_parser("find"); a.add_argument("--project", default="runs"); a.add_argument("--trace"); a.add_argument("--json", action="store_true")
    o = p.parse_args()
    if o.cmd == "load":
        n = runs = 0
        for _, spans in load.read_path(o.path):
            if spans:
                db.insert(spans, o.project); n += len(spans); runs += 1
        print("loaded %d runs, %d steps into project %s" % (runs, n, o.project))
        return
    found = {t: detect.find(s) for t, s in detect.runs(o.project, o.trace).items()}
    if o.json:
        print(json.dumps(found, indent=1, ensure_ascii=False)); return
    for t, F in found.items():
        print("\n%s  %s" % (t, "%d finding(s)" % len(F) if F else "no failure found"))
        for f in F:
            print("  step %-4s %-24s %.1f  %s" % (f["step"], f["failure"], f["confidence"], " ".join(f["why"].split())[:170]))
    print("\n%d run(s), %d with findings" % (len(found), sum(map(bool, found.values()))))

if __name__ == "__main__":
    main()
