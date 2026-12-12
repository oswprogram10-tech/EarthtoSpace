"""Compare two diagnose_longrun JSON files. Values are right minus left, not gates."""
import argparse
import json
from pathlib import Path


def _norm_scenario(value):
    return value.replace("\\", "/") if isinstance(value, str) else value


def compare(a, b):
    if _norm_scenario(a["scenario"]) != _norm_scenario(b["scenario"]):
        raise ValueError("different scenario")
    if a["rules"] != b["rules"]:
        raise ValueError("different rules")
    if a["summary"]["weeks"] != b["summary"]["weeks"]:
        raise ValueError("different horizons")
    changes = [k for k in ("ai_enabled", "seed", "environment") if a[k] != b[k]]
    x, y = a["weekly"][-1], b["weekly"][-1]

    def endpoints(group, fields):
        result = {}
        for code in sorted(x[group].keys() | y[group].keys()):
            if code in x[group] and code in y[group]:
                result[code] = {k: y[group][code][k]-x[group][code][k] for k in fields}
            else:
                result[code] = "UNKNOWN"
        return result

    delta = {k: y[k]-x[k] for k in ("money", "population")}
    delta["countries"] = endpoints("countries", ("population", "treasury", "pop_cash", "investment"))
    delta["outposts"] = endpoints("outposts", ("population", "ice", "deficit"))
    delta["mean_ms"] = {k: v["mean"]-a["summary"]["timing"][k]["mean"]
                        for k, v in b["summary"]["timing"].items()}
    return dict(scenario=a["scenario"], weeks=x["week"], changed_inputs=changes,
                delta=delta, equal_hashes={k: v == b["hashes"][k] for k, v in a["hashes"].items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs=2)
    paths = parser.parse_args().files
    result = compare(*(json.loads(path.read_text(encoding="utf-8")) for path in paths))
    print(json.dumps(dict(files=list(map(str, paths)), **result), indent=2))
