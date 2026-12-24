"""Scratch: look at the learn (2022-24) and check (2025) blocks only. 2026 stays unseen."""
import csv, gzip
from .features import INFO
from .study import EXITS

def show(path):
    learn, check = [], []
    with gzip.open(path, "rt") as f:
        for r in csv.DictReader(f):
            y = r["date"][:4]
            if y > "2025": continue
            for k in list(r):
                if k.startswith("r:") or k in INFO: r[k] = float(r[k])
            (check if y == "2025" else learn).append(r)
    print("rows", len(learn), len(check))
    mean = lambda x: sum(x) / len(x) if x else 0
    ex = ["r:" + e for e in EXITS]
    for s in sorted({r["setup"] for r in learn}):
        a, b = [r for r in learn if r["setup"] == s], [r for r in check if r["setup"] == s]
        print("SETUP %-15s n=%6d/%5d | " % (s, len(a), len(b)) + " | ".join("%+.3f/%+.3f" % (mean([r[e] for r in a]), mean([r[e] for r in b])) for e in ex))
    # features: quintile / value means of the average over setups, per exit 'trail' and 'wide 2R'
    for e in (ex[0], ex[2], ex[3], ex[4]):
        print("== FEATURES", e, "base %+.3f/%+.3f" % (mean([r[e] for r in learn]), mean([r[e] for r in check])))
        for k in INFO:
            vals = sorted(r[k] for r in learn)
            u = sorted(set(vals))
            cuts = u[:-1] if len(u) <= 6 else [vals[len(vals) * i // 5] for i in range(1, 5)]
            def b(v): return sum(v > c for c in cuts)
            A, B = [[] for _ in range(len(cuts) + 1)], [[] for _ in range(len(cuts) + 1)]
            for r in learn: A[b(r[k])].append(r[e])
            for r in check: B[b(r[k])].append(r[e])
            print("%-10s cuts %s : " % (k, [round(c, 2) for c in cuts]) + "  ".join("%+.3f/%+.3f" % (mean(x), mean(y)) for x, y in zip(A, B)))
