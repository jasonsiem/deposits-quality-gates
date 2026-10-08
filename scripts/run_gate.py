"""Run the same steps as .github/workflows/quality-gate.yml, locally.

    python scripts/run_gate.py                     # compare contract against main
    python scripts/run_gate.py --base-ref main --log evidence/gate_main.txt

Like CI, the two jobs are independent: a failure in data-tests does not stop
contract-validation, but within a job a failed step skips the rest. Each job
starts from an empty data/ directory, as a fresh runner would. Exit code is
non-zero if any step failed -- same as the PR check.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
# Mirrors `if: success() || failure()` in the workflow: reported even after
# the data validation fails, so a PR shows every contract problem at once.
ALWAYS_RUN = {"policy diff"}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base-ref", default="main", help="git ref holding the base contract")
    p.add_argument("--log", type=Path, help="also write the full transcript here")
    a = p.parse_args()

    env = {**os.environ, "LARKSPUR_DATA_DIR": "data", "PYTHONUTF8": "1"}
    base_contract = Path(tempfile.gettempdir()) / "larkspur_base.contract.yaml"
    show = subprocess.run(["git", "show", f"{a.base_ref}:contracts/accounts.contract.yaml"],
                          cwd=ROOT, capture_output=True, text=True)
    base_contract.write_text(show.stdout, encoding="utf-8") if show.returncode == 0 else None
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True).stdout.strip() or "(no git)"
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                         capture_output=True, text=True).stdout.strip()

    validate = [PY, "contracts/validate_contract.py", "validate",
                "--contract", "contracts/accounts.contract.yaml", "--data", "data/staging/accounts.csv",
                "--ref", "staging.customers=data/staging/customers.csv",
                "--ref", "staging.dim_branch=data/staging/dim_branch.csv",
                "--report", "reports/contract_report.json"]
    steps = [
        ("data-tests", "generate extract", [PY, "data_gen/generate_core_banking.py", "--out", "data/raw"]),
        ("data-tests", "build staging + marts", [PY, "-m", "pipeline.run", "--data", "data"]),
        ("data-tests", "pytest (layered suite)", [PY, "-m", "pytest", "-q", "--tb=short", "--junitxml=reports/junit.xml"]),
        ("contract-validation", "generate extract", [PY, "data_gen/generate_core_banking.py", "--out", "data/raw"]),
        ("contract-validation", "build staging only", [PY, "-m", "pipeline.run", "--data", "data", "--only", "staging"]),
        ("contract-validation", "validate data vs contract", validate),
        ("contract-validation", "policy diff",
         [PY, "contracts/validate_contract.py", "diff", "--base", str(base_contract),
          "--head", "contracts/accounts.contract.yaml"] if show.returncode == 0 else None),
    ]

    out_lines = [f"== quality gate on branch {branch} @ {sha} (policy diff base: {a.base_ref}) =="]
    results = []
    current_job, job_failed = None, False
    for job, name, cmd in steps:
        if job != current_job:  # fresh runner per job
            current_job, job_failed = job, False
            shutil.rmtree(ROOT / "data", ignore_errors=True)
        out_lines.append(f"\n--- [{job}] {name} ---")
        if job_failed and name not in ALWAYS_RUN:
            out_lines.append("skipped: an earlier step in this job failed")
            results.append((job, name, "SKIP (blocked)"))
            continue
        if cmd is None:
            out_lines.append("skipped: no base contract")
            results.append((job, name, "SKIP"))
            continue
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
        out_lines.append((r.stdout + r.stderr).rstrip())
        results.append((job, name, "PASS" if r.returncode == 0 else f"FAIL (exit {r.returncode})"))
        job_failed = r.returncode != 0

    out_lines.append("\n== summary ==")
    for job in ("data-tests", "contract-validation"):
        job_ok = not any(s.startswith("FAIL") for j, _, s in results if j == job)
        out_lines.append(f"{'PASS' if job_ok else 'FAIL'}  {job}")
        out_lines += [f"        {s:<16}{n}" for j, n, s in results if j == job]
    failed = any(s.startswith("FAIL") for *_, s in results)
    out_lines.append(f"\nMERGE {'BLOCKED' if failed else 'ALLOWED'}")

    text = "\n".join(out_lines)
    print(text)
    if a.log:
        a.log.parent.mkdir(parents=True, exist_ok=True)
        a.log.write_text(text + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
