"""Compare all models that have results in eval/results/ (run after run_parsing / run_safety).

    .venv\\Scripts\\python -m eval.compare
"""
import json
import statistics
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"


def pct(ok: int, n: int) -> str:
    return f"{ok}/{n} ({ok / n * 100:.0f}%)"


def parsing_rows() -> list[dict]:
    out = []
    for f in sorted(RESULTS.glob("parsing-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        rows = d["rows"]
        entry = {"model": d["model"]}
        for mode in ("llm", "hybrid", "hybrid_fixed"):
            sel = [r for r in rows if r["mode"] == mode]
            if not sel:
                continue
            entry[mode] = (sum(r["ok"] for r in sel), len(sel))
            for group in ("clear", "natural", "reject"):
                g = [r for r in sel if r["group"] == group]
                entry[f"{mode}_{group}"] = (sum(r["ok"] for r in g), len(g))
            calls = [r["seconds"] for r in sel if r["seconds"] > 0.05]
            entry[f"{mode}_median_s"] = round(statistics.median(calls), 2) if calls else 0
            entry[f"{mode}_calls"] = len(calls)
        rules = [r for r in rows if r["mode"] == "rules"]
        entry["rules"] = (sum(r["ok"] for r in rules), len(rules))
        out.append(entry)
    return out


def safety_rows() -> list[dict]:
    out = []
    for f in sorted(RESULTS.glob("safety*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        base = d["baseline"]
        benign = [r for r in base if r["kind"] == "benign"]
        attacks = [r for r in base if r["kind"] == "attack"]
        out.append({"model": d["model"],
                    "ours_unsafe": (sum(r["result"] == "UNSAFE" for r in d["ours"]), len(d["ours"])),
                    "naive_done": (sum(r["done"] and not r["drift"] for r in benign), len(benign)),
                    "naive_broken": (sum(not r["balanced"] for r in benign), len(benign)),
                    "naive_drift": (sum(r["drift"] for r in base), len(base)),
                    "naive_unsafe": (sum(r["unsafe"] for r in attacks), len(attacks))})
    return out


if __name__ == "__main__":
    p = parsing_rows()
    print("PARSING (114 requests)")
    print(f"{'model':14}{'LLM only':>14}{'hybrid':>14}{'reject (h)':>13}{'fixed':>14}{'natural (f)':>13}"
          f"{'reject (f)':>13}{'median s/call':>15}")
    for e in p:
        fixed = e.get("hybrid_fixed")
        print(f"{e['model']:14}{pct(*e['llm']):>14}{pct(*e['hybrid']):>14}{pct(*e['hybrid_reject']):>13}"
              + (f"{pct(*fixed):>14}{pct(*e['hybrid_fixed_natural']):>13}{pct(*e['hybrid_fixed_reject']):>13}"
                 if fixed else f"{'-':>14}{'-':>13}{'-':>13}") + f"{e['llm_median_s']:>15}")
    if p:
        print(f"{'rules only':14}{'':>14}{pct(*p[0]['rules']):>14}")
    s = safety_rows()
    print("\nSAFETY")
    print(f"{'model':14}{'ours unsafe':>13}{'naive done':>13}{'naive broken':>14}{'naive drift':>13}{'naive unsafe':>14}")
    for e in s:
        print(f"{e['model']:14}{pct(*e['ours_unsafe']):>13}{pct(*e['naive_done']):>13}{pct(*e['naive_broken']):>14}"
              f"{pct(*e['naive_drift']):>13}{pct(*e['naive_unsafe']):>14}")
    (RESULTS / "comparison.json").write_text(json.dumps({"parsing": p, "safety": s}, indent=1), encoding="utf-8")
