"""Promote verified updates only; never add or remove catalog entries."""
import copy
import json
from pathlib import Path
from audit import BASE, OUT, validate_baseline, version, digest, write

def promote(base, candidates, report):
    old = {p["id"]: p for p in base["packages"]}
    validate_baseline(base["packages"])
    evidence = {(v["id"], v["version"], v["sha256"]): v for v in report["verified"] if v["kind"] == "update"}
    result = copy.deepcopy(base)
    for i, p in enumerate(result["packages"]):
        ident = p["id"]
        choices = [c for c in candidates["packages"] if c["id"] == ident]
        if len(choices) != 1:
            continue
        c = choices[0]
        m, prev = c["manifest"], p["manifest"]
        if version(m["version"]) <= version(prev["version"]):
            continue
        if prev.get("rootRequired") is not False or m.get("rootRequired") is not False:
            continue
        if not prev.get("sourceUrl") or prev["sourceUrl"].rstrip("/") != m.get("sourceUrl", "").rstrip("/"):
            continue
        if prev.get("type") != m.get("type") or p.get("requirements") != c.get("requirements"):
            continue
        e = evidence.get((ident, m["version"], digest(m)))
        if not e or e["bytes"] != m.get("ipkSize", e["bytes"]):
            continue
        if any(digest(q["manifest"]) == digest(m) for q in result["packages"] if q["id"] != ident):
            continue
        # Preserve catalog presentation and existing restrictions.
        p["manifest"].update({k: m[k] for k in ("version", "ipkUrl", "ipkHash")})
        p["manifest"]["ipkSize"] = e["bytes"]
        print("Approved:", ident, prev.get("version"), digest(m))
    validate_baseline(result["packages"])
    assert set(old) == {p["id"] for p in result["packages"]}
    return result

if __name__ == "__main__":
    base = json.loads((BASE / "apps.json").read_text())
    result = promote(base, json.loads((OUT / "candidates.json").read_text()), json.loads((OUT / "report.json").read_text()))
    if result != base:
        write(BASE / "apps.json", result)
