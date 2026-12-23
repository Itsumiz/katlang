#!/usr/bin/env python3
"""AI-native benchmark harness: first-pass compile rate over tasks.json.

For each task, run `katc check <solution> --json` exactly once (that is
the "first pass": no fix-up iteration) and record whether it compiles
and whether it is warning-free. With --run, also execute each solution
with `katc run` and compare stdout against expected_stdout in
tasks.json, which catches solutions that compile but are wrong.

Usage:
    python3 bench/ai_tasks/run_ai_tasks.py           # check only
    python3 bench/ai_tasks/run_ai_tasks.py --run     # check + run + diff
    python3 bench/ai_tasks/run_ai_tasks.py --json-out results.json

Exit code is 1 if any solution fails to compile (or, with --run, any
run output differs). See README.md for what this does and does not
measure -- in particular, the shipped solutions were authored with the
docs in hand, not produced by an external AI in one shot.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def check_one(path, timeout):
    r = subprocess.run(KATC + ["check", path, "--json"],
                       capture_output=True, text=True, timeout=timeout)
    try:
        payload = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "warnings": 0, "errors": 1,
                "detail": f"katc check produced no JSON "
                          f"(exit {r.returncode}): "
                          f"{(r.stdout + r.stderr).strip()[:400]}"}
    diags = payload.get("diagnostics", [])
    warnings = sum(1 for d in diags if d.get("severity") == "warning")
    errors = sum(1 for d in diags if d.get("severity") != "warning")
    detail = ""
    if not payload.get("ok"):
        detail = "; ".join(
            f"{d.get('code')} line {d.get('line')}: {d.get('message')}"
            for d in diags if d.get("severity") != "warning")[:400]
    return {"ok": bool(payload.get("ok")) and r.returncode == 0,
            "warnings": warnings, "errors": errors, "detail": detail}


def run_one(path, expected, timeout):
    r = subprocess.run(KATC + ["run", path],
                       capture_output=True, text=True, timeout=timeout)
    got = r.stdout.strip()
    ok = r.returncode == 0 and got == expected.strip()
    detail = ""
    if not ok:
        detail = (f"exit {r.returncode}; expected {expected.strip()!r}, "
                  f"got {got!r}; stderr: {r.stderr.strip()[:300]}")
    return {"ok": ok, "detail": detail}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", action="store_true",
                    help="also run each solution and diff stdout "
                         "against expected_stdout")
    ap.add_argument("--timeout", type=int, default=60,
                    help="per-task subprocess timeout seconds")
    ap.add_argument("--json-out", default=None,
                    help="write machine-readable results to this path")
    args = ap.parse_args(argv)

    with open(os.path.join(HERE, "tasks.json"), encoding="utf-8") as f:
        tasks = json.load(f)

    results = []
    for task in tasks:
        path = os.path.join(HERE, task["solution"])
        entry = {"id": task["id"], "slug": task["slug"],
                 "category": task["category"],
                 "difficulty": task["difficulty"]}
        try:
            entry["check"] = check_one(path, args.timeout)
        except subprocess.TimeoutExpired:
            entry["check"] = {"ok": False, "warnings": 0, "errors": 1,
                              "detail": f"check timed out "
                                        f"({args.timeout}s)"}
        if args.run and entry["check"]["ok"]:
            try:
                entry["run"] = run_one(path, task["expected_stdout"],
                                       args.timeout)
            except subprocess.TimeoutExpired:
                entry["run"] = {"ok": False,
                                "detail": f"run timed out "
                                          f"({args.timeout}s)"}
        results.append(entry)
        mark = "ok  " if entry["check"]["ok"] else "FAIL"
        warn = (f" ({entry['check']['warnings']} warning(s))"
                if entry["check"]["warnings"] else "")
        run_mark = ""
        if "run" in entry:
            run_mark = " run=ok" if entry["run"]["ok"] else " run=FAIL"
        print(f"[{mark}] {task['id']:02d} {task['slug']:<22} "
              f"{task['category']:<14} {task['difficulty']}{warn}"
              f"{run_mark}")
        for phase in ("check", "run"):
            detail = entry.get(phase, {}).get("detail")
            if detail:
                print(f"       {phase}: {detail}")

    n = len(results)
    compiled = sum(1 for r in results if r["check"]["ok"])
    clean = sum(1 for r in results
                if r["check"]["ok"] and r["check"]["warnings"] == 0)
    print(f"\nfirst-pass compile rate: {compiled}/{n} "
          f"({compiled / n:.1%})")
    print(f"warning-free rate:       {clean}/{n} ({clean / n:.1%})")
    failed = compiled != n
    if args.run:
        ran = [r for r in results if "run" in r]
        passed = sum(1 for r in ran if r["run"]["ok"])
        print(f"run output match:        {passed}/{len(ran)} "
              f"({passed / max(1, len(ran)):.1%}) of compiled")
        failed = failed or passed != len(ran)

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump({"tasks": n, "compiled": compiled,
                       "warning_free": clean, "results": results},
                      f, indent=2)
            f.write("\n")
        print(f"results written to {args.json_out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
